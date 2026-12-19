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

export function shortDate(iso: string, lang: Lang): string {
  return new Date(iso).toLocaleDateString(locale(lang), { timeZone: TZ, day: "numeric", month: "short" });
}

/** Spans days ("1 Nov – 31 Dec"); an overnight window is not multi-day. */
export function isMultiDay(n: Notice): boolean {
  return !!(n.start && n.end && istDate(n.start) !== istDate(n.end) && Date.parse(n.end) - Date.parse(n.start) >= 20 * 3600_000);
}

/** "Tomorrow · Fri, 18 Dec", "10 am – 2 pm" */
export function when(n: Notice, asOf: string, lang: Lang): { day: string; time: string | null } | null {
  const first = n.start || n.end;
  if (!first) return null;
  if (isMultiDay(n)) {
    const range = `${shortDate(n.start!, lang)} – ${shortDate(n.end!, lang)}`;
    return { day: lang === "hi" ? `${range} तक` : range, time: null };
  }
  const day = dayLabel(first, asOf, lang);
  const wholeDay =
    n.start && isMidnight(n.start) && (!n.end || (istDate(n.end) === istDate(n.start) && clock(n.end, "en").startsWith("11:59 pm")));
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

/** Where a notice sits relative to as_of. The backend sends this; the fallback is for jobs made before it did. */
export function timelineOf(n: Notice, asOf: string): NonNullable<Notice["timeline"]> {
  if (n.timeline) return n.timeline;
  const last = n.end || n.start;
  if (!last) return "undated";
  return dayDiff(last, asOf) < 0 ? "past" : "upcoming";
}

/** Google Calendar "create event" link (UTC times, or whole days). */
export function googleCalendarUrl(n: Notice, lang: Lang): string | null {
  const first = n.start || n.end;
  if (!first) return null;
  const utc = (iso: string) => new Date(iso).toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
  const ymd = (iso: string, addDays = 0) =>
    new Date(Date.parse(istDate(iso)) + addDays * 86_400_000).toISOString().slice(0, 10).replace(/-/g, "");
  let dates: string;
  if (isMultiDay(n) && isMidnight(n.start!)) dates = `${ymd(n.start!)}/${ymd(n.end!, 1)}`;
  else if (n.all_day || (isMidnight(first) && (!n.end || istDate(n.end) === istDate(first)))) dates = `${ymd(first)}/${ymd(first, 1)}`;
  else {
    const start = n.start ?? new Date(Date.parse(n.end!) - 30 * 60_000).toISOString();
    const end = n.end ?? new Date(Date.parse(n.start!) + 3600_000).toISOString();
    dates = `${utc(start)}/${utc(end)}`;
  }
  const title = lang === "hi" ? n.title_hi || n.title_en : n.title_en;
  const action = lang === "hi" ? n.action_hi || n.action_en : n.action_en;
  const q = new URLSearchParams({ action: "TEMPLATE", text: title, dates, details: [action, "Kaam Ki Baat"].filter(Boolean).join("\n"), ctz: TZ });
  if (n.affected_area) q.set("location", n.affected_area);
  return `https://calendar.google.com/calendar/render?${q}`;
}
