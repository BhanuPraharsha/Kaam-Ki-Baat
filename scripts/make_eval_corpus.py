"""Generate the evaluation corpus: synthetic WhatsApp group exports + ground-truth labels.

    python scripts/make_eval_corpus.py          # writes data/samples/eval/<name>.txt|.zip + <name>.labels.json

Deterministic (seeded). Every name, flat, phone number, UPI id and email here is invented.

Labels come from the same plan that writes the messages, so they cannot drift apart. They were written from the
messages' meaning (what a careful human reader would tell residents), before any run of the app, and are never
edited to fit app output. Label schema = data/samples/society_dec.labels.json (what kkb.evaluate reads: as_of,
notices[key, category, area, start, end, status, in_digest, source_message_ids]) plus extra fields that the scorer
ignores and evaluate_suite.py uses for breakdowns:

  notices[].lang       en | hinglish | hi (Devanagari) | mixed (scripts mixed in one message) | regional
  notices[].form       relative | weekday | absolute | range | deadline | open (from X, no end) | none
  notices[].kinds      kind of each source message: announcement / reminder / update / cancellation
  notices[].situations repost, update_time, update_place, cancel, postpone, partial_cancel, area, multi_day,
                       deadline, open_ended, past, near_midnight, year_boundary, pii, nahi_hogi, ...
  notices[].sources    per source message: id, kind, time_phrase and what that message means (start/end)
  notices[].ambiguous  true + note when a careful reader could label it differently
  out_of_scope         notices older than the 30-day window (the app does not read them; not misses)
  distractors          non-notice message ids by type (question, rumour, complaint, ad, greeting, ...)
  pii                  planted phone numbers / UPI ids / emails / third-party names (anonymiser check)

Digest labels (in_digest) follow the documented product rule (docs/ARCHITECTURE.md 5.7), implemented here
independently: upcoming items starting in the next 48 h (payment deadlines: 7 days), cancellations of such items,
and things already in effect only if they are news (posted in the last 3 days, started in the last 24 h, or a
short event ending within 48 h). A rule "till further notice" is in effect until it is lifted. Undated notices
are not in the digest. as_of = the last message (what the deployed app uses).
"""

from __future__ import annotations

import io
import json
import random
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "samples" / "eval"
ANALYSE_DAYS = 30
NNBSP = " "
LRM = "‎"


def D(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


# --------------------------------------------------------------------------------------------- plan types


@dataclass
class S:
    """One source message of a notice, with what it means."""

    ts: str
    sender: str
    text: str
    kind: str = "announcement"
    phrase: str = ""  # the exact words that say when (what a perfect model returns as time_phrase)
    start: str | None = "="  # "=" -> the notice's final start/end; None -> no date in this message
    end: str | None = "="
    title: str | None = None  # a perfect model's title for this message (merge reads titles)
    area: str | None = "="


@dataclass
class N:
    key: str
    category: str
    area: str
    start: str | None
    end: str | None
    msgs: list[S]
    title: str
    status: str = "active"
    lang: str = "hinglish"
    form: str = "relative"
    situations: list[str] = field(default_factory=list)
    open_ended: bool = False
    deadline: bool = False
    in_digest: bool | None = None  # None -> from the documented rule
    ambiguous: str | None = None
    # A notice can be two labels sharing messages (partial cancellation): the other label's key.
    shares_with: str | None = None


@dataclass
class X:
    """A message that is NOT a notice, placed on purpose (distractor)."""

    ts: str
    sender: str
    text: str
    type: str  # question | rumour | complaint | ad | greeting | forward | poll | chitchat | system


@dataclass
class Chat:
    name: str
    group: str  # group type
    language: str
    fmt: str  # android12 | android12_upper | android24 | ios12 | ios24 | us_android12 | us_ios12 | dotted24
    title: str  # group name (iOS system lines show it as the sender)
    first: str  # first message time
    as_of: str  # last message time = digest "as of"
    total: int  # messages to write, including notices and distractors
    residents: list[str]
    pools: dict[str, list[str]]  # noise type -> texts
    weights: dict[str, float]
    notices: list[N]
    extras: list[X] = field(default_factory=list)
    pii: list[str] = field(default_factory=list)
    crlf: bool = False
    seed: int = 1
    situations: str = ""


# --------------------------------------------------------------------------------------------- noise pools

HG_GREET = [
    "Good morning all 🌞", "Good morning 🙏", "GM 🙏", "Suprabhat 🌼", "Good night 🌙", "Shubh ratri 🙏",
    "Jai Shri Krishna 🙏", "Radhe Radhe", "🙏🙏", "👍", "🌹🌹🌹", "Thanks 🙏", "Thank you ji", "Ram Ram ji",
    "Happy birthday Neeraj ji 🎂🎉", "Many happy returns of the day 🎂", "Congratulations 👏👏",
    "Merry Christmas everyone 🎄", "Very good morning to all, stay warm 🧣", "Good evening 🙏",
]
HG_CHAT = [
    "Aaj bahut thand hai 🥶", "Fog itna hai ki kuch dikh hi nahi raha", "Haan ji", "Sahi baat hai", "Hahaha 😂",
    "Ji bilkul", "Ok noted", "Ji", "Kal ka match dekha? Kya game tha 🔥", "Gajar ka halwa bana hai aaj 😋",
    "Mil gaya, thanks everyone", "Bachche chhuttiyon ka wait kar rahe hain", "Itni thand mein subah walk mushkil hai",
    "Chai pe charcha kab? ☕", "Bilkul sahi kaha aapne", "Aaj dhoop nikli hai finally ☀️", "😂😂😂",
    "Sabko dhanyavaad", "Ye toh kamaal ho gaya", "Main bhi yahi soch raha tha",
]
HG_QUESTION = [
    "Kisi ke paas achha plumber ka number hai?", "Cook chahiye, koi recommend karo please",
    "Koi electrician bata sakta hai jo aaj aa sake?", "Anyone has a spare room heater to lend for 2 days?",
    "Doodh wala aaj aaya kya kisi ke yahan?", "Car jumper cable kisi ke paas hai? Battery down ho gayi",
    "Koi achha tuition teacher bataye class 8 ke liye?", "Maid ki chhutti hai, koi part-time bata sakta hai?",
]
HG_COMPLAINT = [
    "Paani ka pressure aaj kam lag raha hai", "Guard raat ko so raha tha, please check karo",
    "Gate ka light kharab hai kab se", "Park mein bahut kachra pada hai", "Lift 1 mein ajeeb awaaz aa rahi hai",
    "Parking mein koi apni car galat jagah khadi kar gaya", "Kal raat tower ke paas bahut shor tha",
    "Kutton ka bahut problem ho gaya hai gate pe",
]
HG_AD = [
    "Mega Winter Sale! Flat 50% off on blankets and heaters at Sector 29 market. Call now 98990 11223",
    "Home-made gajar halwa & pinni available, order 1 day in advance. DM",
    "Yoga classes in the clubhouse, first week free! Contact 98111 22334",
    "Selling 2 year old washing machine, good condition ₹9,000. DM me",
]
HG_FWD = [
    "*Winter health tips* 🍵\n1. Garam paani piyo\n2. Subah walk mat karo smog mein\n3. Haldi wala doodh lo\nForwarded as received",
    "Must read 👇 A man asked God... share with 10 people for good luck 🙏",
    "😂😂 Husband: Thand kitni hai? Wife: Itni ki fridge bhi heater maang raha hai",
    "https://youtu.be/xyz123fog",
    "Forwarded many times: From tomorrow WhatsApp will charge ₹5 per message unless you forward this to 20 groups!!",
]
EN_GREET = ["Good morning!", "GM all", "Good night", "Thanks!", "Thank you 🙏", "👍", "Cheers", "Merry Christmas! 🎄",
            "Happy birthday Rohan! 🎉", "Congrats 👏", "Welcome to the group!", "Have a great weekend all"]
EN_CHAT = [
    "lol", "😂😂", "same", "true that", "ok", "noted", "haha yes", "Freezing today 🥶", "Anyone up for chai?",
    "That was a great match yesterday", "Finally some sun today", "Traffic on the expressway is terrible",
    "Ordered pizza, anyone wants to split?", "This fog is unreal", "yes please", "agreed", "sure",
]
EN_QUESTION = [
    "Does anyone have a phone charger I can borrow?", "Anyone know a good laptop repair shop nearby?",
    "Is the gym open on Sundays?", "Who has the notes for yesterday's lecture?", "Anyone going to the airport tomorrow? Can share cab",
    "Can someone recommend a good dentist around here?",
]
EN_COMPLAINT = [
    "The wifi is so slow today 😤", "Someone keeps leaving the common room lights on", "The water in the cooler is warm again",
    "AC on our floor is not cooling at all", "Too much noise from the corridor last night", "Washroom on 2nd floor is not clean",
]
EN_AD = [
    "Selling my cycle, Hero Sprint, ₹3,500. DM", "Selling used office chair, good condition. Ping me",
    "Congratulations! You have won an Amazon voucher, click http://amzn-gift.win.example to claim",
    "Homemade cakes and cookies for Christmas, order on 98765 11122",
]
EN_FWD = ["https://instagram.com/reel/xyz", "Forwarded: 10 tips to stay warm this winter ❄️ ...", "😂 meme of the day <Media omitted>"]
HI_GREET = [
    "सुप्रभात 🙏", "शुभ रात्रि 🌙", "जय श्री कृष्णा 🙏", "राधे राधे", "मेरी क्रिसमस 🎄", "नव वर्ष की हार्दिक शुभकामनाएं 🎉",
    "जन्मदिन की बहुत बहुत बधाई 🎂", "धन्यवाद जी 🙏", "आपका दिन मंगलमय हो 🌼", "जय माता दी 🙏", "शुभ संध्या", "🙏🌹",
]
HI_CHAT = [
    "आज बहुत ठंड है", "जी बिल्कुल", "सही बात है", "बहुत सुंदर 👌", "धूप निकली है आज", "ठंड बहुत है, सब ध्यान रखें",
    "बहुत बढ़िया", "हाँ जी", "बच्चों की छुट्टियाँ शुरू हो गईं",
]
HI_FWD = [
    "आज का विचार: जीवन में सबसे बड़ा गुरु समय है, जो सिखाता है वह कोई नहीं सिखा सकता। 🙏 आगे भेजें",
    "सर्दी में स्वस्थ रहने के उपाय:\n1. गुनगुना पानी पिएं\n2. सुबह धूप लें\n3. हल्दी वाला दूध लें",
    "एक बार एक राजा था... (पूरी कहानी पढ़ें) सबको भेजें 🙏",
]
HI_COMPLAINT = ["पार्क की लाइट दो दिन से खराब है", "गेट पर गार्ड नहीं था रात को", "सड़क पर बहुत गड्ढे हैं, कोई ध्यान दे"]

MEDIA, DELETED = "<<MEDIA>>", "<<DELETED>>"
HG_W = {"greeting": 0.24, "chitchat": 0.32, "question": 0.07, "complaint": 0.07, "ad": 0.04, "forward": 0.08,
        "media": 0.13, "deleted": 0.05}
HG_POOLS = {"greeting": HG_GREET, "chitchat": HG_CHAT, "question": HG_QUESTION, "complaint": HG_COMPLAINT,
            "ad": HG_AD, "forward": HG_FWD}
EN_POOLS = {"greeting": EN_GREET, "chitchat": EN_CHAT, "question": EN_QUESTION, "complaint": EN_COMPLAINT,
            "ad": EN_AD, "forward": EN_FWD}
HG_PII = ["98990 11223", "98111 22334"]
EN_PII = ["98765 11122"]

# --------------------------------------------------------------------------------------------- chats

CHATS: list[Chat] = []

# 1 ------------------------------------------------------------------ Gurugram society, Hinglish, GRAP season
OFF1, RWA1, CUL1 = "Maintenance Office PGR", "RWA President Khurana A-101", "Cultural Committee - Ritika D-1202"
CHATS.append(Chat(
    name="delhi_grap_society", group="Delhi-NCR housing society", language="Hinglish",
    fmt="android12_nnbsp", title="Palm Grove Residency", first="2026-12-14 06:30", as_of="2026-12-19 21:30", total=480,
    residents=["Shalini Arora B-1204", "Vikas Malhotra C-702", "Ritika Sood D-1202", "Anil Bhardwaj A-305",
               "Pooja Chawla E-1101", "Deepak Yadav F-402", "Sanjay Kohli B-303", "Meenakshi Rao C-1504",
               "+91 98101 44556", "+91 99582 76543", "Harpreet Gill E-206", "Col. Sethi (Retd) A-1402"],
    pools=HG_POOLS, weights=HG_W, pii=HG_PII + ["98111 45678", "Manjeet Rawat", "palmgrove.rwa@okhdfcbank",
                                                "50200012345678", "Ritika Sood"],
    situations="GRAP rule + update, PNG, cross-day relative repost, 'nahi hogi' water cut, rumour + clarification "
               "('cancel NAHI hua'), AGM postponed must not cancel party, venue update, undated security alert",
    notices=[
        N("grap", "air_quality_grap", "", "2026-12-19 00:00", None, title="GRAP restrictions in society",
          open_ended=True, form="open", situations=["update", "open_ended"], msgs=[
              S("2026-12-14 19:10", RWA1, "⚠️ *GRAP Stage III* lagu ho gaya hai Delhi-NCR mein. Kal se society premises mein "
                "koi bhi construction, tile cutting ya painting ka kaam allowed nahi hai till further notice. Contractors ko "
                "inform kar dein, violation pe ₹5000 fine.", phrase="Kal se", start="2026-12-15 00:00", end=None,
                title="GRAP Stage III construction ban"),
              S("2026-12-18 18:05", RWA1, "Update on GRAP: Stage III se ab Stage IV ho gaya hai, kal 19 Dec se lagu. "
                "Construction ban continue rahega, truck entry band, aur DG sets sirf emergency ke liye chalenge.",
                kind="update", phrase="kal 19 Dec se", title="GRAP Stage IV construction ban")]),
        N("png_ce", "gas", "C, E", "2026-12-21 10:00", "2026-12-21 16:00", title="IGL PNG meter inspection",
          form="absolute", situations=["area", "pii", "repost"], msgs=[
              S("2026-12-17 11:30", OFF1, "IGL PNG meter inspection: Somvar 21 Dec, subah 10 se 4 baje tak Tower C aur E. "
                "Ghar pe koi adult rahe. Queries: IGL supervisor Manjeet Rawat 98111 45678.", phrase="Somvar 21 Dec, subah 10 se 4 baje tak"),
              S("2026-12-19 20:10", OFF1, "Reminder: Monday ko IGL inspection hai Tower C & E mein, 10 am to 4 pm.",
                kind="reminder", phrase="Monday ko 10 am to 4 pm")]),
        N("water_ab", "water", "A, B", "2026-12-20 09:00", "2026-12-20 13:00", title="Water supply off",
          form="relative", situations=["area", "repost", "nahi_hogi", "cross_day_relative"], msgs=[
              S("2026-12-18 10:15", OFF1, "*Water notice* 💧\nTower A aur B mein parso (Sunday 20 Dec) subah 9 se 1 baje tak "
                "paani ki supply nahi hogi — overhead tank cleaning.\nPlease paani store kar lein.",
                phrase="parso (Sunday 20 Dec) subah 9 se 1 baje tak"),
              S("2026-12-19 09:05", "Pooja Chawla E-1101", "Fwd: Tower A aur B mein kal subah 9 se 1 paani nahi aayega, tank cleaning",
                kind="reminder", phrase="kal subah 9 se 1")]),
        N("power_18", "power", "", "2026-12-18 11:00", "2026-12-18 15:00", title="Power shutdown for transformer work",
          form="absolute", situations=["past", "clarification_not_cancel"], msgs=[
              S("2026-12-16 17:45", OFF1, "Power shutdown notice: Friday 18 Dec ko subah 11 se 3 baje tak DHBVN transformer "
                "maintenance. DG backup sirf lifts aur pumps ke liye.", phrase="Friday 18 Dec ko subah 11 se 3 baje tak"),
              S("2026-12-17 21:40", OFF1, "Clarification: kal ka shutdown cancel NAHI hua hai. 11 se 3 baje tak bijli nahi "
                "rahegi as planned.", kind="reminder", phrase="kal 11 se 3 baje tak", title="Power shutdown as planned")]),
        N("xmas_eve", "event", "", "2026-12-24 19:30", None, title="Christmas Eve party", form="absolute",
          situations=["update_place", "pii"], msgs=[
              S("2026-12-15 20:00", CUL1, "🎄 *Christmas Eve Party* 🎅\n24 Dec, Thursday, shaam 7:30 baje se, Central Lawn.\n"
                "Entry ₹600 per family, pay at the gate or UPI palmgrove.rwa@okhdfcbank and share screenshot with "
                "Ritika Sood (D-1202).", phrase="24 Dec, Thursday, shaam 7:30 baje se"),
              S("2026-12-18 13:00", CUL1, "Small change 🎄: Christmas Eve party ab Central Lawn ki jagah Clubhouse Hall mein "
                "hogi (fog + thand ki wajah se). Time same — 7:30 pm, 24 Dec.", kind="update", phrase="7:30 pm, 24 Dec",
                title="Christmas Eve party moved to Clubhouse Hall")]),
        N("agm", "event", "", "2026-12-20 11:00", None, title="Annual General Body Meeting", status="cancelled",
          form="weekday", situations=["postpone", "cancel"], msgs=[
              S("2026-12-14 12:00", RWA1, "Dear residents, RWA ki Annual General Body Meeting Sunday 20 Dec ko subah 11 baje "
                "Clubhouse mein hogi. Agenda: maintenance hike, CCTV upgrade.", phrase="Sunday 20 Dec ko subah 11 baje"),
              S("2026-12-19 18:30", RWA1, "Important: Kal ki AGM postpone kar di gayi hai due to GRAP restrictions on "
                "gatherings. Nayi date baad mein bataenge.", kind="cancellation", phrase="Kal", start="2026-12-20 00:00",
                end=None, title="AGM postponed")]),
        N("dues_q4", "payment", "", "2026-12-31 00:00", None, title="Q4 maintenance due", deadline=True, form="deadline",
          situations=["deadline", "pii"], msgs=[
              S("2026-12-15 10:30", OFF1, "Q4 maintenance (Jan–Mar) ka bill society app pe aa gaya hai. Last date 31 Dec. "
                "Uske baad 18% interest lagega. Bank transfer: A/c 50200012345678, IFSC HDFC0001234.",
                phrase="Last date 31 Dec")]),
        N("school_fog", "school", "", "2026-12-17 09:00", "2026-12-17 14:30", title="Fog school timings",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-16 21:00", "Shalini Arora B-1204", "Fwd from Heritage School: Due to dense fog, from 17 Dec school "
                "timing 9:00 am se 2:30 pm hogi. Buses 45 min late aayengi.", phrase="from 17 Dec 9:00 am se 2:30 pm")]),
        N("lift_d", "lift", "D", "2026-12-20 08:00", "2026-12-20 12:00", title="Lift 3 servicing", form="relative",
          situations=["area", "edited"], msgs=[
              S("2026-12-19 12:20", OFF1, "Lift No. 3, Tower D: kal Sunday subah 8 baje se 12 baje tak annual servicing. "
                "Please use Lift 4. <This message was edited>", phrase="kal Sunday subah 8 baje se 12 baje tak")]),
        N("security_chain", "security", "", None, None, title="Chain-snatching alert", form="none",
          situations=["undated"], msgs=[
              S("2026-12-17 08:30", "Security Supervisor PGR", "Security alert 🚨: Pichle hafte Sector 54 mein 2 chain-snatching "
                "cases hue hain. Raat ko walk pe jaate waqt valuables na pehnein, aur delivery boys ko gate pass ke bina "
                "entry nahi milegi.", start=None, end=None)]),
        N("sewer_f", "maintenance", "F", "2026-12-21 11:00", "2026-12-21 13:00", title="Sewer line cleaning",
          form="weekday", situations=["area"], msgs=[
              S("2026-12-19 16:00", OFF1, "Tower F: Monday 21 Dec ko 11 am se 1 pm tak sewer line jetting hogi. Is dauraan "
                "kitchen sink aur washing machine use na karein.", phrase="Monday 21 Dec ko 11 am se 1 pm tak")]),
    ],
    extras=[
        X("2026-12-17 21:10", "Vikas Malhotra C-702", "Suna hai kal ka power shutdown cancel ho gaya? Kisi ko pata hai?", "rumour"),
        X("2026-12-19 21:00", "Deepak Yadav F-402", "Kya kal paani band hai? Koi confirm karo please", "question"),
        X("2026-12-18 08:10", "Sanjay Kohli B-303", "Tower B ki lift phir se kharab hai, 2 ghante se band hai 😡", "complaint"),
        X("2026-12-16 12:00", "+91 99582 76543", "POLL:\nCarol night ke liye best day?\nOPTION: 23 Dec (12 votes)\nOPTION: 24 Dec (31 votes)", "poll"),
        X("2026-12-15 14:00", "Meenakshi Rao C-1504", "Suna hai next month se maintenance 20% badhne wala hai, sach hai kya?", "rumour"),
    ],
))

