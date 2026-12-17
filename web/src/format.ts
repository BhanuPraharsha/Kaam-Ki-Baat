import type { Lang, Notice } from "./api";
import { t } from "./i18n";

const TZ = "Asia/Kolkata";
const locale = (lang: Lang) => (lang === "hi" ? "hi-IN" : "en-IN");

function istDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-CA", { timeZone: TZ }); // YYYY-MM-DD
}

function dayDiff(iso: string, asOf: string): number {
  return Math.round((Date.parse(istDate(iso)) - Date.parse(istDate(asOf))) / 86_400_000);
}

export function dayLabel(iso: string, asOf: string, lang: Lang): string {
  const diff = dayDiff(iso, asOf);
  const s = t(lang);
  const date = new Date(iso).toLocaleDateString(locale(lang), { timeZone: TZ, weekday: "short", day: "numeric", month: "short" });
  if (diff === 0) return `${s.today} · ${date}`;
  if (diff === 1) return `${s.tomorrow} · ${date}`;
  return date;
}

export function clock(iso: string, lang: Lang): string {
  return new Date(iso)
    .toLocaleTimeString(locale(lang), { timeZone: TZ, hour: "numeric", minute: "2-digit", hour12: true })
    .replace(":00", "");
}

function isMidnight(iso: string): boolean {
  return clock(iso, "en").startsWith("12 am");
}

/** "Tomorrow · Fri, 18 Dec", "10 am – 2 pm" */
export function when(n: Notice, asOf: string, lang: Lang): { day: string; time: string | null } | null {
  const first = n.start || n.end;
  if (!first) return null;
  const day = dayLabel(first, asOf, lang);
  const wholeDay = n.start && isMidnight(n.start) && (!n.end || clock(n.end, "en").startsWith("11:59 pm"));
  if (n.all_day || wholeDay) return { day, time: null };
  if (n.start && n.end) return { day, time: `${clock(n.start, lang)} – ${clock(n.end, lang)}` };
  if (n.end) {
    const until = t(lang).untilTime;
    return { day, time: lang === "hi" ? `${clock(n.end, lang)} ${until}` : `${until} ${clock(n.end, lang)}` };
  }
  return { day, time: clock(n.start!, lang) };
}

export function asOfLabel(iso: string, lang: Lang): string {
  return new Date(iso).toLocaleString(locale(lang), {
    timeZone: TZ,
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
}

export const CATEGORY_ICON: Record<string, string> = {
  water: "💧",
  power: "⚡",
  gas: "🔥",
  lift: "🛗",
  maintenance: "🔧",
  air_quality_grap: "😷",
  school: "🏫",
  event: "🎉",
  payment: "₹",
  security: "🛡️",
  other: "📌",
};

/** True if the notice starts (or ends) before the as-of day, i.e. it is already over. */
export function isPast(n: Notice, asOf: string): boolean {
  const last = n.end || n.start;
  return !!last && dayDiff(last, asOf) < 0;
}
