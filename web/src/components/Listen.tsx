import { useEffect, useRef, useState } from "react";
import type { Lang } from "../api";
import { t } from "../i18n";

/** Big play/pause button for the spoken digest (Amazon Polly, voice Kajal). */
export default function Listen({ src, lang }: { src: string; lang: Lang }) {
  const s = t(lang);
  const audio = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [progress, setProgress] = useState(0);

  useEffect(() => {
    // New language -> new file: stop and rewind.
    setPlaying(false);
    setProgress(0);
  }, [src]);

  const toggle = () => {
    const a = audio.current;
    if (!a) return;
    if (a.paused) a.play().catch(() => setPlaying(false));
    else a.pause();
  };

  return (
    <div className="listen">
      <button className="btn listen-btn" onClick={toggle} aria-pressed={playing} title={s.listenHint}>
        <span aria-hidden>{playing ? "❚❚" : "▶"}</span> {playing ? s.pause : s.listen}
      </button>
      <span className="listen-bar" aria-hidden>
        <span style={{ width: `${progress * 100}%` }} />
      </span>
      <audio
        ref={audio}
        src={src}
        preload="none"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          setPlaying(false);
          setProgress(0);
        }}
        onTimeUpdate={(e) => {
          const a = e.currentTarget;
          if (a.duration) setProgress(a.currentTime / a.duration);
        }}
      />
    </div>
  );
}