# 2 ------------------------------------------------------------------ College hostel, English + Hinglish, iOS 12 h
WARDEN, SPORTS, MESS, CR = "Warden Office Aravali", "Sports Secy Kunal", "Mess Secy Aditya", "CR Ankit"
CHATS.append(Chat(
    name="hostel_college", group="College hostel", language="English + Hinglish", fmt="ios12",
    title="Aravali Hostel Official", first="2026-12-05 08:00", as_of="2026-12-18 23:30", total=560,
    residents=["Rahul Mehta", "Siddharth K", "Arjun Nair", "Varun 2nd yr", "Pranav Joshi", "Ishaan", "Kartik Bansal",
               "Nikhil R", "Aman Verma", "Rohit Das", "+91 98765 43120", "Yash"],
    pools=EN_POOLS, weights={"greeting": 0.12, "chitchat": 0.42, "question": 0.1, "complaint": 0.07, "ad": 0.04,
                             "forward": 0.07, "media": 0.13, "deleted": 0.05},
    pii=EN_PII + ["hostel.accounts@aravali-college.ac.in", "98765 01234"],
    situations="overnight window, open-ended rules, update that changes the day, cancellation message that also says "
               "another event is ON, deadline + reminder, multi-day closure across the year end, iOS media/deleted",
    notices=[
        N("mess_dinner", "other", "", "2026-12-15 00:00", None, title="Mess closed for dinner", lang="en",
          form="weekday", situations=["past"], msgs=[
              S("2026-12-13 14:00", MESS, "Mess will remain closed for dinner on Tuesday 15 Dec due to the annual mess staff "
                "function. Night canteen will be open till 2 am.", phrase="Tuesday 15 Dec")]),
        N("wifi_night", "maintenance", "", "2026-12-18 23:00", "2026-12-19 05:00", title="Wi-Fi down overnight",
          lang="en", form="relative", situations=["overnight"], msgs=[
              S("2026-12-18 16:40", WARDEN, "Wi-Fi will be down tonight from 11 pm to 5 am for core switch upgrade (all wings). "
                "LAN in the computer centre will work.", phrase="tonight from 11 pm to 5 am")]),
        N("water_wing_b", "water", "B", "2026-12-19 10:00", "2026-12-19 14:00", title="Wing B water tank cleaning",
          lang="en", form="absolute", situations=["area"], msgs=[
              S("2026-12-16 19:00", "Caretaker Ramesh", "Wing B water tank cleaning on Saturday 19 Dec, 10 AM to 2 PM. Water "
                "supply will be off in Wing B washrooms. Use Wing C washrooms.", phrase="Saturday 19 Dec, 10 AM to 2 PM")]),
        N("dsa_exam", "school", "", "2026-12-17 14:00", None, title="DSA end-sem exam", lang="en", form="absolute",
          situations=["update_time", "past"], ambiguous="category: an exam timing could be school, event or other",
          msgs=[
              S("2026-12-10 18:00", CR, "Fwd: End-sem DSA exam on 16 Dec at 9:30 AM in LHC 101.", phrase="16 Dec at 9:30 AM",
                start="2026-12-16 09:30", end=None),
              S("2026-12-14 21:15", CR, "UPDATE: DSA end-sem shifted to 17 Dec, 2 PM, same venue. Please share with your wing.",
                kind="update", phrase="17 Dec, 2 PM", title="DSA exam shifted to 17 Dec")]),
        N("hostel_fee", "payment", "", "2026-12-22 00:00", None, title="Hostel fee due", lang="en", deadline=True,
          form="deadline", situations=["deadline", "pii", "repost"], msgs=[
              S("2026-12-12 11:00", WARDEN, "Hostel fee for Jan–May semester: ₹38,500. Pay by 22 Dec on the SBI Collect portal. "
                "Late fee ₹100/day after that. Queries: hostel.accounts@aravali-college.ac.in", phrase="Pay by 22 Dec"),
              S("2026-12-18 10:00", WARDEN, "Reminder: hostel fee last date 22 Dec. 140 students haven't paid yet.",
                kind="reminder", phrase="last date 22 Dec")]),
        N("winter_closure", "other", "", "2026-12-24 00:00", "2027-01-03 23:59", title="Hostel closed for winter break",
          lang="en", form="range", situations=["multi_day", "year_boundary"], msgs=[
              S("2026-12-15 17:00", WARDEN, "Winter break: hostel closes from 24 Dec to 3 Jan. Please vacate your room before "
                "you leave and deposit keys at the office.", phrase="from 24 Dec to 3 Jan")]),
        N("football", "event", "", "2026-12-19 16:00", None, title="Inter-wing football final", lang="en",
          form="absolute", situations=["other_event_cancelled_in_same_msg"], msgs=[
              S("2026-12-14 20:00", SPORTS, "Inter-wing football final: Saturday 19 Dec, 4 PM, main ground. Wing A vs Wing C. "
                "Come support!", phrase="Saturday 19 Dec, 4 PM"),
              S("2026-12-18 21:45", SPORTS, "Sunday's cricket match is cancelled due to the fog warning. Football final on "
                "Saturday is ON as planned.", kind="reminder", phrase="Saturday", start="2026-12-19 00:00", end=None,
                title="Football final on as planned")]),
        N("cricket", "event", "", "2026-12-20 07:00", None, title="Inter-wing cricket match", status="cancelled",
          lang="en", form="absolute", situations=["cancel"], msgs=[
              S("2026-12-15 20:30", SPORTS, "Inter-wing cricket match on Sunday 20 Dec, 7 AM, main ground. Wing B vs Wing D.",
                phrase="Sunday 20 Dec, 7 AM"),
              S("2026-12-18 21:45", SPORTS, "", kind="cancellation", phrase="Sunday's", start="2026-12-20 00:00", end=None,
                title="Cricket match cancelled")]),  # same message as football's reminder (text filled below)
        N("breakfast_time", "other", "", "2026-12-10 07:30", "2026-12-10 09:30", title="Winter breakfast timing",
          lang="en", open_ended=True, form="open", situations=["open_ended", "past"], msgs=[
              S("2026-12-09 13:00", MESS, "From tomorrow, winter breakfast timing will be 7:30–9:30 AM (was 7–9).",
                phrase="From tomorrow 7:30–9:30 AM")]),
        N("gate_time", "security", "", "2026-12-17 22:30", None, title="Hostel gate closes at 10:30 PM", lang="en",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-17 22:00", WARDEN, "All students: gate closes at 10:30 PM from tonight. Late entry only with the "
                "warden's permission. Biometric attendance at 10 PM.", phrase="10:30 PM from tonight")]),
        N("geyser_c", "maintenance", "C", "2026-12-13 06:00", "2026-12-13 08:00", title="Wing C geysers off",
          lang="hinglish", form="relative", situations=["area", "past"], msgs=[
              S("2026-12-12 21:00", "Caretaker Ramesh", "Wing C ke geysers kal subah 6 se 8 baje tak band rahenge, repair "
                "hoga. Bucket mein garam paani pehle le lena.", phrase="kal subah 6 se 8 baje tak")]),
    ],
    extras=[
        X("2026-12-14 22:00", "Varun 2nd yr", "bro is mess closed tomorrow?? someone said so", "rumour"),
        X("2026-12-16 13:00", "Arjun Nair", "Lost: black Casio calculator near LHC, call 98765 01234 if found", "question"),
        X("2026-12-17 08:00", "Ishaan", "Wifi is down again since morning 😤 anyone else?", "complaint"),
        X("2026-12-11 19:00", "Kartik Bansal", "Selling my Hero Sprint cycle, ₹3,500, barely used", "ad"),
    ],
))

