import { useState } from "react";
import { calendarUrl, type Lang, type Notice } from "../api";
import { t } from "../i18n";
import { CATEGORY_ICON, googleCalendarUrl, timelineOf, when } from "../format";

const WHOLE = /^(society|all|whole|entire|clubhouse|common)/i;

interface Props {
  notice: Notice;
  asOf: string;
  lang: Lang;
  jobId: string;
}

export default function NoticeCard({ notice: n, asOf, lang, jobId }: Props) {
  const s = t(lang);
  const [open, setOpen] = useState(false);
  const w = when(n, asOf, lang);
  const title = lang === "hi" ? n.title_hi || n.title_en : n.title_en;
  const action = lang === "hi" ? n.action_hi || n.action_en : n.action_en;
  const cancelled = n.status === "cancelled";
  const area = n.affected_area && !WHOLE.test(n.affected_area) ? n.affected_area : null;
  const timeline = timelineOf(n, asOf);
  const canCalendar = !!(n.start || n.end) && !cancelled && timeline !== "past";
  const google = canCalendar ? googleCalendarUrl(n, lang) : null;

  return (
    <article className={`notice cat-${n.category}${cancelled ? " is-cancelled" : ""}`}>
      <div className="n-icon" aria-hidden>
        {CATEGORY_ICON[n.category] ?? "📌"}
      </div>
      <div className="n-body">
        <div className="n-meta">
          <span className="n-cat">{s.categories[n.category] ?? n.category}</span>
          {cancelled && <span className="badge danger">{s.cancelled}</span>}
          {n.status === "updated" && <span className="badge info">{s.updated}</span>}
          {n.date_status === "needs_review" && <span className="badge warn">⚠︎ {s.checkOriginal}</span>}
        </div>
        <h3 className="n-title">{title}</h3>
        <p className="n-when">
          {w ? (
            <>
              <strong>{w.day}</strong>
              {w.time && <span> · {w.time}</span>}
            </>
          ) : (
            <span className="muted">{s.noDate}</span>
          )}
          <span className="n-area">{area ?? s.whole}</span>
        </p>
        {action && !cancelled && <p className="n-action">👉 {action}</p>}
        <div className="n-links">
          {canCalendar && n.n !== undefined && (
            <a className="chip-link" href={calendarUrl(jobId, lang, n.n)}>
              📅 {s.addOne}
            </a>
          )}
          {google && (
            <a className="link" href={google} target="_blank" rel="noopener noreferrer">
              {s.google}
            </a>
          )}
          {n.sources?.length > 0 && (
            <button className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? s.hideOriginal : s.showOriginal} ({n.sources.length})
            </button>
          )}
        </div>
        {open && n.sources?.length > 0 && (
          <ul className="sources">
            {n.sources.map((src) => (
              <li key={src.id}>
                <span className="muted">#{src.id}</span> {src.text}
              </li>
            ))}
          </ul>
        )}
      </div>
    </article>
  );
}
