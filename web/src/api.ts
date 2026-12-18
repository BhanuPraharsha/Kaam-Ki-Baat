// Talks to the SAM backend: POST /uploads -> presigned S3 POST -> poll GET /jobs/{id}.

const FALLBACK_API = "https://5y5wrhssu4.execute-api.ap-south-1.amazonaws.com";
export const API_URL = (import.meta.env.VITE_API_URL || FALLBACK_API).replace(/\/+$/, "");

export type Lang = "en" | "hi";

export interface Source {
  id: number;
  text: string;
}

export interface Notice {
  category: string;
  kind: string;
  title_en: string;
  title_hi: string;
  time_phrase: string;
  start: string | null;
  end: string | null;
  all_day: boolean;
  affected_area: string | null;
  action_en: string | null;
  action_hi: string | null;
  source_message_ids: number[];
  confidence: number;
  date_status: "confirmed" | "inferred" | "needs_review" | "no_date";
  status: "active" | "updated" | "cancelled";
  history: string[];
  sources: Source[];
  n?: number; // index for /calendar.ics?n= (missing on jobs made before P2)
  timeline?: "upcoming" | "ongoing" | "past" | "undated";
  anchor_ts?: string | null;
}

export interface Stats {
  messages: number;
  kept_by_filter: number;
  dropped_by_filter: number;
  drop_reasons: Record<string, number>;
  notices: number;
  in_digest: number;
  llm_seconds?: number;
  total_seconds?: number;
}

export interface Progress {
  stage: "parsing" | "extracting" | "merging" | "voice";
  messages?: number;
  kept?: number;
  chunks_done?: number;
  chunks_total?: number;
}

export interface Job {
  jobId: string;
  status: "PENDING" | "PROCESSING" | "DONE" | "FAILED";
  file_name?: string;
  created_at?: string;
  progress?: Progress;
  error?: string;
  stats?: Stats;
  as_of?: string;
  digest_en?: string;
  digest_hi?: string;
  digest_lines_en?: string[];
  digest_lines_hi?: string[];
  digest_notice_ids?: number[]; // notices[] index for each digest line (flags come from the notice, not the text)
  notices?: Notice[];
  audio?: Partial<Record<Lang, string>>; // presigned MP3 URLs (Amazon Polly, voice Kajal)
}

export const MAX_BYTES = 5 * 1024 * 1024;

async function json<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((body as { error?: string }).error || `Request failed (${res.status})`);
  return body as T;
}

/** Creates a job and uploads the file straight to S3. Returns the job id. */
export async function uploadExport(file: File): Promise<string> {
  const { jobId, upload } = await json<{ jobId: string; upload: { url: string; fields: Record<string, string> } }>(
    await fetch(`${API_URL}/uploads`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ filename: file.name }),
    }),
  );
  const form = new FormData();
  for (const [k, v] of Object.entries(upload.fields)) form.append(k, v);
  form.append("file", file); // must be the last field for S3
  const res = await fetch(upload.url, { method: "POST", body: form });
  if (!res.ok) throw new Error(`Upload failed (${res.status})`);
  return jobId;
}

export function calendarUrl(jobId: string, lang: Lang, n?: number): string {
  const q = new URLSearchParams({ lang });
  if (n !== undefined) q.set("n", String(n));
  return `${API_URL}/jobs/${encodeURIComponent(jobId)}/calendar.ics?${q}`;
}

export async function getJob(jobId: string): Promise<Job> {
  return json<Job>(await fetch(`${API_URL}/jobs/${encodeURIComponent(jobId)}`));
}