# 3 ------------------------------------------------------------------ School parents group, English, Android 24 h
TEACHER = "Mrs. Fernandes Class Teacher"
CHATS.append(Chat(
    name="school_parents", group="School parents group", language="English (some Hinglish)", fmt="android24",
    title="Class 4-B Parents LFPS", first="2026-12-01 07:00", as_of="2026-12-18 20:00", total=320,
    residents=["Shruti (Aarav's mom)", "Neha Gupta", "Rajiv Khanna", "Priya Iyer", "Anjali (Myra's mom)", "Vivek Saxena",
               "+91 99100 12345", "Farah Khan", "Kunal Mehra", "Sonal (Ishaan's mom)"],
    pools={**EN_POOLS, "question": EN_QUESTION + ["Is tomorrow a holiday?? My son says so 🙄",
                                                   "Kisi ke paas Maths homework ki photo hai?"],
           "complaint": ["Van driver was 40 min late today", "Too much homework this week honestly",
                         "The canteen food quality has gone down"]},
    weights={"greeting": 0.2, "chitchat": 0.35, "question": 0.12, "complaint": 0.06, "ad": 0.03, "forward": 0.06,
             "media": 0.13, "deleted": 0.05},
    pii=EN_PII + ["shruti.aarav@okicici", "98765 01239", "99887 66554"],
    situations="update that changes time, cancellation that must not cancel another event, two notices in one "
               "message (event + payment), fake 'holiday' forward, open-ended fog timings, deadline in next year",
    notices=[
        N("ptm", "school", "", "2026-12-19 09:30", "2026-12-19 12:30", title="PTM for Class 4-B", lang="en",
          form="absolute", situations=["update_time"], ambiguous="category: a PTM could be school or event", msgs=[
              S("2026-12-14 15:30", TEACHER, "Dear Parents, PTM for Class 4-B will be held on Saturday 19 Dec from 10 am to 1 pm. "
                "Please collect report cards.", phrase="Saturday 19 Dec from 10 am to 1 pm", start="2026-12-19 10:00",
                end="2026-12-19 13:00"),
              S("2026-12-17 18:00", TEACHER, "Revised: PTM on Saturday 19 Dec will now start at 9:30 am and end at 12:30 pm due "
                "to the annual day rehearsal.", kind="update", phrase="Saturday 19 Dec 9:30 am and end at 12:30 pm",
                title="PTM time revised")]),
        N("winter_vacation", "school", "", "2026-12-25 00:00", "2027-01-05 23:59", title="Winter vacation", lang="en",
          form="range", situations=["multi_day", "year_boundary"], msgs=[
              S("2026-12-18 14:00", TEACHER, "Winter vacation for classes Nursery–8 will be from 25 Dec to 5 Jan. School "
                "reopens on 6 Jan (Wednesday).", phrase="from 25 Dec to 5 Jan")]),
        N("annual_day", "event", "", "2026-12-22 16:00", None, title="Annual Day Utsav 2026", lang="en", form="absolute",
          situations=["other_event_cancelled_in_same_msg"], msgs=[
              S("2026-12-09 12:00", TEACHER, "Annual Day 'Utsav 2026' on Tuesday 22 Dec at 4 pm in the school auditorium. "
                "Children to report at 2:30 pm in costume.", phrase="Tuesday 22 Dec at 4 pm"),
              S("2026-12-18 19:00", TEACHER, "Monday's dress rehearsal is cancelled. Annual Day on 22 Dec remains as scheduled.",
                kind="reminder", phrase="22 Dec", start="2026-12-22 00:00", end=None, title="Annual Day as scheduled")]),
        N("rehearsal", "event", "", "2026-12-21 09:00", "2026-12-21 12:00", title="Annual Day dress rehearsal",
          status="cancelled", lang="en", form="absolute", situations=["cancel"], msgs=[
              S("2026-12-14 16:00", TEACHER, "Dress rehearsal for Annual Day on Monday 21 Dec, 9 am to 12 noon. Children must "
                "bring their costumes.", phrase="Monday 21 Dec, 9 am to 12 noon"),
              S("2026-12-18 19:00", TEACHER, "", kind="cancellation", phrase="Monday's", start="2026-12-21 00:00", end=None,
                title="Dress rehearsal cancelled")]),
        N("q4_fee", "payment", "", "2027-01-10 00:00", None, title="Q4 school fee due", lang="en", deadline=True,
          form="deadline", situations=["deadline", "year_boundary"], msgs=[
              S("2026-12-01 10:00", TEACHER, "Q4 fee (Jan–Mar) is due by 10 Jan 2027. Please pay on the school ERP to avoid "
                "the late fine.", phrase="due by 10 Jan 2027")]),
        N("fog_timing", "school", "", "2026-12-17 09:00", "2026-12-17 14:00", title="Fog school timings", lang="en",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-16 19:30", TEACHER, "Due to dense fog, school timings from Thursday 17 Dec: 9:00 am to 2:00 pm till "
                "further orders. Van timings will shift by 30 minutes.", phrase="from Thursday 17 Dec: 9:00 am to 2:00 pm")]),
        N("grap_closed", "school", "", "2026-12-14 00:00", None, title="School closed for classes up to 5", lang="en",
          form="relative", situations=["past"], msgs=[
              S("2026-12-13 20:30", TEACHER, "As per the DM order, school will remain closed tomorrow (14 Dec) for classes up to "
                "5 due to GRAP-IV. Online classes on Google Meet 9–12.", phrase="tomorrow (14 Dec)")]),
        N("picnic", "event", "", "2026-12-23 00:00", None, title="Class picnic to Okhla Bird Sanctuary", lang="en",
          form="absolute", situations=["two_in_one_msg"], msgs=[
              S("2026-12-15 21:00", "Shruti (Aarav's mom)", "Class picnic to Okhla Bird Sanctuary on Wednesday 23 Dec. ₹450 per "
                "child — please pay by Sunday 20 Dec to my UPI shruti.aarav@okicici or GPay 98765 01239.",
                phrase="Wednesday 23 Dec")]),
        N("picnic_pay", "payment", "", "2026-12-20 00:00", None, title="Pay for class picnic", lang="en", deadline=True,
          form="deadline", situations=["deadline", "pii", "two_in_one_msg"],
          ambiguous="one message, two notices (picnic + its payment); a system that reports one notice is defensible",
          msgs=[S("2026-12-15 21:00", "Shruti (Aarav's mom)", "", phrase="pay by Sunday 20 Dec")]),
    ],
    extras=[
        X("2026-12-17 21:30", "Rajiv Khanna", "Fwd: Govt has declared winter holidays from 20 Dec in all Noida schools!! "
          "Forward to all parents", "rumour"),
        X("2026-12-10 08:30", "Priya Iyer", "Selling Class 4 books set, ₹800, call 99887 66554", "ad"),
        X("2026-12-16 21:15", "Vivek Saxena", "Is the van coming at the new time from tomorrow or same time?", "question"),
    ],
))

# 4 ------------------------------------------------------------------ Office building, English only
FAC = "Facility Desk CG2"
CHATS.append(Chat(
    name="office_building", group="Office / commercial building", language="English", fmt="android12_upper",
    title="Cyber Greens Tower 2 Occupants", first="2026-12-07 09:00", as_of="2026-12-18 18:30", total=260,
    residents=["Neeraj Kulkarni (Infra, 7F)", "Aditi Shah - Admin 5F", "Rohan Pillai", "Megha Jain 9F", "Tarun (IT 3F)",
               "Sameer Qureshi", "Divya Menon HR", "+91 98100 55667", "Karan Oberoi 6F"],
    pools={**EN_POOLS, "question": ["Is the AC not working on 7th floor or is it just us?", "Anyone up for badminton after 6?",
                                    "Where do we collect courier packages now?", "Does the cafeteria take UPI?"],
           "complaint": ["Lift 2 is taking forever in the morning rush", "Washroom on 4F needs attention",
                         "Parking in B1 is full by 9:30, it's a mess"]},
    weights={"greeting": 0.14, "chitchat": 0.4, "question": 0.12, "complaint": 0.09, "ad": 0.04, "forward": 0.04,
             "media": 0.12, "deleted": 0.05},
    pii=EN_PII + ["facility.desk@cybergreens.example.in", "0124-4567890"],
    situations="'rescheduled to <new date>' (update, not cancellation), 'called off', floors as areas, past "
               "same-day notice, overnight maintenance window, open-ended rule",
    notices=[
        N("power_sun", "power", "", "2026-12-20 08:00", "2026-12-20 18:00", title="Planned power shutdown", lang="en",
          form="absolute", msgs=[
              S("2026-12-14 11:00", FAC, "Planned power shutdown: Sunday 20 Dec, 8:00 AM to 6:00 PM, for HT panel maintenance. "
                "DG will support only lifts, fire systems and common lighting. Tenants please shut down servers safely before "
                "7:45 AM.", phrase="Sunday 20 Dec, 8:00 AM to 6:00 PM")]),
        N("fire_drill", "other", "", "2026-12-19 11:30", None, title="Fire evacuation drill", lang="en", form="weekday",
          situations=["update_time", "rescheduled"], ambiguous="category: a fire drill could be other or security",
          msgs=[
              S("2026-12-10 16:00", FAC, "Mandatory fire evacuation drill on Thursday 17 Dec at 11:00 AM. All floors.",
                phrase="Thursday 17 Dec at 11:00 AM", start="2026-12-17 11:00", end=None),
              S("2026-12-15 17:30", FAC, "Fire drill rescheduled to Saturday 19 Dec, 11:30 AM (same procedure).",
                kind="update", phrase="Saturday 19 Dec, 11:30 AM", title="Fire drill rescheduled to Saturday")]),
        N("parking_b2", "maintenance", "Basement B2", "2026-12-21 00:00", "2026-12-23 23:59", title="B2 parking closed",
          lang="en", form="range", situations=["multi_day", "area"], msgs=[
              S("2026-12-16 12:00", FAC, "Basement B2 parking will be closed from 21 Dec to 23 Dec for epoxy flooring. Please "
                "use B1 or the surface lot.", phrase="from 21 Dec to 23 Dec")]),
        N("visitor_rule", "security", "", "2026-12-14 00:00", None, title="Visitors must pre-register", lang="en",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-11 10:00", FAC, "From Monday 14 Dec, all visitors must pre-register on the CG Connect app. Walk-in "
                "visitor passes will not be issued.", phrase="From Monday 14 Dec")]),
        N("pest_5_9", "maintenance", "Floors 5-9", "2026-12-18 19:00", "2026-12-18 22:00", title="Pest control in pantries",
          lang="en", form="relative", situations=["area"], msgs=[
              S("2026-12-17 15:00", FAC, "Pest control (gel treatment) in all pantries on floors 5 to 9 tomorrow, 7 PM to "
                "10 PM. Please keep pantry counters clear.", phrase="tomorrow, 7 PM to 10 PM")]),
        N("xmas_potluck", "event", "", "2026-12-24 13:00", None, title="Christmas potluck", lang="en", form="absolute",
          msgs=[S("2026-12-16 15:30", "Divya Menon HR", "Christmas potluck in the 3rd floor cafeteria on Thursday 24 Dec, 1 PM. "
                  "Contribution ₹300 per head, collected at the counter.", phrase="Thursday 24 Dec, 1 PM")]),
        N("water_1_4", "water", "Floors 1-4", "2026-12-18 14:00", "2026-12-18 16:00", title="Washroom water off",
          lang="en", form="relative", situations=["past", "area"], msgs=[
              S("2026-12-18 09:00", FAC, "Water supply to washrooms on floors 1 to 4 will be off today from 2 PM to 4 PM for "
                "valve replacement.", phrase="today from 2 PM to 4 PM")]),
        N("lift4", "lift", "", "2026-12-19 09:00", "2026-12-19 13:00", title="Service lift AMC servicing",
          status="cancelled", lang="en", form="absolute", situations=["cancel"], msgs=[
              S("2026-12-15 12:00", FAC, "Lift 4 (service lift) AMC servicing on Saturday 19 Dec, 9 AM–1 PM.",
                phrase="Saturday 19 Dec, 9 AM–1 PM"),
              S("2026-12-18 12:30", FAC, "Lift 4 servicing on Saturday is called off — vendor unavailable.",
                kind="cancellation", phrase="Saturday", start="2026-12-19 00:00", end=None,
                title="Service lift servicing called off")]),
        N("isp_window", "maintenance", "", "2026-12-19 02:00", "2026-12-19 04:00", title="Internet leased line maintenance",
          lang="en", form="weekday", situations=["night"], msgs=[
              S("2026-12-17 17:00", FAC, "Airtel leased line maintenance window: Saturday 19 Dec, 2 AM to 4 AM. Expect short "
                "outages on the building Wi-Fi. Helpdesk: facility.desk@cybergreens.example.in / 0124-4567890",
                phrase="Saturday 19 Dec, 2 AM to 4 AM")]),
    ],
    extras=[
        X("2026-12-18 15:00", "Megha Jain 9F", "Is the water off on our floor too? 9F washroom has no water", "question"),
        X("2026-12-12 12:00", "Rohan Pillai", "Congratulations! You have won an Amazon voucher, click http://amzn-gift.win.example", "ad"),
    ],
))

