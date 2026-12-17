"""Generate a synthetic December society WhatsApp export (Android format) plus ground-truth labels.

    python scripts/make_sample_chat.py            # writes data/samples/society_dec.txt and .labels.json

Everything here is invented: names, flats and phone numbers are fake.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "samples"
START = datetime(2026, 12, 15, 6, 30)  # Tue 15 Dec 2026
END = datetime(2026, 12, 17, 21, 30)  # Thu 17 Dec 2026, 9:30 PM (digest "as of")
TARGET_TOTAL = 400

RESIDENTS = [
    "Sharma Ji C-402", "Neha Gupta B-1103", "Rakesh Verma A-204", "Pooja Malhotra D-701", "Vikram Singh A-905",
    "Anita Kapoor B-1104", "Suresh Yadav C-1201", "Meena Aggarwal D-302", "Rohit Khanna A-1502", "Kavita Joshi B-604",
    "Amit Chauhan C-803", "Dr. Bhatia D-1001", "Sunita Arora A-306", "Manoj Tiwari B-208", "Priya Nair C-1404",
    "Col. Rathore (Retd) D-1203", "Harish Mehra A-701", "Deepa Sethi B-905", "Gaurav Bansal C-505", "Ritu Saxena D-404",
    "+91 98110 23456", "+91 99990 54321", "+91 98731 11223",
]
OFFICE = "Maintenance Office"
RWA = "RWA Secretary Mehta A-101"
CULTURE = "Cultural Committee - Ritu D-404"

# (when, sender, text, label or None). Label = what a correct system should report.
NOTICES = [
    (datetime(2026, 12, 15, 10, 5), OFFICE,
     "*Water supply notice* 💧\nKal (16 Dec) subah 10 se 2 Tower C aur D mein paani supply band rahegi due to tank cleaning.\nPlease store water.",
     {"key": "water_cd_16", "category": "water", "area": "C, D", "start": "2026-12-16T10:00", "end": "2026-12-16T14:00", "status": "active", "in_digest": False}),
    (datetime(2026, 12, 15, 16, 0), RWA,
     "Dear residents, Sunday 20 Dec ko AGM hai, clubhouse mein 11 am. Sabhi flat owners please attend.",
     {"key": "agm_20", "category": "event", "area": "", "start": "2026-12-20T11:00", "end": None, "status": "cancelled", "in_digest": False}),
    (datetime(2026, 12, 15, 18, 20), OFFICE,
     "Reminder: Q3 maintenance dues ki last date 20 Dec hai. Uske baad ₹200 late fee lagegi. Pay via society app.",
     {"key": "dues_20", "category": "payment", "area": "", "start": "2026-12-20T00:00", "end": None, "status": "active", "in_digest": True}),
    (datetime(2026, 12, 16, 11, 15), OFFICE,
     "IGL PNG safety check kal 18 Dec subah 10 se 5 baje tak Tower D ke flats mein hoga. Ghar pe kisi ka rehna zaroori hai.",
     {"key": "png_d_18", "category": "gas", "area": "D", "start": "2026-12-18T10:00", "end": "2026-12-18T17:00", "status": "cancelled", "in_digest": True}),
    (datetime(2026, 12, 16, 18, 40), RWA,
     "Attention all ⚠️ GRAP Stage 4 lagu ho gaya hai NCR mein. Kal se society mein koi bhi construction ya renovation work allowed nahi hai till further notice. Apne contractors ko inform kar dein.",
     {"key": "grap4", "category": "air_quality_grap", "area": "", "start": "2026-12-17T00:00", "end": None, "status": "active", "in_digest": False}),
    (datetime(2026, 12, 16, 19, 0), CULTURE,
     "🎄 Christmas & New Year Party 🎉\n24 Dec shaam 7 baje clubhouse mein.\n₹500 per family, register by 22 Dec with Anita Kapoor B-1104 or pay on UPI greenvalleyrwa@okaxis",
     {"key": "xmas_party", "category": "event", "area": "", "start": "2026-12-24T19:00", "end": None, "status": "active", "in_digest": False}),
    (datetime(2026, 12, 16, 20, 10), "Kavita Joshi B-604",
     "DPS circular aaya hai: fog ki wajah se kal se school 9:30 baje lagega, buses 8:45 pe aayengi",
     {"key": "school_fog", "category": "school", "area": "", "start": "2026-12-17T09:30", "end": None, "status": "active", "in_digest": False}),
    (datetime(2026, 12, 17, 9, 40), OFFICE,
     "Lift no. 2 Tower B Friday 10 am se 1 pm maintenance mein rahegi. Please use lift 1.",
     {"key": "lift_b_18", "category": "lift", "area": "B", "start": "2026-12-18T10:00", "end": "2026-12-18T13:00", "status": "active", "in_digest": True}),
    (datetime(2026, 12, 17, 11, 20), OFFICE,
     "Notice: Kal subah 10 se 2 baje tak Tower A aur B mein paani nahi aayega - main pipeline repair.\nRaat ko paani bhar ke rakh lein 🙏",
     {"key": "water_ab_18", "category": "water", "area": "A, B", "start": "2026-12-18T10:00", "end": "2026-12-18T14:00", "status": "active", "in_digest": True}),
    (datetime(2026, 12, 17, 12, 30), RWA,
     "Electricity dept se message: parso (19 Dec) subah 11 se dopahar 3 baje tak transformer maintenance ke liye power shutdown rahega. DG backup sirf lifts aur common area ke liye hoga.",
     {"key": "power_19", "category": "power", "area": "", "start": "2026-12-19T11:00", "end": "2026-12-19T15:00", "status": "active", "in_digest": True}),
    (datetime(2026, 12, 17, 15, 5), "Neha Gupta B-1103",
     "Fwd: kal subah 10 se 2 paani band hai A aur B tower mein, please note", "water_ab_18"),
    (datetime(2026, 12, 17, 18, 10), RWA,
     "Update: Sunday ki AGM postpone ho gayi hai, nayi date jaldi batayenge.", "agm_20"),
    (datetime(2026, 12, 17, 19, 30), OFFICE,
     "IGL ka kal ka visit cancel ho gaya hai Tower D ke liye, they will reschedule. Sorry for the inconvenience.", "png_d_18"),
    (datetime(2026, 12, 17, 20, 45), OFFICE,
     "Reminder: kal 10 se 2 water supply band rahegi (Tower A & B). Paani store kar lein.", "water_ab_18"),
]

GREETINGS = [
    "Good morning all 🌞", "Good morning 🙏", "GM everyone", "Suprabhat 🌼", "Good morning friends, have a blessed day",
    "Good night 🌙", "Shubh ratri 🙏", "Merry Christmas in advance 🎄", "Jai Shri Ram 🙏", "Radhe Radhe",
    "Good morning, stay warm 🧣", "Very good morning to all", "🙏🙏", "👍", "🌹🌹🌹", "Thanks", "Thank you 🙏",
    "Happy birthday Rohit ji 🎂🎉", "Many many happy returns of the day 🎂", "Congratulations 👏",
]
CHATTER = [
    "Aaj bahut thand hai yaar 🥶", "Fog itna hai ki gate bhi nahi dikh raha", "Kisi ke paas achha plumber ka number hai?",
    "Raju plumber - 98100 77889, achha kaam karta hai", "Kal raat light gayi thi kya B tower mein?",
    "Paani ka pressure aaj kam lag raha hai", "Kal ka match dekha? Kya game tha 🔥", "Anyone has a spare room heater to lend for 2 days?",
    "Kisi ka black jacket gym mein reh gaya hai, guard ke paas hai", "Cook chahiye, koi recommend karo please",
    "Doodh wala aaj nahi aaya", "Society ke bahar wale park mein bahut kachra hai", "Is anyone going to Cyber Hub this evening?",
    "AQI aaj bhi 400 ke upar hai 😷", "Bachon ki chutti kab se hai winter vacation ki?", "Gajar ka halwa bana hai aaj ghar pe 😋",
    "Mere car ki battery down ho gayi thand mein, jumper cable kisi ke paas?", "Mil gaya, thanks everyone",
    "Haan wahi toh", "Sahi baat hai", "Hahaha 😂😂", "Ji bilkul", "Ok", "Noted", "Ji",
    "Lift 1 mein bahut awaaz aa rahi hai", "Guard raat ko so raha tha, please check karo", "Diwali ke baad se gate ka light kharab hai",
]
FORWARDS = [
    "*Winter health tips* 🍵\n1. Garam paani piyo\n2. Subah walk mat karo smog mein\n3. Haldi wala doodh lo\nForwarded as received",
    "Must read 👇 A man asked God... (long story) ...Share with 10 people for good luck 🙏",
    "Mega Winter Sale! Flat 50% off on blankets and heaters at Sector 29 market. Call now!",
    "https://youtu.be/xyz123fog", "😂😂 Husband: Thand kitni hai? Wife: Itni ki fridge bhi heater maang raha hai",
    "Beautiful sunrise from D tower terrace today <Media omitted>",
]
SYSTEM = ["Messages and calls are end-to-end encrypted. Only people in this chat can read, listen to, or share them. Learn more."]


def fmt(ts: datetime, sender: str, text: str) -> str:
    h = ts.hour % 12 or 12
    ampm = "am" if ts.hour < 12 else "pm"
    return f"{ts:%d/%m/%y}, {h}:{ts:%M} {ampm} - {sender}: {text}"


def main() -> None:
    rng = random.Random(42)
    entries: list[tuple[datetime, str, str, object]] = []
    for when, sender, text, label in NOTICES:
        entries.append((when, sender, text, label))

    span = (END - START).total_seconds()
    while len(entries) < TARGET_TOTAL - 1:
        when = START + timedelta(seconds=rng.random() * span)
        if 0 <= when.hour < 6:
            continue  # nobody posts at 3 AM
        roll = rng.random()
        if roll < 0.35:
            sender, text = rng.choice(RESIDENTS), rng.choice(GREETINGS)
            if when.hour < 11 and rng.random() < 0.6:
                text = "<Media omitted>"  # the classic good-morning image
        elif roll < 0.75:
            sender, text = rng.choice(RESIDENTS), rng.choice(CHATTER)
        elif roll < 0.9:
            sender, text = rng.choice(RESIDENTS), rng.choice(FORWARDS)
        elif roll < 0.95:
            sender, text = rng.choice(RESIDENTS), "This message was deleted"
        else:
            sender, text = rng.choice(RESIDENTS), "<Media omitted>"
        entries.append((when.replace(second=0, microsecond=0), sender, text, None))

    entries.sort(key=lambda e: e[0])
    lines = [f"{START:%d/%m/%y}, 6:00 am - {SYSTEM[0]}"]
    ids_by_key: dict[str, list[int]] = {}
    labels: dict[str, dict] = {}
    for i, (when, sender, text, label) in enumerate(entries, start=2):  # id 1 is the system line
        lines.append(fmt(when, sender, text))
        if isinstance(label, dict):
            labels[label["key"]] = dict(label)
            ids_by_key.setdefault(label["key"], []).append(i)
        elif isinstance(label, str):
            ids_by_key.setdefault(label, []).append(i)
    for k, ids in ids_by_key.items():
        labels[k]["source_message_ids"] = ids

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "society_dec.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    meta = {"as_of": END.strftime("%Y-%m-%dT%H:%M"), "messages": len(lines), "notices": list(labels.values())}
    (OUT / "society_dec.labels.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {len(lines)} messages, {len(labels)} labelled notices -> {OUT}")


if __name__ == "__main__":
    main()
