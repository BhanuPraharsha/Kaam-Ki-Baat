import { useCallback, useEffect, useRef, useState } from "react";
import { getJob, uploadExport, type Job, type Lang } from "./api";
import { t } from "./i18n";
import Upload from "./components/Upload";
import Working from "./components/Working";
import Results from "./components/Results";

type View =
  | { kind: "idle"; error?: string }
  | { kind: "working"; job: Job | null }
  | { kind: "done"; job: Job }
  | { kind: "failed"; error: string };

const POLL_MS = 2000;
const POLL_LIMIT_MS = 11 * 60 * 1000;

function initialLang(): Lang {
  try {
    const saved = localStorage.getItem("kkb.lang");
    if (saved === "en" || saved === "hi") return saved;
  } catch {
    /* storage unavailable */
  }
  return navigator.language?.startsWith("hi") ? "hi" : "en";
}

function setJobInUrl(jobId: string | null) {
  const url = new URL(window.location.href);
  if (jobId) url.searchParams.set("job", jobId);
  else url.searchParams.delete("job");
  window.history.replaceState(null, "", url);
}

export default function App() {
  const [lang, setLang] = useState<Lang>(initialLang);
  const [view, setView] = useState<View>({ kind: "idle" });
  const pollId = useRef(0);
  const s = t(lang);

  useEffect(() => {
    document.documentElement.lang = lang;
    try {
      localStorage.setItem("kkb.lang", lang);
    } catch {
      /* ignore */
    }
  }, [lang]);

  const poll = useCallback(async (jobId: string) => {
    const id = ++pollId.current;
    const started = Date.now();
    setJobInUrl(jobId);
    while (id === pollId.current) {
      try {
        const job = await getJob(jobId);
        if (id !== pollId.current) return;
        if (job.status === "DONE") return setView({ kind: "done", job });
        if (job.status === "FAILED") return setView({ kind: "failed", error: job.error || "" });
        setView({ kind: "working", job });
      } catch (e) {
        if (id !== pollId.current) return;
        // A job link older than 7 days, or a typo: go back to the upload page.
        setJobInUrl(null);
        return setView({ kind: "idle", error: (e as Error).message });
      }
      if (Date.now() - started > POLL_LIMIT_MS) return setView({ kind: "failed", error: "" });
      await new Promise((r) => setTimeout(r, POLL_MS));
    }
  }, []);

  // Reopen a result from a shared link (?job=<id>).
  useEffect(() => {
    const jobId = new URLSearchParams(window.location.search).get("job");
    if (jobId) {
      setView({ kind: "working", job: null });
      poll(jobId);
    }
    return () => {
      pollId.current++;
    };
  }, [poll]);

  const start = async (file: File) => {
    setView({ kind: "working", job: null });
    try {
      poll(await uploadExport(file));
    } catch (e) {
      setView({ kind: "idle", error: (e as Error).message });
    }
  };

  const reset = () => {
    pollId.current++;
    setJobInUrl(null);
    setView({ kind: "idle" });
    window.scrollTo({ top: 0 });
  };

  return (
    <div className="page">
      <header className="top">
        <button className="brand" onClick={reset} aria-label="Kaam Ki Baat home">
          <img src="/favicon.svg" alt="" width={36} height={36} />
          <span className="brand-name">
            Kaam Ki Baat <span className="brand-hi">काम की बात</span>
          </span>
        </button>
        <div className="lang" role="group" aria-label="Language">
          <button aria-pressed={lang === "en"} onClick={() => setLang("en")}>
            English
          </button>
          <button aria-pressed={lang === "hi"} onClick={() => setLang("hi")} lang="hi">
            हिंदी
          </button>
        </div>
      </header>

      <main>
        {view.kind === "idle" && <Upload lang={lang} onFile={start} error={view.error} />}
        {view.kind === "working" && <Working lang={lang} job={view.job} />}
        {view.kind === "failed" && (
          <section className="card failed" role="alert">
            <h2>{s.failed}</h2>
            {view.error && <p>{view.error}</p>}
            <button className="btn primary" onClick={reset}>
              {s.tryAgain}
            </button>
          </section>
        )}
        {view.kind === "done" && <Results lang={lang} job={view.job} onReset={reset} />}
      </main>

      <footer className="foot">
        <span>{s.builtWith}:</span>
        {["Amazon Bedrock", "AWS Lambda", "Amazon S3", "Amazon DynamoDB", "API Gateway", "AWS Amplify"].map((x) => (
          <span key={x} className="aws-chip">
            {x}
          </span>
        ))}
      </footer>
    </div>
  );
}