# 5 ------------------------------------------------------------------ Pune villa community, US month-first export
MGR = "Estate Manager WPV"
CHATS.append(Chat(
    name="pune_villas_us_format", group="Small villa community", language="English + Marathi words",
    fmt="us_android12", title="Whispering Palms Villas", first="2026-12-01 08:00", as_of="2026-12-20 19:00", total=170,
    residents=["Mrs. D'Souza Villa 12", "Kulkarni Villa 21", "Anand Deshpande", "Sneha Patil V-7", "Rajesh Gokhale",
               "+91 98220 33445", "Meera Joshi V-30", "Treasurer Kulkarni"],
    pools={"greeting": EN_GREET + ["Shubh sakal 🌞", "Namaskar"],
           "chitchat": EN_CHAT + ["Kaal raatri khup thandi hoti", "Barobar", "Ho na", "Mast!"],
           "question": ["Udya pani yenar ka? Koni sangel ka?", "Anyone has a good gardener contact?",
                        "Is the clubhouse booked this Saturday?"],
           "complaint": ["Street light near villa 18 not working", "Stray dogs near the gate again"],
           "ad": ["Fresh organic veggies delivery Tuesdays — call Sunil 98220 33445"], "forward": EN_FWD},
    weights={"greeting": 0.2, "chitchat": 0.4, "question": 0.1, "complaint": 0.07, "ad": 0.04, "forward": 0.04,
             "media": 0.11, "deleted": 0.04},
    pii=["98220 33445", "wpva@ptyes", "treasurer.wpva@gmail.com", "912010034567890"],
    situations="US month-first dates, new-style Paytm UPI handle (@ptyes), 'from today till <date>', payment split "
               "from the work notice, undated security alert",
    notices=[
        N("pmc_water", "water", "", "2026-12-19 06:00", "2026-12-19 18:00", title="PMC water supply off", lang="en",
          form="relative", situations=["past"], msgs=[
              S("2026-12-18 18:00", MGR, "PMC water supply off in our area tomorrow (Saturday) 6 am to 6 pm due to pipeline "
                "work. Society tanker will fill the sumps tonight. Please use water carefully.",
                phrase="tomorrow (Saturday) 6 am to 6 pm")]),
        N("garbage_time", "other", "", "2026-12-16 08:30", "2026-12-16 09:30", title="New garbage pickup timing",
          lang="en", open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-14 10:00", MGR, "From Wednesday 16 Dec, garbage pickup timing changes to 8:30–9:30 am. Please keep wet "
                "and dry waste separate.", phrase="From Wednesday 16 Dec, 8:30–9:30 am")]),
        N("gate_rfid_install", "maintenance", "", "2026-12-22 10:00", "2026-12-22 17:00", title="Boom barrier installation",
          lang="en", form="absolute", msgs=[
              S("2026-12-17 11:00", MGR, "Main gate boom barrier + RFID installation on Tuesday 22 Dec, 10 am to 5 pm. Gate will "
                "be manual that day; expect delays.", phrase="Tuesday 22 Dec, 10 am to 5 pm")]),
        N("rfid_pay", "payment", "", "2026-12-21 00:00", None, title="Pay for RFID tags", lang="en", deadline=True,
          form="deadline", situations=["deadline", "pii"], msgs=[
              S("2026-12-17 11:05", MGR, "RFID tags: ₹350 per car. Pay to the association UPI wpva@ptyes by Monday 21 Dec and "
                "fill the form.", phrase="by Monday 21 Dec")]),
        N("carols", "event", "", "2026-12-23 19:00", None, title="Carol singing round the villas", lang="en",
          form="absolute", msgs=[
              S("2026-12-15 18:00", "Mrs. D'Souza Villa 12", "Carol singing round the villas on Wednesday 23 Dec from 7 pm. "
                "Kids meet at the clubhouse at 6:45.", phrase="Wednesday 23 Dec from 7 pm")]),
        N("half_yearly_due", "payment", "", "2026-12-15 00:00", None, title="Half-yearly maintenance due", lang="en",
          deadline=True, form="deadline", situations=["deadline", "past", "pii"], msgs=[
              S("2026-12-01 09:30", "Treasurer Kulkarni", "Half-yearly maintenance ₹18,000 due by 15 Dec. Pay via NEFT to "
                "Whispering Palms Villa Owners Assn, A/c 912010034567890, Axis Bank, IFSC UTIB0000456. Mail the UTR to "
                "treasurer.wpva@gmail.com", phrase="due by 15 Dec")]),
        N("theft_alert", "security", "", None, None, title="Thefts in nearby villas", lang="en", form="none",
          situations=["undated"], msgs=[
              S("2026-12-19 10:00", "Security Head WPV", "Alert: two car thefts reported in Baner villa societies this week. "
                "Please lock your cars and don't leave valuables inside. Night patrol has been increased.",
                start=None, end=None)]),
        N("pool_closed", "maintenance", "", "2026-12-01 00:00", "2027-02-15 23:59", title="Pool closed for winter",
          lang="en", form="range", situations=["multi_day", "from_today_till"], msgs=[
              S("2026-12-01 09:00", MGR, "Swimming pool will be closed for the winter from today till 15 Feb.",
                phrase="from today till 15 Feb")]),
        N("dg_test", "power", "", "2026-12-21 11:00", None, title="DG test run", lang="en", form="absolute", msgs=[
            S("2026-12-20 10:00", MGR, "Generator test run on Monday 21 Dec at 11 am, power will blink for about 15 minutes.",
              phrase="Monday 21 Dec at 11 am")]),
    ],
    extras=[X("2026-12-19 20:00", "Anand Deshpande", "Udya pani yenar ka? Koni sangel ka?", "question")],
))

# 6 ------------------------------------------------------------------ Mumbai CHS, Hinglish + Marathi, dotted 24 h, CRLF
SEC6, TRE6, COM6 = "Secretary Sea Breeze CHS", "Treasurer SB CHS", "Committee SB"
CHATS.append(Chat(
    name="mumbai_chs_yearend", group="Mumbai co-op housing society", language="Hinglish + Marathi",
    fmt="dotted24", title="Sea Breeze CHS Andheri", first="2026-12-18 07:00", as_of="2026-12-31 22:00", total=420,
    residents=["Mehul Shah A-wing 302", "Sunita Kamat B-504", "Prakash Naik", "Fatima Shaikh C-101", "Ajay Rane B-201",
               "Kavita Desai A-604", "+91 98200 11234", "Nilesh Pawar", "Rekha Iyer C-702"],
    pools={**HG_POOLS, "question": HG_QUESTION + ["Aaj pani kami ala, kunala problem aahe ka?"],
           "complaint": HG_COMPLAINT + ["Building cha lift parat band ahe 😠"],
           "chitchat": HG_CHAT + ["Kay mast weather aahe", "Ho barobar", "Chalel"]},
    weights=HG_W, crlf=True, pii=HG_PII + ["seabreezechs@sbi"],
    situations="year boundary (kal / parso / 2 Jan / 5 Jan from 30-31 Dec), overnight window, multi-day BMC cut, "
               "'postponed to <new date>', 'kal' posted at 00:15 (ambiguous), CRLF line endings",
    notices=[
        N("bmc_cut", "water", "", "2026-12-28 00:00", "2027-01-03 23:59", title="BMC 10% water cut", form="range",
          situations=["multi_day", "year_boundary"], msgs=[
              S("2026-12-21 10:00", SEC6, "BMC notice: 10% water cut in K-West ward from 28 Dec to 3 Jan due to pumping station "
                "repair. Society will use tanker as backup. Please use water judiciously.", phrase="from 28 Dec to 3 Jan")]),
        N("pump_b", "water", "B", "2026-12-30 23:00", "2026-12-31 05:00", title="No water during pump repair",
          form="relative", situations=["overnight", "area", "past"], msgs=[
              S("2026-12-30 18:00", SEC6, "Motor pump repair: aaj raat 11 se kal subah 5 baje tak B-wing mein paani nahi aayega. "
                "Buckets bhar ke rakho.", phrase="aaj raat 11 se kal subah 5 baje tak")]),
        N("nye_party", "event", "", "2026-12-31 21:00", "2027-01-01 01:00", title="New Year's Eve terrace party",
          form="absolute", situations=["pii", "year_boundary", "overnight"], msgs=[
              S("2026-12-26 12:00", COM6, "🎉 New Year's Eve party on the terrace — 31 Dec, 9 pm se 1 am tak. Music allowed only "
                "till 12:30 am (police rule). ₹1000 per flat, pay to treasurer UPI seabreezechs@sbi.",
                phrase="31 Dec, 9 pm se 1 am tak")]),
        N("lift_a_jan1", "lift", "A", "2027-01-01 10:00", "2027-01-01 13:00", title="A-wing lift servicing",
          form="relative", situations=["year_boundary", "area"], msgs=[
              S("2026-12-31 20:30", SEC6, "A-wing lift servicing kal subah 10 se 1 baje tak. Senior citizens please note.",
                phrase="kal subah 10 se 1 baje tak")]),
        N("pest_jan2", "maintenance", "", "2027-01-02 11:00", "2027-01-02 16:00", title="Pest control in all flats",
          form="absolute", situations=["year_boundary"], msgs=[
              S("2026-12-30 19:00", SEC6, "Pest control (cockroach gel) parso — Saturday 2 Jan — all flats, 11 am se 4 pm. "
                "Kitchen khaali rakho.", phrase="parso — Saturday 2 Jan — 11 am se 4 pm")]),
        N("dues_jan5", "payment", "", "2027-01-05 00:00", None, title="Jan–Mar maintenance due", deadline=True,
          form="deadline", situations=["deadline", "year_boundary"], msgs=[
              S("2026-12-28 11:00", TRE6, "Jan–Mar maintenance bill generated. Pay by 5 Jan 2027 to avoid ₹250 penalty. NEFT "
                "details on the notice board.", phrase="Pay by 5 Jan 2027")]),
        N("mc_meeting", "event", "", "2027-01-03 11:00", None, title="Managing committee meeting", form="absolute",
          situations=["postpone_with_new_date", "update_time"], msgs=[
              S("2026-12-22 09:00", SEC6, "Managing committee meeting Sunday 27 Dec, 11 am, society office.",
                phrase="Sunday 27 Dec, 11 am", start="2026-12-27 11:00", end=None),
              S("2026-12-24 18:00", SEC6, "Sunday ki committee meeting postponed to 3 Jan (Sunday), same time 11 am.",
                kind="update", phrase="3 Jan (Sunday), 11 am", title="Committee meeting moved to 3 Jan")]),
        N("tanker_0015", "water", "", "2026-12-26 07:00", "2026-12-26 10:00", title="Slow water supply during tanker refill",
          form="relative", situations=["near_midnight", "past"],
          ambiguous="'kal' posted at 00:15 on 26 Dec: the writer most likely means the same morning (26 Dec); the "
                    "literal reading is 27 Dec", msgs=[
              S("2026-12-26 00:15", SEC6, "Kal subah 7 baje tanker aayega, sump cleaning ke baad. 7 se 10 tak supply slow "
                "rahegi.", phrase="Kal subah 7 se 10 tak")]),
        N("xmas_garden", "event", "", "2026-12-25 19:00", None, title="Christmas get-together", form="absolute",
          situations=["past"], msgs=[
              S("2026-12-21 20:00", COM6, "Christmas get-together 25 Dec shaam 7 baje, garden mein. Kids ke liye Santa 🎅",
                phrase="25 Dec shaam 7 baje")]),
        N("office_holiday", "other", "", "2027-01-01 00:00", None, title="Society office closed on 1 Jan",
          form="absolute", situations=["year_boundary"], msgs=[
              S("2026-12-31 11:00", SEC6, "Society office 1 Jan ko band rahega (New Year holiday). Urgent kaam ke liye watchman "
                "se contact karein.", phrase="1 Jan")]),
    ],
    extras=[
        X("2026-12-31 19:00", "Ajay Rane B-201", "Viral msg: Mumbai police says no celebrations after 10 pm this year — is this true?", "rumour"),
        X("2026-12-29 09:00", "Sunita Kamat B-504", "Aaj pani kami ala, kunala problem aahe ka?", "complaint"),
    ],
))

# 7 ------------------------------------------------------------------ Bengaluru apartment, English + Kannada, iOS 24 h
ADM = "Association Admin LM"
CHATS.append(Chat(
    name="bengaluru_apartment", group="Bengaluru apartment", language="English + Kannada words", fmt="ios24",
    title="Lakeshore Meadows Residents", first="2026-12-10 07:00", as_of="2026-12-19 20:00", total=360,
    residents=["Ravi Shankar 2-104", "Deepa Hegde", "Arun Kumar B5", "Lakshmi Narayan", "Suresh Gowda 3-302",
               "Anitha Rao", "+91 98450 12345", "Vinay Patil", "Priyanka S 6-401"],
    pools={"greeting": EN_GREET + ["Shubhodaya 🌞", "Namaskara"],
           "chitchat": EN_CHAT + ["Sakkath chali ide today", "Howdu", "Super ri", "Traffic on ORR is crazy"],
           "question": ["Naale neeru barutta? Yaarigadru gottha?", "Anyone has a good maid contact?",
                        "Is the clubhouse gym open this weekend?"],
           "complaint": ["Block 4 lift making weird noise since morning", "Too many mosquitoes near the STP"],
           "ad": ["Selling Royal Enfield Classic 350, 2019, ₹1.2L, call 98450 12345"], "forward": EN_FWD},
    weights={"greeting": 0.16, "chitchat": 0.4, "question": 0.1, "complaint": 0.08, "ad": 0.04, "forward": 0.05,
             "media": 0.12, "deleted": 0.05},
    pii=["98450 12345"],
    situations="numbered blocks (Block 2 vs Block 5 same day), BESCOM / BWSSB, 'from tomorrow till 3 Jan', "
               "Kannada part-of-day word (beligge = morning), deadline within 7 days",
    notices=[
        N("bescom", "power", "", "2026-12-20 10:00", "2026-12-20 16:00", title="BESCOM power cut", lang="en",
          form="absolute", msgs=[
              S("2026-12-17 10:00", ADM, "BESCOM scheduled power cut: Sunday 20 Dec, 10 am to 4 pm (Whitefield substation "
                "maintenance). DG will run for lifts, pumps and common areas only. Please plan WFH accordingly.",
                phrase="Sunday 20 Dec, 10 am to 4 pm")]),
        N("cauvery", "water", "", "2026-12-21 00:00", "2026-12-23 23:59", title="Cauvery water supply stopped",
          lang="en", form="range", situations=["multi_day"], msgs=[
              S("2026-12-14 09:00", ADM, "BWSSB Cauvery water supply will be stopped 21 to 23 Dec for pipeline interconnection "
                "works. Tankers arranged; borewell water for flushing.", phrase="21 to 23 Dec")]),
        N("block2_sump", "water", "Block 2", "2026-12-20 09:00", "2026-12-20 12:00", title="Block 2 sump cleaning",
          lang="en", form="relative", situations=["area", "numeric_block"], msgs=[
              S("2026-12-19 17:00", ADM, "Block 2: sump cleaning tomorrow 9 am to 12 noon, no water during this time.",
                phrase="tomorrow 9 am to 12 noon")]),
        N("block5_tank", "water", "Block 5", "2026-12-20 14:00", "2026-12-20 17:00", title="Block 5 tank cleaning",
          lang="en", form="relative", situations=["area", "numeric_block"], msgs=[
              S("2026-12-19 17:05", ADM, "Block 5: overhead tank cleaning tomorrow 2 pm to 5 pm, no water in Block 5 during "
                "this time.", phrase="tomorrow 2 pm to 5 pm")]),
        N("pool_winter", "maintenance", "", "2026-12-16 00:00", None, title="Swimming pool closed", lang="en",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-15 12:00", ADM, "Swimming pool closed for maintenance and winter from 16 Dec until further notice.",
                phrase="from 16 Dec until further notice")]),
        N("carols_24", "event", "", "2026-12-24 19:00", None, title="Christmas carols", lang="regional", form="absolute",
          msgs=[S("2026-12-16 19:00", "Cultural Team LM", "Christmas carols on 24 Dec 7 pm at the clubhouse. Ellarigu swagata! 🎄",
                  phrase="24 Dec 7 pm")]),
        N("dues_25", "payment", "", "2026-12-25 00:00", None, title="Q3 maintenance dues", lang="en", deadline=True,
          form="deadline", situations=["deadline"], msgs=[
              S("2026-12-12 10:00", ADM, "Q3 maintenance dues last date is 25 Dec. Pay via the ADDA app.",
                phrase="last date is 25 Dec")]),
        N("gym_closed", "maintenance", "", "2026-12-19 00:00", "2027-01-03 23:59", title="Gym closed for flooring",
          lang="en", form="range", situations=["multi_day", "from_today_till", "year_boundary"], msgs=[
              S("2026-12-18 19:00", ADM, "Gym will be closed from tomorrow till 3 Jan for flooring work.",
                phrase="from tomorrow till 3 Jan")]),
        N("block3_kannada", "water", "Block 3", "2026-12-17 06:00", "2026-12-17 09:00", title="Block 3 no water",
          lang="regional", form="absolute", situations=["area", "numeric_block", "regional_part_of_day", "past"], msgs=[
              S("2026-12-16 18:30", ADM, "Block 3 residents gamanakke: naale (17 Dec) beligge 6 to 9 neeru supply illa, motor "
                "repair.", phrase="naale (17 Dec) beligge 6 to 9")]),
    ],
    extras=[
        X("2026-12-19 19:30", "Deepa Hegde", "Naale neeru barutta? Yaarigadru gottha?", "question"),
        X("2026-12-18 09:00", "Arun Kumar B5", "Block 4 lift making weird noise since morning", "complaint"),
    ],
))

