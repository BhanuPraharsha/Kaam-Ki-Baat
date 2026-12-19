import { useMemo, useState } from "react";
import { calendarUrl, type Job, type Lang, type Notice } from "../api";
import { t } from "../i18n";
import { asOfLabel, shortDate, timelineOf } from "../format";
import NoticeCard from "./NoticeCard";
import Listen from "./Listen";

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
  const audio = job.audio?.[lang];
  const [copied, setCopied] = useState(false);

  const groups = useMemo(() => {
    const all = [...(job.notices ?? [])].sort((a, b) => sortKey(a) - sortKey(b));
    const of = (...kinds: string[]) => all.filter((n) => kinds.includes(timelineOf(n, asOf)));
    return { upcoming: of("upcoming", "undated"), ongoing: of("ongoing"), past: of("past").reverse() };
  }, [job.notices, asOf]);

  const calendarCount = [...groups.upcoming, ...groups.ongoing].filter(
    (n) => (n.start || n.end) && n.status !== "cancelled",
  ).length;
  const hasIndexes = (job.notices ?? []).every((n) => n.n !== undefined);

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
  const cards = (list: Notice[]) => (
    <div className="notices">
      {list.map((n, i) => (
        <NoticeCard key={n.n ?? i} notice={n} asOf={asOf} lang={lang} jobId={job.jobId} />
      ))}
    </div>
  );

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
      {stats.analysed_from && (stats.skipped_old || stats.skipped_cap) ? (
        <p className="note" role="note">
          {s.analysedFrom(shortDate(stats.analysed_from, lang), (stats.skipped_old ?? 0) + (stats.skipped_cap ?? 0))}
        </p>
      ) : null}
      {(stats.llm_failed_chunks ?? 0) > 0 && (
        <p className="note warn" role="note">
          {s.partial}
        </p>
      )}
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
        {audio && <Listen src={audio} lang={lang} />}
        {lines.length ? (
          <ol className="digest-lines">
            {lines.map((l, i) => {
              const src = job.notices?.[job.digest_notice_ids?.[i] ?? -1];
              const cancelled = src?.status === "cancelled";
              const review = src?.date_status === "needs_review";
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
        {hasIndexes && calendarCount > 0 && (
          <div className="digest-foot">
            <a className="btn ghost small" href={calendarUrl(job.jobId, lang)}>
              📅 {s.addAll} ({calendarCount})
            </a>
          </div>
        )}
      </section>

      <section aria-labelledby="all-h">
        <h2 id="all-h" className="section-title">
          {s.allNotices} <span className="count">{groups.upcoming.length}</span>
        </h2>
        {cards(groups.upcoming)}
      </section>

      {groups.ongoing.length > 0 && (
        <section aria-labelledby="ongoing-h" className="group">
          <h2 id="ongoing-h" className="section-title">
            {s.ongoing} <span className="count">{groups.ongoing.length}</span>
          </h2>
          {cards(groups.ongoing)}
        </section>
      )}

      {groups.past.length > 0 && (
        <details className="past">
          <summary>
            {s.earlier} <span className="count">{groups.past.length}</span>
          </summary>
          {cards(groups.past)}
        </details>
      )}

      <div className="again">
        <button className="btn primary" onClick={onReset}>
          {s.newChat}
        </button>
      </div>
    </div>
  );
}
