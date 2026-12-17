import { useMemo, useState } from "react";
import type { Job, Lang, Notice } from "../api";
import { t } from "../i18n";
import { asOfLabel, isPast } from "../format";
import NoticeCard from "./NoticeCard";

interface Props {
  lang: Lang;
  job: Job;
  onReset: () => void;
}

const HORIZON_HOURS = 48;

function sortKey(n: Notice): number {
  const first = n.start || n.end;
  return first ? Date.parse(first) : Number.MAX_SAFE_INTEGER;
}

export default function Results({ lang, job, onReset }: Props) {
  const s = t(lang);
  const stats = job.stats!;
  const asOf = job.as_of!;
  const lines = (lang === "hi" ? job.digest_lines_hi : job.digest_lines_en) ?? [];
  const text = (lang === "hi" ? job.digest_hi : job.digest_en) ?? "";
  const [upcoming, past] = useMemo(() => {
    const all = [...(job.notices ?? [])].sort((a, b) => sortKey(a) - sortKey(b));
    return [all.filter((n) => !isPast(n, asOf)), all.filter((n) => isPast(n, asOf)).reverse()];
  }, [job.notices, asOf]);
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked */
    }
  };

  const funnel = [
    { n: stats.messages, label: s.funnelMessages },
    { n: stats.kept_by_filter, label: s.funnelKept },
    { n: stats.notices, label: s.funnelNotices },
    { n: stats.in_digest, label: s.funnelDigest },
  ];
  const reasons = Object.entries(stats.drop_reasons ?? {}).sort((a, b) => b[1] - a[1]);

  return (
    <div className="results">
      <section className="funnel" aria-label="Summary">
        {funnel.map((f, i) => (
          <div key={f.label} className={`f-step f${i}`}>
            <strong>{f.n}</strong>
            <span>{f.label}</span>
          </div>
        ))}
      </section>
      {reasons.length > 0 && (
        <p className="noise muted">
          {s.dropped}: {reasons.map(([k, v]) => `${v} ${s.reasons[k] ?? k}`).join(" · ")}
          {stats.total_seconds != null && <> · {s.seconds(Math.round(stats.total_seconds))}</>}
        </p>
      )}

      <section className="card digest" aria-labelledby="digest-h">
        <div className="digest-head">
          <div>
            <h2 id="digest-h">{s.digestTitle(HORIZON_HOURS)}</h2>
            <p className="muted">
              {s.asOf} {asOfLabel(asOf, lang)}
            </p>
          </div>
          <div className="digest-actions">
            <button className="btn ghost small" onClick={copy}>
              {copied ? s.copied : s.copy}
            </button>
            <a
              className="btn whatsapp small"
              href={`https://wa.me/?text=${encodeURIComponent(text)}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              {s.share}
            </a>
          </div>
        </div>
        {lines.length ? (
          <ol className="digest-lines">
            {lines.map((l, i) => {
              const cancelled = /^(CANCELLED:|रद्द:)/.test(l);
              const review = /\((check the original message|मूल संदेश देखें)\)$/.test(l);
              return (
                <li key={i} className={cancelled ? "cancelled" : ""}>
                  {l}
                  {review && <span className="badge warn"> ⚠︎</span>}
                </li>
              );
            })}
          </ol>
        ) : (
          <p>{s.nothing}</p>
        )}
      </section>

      <section aria-labelledby="all-h">
        <h2 id="all-h" className="section-title">
          {s.allNotices} <span className="count">{upcoming.length}</span>
        </h2>
        <div className="notices">
          {upcoming.map((n, i) => (
            <NoticeCard key={i} notice={n} asOf={asOf} lang={lang} />
          ))}
        </div>
        {past.length > 0 && (
          <details className="past">
            <summary>
              {s.earlier} <span className="count">{past.length}</span>
            </summary>
            <div className="notices">
              {past.map((n, i) => (
                <NoticeCard key={i} notice={n} asOf={asOf} lang={lang} />
              ))}
            </div>
          </details>
        )}
      </section>

      <div className="again">
        <button className="btn primary" onClick={onReset}>
          {s.newChat}
        </button>
      </div>
    </div>
  );
}