# 8 ------------------------------------------------------------------ Delhi RWA, mostly Devanagari, festive noise
SEC8, TRE8, CUL8 = "सचिव शांति विहार", "कोषाध्यक्ष बंसल", "सांस्कृतिक समिति"
CHATS.append(Chat(
    name="rwa_festive_hindi", group="RWA group, mostly festive noise", language="Hindi (Devanagari)",
    fmt="android12", title="Shanti Vihar RWA", first="2026-12-21 06:00", as_of="2026-12-27 21:00", total=230,
    residents=["राजेश अग्रवाल", "सुनीता शर्मा", "Gupta ji C-12", "मनोज तिवारी", "Kamla Devi", "+91 98100 98100",
               "विनोद कुमार B-44", "Rekha Bhatia"],
    pools={"greeting": HI_GREET + HG_GREET[:6], "chitchat": HI_CHAT, "question": ["कोई अच्छा प्लंबर बताइए", "दूध वाला आया क्या?"],
           "complaint": HI_COMPLAINT, "ad": ["घर का बना गाजर का हलवा उपलब्ध है, ऑर्डर करें 98100 98100"], "forward": HI_FWD},
    weights={"greeting": 0.42, "chitchat": 0.15, "question": 0.04, "complaint": 0.04, "ad": 0.02, "forward": 0.1,
             "media": 0.2, "deleted": 0.03},
    pii=["shantiviharrwa@ybl", "98100 98100"],
    situations="formal Hindi (प्रातः, सायं, दिनांक), Devanagari ranges and deadlines, greeting + short notice in one "
               "message, festive flood",
    notices=[
        N("water_c", "water", "C", "2026-12-24 10:00", "2026-12-24 14:00", title="Block C water supply interrupted",
          lang="hi", form="absolute", situations=["area", "formal_hindi", "past"], msgs=[
              S("2026-12-22 10:00", SEC8, "सूचना: दिनांक 24/12/2026 (गुरुवार) को प्रातः 10 बजे से दोपहर 2 बजे तक ब्लॉक C में "
                "जलापूर्ति बाधित रहेगी। कृपया पानी का भंडारण कर लें।",
                phrase="दिनांक 24/12/2026 (गुरुवार) को प्रातः 10 बजे से दोपहर 2 बजे तक")]),
        N("new_year_milan", "event", "", "2026-12-31 19:00", None, title="New Year get-together", lang="hi",
          form="absolute", situations=["formal_hindi"], msgs=[
              S("2026-12-26 11:00", CUL8, "नववर्ष मिलन समारोह: 31 दिसंबर, सायं 7 बजे से, सामुदायिक भवन में। सभी परिवार सादर "
                "आमंत्रित हैं।", phrase="31 दिसंबर, सायं 7 बजे से")]),
        N("power_ab", "power", "A, B", "2026-12-28 11:00", "2026-12-28 16:00", title="Power cut in Blocks A and B",
          lang="hi", form="relative", situations=["area"], msgs=[
              S("2026-12-27 18:00", SEC8, "बिजली कटौती: कल सोमवार 28 दिसंबर को सुबह 11 बजे से शाम 4 बजे तक ब्लॉक A और B में "
                "बिजली नहीं रहेगी (ट्रांसफार्मर मरम्मत)।", phrase="कल सोमवार 28 दिसंबर को सुबह 11 बजे से शाम 4 बजे तक")]),
        N("carols_greeting", "event", "", "2026-12-24 00:00", None, title="Christmas carols tonight", lang="en",
          form="relative", situations=["greeting_plus_notice", "past"], msgs=[
              S("2026-12-24 10:30", CUL8, "Merry Christmas! Carols tonight, all welcome 🎄", phrase="tonight")]),
        N("dues_31", "payment", "", "2026-12-31 00:00", None, title="Quarterly maintenance due", lang="hi",
          deadline=True, form="deadline", situations=["deadline", "pii"], msgs=[
              S("2026-12-21 12:00", TRE8, "सभी सदस्यों से निवेदन है कि तिमाही रखरखाव शुल्क ₹3,000 दिनांक 31 दिसंबर तक जमा करें। "
                "UPI: shantiviharrwa@ybl", phrase="दिनांक 31 दिसंबर तक")]),
        N("grap_hi", "air_quality_grap", "", "2026-12-23 00:00", "2026-12-30 23:59", title="Construction ban under GRAP",
          lang="hi", form="deadline", situations=["until_only"],
          ambiguous="'30 दिसंबर तक' gives only the end; the ban is in force from the day it was posted", msgs=[
              S("2026-12-23 17:00", SEC8, "GRAP-4 के कारण 30 दिसंबर तक कॉलोनी में निर्माण कार्य पूर्णतः बंद रहेगा। उल्लंघन पर "
                "जुर्माना लगेगा।", phrase="30 दिसंबर तक")]),
        N("drawing", "event", "", "2026-12-28 15:00", None, title="Children's drawing competition", lang="hi",
          form="relative", msgs=[
              S("2026-12-27 11:00", CUL8, "कल दोपहर 3 बजे पार्क में बच्चों की ड्राइंग प्रतियोगिता होगी। अपने बच्चों को रंग लेकर "
                "भेजें।", phrase="कल दोपहर 3 बजे")]),
    ],
    extras=[
        X("2026-12-23 20:00", "मनोज तिवारी", "क्या कल पानी आएगा? किसी को पता है?", "question"),
        X("2026-12-26 09:00", "Kamla Devi", "सुना है 1 जनवरी से मेंटेनेंस बढ़ रहा है?", "rumour"),
        X("2026-12-25 08:00", "सुनीता शर्मा", "पार्क की लाइट दो दिन से खराब है", "complaint"),
    ],
))

# 9 ------------------------------------------------------------------ Gurugram towers: updates, partial cancellations
OFF9 = "Sunrise Heights Office"
CHATS.append(Chat(
    name="gurgaon_tower_updates", group="Delhi-NCR housing society (many updates)", language="Hinglish + Devanagari mixed",
    fmt="android12", title="Sunrise Heights Sec 82", first="2026-12-13 07:00", as_of="2026-12-22 23:50", total=420,
    residents=["Amit Arora A-1001", "Neelam Batra B-702", "Rakesh Jain C-305", "Simran Kaur D-1404", "Gaurav Tyagi E-502",
               "Pallavi Singh F-801", "+91 99999 87654", "Manish Goel G-203", "Seema Dutta H-1102"],
    pools=HG_POOLS, weights=HG_W, pii=HG_PII,
    situations="two towers same slot + cancellation of one, partial cancellation of a two-tower notice, time "
               "change update, 'aaj raat 12 baje' posted at 23:40, 'kal' posted at 00:25, Devanagari inside Hinglish, "
               "'10 baje se dopahar 2 baje tak', 'supply nahi hogi'",
    notices=[
        N("water_a", "water", "A", "2026-12-23 10:00", "2026-12-23 13:00", title="Tower A water shutdown",
          status="cancelled", form="relative", situations=["area", "cancel"], msgs=[
              S("2026-12-22 11:00", OFF9, "Tower A: kal (23 Dec) subah 10 se 1 baje tak paani band — riser valve change.",
                phrase="kal (23 Dec) subah 10 se 1 baje tak"),
              S("2026-12-22 21:30", OFF9, "Tower A ka kal ka water shutdown cancel ho gaya hai, plumber nahi aa raha. Tower B "
                "mein kaam as scheduled hoga.", kind="cancellation", phrase="kal", start="2026-12-23 00:00", end=None,
                title="Tower A water shutdown cancelled")]),
        N("water_b", "water", "B", "2026-12-23 10:00", "2026-12-23 13:00", title="Tower B water shutdown",
          form="relative", situations=["area", "other_event_cancelled_in_same_msg"], msgs=[
              S("2026-12-22 11:02", OFF9, "Tower B: kal (23 Dec) subah 10 se 1 baje tak paani band — riser valve change.",
                phrase="kal (23 Dec) subah 10 se 1 baje tak"),
              S("2026-12-22 21:30", OFF9, "", kind="reminder", phrase="kal", start="2026-12-23 00:00", end=None,
                title="Tower B water shutdown as scheduled")]),
        N("lift_c", "lift", "C", "2026-12-23 11:00", "2026-12-23 14:00", title="Lift 1 servicing in Tower C",
          form="weekday", situations=["area", "partial_cancel"], shares_with="lift_d", msgs=[
              S("2026-12-20 10:00", OFF9, "Tower C aur D: lift no. 1 ki servicing Wednesday 23 Dec subah 11 se 2.",
                phrase="Wednesday 23 Dec subah 11 se 2", area="C, D", title="Lift 1 servicing in Towers C and D"),
              S("2026-12-22 19:00", OFF9, "Tower D ki lift servicing cancel — part nahi aaya. Tower C mein servicing hogi as "
                "planned.", kind="reminder", phrase="", start=None, end=None, title="Tower C lift servicing as planned")]),
        N("lift_d", "lift", "D", "2026-12-23 11:00", "2026-12-23 14:00", title="Lift 1 servicing in Tower D",
          status="cancelled", form="weekday", situations=["area", "partial_cancel", "cancel"], shares_with="lift_c",
          msgs=[S("2026-12-20 10:00", OFF9, "", phrase="Wednesday 23 Dec subah 11 se 2", area="C, D"),
                S("2026-12-22 19:00", OFF9, "", kind="cancellation", phrase="", start=None, end=None,
                  title="Tower D lift servicing cancelled")]),
        N("power_24", "power", "", "2026-12-24 15:00", "2026-12-24 18:00", title="Power shutdown all towers",
          form="weekday", situations=["update_time"], msgs=[
              S("2026-12-18 12:00", OFF9, "Power shutdown on Thursday 24 Dec, 2 pm se 5 pm, all towers (DHBVN feeder work).",
                phrase="Thursday 24 Dec, 2 pm se 5 pm", start="2026-12-24 14:00", end="2026-12-24 17:00"),
              S("2026-12-22 12:00", OFF9, "Time change for Thursday's power shutdown: ab 3 se 6 baje tak hoga.",
                kind="update", phrase="Thursday's ab 3 se 6 baje tak", title="Power shutdown time changed")]),
        N("tower_e_midnight", "power", "E", "2026-12-23 00:00", "2026-12-23 02:00", title="Tower E power off for cable repair",
          form="relative", situations=["near_midnight", "area"], msgs=[
              S("2026-12-22 23:40", OFF9, "Urgent: aaj raat 12 baje se 2 baje tak Tower E mein bijli nahi rahegi — cable fault "
                "repair.", phrase="aaj raat 12 baje se 2 baje tak")]),
        N("geyser_f", "maintenance", "F", "2026-12-20 09:00", "2026-12-20 11:00", title="Tower F geyser line maintenance",
          form="relative", situations=["near_midnight", "area", "past"],
          ambiguous="'kal subah' posted at 00:25 on Sunday 20 Dec: most likely the same morning (20 Dec); the literal "
                    "reading is Monday 21 Dec", msgs=[
              S("2026-12-20 00:25", OFF9, "Kal subah 9 baje se Tower F mein geyser line maintenance, 9 se 11.",
                phrase="Kal subah 9 se 11")]),
        N("lift_g", "lift", "G", "2026-12-18 10:00", "2026-12-18 13:00", title="Tower G lift closed", lang="mixed",
          form="relative", situations=["area", "past", "devanagari_in_hinglish"], msgs=[
              S("2026-12-17 18:00", OFF9, "Tower G mein कल सुबह 10 से 1 तक lift बंद रहेगी (AMC visit).",
                phrase="कल सुबह 10 से 1 तक")]),
        N("water_h", "water", "H", "2026-12-20 08:00", "2026-12-20 11:00", title="Tower H water supply off",
          form="relative", situations=["area", "past", "nahi_hogi"], msgs=[
              S("2026-12-19 17:00", OFF9, "Tower H: kal subah 8 se 11 baje tak paani ki supply nahi hogi (tank cleaning).",
                phrase="kal subah 8 se 11 baje tak")]),
        N("fire_audit", "maintenance", "", "2026-12-16 10:00", "2026-12-16 14:00", title="Fire safety audit",
          form="weekday", situations=["past", "dopahar_range"], msgs=[
              S("2026-12-14 12:00", OFF9, "Sabhi towers mein Wednesday 16 Dec ko 10 baje se dopahar 2 baje tak fire safety "
                "audit hoga, fire team flats mein aa sakti hai.", phrase="Wednesday 16 Dec ko 10 baje se dopahar 2 baje tak")]),
    ],
    extras=[
        X("2026-12-22 21:40", "Neelam Batra B-702", "Suna hai Tower B wala shutdown bhi cancel hai? Confirm karo", "rumour"),
        X("2026-12-21 08:00", "Gaurav Tyagi E-502", "Kya kal paani band hai? Group pe kuch aaya tha", "question"),
    ],
))

