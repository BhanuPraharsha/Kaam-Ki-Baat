# Kaam Ki Baat — काम की बात

**The few messages that matter in a 400-message society WhatsApp group.**

Upload a WhatsApp export from your housing society's residents' group and get back a short digest of
the notices that actually affect you — water and power cuts, lift maintenance, GRAP restrictions,
school timing changes, event and payment deadlines — with correct dates, in **English and Hindi**.

Built on AWS for **WeMakeDevs Winter Hacks 2026** (AWS Builder Center), Dec 17–20, 2026.

**Try it:** https://preview-iise--kaam-ki-baat.amplify.app — press *"Try a sample December society chat"* if you
don't have an export handy.

---

## The problem

> A resident in Gurugram misses *"kal subah 10 se 2 paani nahi aayega"* because it was buried between
> 200 good-morning and Merry-Christmas forwards.

Winter makes this worse from both sides. The groups fill up with Christmas, New Year and Lohri greetings
and fog photos — and at the same time the notices that matter multiply: GRAP stage changes and
construction bans, school timing changes for fog, water and power cuts, PNG safety checks, society
events with RSVP and payment deadlines. The people hit hardest are often elderly parents who can't
scroll through hundreds of messages.

## What it does

From a 400-message synthetic December society chat (`data/samples/society_dec.txt`):

```
400 messages -> 184 kept by filter -> 14 notices -> 6 in digest

Kaam Ki Baat: 6 thing(s) for the next 2 days
1. Today — GRAP Stage 4 imposed: No construction or renovation work. Inform contractors; no construction or renovation work allowed
2. Tomorrow (Fri 18 Dec), 10 AM–1 PM — Tower B: Lift No. 2 Tower B maintenance. Use Lift No. 1
3. Tomorrow (Fri 18 Dec), 10 AM–2 PM — Tower A, B: Water supply shut off in Towers A and B. Store water overnight
4. CANCELLED: Tomorrow (Fri 18 Dec), 10 AM–5 PM — Tower D: IGL PNG safety check in Tower D
5. Sat 19 Dec, 11 AM–3 PM — Power shutdown for transformer maintenance. DG backup available only for lifts and common areas
6. Sun 20 Dec — Q3 maintenance dues deadline. Pay via society app before deadline to avoid ₹200 late fee.

काम की बात: अगले 2 दिनों की 6 ज़रूरी बातें
3. कल सुबह 10 बजे से दोपहर 2 बजे तक — टावर A, B: टॉवर A और B में पानी बंद। रात को पानी भर कर रख लें
4. रद्द: कल सुबह 10 बजे से शाम 5 बजे तक — टावर D: आईजीएल पीएनजी सुरक्षा जांच टावर डी में
...
```

What's going on in that output:

