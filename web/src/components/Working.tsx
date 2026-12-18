import type { Job, Lang } from "../api";
import { t } from "../i18n";

const ORDER = ["upload", "read", "filter", "ai", "digest", "voice"] as const;
type Step = (typeof ORDER)[number];

function currentStep(job: Job | null): Step {
  if (!job || job.status === "PENDING") return job ? "read" : "upload";
  switch (job.progress?.stage) {
    case "extracting":
      return "ai";
    case "merging":
      return "digest";
    case "voice":
      return "voice";
    default:
      return "read";
  }
}

export default function Working({ lang, job }: { lang: Lang; job: Job | null }) {
  const s = t(lang);
  const step = currentStep(job);
  const p = job?.progress;
  const labels: Record<Step, string> = {
    upload: s.stepUpload,
    read: s.stepRead,
    filter: s.stepFilter,
    ai: s.stepAi,
    digest: s.stepDigest,
    voice: s.stepVoice,
  };
  const detail: Partial<Record<Step, string>> = {};
  if (p?.messages && p.kept != null) detail.filter = s.kept(p.kept, p.messages);
  if (p?.chunks_total) detail.ai = s.chunks(Math.min((p.chunks_done ?? 0) + 1, p.chunks_total), p.chunks_total);

  const idx = ORDER.indexOf(step);
  // Overall bar: steps before AI are quick; AI is most of the wait.
  const aiShare = p?.chunks_total ? (p.chunks_done ?? 0) / p.chunks_total : 0;
  const pct = [5, 12, 20, 25 + 60 * aiShare, 88, 95][idx];

  return (
    <section className="card working" aria-live="polite">
      <div className="bar" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
        <span style={{ width: `${pct}%` }} />
      </div>
      <ol className="steps">
        {ORDER.map((k, i) => {
          const state = i < idx ? "done" : i === idx ? "now" : "todo";
          return (
            <li key={k} className={state}>
              <span className="dot" aria-hidden>
                {state === "done" ? "✓" : state === "now" ? <span className="spin" /> : ""}
              </span>
              <span>
                {labels[k]}
                {detail[k] && state !== "todo" && <small className="muted"> · {detail[k]}</small>}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