# 10 ----------------------------------------------------------------- Chennai apartment, iOS 12 h US order
ASSN = "Ashoka Gardens Assn"
CHATS.append(Chat(
    name="chennai_apartment_us_ios", group="Chennai apartment", language="English + Tamil words", fmt="us_ios12",
    title="Ashoka Gardens Velachery", first="2026-12-03 07:00", as_of="2026-12-21 08:30", total=260,
    residents=["Lakshmi Venkat B-204", "Karthik R", "Meenakshi Sundaram", "Arvind Raghavan A-12", "Divya Prakash",
               "+91 98400 12345", "Senthil Kumar C-301", "Revathi S"],
    pools={"greeting": EN_GREET + ["Vanakkam 🙏", "Iniya kaalai vanakkam"],
           "chitchat": EN_CHAT + ["Semma rain today", "Romba kulir", "Seri seri", "Paravaillai"],
           "question": ["Inniki current illaya? Block A la power pochu", "Anyone has a good maid contact?",
                        "Heard schools are closed tomorrow due to rain?"],
           "complaint": ["Water stagnation near Block C entrance again", "Mosquitoes are terrible this week"],
           "ad": ["Fresh idli batter, homemade, order by 8 pm — 98400 12345"], "forward": EN_FWD},
    weights={"greeting": 0.18, "chitchat": 0.38, "question": 0.1, "complaint": 0.08, "ad": 0.04, "forward": 0.05,
             "media": 0.12, "deleted": 0.05},
    pii=["98400 12345", "Lakshmi"],
    situations="iOS month-first export, morning as-of, '23 and 24 Dec', rain alert with a same-day deadline, "
               "cancelled meeting with 'new date will be informed', Tamil words",
    notices=[
        N("tangedco", "power", "", "2026-12-22 09:00", "2026-12-22 14:00", title="TANGEDCO maintenance shutdown",
          lang="en", form="absolute", msgs=[
              S("2026-12-18 10:00", ASSN, "TANGEDCO maintenance shutdown on Tuesday 22 Dec from 9 am to 2 pm (Velachery "
                "feeder). Lifts and motor will run on DG.", phrase="Tuesday 22 Dec from 9 am to 2 pm")]),
        N("rain_alert", "other", "", "2026-12-16 20:00", None, title="Move two-wheelers out of basement", lang="en",
          form="relative", situations=["past"], ambiguous="category: a rain alert with an action could be other or security",
          msgs=[S("2026-12-16 10:00", ASSN, "IMD heavy rain alert for Chennai tonight and tomorrow. Please move two-wheelers out "
                  "of the basement to the upper parking by 8 pm today.", phrase="by 8 pm today")]),
        N("metro_water", "water", "", "2026-12-23 00:00", "2026-12-24 23:59", title="Metro water supply suspended",
          lang="en", form="range", situations=["multi_day", "two_days_with_and"], msgs=[
              S("2026-12-17 12:00", ASSN, "CMWSSB: Metro water supply will be suspended on 23 and 24 Dec due to pipeline work. "
                "Lorry supply will be arranged.", phrase="23 and 24 Dec")]),
        N("kolam", "event", "", "2026-12-27 06:30", None, title="Margazhi kolam competition", lang="en", form="absolute",
          situations=["pii"], msgs=[
              S("2026-12-15 19:00", "Cultural Wing AG", "Margazhi kolam competition on Sunday 27 Dec, 6:30 am, near the main "
                "gate. Register with Lakshmi aunty (B-204) by Thursday.", phrase="Sunday 27 Dec, 6:30 am")]),
        N("lift_b_today", "lift", "B", "2026-12-21 11:00", "2026-12-21 15:00", title="Block B lift maintenance", lang="en",
          form="relative", situations=["area"], msgs=[
              S("2026-12-21 08:15", ASSN, "Block B lift will be under maintenance today 11 am to 3 pm. Please use the stairs or "
                "Block A lift.", phrase="today 11 am to 3 pm")]),
        N("dec_dues", "payment", "", "2026-12-25 00:00", None, title="December maintenance due", lang="en",
          deadline=True, form="deadline", situations=["deadline"], msgs=[
              S("2026-12-10 10:00", ASSN, "Maintenance for Dec (₹4,500) — pay by 25 Dec via MyGate. Late fee ₹200.",
                phrase="pay by 25 Dec")]),
        N("pongal", "event", "", "2027-01-14 00:00", None, title="Pongal celebration", lang="en", form="absolute",
          situations=["year_boundary"], msgs=[
              S("2026-12-19 18:00", "Cultural Wing AG", "Pongal celebration on 14 Jan in the party hall, details later. Save "
                "the date!", phrase="14 Jan")]),
        N("fogging", "maintenance", "", "2026-12-21 18:00", "2026-12-21 19:00", title="Mosquito fogging", lang="en",
          form="relative", msgs=[
              S("2026-12-20 19:00", ASSN, "Mosquito fogging in all blocks tomorrow evening 6 to 7 pm. Keep windows closed.",
                phrase="tomorrow evening 6 to 7 pm")]),
        N("gbm", "event", "", "2026-12-20 10:00", None, title="General body meeting", status="cancelled", lang="en",
          form="absolute", situations=["cancel", "postpone", "past"], msgs=[
              S("2026-12-10 18:00", ASSN, "General body meeting on Sunday 20 Dec at 10 am in the party hall. All owners please "
                "attend.", phrase="Sunday 20 Dec at 10 am"),
              S("2026-12-19 09:00", ASSN, "Tomorrow's general body meeting is cancelled due to the rain; the new date will be "
                "informed.", kind="cancellation", phrase="Tomorrow's", start="2026-12-20 00:00", end=None,
                title="General body meeting cancelled")]),
        N("tank_c_tamil", "water", "C", "2026-12-21 10:00", "2026-12-21 13:00", title="Block C tank cleaning",
          lang="regional", form="relative", situations=["area"], msgs=[
              S("2026-12-20 17:00", ASSN, "Naalai (tomorrow) water tank cleaning in Block C, 10 am – 1 pm. Thanni varaadhu, "
                "please store water.", phrase="Naalai (tomorrow) 10 am – 1 pm")]),
    ],
    extras=[
        X("2026-12-20 20:00", "Karthik R", "Heard schools are closed tomorrow due to rain?", "rumour"),
        X("2026-12-18 13:00", "Senthil Kumar C-301", "Inniki current illaya? Block A la power pochu", "question"),
    ],
))

# 12 ----------------------------------------------------------------- Jaipur society, Devanagari, Android 24 h
SEC12, CUL12 = "सचिव श्रीराम एन्क्लेव", "सांस्कृतिक समिति SRE"
CHATS.append(Chat(
    name="jaipur_hindi_society", group="Hindi-speaking society (Devanagari notices)", language="Hindi (Devanagari)",
    fmt="android24", title="Shri Ram Enclave Jaipur", first="2026-12-06 06:30", as_of="2026-12-20 20:00", total=300,
    residents=["रमेश चंद्र", "Sushma Agarwal B-12", "महेश शर्मा", "Pradeep Jain D-7", "Usha Mathur", "+91 94140 12345",
               "राकेश गुप्ता A-3", "Neetu Khandelwal"],
    pools={"greeting": HI_GREET, "chitchat": HI_CHAT + HG_CHAT[:5], "question": ["कोई अच्छा इलेक्ट्रीशियन बताइए", "आज दूध वाला आया?"],
           "complaint": HI_COMPLAINT, "ad": ["शुद्ध देसी घी उपलब्ध, संपर्क करें 94140 12345"], "forward": HI_FWD},
    weights={"greeting": 0.33, "chitchat": 0.22, "question": 0.05, "complaint": 0.05, "ad": 0.03, "forward": 0.1,
             "media": 0.18, "deleted": 0.04},
    pii=["94140 12345"],
    situations="Devanagari announcements, reposts, updates (date and time), cancellations with रद्द and with "
               "'नहीं होगा', multi-day ranges, deadline, undated security warning",
    notices=[
        N("water_b_hi", "water", "B", "2026-12-19 09:00", "2026-12-19 12:00", title="Block B water supply off",
          lang="hi", form="relative", situations=["area", "repost", "past", "cross_day_relative"], msgs=[
              S("2026-12-18 17:00", SEC12, "सूचना: कल (शनिवार 19 दिसंबर) सुबह 9 बजे से दोपहर 12 बजे तक ब्लॉक B में पानी की "
                "सप्लाई बंद रहेगी। टंकी की सफाई होगी।", phrase="कल (शनिवार 19 दिसंबर) सुबह 9 बजे से दोपहर 12 बजे तक"),
              S("2026-12-19 07:30", SEC12, "याद दिलाना: आज सुबह 9 से 12 ब्लॉक B में पानी बंद रहेगा।", kind="reminder",
                phrase="आज सुबह 9 से 12")]),
        N("meeting_hi", "event", "", "2026-12-20 17:00", None, title="Committee meeting", status="cancelled", lang="hi",
          form="weekday", situations=["cancel", "past"], msgs=[
              S("2026-12-14 18:00", SEC12, "समिति की बैठक रविवार 20 दिसंबर को शाम 5 बजे क्लब हाउस में होगी। सभी सदस्य आएं।",
                phrase="रविवार 20 दिसंबर को शाम 5 बजे"),
              S("2026-12-19 20:00", SEC12, "कल की समिति बैठक रद्द कर दी गई है। नई तारीख बाद में बताई जाएगी।",
                kind="cancellation", phrase="कल", start="2026-12-20 00:00", end=None, title="Committee meeting cancelled")]),
        N("bhajan_hi", "event", "", "2026-12-26 19:00", None, title="Bhajan sandhya", lang="hi", form="absolute",
          situations=["update_time"], msgs=[
              S("2026-12-12 19:00", CUL12, "भजन संध्या शुक्रवार 25 दिसंबर को शाम 7 बजे मंदिर प्रांगण में।",
                phrase="शुक्रवार 25 दिसंबर को शाम 7 बजे", start="2026-12-25 19:00", end=None),
              S("2026-12-18 12:00", CUL12, "भजन संध्या अब 25 की जगह 26 दिसंबर (शनिवार) को शाम 7 बजे होगी।", kind="update",
                phrase="26 दिसंबर (शनिवार) को शाम 7 बजे", title="Bhajan sandhya moved to 26 Dec")]),
        N("power_range_hi", "power", "", "2026-12-21 00:00", "2026-12-23 23:59", title="Daily power cuts", lang="hi",
          form="range", situations=["multi_day"], msgs=[
              S("2026-12-19 11:00", SEC12, "बिजली विभाग की सूचना: 21 से 23 दिसंबर तक रोज़ सुबह 10 से 2 बजे तक बिजली कटौती रहेगी।",
                phrase="21 से 23 दिसंबर तक")]),
        N("dues_hi2", "payment", "", "2026-12-25 00:00", None, title="December maintenance due", lang="hi",
          deadline=True, form="deadline", situations=["deadline"], msgs=[
              S("2026-12-15 10:00", SEC12, "दिसंबर का रखरखाव शुल्क ₹2,500 दिनांक 25 दिसंबर तक जमा करें। देर होने पर ₹100 "
                "जुर्माना लगेगा।", phrase="दिनांक 25 दिसंबर तक")]),
        N("lift_c_hi", "lift", "C", "2026-12-22 14:00", "2026-12-22 17:00", title="Block C lift servicing", lang="hi",
          form="weekday", situations=["area", "update_time"], msgs=[
              S("2026-12-17 16:00", SEC12, "ब्लॉक C की लिफ्ट मंगलवार 22 दिसंबर को सुबह 10 से 1 बजे तक बंद रहेगी (सर्विसिंग)।",
                phrase="मंगलवार 22 दिसंबर को सुबह 10 से 1 बजे तक", start="2026-12-22 10:00", end="2026-12-22 13:00"),
              S("2026-12-20 11:00", SEC12, "ब्लॉक C लिफ्ट सर्विसिंग का समय बदला: अब मंगलवार को दोपहर 2 से शाम 5 बजे तक।",
                kind="update", phrase="मंगलवार को दोपहर 2 से शाम 5 बजे तक", title="Block C lift servicing time changed")]),
        N("school_cold_hi", "school", "", "2026-12-22 00:00", "2026-12-27 23:59", title="Schools closed for cold wave",
          lang="hi", form="range", situations=["multi_day"], msgs=[
              S("2026-12-20 09:00", "Sushma Agarwal B-12", "जिला कलेक्टर का आदेश: शीतलहर के कारण कक्षा 8 तक के स्कूल 22 से 27 "
                "दिसंबर तक बंद रहेंगे।", phrase="22 से 27 दिसंबर तक")]),
        N("havan_hi", "event", "", "2027-01-01 08:00", None, title="New Year havan", lang="hi", form="absolute",
          situations=["year_boundary"], msgs=[
              S("2026-12-16 18:00", CUL12, "नववर्ष पर 1 जनवरी को प्रातः 8 बजे हवन होगा, सभी परिवार आमंत्रित हैं।",
                phrase="1 जनवरी को प्रातः 8 बजे")]),
        N("meter_fraud_hi", "security", "", None, None, title="Fake meter checkers", lang="hi", form="none",
          situations=["undated"], msgs=[
              S("2026-12-19 18:30", SEC12, "सावधान: कॉलोनी में अनजान लोग बिजली मीटर चेक करने के नाम पर आ रहे हैं। बिना पहचान "
                "पत्र किसी को घर में न आने दें।", start=None, end=None)]),
        N("tanker_hi", "water", "A, D", "2026-12-20 07:00", None, title="Water tanker for Blocks A and D", lang="hi",
          form="relative", situations=["area", "past"], msgs=[
              S("2026-12-19 21:00", SEC12, "कल रविवार सुबह 7 बजे पानी का टैंकर आएगा, ब्लॉक A और D के लोग बर्तन तैयार रखें।",
                phrase="कल रविवार सुबह 7 बजे")]),
        N("gas_d_hi", "gas", "D", "2026-12-21 11:00", None, title="Gas pipeline check in Block D", lang="hi",
          form="weekday", situations=["area"], msgs=[
              S("2026-12-18 10:00", SEC12, "गैस पाइपलाइन जाँच सोमवार 21 दिसंबर को सुबह 11 बजे से ब्लॉक D में होगी। घर पर कोई "
                "रहे।", phrase="सोमवार 21 दिसंबर को सुबह 11 बजे से")]),
        N("carrom_hi", "event", "", "2026-12-20 10:00", None, title="Carrom tournament", status="cancelled", lang="hi",
          form="weekday", situations=["cancel", "past", "hindi_cancel_without_radd"], msgs=[
              S("2026-12-13 17:00", CUL12, "रविवार 20 दिसंबर सुबह 10 बजे क्लब हाउस में कैरम टूर्नामेंट। नाम 18 तारीख तक दें।",
                phrase="रविवार 20 दिसंबर सुबह 10 बजे"),
              S("2026-12-18 19:00", CUL12, "इस रविवार का कैरम टूर्नामेंट नहीं होगा, अगले महीने करेंगे।", kind="cancellation",
                phrase="इस रविवार", start="2026-12-20 00:00", end=None, title="Carrom tournament cancelled")]),
    ],
    extras=[
        X("2026-12-18 20:00", "महेश शर्मा", "क्या कल पूरे दिन पानी नहीं आएगा? किसी को पता है?", "question"),
        X("2026-12-20 12:00", "Usha Mathur", "सुना है बैठक फिर से होगी अगले हफ्ते?", "rumour"),
        X("2026-12-17 09:00", "Pradeep Jain D-7", "ब्लॉक D की लिफ्ट कल से खराब है, कोई देखे", "complaint"),
    ],
))

