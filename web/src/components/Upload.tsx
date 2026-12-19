import { useRef, useState } from "react";
import { MAX_BYTES, type Lang } from "../api";
import { t } from "../i18n";

interface Props {
  lang: Lang;
  onFile: (f: File) => void;
  error?: string;
}

export default function Upload({ lang, onFile, error }: Props) {
  const s = t(lang);
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [loadingSample, setLoadingSample] = useState(false);

  const pick = (f: File | undefined) => {
    if (!f) return;
    if (!/\.(txt|zip)$/i.test(f.name)) return setProblem(s.badFile);
    if (f.size > MAX_BYTES) return setProblem(s.tooBig);
    setProblem(null);
    onFile(f);
  };

  const sample = async () => {
    setLoadingSample(true);
    try {
      const res = await fetch("/samples/society_dec.txt");
      if (!res.ok) throw new Error(String(res.status));
      onFile(new File([await res.blob()], "society_dec.txt", { type: "text/plain" }));
    } catch {
      setProblem(s.errors.upload_failed);
    } finally {
      setLoadingSample(false);
    }
  };

  const message = problem || error;

  return (
    <section className="upload">
      <div className="hero">
        <h1>{s.tagline}</h1>
        <p className="lead">{s.intro}</p>
      </div>

      <div
        className={`drop${drag ? " over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          pick(e.dataTransfer.files[0]);
        }}
      >
        <div className="drop-icon" aria-hidden>
          📄
        </div>
        <p className="drop-title">{s.dropTitle}</p>
        <p className="muted">{s.dropHint}</p>
        <button className="btn primary big" onClick={() => input.current?.click()}>
          {s.choose}
        </button>
        <input
          ref={input}
          type="file"
          accept=".txt,.zip,text/plain,application/zip"
          hidden
          onChange={(e) => {
            pick(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        {message && (
          <p className="error" role="alert">
            {message}
          </p>
        )}
      </div>

      <div className="sample">
        <span className="muted">{s.orSample}</span>
        <button className="btn ghost" onClick={sample} disabled={loadingSample}>
          ❄️ {s.trySample}
        </button>
      </div>

      <div className="info-grid">
        <details className="card how">
          <summary>{s.howTo}</summary>
          <ol>
            {s.howSteps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </details>
        <div className="card privacy">
          <span aria-hidden>🔒</span>
          <p>{s.privacy}</p>
        </div>
      </div>
    </section>
  );
}