- **Noise removed before any model call** — 54% of messages (greetings, media, deleted messages, emoji, links) are dropped by cheap rules.
- **Repeats merged** — the water-cut notice was posted three times (office notice, a resident's forward, an evening reminder); it appears once.
- **Cancellations applied** — *"IGL ka kal ka visit cancel ho gaya hai"* cancels the earlier PNG safety-check notice, and the digest says so.
- **Hinglish dates resolved by code** — *"kal subah 10 se 2"*, *"parso 11 se dopahar 3"*, *"Friday 10 am se 1 pm"* are turned into exact times relative to *when each message was sent*.
- **Privacy** — names become "Resident N" and phone numbers / UPI IDs are masked before anything is sent to the model.
- **Only what's new** — a rule that has been in force for weeks ("dahi portion reduced from 1 Nov") is listed under *In effect now*, not in the 2-day digest.

On the web page you also get:

- **Listen** — the digest read aloud in Hindi or English by Amazon Polly (voice Kajal), for people who prefer listening to reading.
- **Add to calendar** — one `.ics` with every upcoming notice, or one per notice, with a reminder the evening before
  morning cuts ("store water tonight"); also a Google Calendar link.
- **Share on WhatsApp** — send the digest back to the family group in one tap.

## How it works

```mermaid
flowchart LR
    A["WhatsApp export<br/>.txt / .zip"] --> B["1. Parse"]
    B --> C["2. Pre-filter<br/>rules drop noise"]
    C --> D["3. Anonymise"]
    D --> E["4. Extract notices<br/>Amazon Bedrock"]
    E --> F["5. Resolve + check dates<br/>code decides"]
    F --> G["6. Merge repeats,<br/>updates, cancellations"]
    G --> H["7. Digest<br/>English + Hindi"]
```

| Step | Module | What it does |
|---|---|---|
| Parse | `parser.py` | Android and iOS export formats, multi-line messages, system lines, `.zip` exports, UTF-8 or UTF-16 (a chat re-saved in Windows Notepad). Only the last 30 days (`ANALYSE_DAYS`, at most `MAX_CANDIDATES` messages) go on to the model: older messages cannot change the next two days |
| Pre-filter | `prefilter.py` | Drops greetings, media, deleted, emoji-only and link-only messages; anything with a notice signal (*paani, bijli, band, kal, 10 se 2, GRAP, dues…*, also in Devanagari: *कल पानी बंद*) is always kept |
| Anonymise | `anonymise.py` | Names → `Resident N`, flat numbers kept (they say which tower is affected), phones (mobile and landline, any spacing, `+91` / `0` prefixes) / emails / UPI IDs masked |
| Extract | `extractor.py` | Amazon Bedrock with a JSON-schema response: category, kind (announcement / update / cancellation / reminder), English and Hindi title, the exact time phrase, affected towers, action to take, and exact quotes that code uses to find the source messages |
| Dates | `dates.py` | Deterministic Hinglish resolver (*aaj, kal, parso, subah, dopahar, shaam, raat, somvar…ravivar, 24 Dec, 24/12, 10 se 2, … tak*, day ranges like *20 se 31 Dec*, and the same words in Devanagari via `hindi.py`). The model's reading and the code's reading are compared: `confirmed`, `inferred` or `needs_review` |
| Merge | `merge.py` | One notice per real event. A cancellation only counts if the original message says so, and only applies to the matching event |
| Digest | `digest.py` | Upcoming items first, then cancellations and deadlines; rendered from templates in English and Hindi. Things already in effect only count if posted in the last 3 days |
| Calendar | `ics.py` | iCalendar file (RFC 5545) with reminders, Hindi or English |
| Voice | `voice.py` | Speakable digest text + Amazon Polly (Kajal, neural, `hi-IN` / `en-IN`) |

The full design — data model, API, sequence diagrams, security — is in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

## AWS

| Service | Used for | Status |
|---|---|---|
| **Amazon Bedrock** | Notice extraction with `qwen.qwen3-next-80b-a3b-instruct` via Bedrock's OpenAI-compatible endpoint (`bedrock-mantle`), SigV4-signed with normal AWS credentials | ✅ working |
| AWS Lambda | Runs the pipeline, serves jobs and calendar files (4 functions, Python 3.13) | ✅ |
| Amazon S3 | Uploaded exports (deleted right after processing), digest audio (7 days) | ✅ |
| Amazon DynamoDB | Jobs, notices, digests (7-day TTL) | ✅ |
| Amazon API Gateway | HTTP API for the web app | ✅ |
| AWS Amplify Hosting | React web app (Gen 3) | ✅ |
| AWS SAM | Infrastructure as code | ✅ |
| Amazon Polly | Spoken digest in Hindi and English (Kajal, neural) | ✅ |
| Amazon EventBridge Scheduler | 8 PM daily digest for live groups | P5 |

**Why `bedrock-mantle`?** Our new AWS account started with zero quota on Bedrock's classic runtime API
(every `Converse` call returned *"Operation not allowed"*, and AWS declined the increase). Bedrock's
OpenAI-compatible endpoint has separate quotas and serves the same model catalog, so the app uses it.
The classic API is still supported (`LLM_PROVIDER=bedrock-converse`) for accounts where it is open.

## Getting started

**Requirements:** Python 3.12+, AWS credentials with access to Bedrock (`bedrock-mantle:CreateInference`
in `us-east-1`; AWS's managed policy `AmazonBedrockMantleInferenceAccess` covers it).

```bash
git clone https://github.com/BhanuPraharsha/Kaam-Ki-Baat.git
cd Kaam-Ki-Baat
python -m venv .venv && source .venv/bin/activate   # fish: source .venv/bin/activate.fish
pip install -e "backend[dev]"

cp backend/.env.example backend/.env                # then edit if needed
aws sts get-caller-identity                         # check your AWS credentials work

cd backend
pytest -q                                           # unit tests (no AWS needed)
kkb ../data/samples/society_dec.txt                 # digest for the sample chat
kkb ../data/samples/society_dec.txt --json          # full result as JSON
kkb ../data/samples/society_dec.txt --as-of 2026-12-18T08:00   # digest as of another time
kkb ../data/samples/society_dec.txt --audio ../out --ics ../out/kkb.ics   # + Polly MP3s and a calendar file
```

To try it on your own group: in WhatsApp open the group → ⋮ → **More → Export chat → Without media**,
save the file in `data/private/` (git-ignored) and run `kkb ../data/private/<file>.txt`.

### Deploy to AWS (backend: SAM, web: Amplify)

Needs the AWS SAM CLI and Node.js 22+. The stack goes to `ap-south-1`; Bedrock calls go to `us-east-1`.

```bash
# 1. Backend: S3 + 3 Lambdas + DynamoDB + HTTP API
cd backend
sam build && sam deploy                      # prints ApiUrl
python ../scripts/e2e_upload.py <ApiUrl>     # end-to-end check with the sample chat
python ../scripts/smoke_test.py <ApiUrl>     # error paths, limits, CORS, calendar checks + one full run

# 2. Web app on AWS Amplify (Gen 3) — run every amplifygen3 command from web/
cd ../web
npm ci && npm run build                      # optional local check
aws amplifygen3 create                       # creates the app "kaam-ki-baat" from web/amplify.jsonc
aws amplifygen3 var set VITE_API_URL <ApiUrl> -e preview -e production
aws amplifygen3 deploy                       # preview URL
aws amplifygen3 deploy -e production         # https://kaam-ki-baat.amplify.app
```

> **Run the Amplify commands inside `web/`.** Amplify uploads and builds the folder you run them from. From the
> repo root, `create` makes a second app named after the folder and `deploy` fails with
> `npm error enoent Could not read package.json`. Check that `deploy` prints `Deploying to App "kaam-ki-baat"`.

Local web development: `cp web/.env.example web/.env.local`, then `cd web && npm run dev`.

### Configuration (`backend/.env`)

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `bedrock` | `bedrock` (OpenAI-compatible endpoint), `bedrock-converse` (classic API) or `none` (skip the model) |
| `BEDROCK_MODEL_ID` | `qwen.qwen3-next-80b-a3b-instruct` | Any model on the Bedrock endpoint |
| `BEDROCK_REGION` | `us-east-1` | Region of the Bedrock endpoint |
| `AWS_REGION` | `ap-south-1` | Region for the rest of the stack |
| `LLM_CHUNK_SIZE` | `40` | Messages per model call |
| `LLM_TIMEOUT` | `120` | Seconds before one model call is given up |
| `ANALYSE_DAYS` | `30` | Only messages from the last N days (whole days) go to the model |
| `MAX_CANDIDATES` | `2000` | At most this many messages (the newest) go to the model, so a job stays well inside the 10-minute Lambda limit |
| `DIGEST_HORIZON_HOURS` | `48` | How far ahead the digest looks |
| `DIGEST_LIMIT` | `6` | Maximum lines in the digest |
| `LLM_CACHE_DIR` | unset | Development only: reuse model answers for identical prompts |

## Sample data and testing

- `data/samples/society_dec.txt` — 400-message synthetic December chat (Android export format). All names, flats and numbers are invented. Regenerate with `python scripts/make_sample_chat.py`.
- `data/samples/society_dec.labels.json` — the 10 notices a correct system should find, including repeats, a cancellation, a postponement and the expected digest items.
- `backend/tests/` — 147 unit tests: parser formats and encodings, pre-filter, anonymiser, Hinglish and Devanagari date phrases, day ranges, merge rules (including *"AGM postponed must not cancel the Christmas party"*), quote → message lookup, digest rendering and timeline (old notices stay out), calendar files, spoken text, scoring, Lambda handlers (job claim, stuck jobs, readable errors, input validation).
- `scripts/smoke_test.py <ApiUrl>` — checks the deployed API: bad input → 400/404, S3 refuses files over 5 MB, a non-WhatsApp file and a broken zip fail with a readable message, CORS preflight, calendar `?n=` checks, and one full run on the zipped sample.

### Accuracy (P4)

`python scripts/evaluate.py --markdown` runs the whole pipeline on the sample chat and scores it against the
labels. A found notice matches a labelled one when they cite the same source message.

| Metric | Result |
|---|---|
| Notices found (recall) | **100%** (10 of 10) |
| Notices that are real (precision) | **77%** (10 of 13) |
| Correct category / date / status / area | 100% / 100% / 100% / 100% |
| Digest: right items shown (precision / recall) | 83% / 100% |
| Noise removed before the model | 54% of messages, no labelled notice lost (14/14) |
| Every source quote found in the chat | 100% (no notice without evidence) |
| Time | 20.6 s for 400 messages |

Live run on 2026-12-19, `qwen.qwen3-next-80b-a3b-instruct` on Amazon Bedrock. Model answers vary a little from
run to run.

What the numbers hide, honestly:

- **The 3 extra notices** are residents' observations ("AQI above 400", "lift 1 is noisy", twice). They are
  listed under *Earlier* and never reach the digest.
- **The one digest miss** is "GRAP Stage 4 in force from today": the label (written before the system) says
  it should not be in the 2-day digest; the system shows it because it was posted the evening before. We kept
  the label as written.
- **Evaluation found a real bug, now fixed by design:** the model sometimes copied a neighbouring message
  number (the GRAP notice pointed at a "winter sale" ad; "AGM postponed" pointed at an unrelated message, so it
  was read as an update instead of a cancellation). Now the model never sees message numbers: it quotes a few
  exact words from each source message and **code finds the message**. A notice whose quotes are not in the
  chat is dropped. First live run with message numbers: recall 90%, precision 64% (GRAP pointed at the ad);
  with quotes: recall 100%, precision 77%.
- One labelled chat of 400 messages is a small test set; numbers on real groups will be lower.

**Real chats never go in the repository.** `data/private/`, `.env` files and the model cache are git-ignored.

## Repository layout

```
backend/
  template.yaml   AWS SAM: S3, Lambda, DynamoDB, HTTP API
  src/kkb/        core engine (parser, prefilter, anonymise, extractor, dates, merge, digest, pipeline, cli)
  src/handlers/   Lambda entry points: create_upload, process_export, get_job
  tests/          pytest unit tests
  .env.example    configuration template
web/              React + Vite + TypeScript upload page (Amplify Gen 3: amplify.jsonc)
data/samples/     synthetic chat + expected notices
docs/             ARCHITECTURE.md
scripts/          sample-chat generator, end-to-end API check, accuracy evaluation
```

## Roadmap

| Phase | | Status |
|---|---|---|
| P0 | Core engine: export → digest on the command line, on Amazon Bedrock | ✅ done |
| P1 | Cloud prototype: React upload page on Amplify → API Gateway → Lambda → S3 / DynamoDB | ✅ done |
| P2 | "Add to calendar" (`.ics`) for each notice and for the whole list | ✅ done |
| P3 | Voice digest with Amazon Polly (Hindi + English) | ✅ done |
| P4 | Accuracy numbers against the labelled chat (`scripts/evaluate.py`) | ✅ done |
| P5 | Telegram group bot with an 8 PM digest (EventBridge Scheduler) | planned |

## Limitations

- WhatsApp has no bot access to groups, so the input is an exported chat file (a live Telegram bot is planned).
- Long chats: only the last 30 days (at most 2,000 messages after filtering) are read; the page says so when older messages were skipped. If the model is slow or fails for part of the chat, the job still finishes with what was read and the page warns that a notice may be missing; if it fails completely, the job fails with a clear message instead of an empty digest.
- The web app has no login: anyone with a result link can open it. Uploads are deleted from S3 as soon as they are processed (1-day expiry as a backstop) and results are kept for 7 days.
- Model output can be wrong. Dates are checked by code and flagged for review when the model and the code disagree, and cancellations need proof in the original message, but always check the original notice for anything important.