# 13 ----------------------------------------------------------------- Noida: updates and cancellations everywhere
OFF13 = "Lotus Valley FM Office"
CHATS.append(Chat(
    name="noida_updates_cancellations", group="Delhi-NCR housing society (updates and cancellations)",
    language="Hinglish + English", fmt="android12_nnbsp", title="Lotus Valley Sec 150", first="2026-12-08 07:00",
    as_of="2026-12-21 22:00", total=350,
    residents=["Rajat Bhatia K-1203", "Swati Nanda L-904", "Imran Siddiqui M-602", "Kirti Malhotra N-1501",
               "Arvind Chopra K-304", "+91 98731 66778", "Tanya Bose L-1102", "Ved Prakash M-201"],
    pools=HG_POOLS, weights=HG_W, pii=HG_PII,
    situations="postponed to a new date, extended time, 'nahi hoga' / 'radd' cancellations, deadline extended, "
               "venue change, rule changed, day shifted, cancellation inside the digest window",
    notices=[
        N("tank_k_postponed", "water", "K", "2026-12-26 10:00", "2026-12-26 14:00", title="Tower K tank cleaning",
          form="weekday", situations=["area", "postpone_with_new_date", "update_time"], msgs=[
              S("2026-12-17 11:00", OFF13, "Tower K: water tank cleaning Tuesday 22 Dec, 10 am se 2 pm. Is dauraan paani nahi "
                "aayega.", phrase="Tuesday 22 Dec, 10 am se 2 pm", start="2026-12-22 10:00", end="2026-12-22 14:00"),
              S("2026-12-21 18:00", OFF13, "Tower K tank cleaning postponed to Saturday 26 Dec, same time 10 se 2.",
                kind="update", phrase="Saturday 26 Dec, 10 se 2", title="Tower K tank cleaning moved to 26 Dec")]),
        N("power_extended", "power", "", "2026-12-23 10:00", "2026-12-23 16:00", title="Power cut all towers",
          form="weekday", situations=["update_time"], msgs=[
              S("2026-12-18 12:00", OFF13, "Power cut on Wednesday 23 Dec, 10 am to 1 pm, all towers (substation work).",
                phrase="Wednesday 23 Dec, 10 am to 1 pm", start="2026-12-23 10:00", end="2026-12-23 13:00"),
              S("2026-12-21 12:00", OFF13, "Update: Wednesday ka power cut ab 10 se 4 baje tak extend ho gaya hai.",
                kind="update", phrase="Wednesday ab 10 se 4 baje tak", title="Power cut extended to 4 pm")]),
        N("yoga_nahi_hoga", "event", "", "2026-12-20 07:00", None, title="Sunday yoga session", status="cancelled",
          form="weekday", situations=["cancel", "past"], msgs=[
              S("2026-12-15 18:00", "Kirti Malhotra N-1501", "Sunday 20 Dec subah 7 baje central park mein yoga session, sab "
                "aaiye 🧘", phrase="Sunday 20 Dec subah 7 baje"),
              S("2026-12-19 19:00", "Kirti Malhotra N-1501", "Kal ka yoga session nahi hoga, bahut fog hai.",
                kind="cancellation", phrase="Kal", start="2026-12-20 00:00", end=None, title="Yoga session cancelled")]),
        N("carol_radd", "event", "", "2026-12-24 20:00", None, title="Christmas carol night", status="cancelled",
          form="weekday", situations=["cancel"], msgs=[
              S("2026-12-14 19:00", "Cultural Committee LV", "Christmas carol night Thursday 24 Dec 8 pm clubhouse mein. "
                "Bachon ke liye Santa bhi aayenge 🎅", phrase="Thursday 24 Dec 8 pm"),
              S("2026-12-21 20:00", "Cultural Committee LV", "Carol night radd kar di gayi hai — clubhouse renovation chal "
                "raha hai. Sorry!", kind="cancellation", phrase="", start=None, end=None, title="Carol night cancelled")]),
        N("dues_extended", "payment", "", "2026-12-27 00:00", None, title="December maintenance due", deadline=True,
          form="deadline", situations=["deadline", "update_time"], msgs=[
              S("2026-12-10 10:00", OFF13, "December maintenance ki last date 20 Dec hai. Society app se pay karein.",
                phrase="last date 20 Dec", start="2026-12-20 00:00", end=None),
              S("2026-12-19 10:00", OFF13, "Maintenance ki last date extend karke 27 Dec kar di gayi hai.", kind="update",
                phrase="27 Dec", title="Maintenance deadline extended to 27 Dec")]),
        N("blood_camp", "event", "", "2026-12-27 09:00", "2026-12-27 13:00", title="Blood donation camp", lang="en",
          form="weekday", situations=["update_place"], msgs=[
              S("2026-12-16 10:00", OFF13, "Blood donation camp on Sunday 27 Dec, 9 am to 1 pm at the clubhouse. Please "
                "register at the FM office.", phrase="Sunday 27 Dec, 9 am to 1 pm"),
              S("2026-12-21 11:00", OFF13, "Blood donation camp venue changed to the community hall in Tower N basement. Date and "
                "time same.", kind="update", phrase="", start=None, end=None, title="Blood camp venue changed")]),
        N("lohri", "event", "", "2027-01-13 19:00", None, title="Lohri bonfire", form="absolute",
          situations=["year_boundary"], msgs=[
              S("2026-12-21 19:30", "Cultural Committee LV", "Advance notice: Lohri bonfire 13 Jan shaam 7 baje central lawn "
                "mein. Rewari aur moongfali ka intezaam society karegi.", phrase="13 Jan shaam 7 baje")]),
        N("gate_rule", "security", "", "2026-12-20 22:00", None, title="Main gate closing time", lang="en",
          open_ended=True, form="open", situations=["open_ended", "update_time"], msgs=[
              S("2026-12-12 10:00", OFF13, "From 15 Dec, main gate closes at 11 pm; use Gate 2 after that.",
                phrase="From 15 Dec, 11 pm", start="2026-12-15 23:00", end=None),
              S("2026-12-20 17:00", OFF13, "Update: from tonight main gate will close at 10 pm instead of 11 pm (security "
                "review). Gate 2 open all night.", kind="update", phrase="from tonight 10 pm",
                title="Main gate now closes at 10 pm")]),
        N("pest_shifted", "maintenance", "K, L", "2026-12-20 11:00", "2026-12-20 16:00", title="Pest control in K and L",
          form="weekday", situations=["area", "update_time", "past"], msgs=[
              S("2026-12-14 12:00", OFF13, "Pest control Saturday 19 Dec, 11 am se 4 pm, Towers K and L.",
                phrase="Saturday 19 Dec, 11 am se 4 pm", start="2026-12-19 11:00", end="2026-12-19 16:00"),
              S("2026-12-17 15:00", OFF13, "Pest control Saturday se Sunday 20 Dec pe shift ho gaya hai, time same.",
                kind="update", phrase="Sunday 20 Dec", start="2026-12-20 00:00", end=None,
                title="Pest control shifted to Sunday")]),
        N("stp_cancel", "maintenance", "", "2026-12-22 14:00", "2026-12-22 18:00", title="STP maintenance",
          status="cancelled", lang="en", form="weekday", situations=["cancel"], msgs=[
              S("2026-12-19 11:00", OFF13, "STP maintenance on Tuesday 22 Dec, 2 pm to 6 pm. Some smell possible near the "
                "basement.", phrase="Tuesday 22 Dec, 2 pm to 6 pm"),
              S("2026-12-21 21:00", OFF13, "STP maintenance on Tuesday is cancelled.", kind="cancellation", phrase="Tuesday",
                start="2026-12-22 00:00", end=None, title="STP maintenance cancelled")]),
        N("bus_timing", "school", "", "2026-12-21 07:45", None, title="School bus route 5 new timing", lang="en",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-19 20:00", "Swati Nanda L-904", "Parents note: school bus route 5 timing from Monday 21 Dec — pick-up "
                "at 7:45 instead of 7:15 (fog).", phrase="from Monday 21 Dec 7:45")]),
    ],
    extras=[
        X("2026-12-21 13:00", "Imran Siddiqui M-602", "Kya Wednesday ka power cut cancel ho gaya? Kisi ko pata hai?", "question"),
        X("2026-12-20 09:00", "Arvind Chopra K-304", "Kal raat Tower K ke paas phir se paani leak ho raha tha", "complaint"),
        X("2026-12-19 21:00", "Tanya Bose L-1102", "Suna hai carol night bhi cancel ho rahi hai?", "rumour"),
    ],
))

# 11 ----------------------------------------------------------------- Long Noida chat: 60 days, ~5,000 messages
OFF11, RWA11 = "GM Society Office", "RWA Secretary Bhalla"
CHATS.append(Chat(
    name="long_noida_60days", group="Large Delhi-NCR society (60 days)", language="Hinglish", fmt="android12",
    title="Green Meadows Sec 137", first="2026-10-19 06:00", as_of="2026-12-18 21:00", total=5000,
    residents=[f"{n} {t}-{f}" for n, t, f in [
        ("Ashok Mittal", "A", 101), ("Bhavna Kapoor", "B", 202), ("Chetan Arya", "C", 303), ("Divya Sharma", "D", 404),
        ("Eshan Puri", "E", 505), ("Farhan Ali", "F", 606), ("Gita Menon", "G", 707), ("Hemant Rawat", "H", 808),
        ("Indu Bala", "J", 909), ("Jatin Sehgal", "A", 1001), ("Komal Bedi", "B", 1102), ("Lalit Joshi", "C", 1203)]]
              + ["+91 98111 00001", "+91 98111 00002"],
    pools=HG_POOLS, weights=HG_W, pii=HG_PII,
    situations="30-day window (notices before 18 Nov are out of scope), boundary day, a dues notice whose "
               "announcement is outside the window but the reminder is inside, repost, cancellation, open-ended rule",
    notices=[
        # in scope (on or after 18 Nov 00:00 = midnight 30 days before the last message)
        N("tank_e_boundary", "water", "E", "2026-11-20 10:00", "2026-11-20 14:00", title="Tower E tank cleaning",
          form="absolute", situations=["area", "past", "window_boundary"], msgs=[
              S("2026-11-18 09:00", OFF11, "Tower E water tank cleaning on 20 Nov, 10 se 2 baje tak paani nahi aayega.",
                phrase="20 Nov, 10 se 2 baje tak")]),
        N("sinking_fund", "payment", "", "2026-12-20 00:00", None, title="Annual sinking fund due", deadline=True,
          form="deadline", situations=["deadline", "straddles_window"], msgs=[
              S("2026-11-05 11:00", OFF11, "Annual sinking fund ₹12,000 per flat is now due. Last date 20 Dec. Pay through the "
                "society app.", phrase="Last date 20 Dec"),
              S("2026-12-10 11:00", OFF11, "Reminder: annual sinking fund ₹12,000 ki last date 20 Dec hai. 60% flats ne abhi "
                "tak pay nahi kiya.", kind="reminder", phrase="last date 20 Dec")]),
        N("grap4_dec", "air_quality_grap", "", "2026-12-14 00:00", None, title="GRAP Stage IV construction ban",
          open_ended=True, form="open", situations=["open_ended"], msgs=[
              S("2026-12-13 18:00", RWA11, "GRAP Stage IV lagu: kal se agle order tak society mein koi construction / "
                "renovation nahi hoga. Contractors ko entry nahi milegi.", phrase="kal se agle order tak")]),
        N("water_bc_19", "water", "B, C", "2026-12-19 10:00", "2026-12-19 14:00", title="Water supply off in B and C",
          form="relative", situations=["area", "repost"], msgs=[
              S("2026-12-18 11:00", OFF11, "Tower B aur C: kal subah 10 se 2 baje tak water supply band rahegi, pipeline repair.",
                phrase="kal subah 10 se 2 baje tak"),
              S("2026-12-18 19:30", "Bhavna Kapoor B-202", "Fwd: kal B aur C tower mein 10 se 2 paani band, store kar lo",
                kind="reminder", phrase="kal 10 se 2")]),
        N("power_20", "power", "", "2026-12-20 13:00", "2026-12-20 16:00", title="Power cut all towers", form="weekday",
          msgs=[S("2026-12-16 10:00", OFF11, "Sunday 20 Dec ko 1 pm se 4 pm tak sabhi towers mein power cut rahega (NPCL "
                  "maintenance). Lifts DG pe chalenge.", phrase="Sunday 20 Dec ko 1 pm se 4 pm tak")]),
        N("xmas_25", "event", "", "2026-12-25 19:00", None, title="Christmas party", form="absolute", msgs=[
            S("2026-12-12 19:00", RWA11, "Christmas party 25 Dec shaam 7 baje clubhouse mein. ₹500 per family, register at the "
              "office.", phrase="25 Dec shaam 7 baje")]),
        N("png_g_22nov", "gas", "G", "2026-11-22 10:00", "2026-11-22 17:00", title="IGL leak check Tower G", form="absolute",
          situations=["area", "past"], msgs=[
              S("2026-11-20 16:00", OFF11, "IGL leak check in Tower G on Sunday 22 Nov, 10 am to 5 pm. Please be at home.",
                phrase="Sunday 22 Nov, 10 am to 5 pm")]),
        N("yoga_camp", "event", "", "2026-12-05 00:00", "2026-12-07 23:59", title="Yoga camp", status="cancelled",
          form="range", situations=["multi_day", "cancel", "past"], msgs=[
              S("2026-11-28 10:00", RWA11, "3-day yoga camp in the central park from 5 to 7 Dec, 6:30 am daily. Free for "
                "residents.", phrase="from 5 to 7 Dec"),
              S("2026-12-03 18:00", RWA11, "Yoga camp is cancelled due to the bad AQI. Sorry everyone.", kind="cancellation",
                phrase="", start=None, end=None, title="Yoga camp cancelled")]),
        N("battery_theft", "security", "", None, None, title="Car battery theft in P2", form="none",
          situations=["undated"], msgs=[
              S("2026-12-02 09:00", "Security Head GM", "Car battery theft reported in parking P2 last night. CCTV being checked. "
                "Please don't leave valuables in cars and report anyone suspicious.", start=None, end=None)]),
        N("lift_f_21", "lift", "F", "2026-12-21 10:00", "2026-12-21 13:00", title="Lift 2 servicing in Tower F",
          form="weekday", situations=["area"], msgs=[
              S("2026-12-18 14:00", OFF11, "Lift 2 Tower F servicing on Monday 21 Dec, 10 am – 1 pm. Use lift 1.",
                phrase="Monday 21 Dec, 10 am – 1 pm")]),
        N("parking_j", "maintenance", "J", "2026-12-15 00:00", "2026-12-16 23:59", title="Tower J parking repainting",
          form="range", situations=["multi_day", "area", "past"], msgs=[
              S("2026-12-13 10:00", OFF11, "Tower J stilt parking repainting 15-16 Dec. Cars ko visitor parking mein lagayein.",
                phrase="15-16 Dec")]),
        N("car_free_sunday", "event", "", "2026-12-13 07:00", "2026-12-13 10:00", title="Car-free Sunday morning",
          form="weekday", situations=["past"], msgs=[
              S("2026-12-11 20:00", RWA11, "Car-free Sunday: 13 Dec subah 7 se 10 baje tak internal roads pe gaadi nahi chalegi. "
                "Bachon ke liye cycling aur skating.", phrase="13 Dec subah 7 se 10 baje tak")]),
        N("meter_reading", "water", "", "2026-12-09 00:00", None, title="Water meter reading", form="absolute",
          situations=["past"], msgs=[
              S("2026-12-07 12:00", OFF11, "Water meter reading 9 Dec ko hogi, staff flats mein aayega. Kripya cooperate karein.",
                phrase="9 Dec")]),
        # out of scope (all messages before the window)
        N("diwali_mela", "event", "", "2026-11-07 18:00", None, title="Diwali Mela", form="absolute", msgs=[
            S("2026-10-28 19:00", RWA11, "Diwali Mela 7 Nov shaam 6 baje se central park mein. Stalls ke liye office mein naam "
              "likhwayein.", phrase="7 Nov shaam 6 baje se")]),
        N("water_c_oct", "water", "C", "2026-10-27 10:00", "2026-10-27 14:00", title="Tower C water off", form="relative",
          msgs=[S("2026-10-26 15:00", OFF11, "Tower C: kal 10 se 2 paani band rahega, tank cleaning.", phrase="kal 10 se 2")]),
        N("grap2_oct", "air_quality_grap", "", "2026-10-21 00:00", None, title="GRAP Stage II", open_ended=True,
          form="open", msgs=[S("2026-10-20 18:00", RWA11, "GRAP Stage II lagu ho gaya hai kal se. DG sets ka use band, sirf "
                               "emergency mein.", phrase="kal se")]),
        N("q3_dues_nov", "payment", "", "2026-11-15 00:00", None, title="Q3 dues", deadline=True, form="deadline",
          msgs=[S("2026-11-01 10:00", OFF11, "Q3 maintenance dues last date 15 Nov.", phrase="last date 15 Nov")]),
        N("pest_nov", "maintenance", "", "2026-11-12 11:00", "2026-11-12 16:00", title="Pest control", form="absolute",
          msgs=[S("2026-11-10 10:00", OFF11, "Pest control 12 Nov 11 am se 4 pm, sabhi flats.", phrase="12 Nov 11 am se 4 pm")]),
        N("lift_b_17nov", "lift", "B", "2026-11-17 10:00", "2026-11-17 13:00", title="Tower B lift servicing",
          form="relative", situations=["window_boundary"], msgs=[
              S("2026-11-16 10:00", OFF11, "Tower B lift servicing kal 10 se 1 baje tak.", phrase="kal 10 se 1 baje tak")]),
    ],
    extras=[
        X("2026-12-18 20:30", "Chetan Arya C-303", "Kya kal B aur C mein paani band hai? Confirm please", "question"),
        X("2026-11-25 10:00", "Gita Menon G-707", "Suna hai society ka swimming pool hamesha ke liye band ho raha hai?", "rumour"),
    ],
))

# Messages that are a second notice's source text: fill the shared texts.
_SHARED_TEXT = {
    ("hostel_college", "cricket"): ("football", 1),
    ("school_parents", "rehearsal"): ("annual_day", 1),
    ("school_parents", "picnic_pay"): ("picnic", 0),
    ("gurgaon_tower_updates", "water_b"): ("water_a", 1),
    ("gurgaon_tower_updates", "lift_d"): ("lift_c", 0),
}
_SHARED_TEXT_2 = {("gurgaon_tower_updates", "lift_d", 1): ("lift_c", 1)}

# --------------------------------------------------------------------------------------------- rendering


def _ampm12(ts: datetime) -> tuple[int, str]:
    return ts.hour % 12 or 12, "am" if ts.hour < 12 else "pm"


def header(fmt: str, ts: datetime) -> str:
    h, ap = _ampm12(ts)
    if fmt == "android12":
        return f"{ts:%d/%m/%y}, {h}:{ts:%M} {ap} - "
    if fmt == "android12_nnbsp":
        return f"{ts:%d/%m/%y}, {h}:{ts:%M}{NNBSP}{ap} - "
    if fmt == "android12_upper":
        return f"{ts:%d/%m/%y}, {h}:{ts:%M} {ap.upper()} - "
    if fmt == "android24":
        return f"{ts:%d/%m/%Y}, {ts:%H:%M} - "
    if fmt == "dotted24":
        return f"{ts:%d.%m.%y}, {ts:%H:%M} - "
    if fmt == "us_android12":
        return f"{ts.month}/{ts.day}/{ts:%y}, {h}:{ts:%M}{NNBSP}{ap.upper()} - "
    if fmt == "ios12":
        return f"[{ts:%d/%m/%y}, {h}:{ts:%M:%S}{NNBSP}{ap.upper()}] "
    if fmt == "ios24":
        return f"[{ts:%d/%m/%y}, {ts:%H:%M:%S}] "
    if fmt == "us_ios12":
        return f"[{ts.month}/{ts.day}/{ts:%y}, {h}:{ts:%M:%S}{NNBSP}{ap.upper()}] "
    raise ValueError(fmt)


def is_ios(fmt: str) -> bool:
    return "ios" in fmt


def render_body(fmt: str, text: str, rng: random.Random) -> tuple[str, str, bool]:
    """(text as written in the export, text as a correct parser returns it, is_media)."""
    if text == MEDIA:
        if is_ios(fmt):
            t = rng.choice(["image omitted", "video omitted", "sticker omitted", "GIF omitted", "audio omitted"])
            return LRM + t, t, True
        return "<Media omitted>", "<Media omitted>", True
    if text == DELETED:
        if is_ios(fmt):
            return LRM + "This message was deleted.", "This message was deleted.", False
        return "This message was deleted", "This message was deleted", False
    return text, text, False


@dataclass
class Entry:
    ts: datetime
    sender: str
    text: str
    role: str  # notice | distractor | noise | system
    type: str = ""  # noise / distractor type
    ref: tuple | None = None  # (notice key, message index) for notice messages
    id: int = 0
    written: str = ""  # the full export line(s)
    expect_text: str = ""
    expect_media: bool = False


def build(chat: Chat) -> tuple[list[Entry], dict]:
    rng = random.Random(f"{chat.name}-{chat.seed}")
    first, as_of = D(chat.first), D(chat.as_of)
    by_key = {n.key: n for n in chat.notices}
    for (cname, key), (src_key, idx) in _SHARED_TEXT.items():
        if cname == chat.name:
            by_key[key].msgs[0 if key in ("picnic_pay", "lift_d") else 1].text = by_key[src_key].msgs[idx].text
    for (cname, key, i), (src_key, idx) in _SHARED_TEXT_2.items():
        if cname == chat.name:
            by_key[key].msgs[i].text = by_key[src_key].msgs[idx].text

    entries: list[Entry] = []
    seen_msgs: dict[tuple[str, str], Entry] = {}
    for n in chat.notices:
        for i, s in enumerate(n.msgs):
            ident = (s.ts, s.text)
            if ident in seen_msgs:  # one message that is the source of two notices
                seen_msgs[ident].ref = seen_msgs[ident].ref + ((n.key, i),)
                continue
            e = Entry(D(s.ts), s.sender, s.text, "notice", ref=((n.key, i),))
            seen_msgs[ident] = e
            entries.append(e)
    for x in chat.extras:
        entries.append(Entry(D(x.ts), x.sender, x.text, "distractor", x.type))
    # The system line first, then noise up to the last message.
    sys_text = "Messages and calls are end-to-end encrypted. Only people in this chat can read, listen to, or share them. Learn more."
    entries.append(Entry(first, "", sys_text, "system", "system"))
    entries.append(Entry(as_of, rng.choice(chat.residents), rng.choice(chat.pools["greeting"]), "noise", "greeting"))
    span = (as_of - first).total_seconds() - 120
    types = list(chat.weights)
    while len(entries) < chat.total:
        when = first + timedelta(seconds=60 + rng.random() * span)
        if 0 <= when.hour < 6 and rng.random() < 0.9:
            continue
        t = rng.choices(types, [chat.weights[k] for k in types])[0]
        if t == "media":
            text = MEDIA
        elif t == "deleted":
            text = DELETED
        else:
            text = rng.choice(chat.pools[t])
            if t == "greeting" and when.hour < 11 and rng.random() < 0.5:
                t, text = "media", MEDIA  # the good-morning image
            elif t in ("chitchat", "question") and rng.random() < 0.03:
                text += " <This message was edited>"
        entries.append(Entry(when.replace(second=0, microsecond=0), rng.choice(chat.residents), text, "noise", t))

    entries.sort(key=lambda e: (e.ts, e.role != "system"))
    lines = []
    for i, e in enumerate(entries, start=1):
        e.id = i
        sec = 0 if (e.ts == as_of or e.role == "notice") else rng.randrange(60)
        ts = e.ts.replace(second=sec) if is_ios(chat.fmt) else e.ts
        e.ts = ts
        written, e.expect_text, e.expect_media = render_body(chat.fmt, e.text, rng)
        if e.role == "system":
            if is_ios(chat.fmt):  # iOS puts the group name in front of system lines
                line = f"{header(chat.fmt, ts)}{chat.title}: {LRM}{written}"
            else:
                line = f"{header(chat.fmt, ts)}{written}"
        else:
            line = f"{header(chat.fmt, ts)}{e.sender}: {written}"
        e.written = line
        lines.append(line)
    nl = "\r\n" if chat.crlf else "\n"
    text = nl.join(l.replace("\n", nl) for l in lines) + nl
    return entries, {"text": text}


# --------------------------------------------------------------------------------------------- labels


def _iso(s: str | None) -> str | None:
    return D(s).strftime("%Y-%m-%dT%H:%M") if s else None


def expected_in_digest(n: N, posted: datetime, as_of: datetime, horizon_h: int = 48) -> bool:
    """The documented digest rule (ARCHITECTURE 5.7), written from the spec, not from digest.py."""
    if n.in_digest is not None:
        return n.in_digest
    if n.start is None and n.end is None:
        return False  # undated
    first = D(n.start) if n.start else D(n.end)
    if n.deadline:
        first = first.replace(hour=23, minute=59)
    if n.open_ended:
        last = datetime.max
    elif n.end:
        last = D(n.end)
    elif (first.hour, first.minute) in ((0, 0), (23, 59)):
        last = first.replace(hour=0, minute=0) + timedelta(days=1)
    else:
        last = first
    horizon = as_of + timedelta(hours=horizon_h)
    if last < as_of:
        return False
    if first >= as_of:
        return first <= as_of + timedelta(days=7) if n.category == "payment" else first <= horizon
    return posted >= as_of - timedelta(days=3) or first >= as_of - timedelta(hours=24) or (
        last <= horizon and last - first <= timedelta(days=7))


def labels_for(chat: Chat, entries: list[Entry]) -> dict:
    as_of = D(chat.as_of)
    cutoff = datetime.combine((as_of - timedelta(days=ANALYSE_DAYS)).date(), datetime.min.time())
    ids: dict[str, list[tuple[int, int]]] = {}
    ts_of = {}
    for e in entries:
        ts_of[e.id] = e.ts
        for key, i in e.ref or ():
            ids.setdefault(key, []).append((i, e.id))
    in_scope, out_scope = [], []
    for n in chat.notices:
        pairs = sorted(ids[n.key])
        src_ids = [mid for _, mid in pairs]
        in_win = [mid for mid in src_ids if ts_of[mid] >= cutoff]
        sources = []
        for i, mid in pairs:
            s = n.msgs[i]
            sources.append({
                "id": mid, "kind": s.kind, "time_phrase": s.phrase,
                "start": _iso(n.start) if s.start == "=" else _iso(s.start),
                "end": _iso(n.end) if s.end == "=" else _iso(s.end),
                "title_en": s.title or (n.title + (" cancelled" if s.kind == "cancellation" else "")),
                "area": n.area if s.area == "=" else s.area, "in_window": ts_of[mid] >= cutoff,
            })
        posted = max(ts_of[mid] for i, mid in pairs if n.msgs[i].kind != "cancellation")
        lab = {
            "key": n.key, "category": n.category, "area": n.area, "start": _iso(n.start), "end": _iso(n.end),
            "status": n.status, "in_digest": False, "source_message_ids": in_win,
            "open_ended": n.open_ended, "deadline": n.deadline, "lang": n.lang, "form": n.form,
            "kinds": sorted({s.kind for s in n.msgs}), "situations": n.situations, "title_en": n.title,
            "sources": sources,
        }
        if n.ambiguous:
            lab["ambiguous"] = True
            lab["note"] = n.ambiguous
        if n.shares_with:
            lab["shares_messages_with"] = n.shares_with
        if not in_win:
            lab["source_message_ids"] = src_ids
            out_scope.append(lab)
            continue
        if len(in_win) < len(src_ids):
            lab["out_of_window_ids"] = [mid for mid in src_ids if mid not in in_win]
        lab["in_digest"] = expected_in_digest(n, posted, as_of)
        in_scope.append(lab)
    assert sum(l["in_digest"] for l in in_scope) <= 6, f"{chat.name}: more than DIGEST_LIMIT expected digest items"
    distractors: dict[str, list[int]] = {}
    for e in entries:
        if e.role in ("distractor", "noise", "system"):
            distractors.setdefault(e.type, []).append(e.id)
    return {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M"),
        "messages": len(entries),
        "notices": in_scope,
        "chat": chat.name,
        "group": chat.group,
        "language": chat.language,
        "format": chat.fmt + (" CRLF" if chat.crlf else ""),
        "situations": chat.situations,
        "analysed_from": cutoff.strftime("%Y-%m-%dT%H:%M"),
        "out_of_scope": out_scope,
        "distractors": distractors,
        "planted_distractors": [{"id": e.id, "type": e.type} for e in entries if e.role == "distractor"],
        "pii": chat.pii,
    }


def chat_by_name(name: str) -> Chat:
    return next(c for c in CHATS if c.name == name)


VARIANT_OF = "rwa_festive_hindi"  # the chat also written as UTF-16 (Notepad re-save) and as a WhatsApp .zip


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for chat in CHATS:
        entries, out = build(chat)
        labels = labels_for(chat, entries)
        data = out["text"].encode("utf-8")
        (OUT / f"{chat.name}.txt").write_bytes(data)
        (OUT / f"{chat.name}.labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")
        total += len(labels["notices"])
        print(f"{chat.name:28} {labels['messages']:5} msgs  {len(labels['notices']):3} notices  "
              f"{sum(n['in_digest'] for n in labels['notices'])} in digest  {len(labels['out_of_scope'])} out of scope")
        if chat.name == VARIANT_OF:
            for suffix, blob, fname in [
                ("utf16", out["text"].encode("utf-16"), f"{chat.name}_utf16.txt"),
            ]:
                (OUT / fname).write_bytes(blob)
                (OUT / f"{chat.name}_{suffix}.labels.json").write_text(
                    json.dumps({**labels, "chat": f"{chat.name}_{suffix}", "variant_of": chat.name}, ensure_ascii=False,
                               indent=1), encoding="utf-8")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(f"WhatsApp Chat with {chat.title}.txt", data)
                zf.writestr("IMG-20261224-WA0007.jpg", b"\xff\xd8\xff\xe0" + bytes(2048))
            (OUT / f"{chat.name}_zip.zip").write_bytes(buf.getvalue())
            (OUT / f"{chat.name}_zip.labels.json").write_text(
                json.dumps({**labels, "chat": f"{chat.name}_zip", "variant_of": chat.name}, ensure_ascii=False, indent=1),
                encoding="utf-8")
    print(f"{total} labelled notices in scope -> {OUT}")


if __name__ == "__main__":
    main()
