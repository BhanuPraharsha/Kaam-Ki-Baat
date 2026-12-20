# Kaam Ki Baat (काम की बात)

**Your society's WhatsApp group, minus the noise.**

> A resident in Gurugram misses *"kal subah 10 se 2 paani nahi aayega"* because it was buried between
> 200 good-morning and Merry-Christmas forwards.

Kaam Ki Baat reads your housing society's WhatsApp chat and hands back only what matters for the next two days.
That means water and power cuts, lift work, pollution rules, school timing changes, events and payment deadlines, with
the right dates and times, in English or Hindi. You can listen to it, add it to your calendar, and share it with
your family.

**Try it:** https://kaam-ki-baat.amplify.app 

Built on AWS by team codeNchill for WeMakeDevs × AWS Winter Hacks 2026. Amazon Bedrock reads the chat, Amazon Polly
reads the result aloud, and Lambda, S3, DynamoDB, API Gateway and Amplify run the rest, all deployed with AWS SAM.

![The 2-day list for the sample chat, in English and Hindi](docs/screenshot.png)

## 400 messages in, 6 lines out

This is the output for our sample chat (`data/samples/society_dec.txt`), shortened a little:

```
Kaam Ki Baat: 6 thing(s) for the next 2 days
1. Today — Pollution alert, Stage 4: No construction or renovation work. Inform contractors
2. Tomorrow (Fri 18 Dec), 10 AM–1 PM — Tower B: Lift No. 2 Tower B maintenance. Use Lift No. 1
3. Tomorrow (Fri 18 Dec), 10 AM–2 PM — Tower A, B: Water supply shut off in Towers A and B. Store water overnight
4. CANCELLED: Tomorrow (Fri 18 Dec), 10 AM–5 PM — Tower D: IGL PNG safety check in Tower D
5. Sat 19 Dec, 11 AM–3 PM — Power shutdown for transformer maintenance. DG backup only for lifts
6. Sun 20 Dec — Q3 maintenance dues deadline. Pay before the deadline to avoid ₹200 late fee.

काम की बात: अगले 2 दिनों की 6 ज़रूरी बातें
3. कल सुबह 10 बजे से दोपहर 2 बजे तक — टावर A, B: टॉवर A और B में पानी बंद। रात को पानी भर कर रख लें
4. रद्द: कल सुबह 10 बजे से शाम 5 बजे तक — टावर D: आईजीएल पीएनजी सुरक्षा जांच टावर डी में
...
```

Several things happened to get there:

- About half the chat (greetings, photos, deleted messages) was dropped before the AI saw anything, and names and
  phone numbers were hidden.
- The water notice was posted three times, but you see it once.
- The gas check was cancelled later in the chat, and the list says so.
- "Kal subah 10 se 2" became an exact time, worked out from when the message was sent.
- A rule that has been in force for weeks isn't treated as news.

On the website you also get:

- **Hindi with one tap.** The whole page switches, not just the summary.
- **Listen.** Amazon Polly reads the list aloud in Hindi or English.
- **Add to calendar.** Every notice can go into your calendar, and a morning water cut reminds you the night
  before to store water.
- **Share on WhatsApp.** Send the list back to the family group.
- **The original messages.** One tap from every notice, so you can always check.

## Why winter?

December is when the society group falls apart. Good mornings, Christmas and New Year wishes, Lohri greetings and
fog photos pour in all day. That's also exactly when the important notices pile up:

- pollution alerts that stop all construction work overnight;
- schools changing timings for fog;
- water and power cuts for winter maintenance;
- gas pipeline checks;
- festive events with payment deadlines.

Some of them get updated or cancelled a few screens later. The people who miss them most are our parents and
grandparents, who aren't going to scroll through 400 messages.

## The AI reads. Code decides.

A wrong summary is worse than no summary: telling Tower A the water cut is off when it isn't is the worst mistake
this app could make. So Amazon Bedrock does the reading, but plain code has the final say on what hurts most:

- The model must quote the exact words it used. Code finds them in the chat, and a notice with no real source is
  dropped.
- Code works out what "kal", "parso", "रविवार" or "20 se 31 Dec" mean, checks the model's date, and flags
  disagreements.
- A notice only counts as cancelled if the chat really says so, and only for the matching event. "AGM postponed"
  must not cancel the Christmas party.

## How it works

```mermaid
flowchart LR
    A["WhatsApp export<br/>.txt / .zip"] --> B["Parse"]
    B --> C["Pre-filter<br/>rules drop noise"]
    C --> D["Redact"]
    D --> E["Extract notices<br/>Amazon Bedrock"]
    E --> F["Resolve + check dates<br/>code decides"]
    F --> G["Merge repeats,<br/>updates, cancellations"]
    G --> H["Digest<br/>English + Hindi"]
```

| Step | Module | What it does |
|---|---|---|
| Parse | `parser.py` | Android and iOS export formats, multi-line messages, system lines, `.zip` exports, UTF-8 or UTF-16 (a chat re-saved in Windows Notepad). Only the last 30 days (`ANALYSE_DAYS`, at most `MAX_CANDIDATES` messages) go on to the model: older messages cannot change the next two days |
| Pre-filter | `prefilter.py` | Drops greetings, media, deleted, emoji-only and link-only messages; anything with a notice signal (*paani, bijli, band, kal, 10 se 2, dues…*, also in Devanagari: *कल पानी बंद*) is always kept |
| Redact | `anonymise.py` | Names → `Resident N`, flat numbers kept (they say which tower is affected), phones (mobile and landline, any spacing, `+91` / `0` prefixes) / emails / UPI IDs masked |
| Extract | `extractor.py` | Amazon Bedrock with a JSON-schema response: category, kind (announcement / update / cancellation / reminder), English and Hindi title, the exact time phrase, affected towers, action to take, and exact quotes that code uses to find the source messages |
| Dates | `dates.py` | Deterministic Hinglish resolver (*aaj, kal, parso, subah, dopahar, shaam, raat, somvar…ravivar, 24 Dec, 24/12, 10 se 2, … tak*, day ranges like *20 se 31 Dec*, and the same words in Devanagari via `hindi.py`). The model's reading and the code's reading are compared: `confirmed`, `inferred` or `needs_review` |
| Merge | `merge.py` | One notice per real event. A cancellation only counts if the original message says so, and only applies to the matching event |
| Digest | `digest.py` | The next 48 hours (payment deadlines up to a week ahead), at most 6 lines in time order, rendered from templates in English and Hindi. Things already in effect only count if they're fresh: posted in the last 3 days or started in the last 24 hours |
| Calendar | `ics.py` | iCalendar file (RFC 5545) with reminders, Hindi or English |
| Voice | `voice.py` | Speakable digest text + Amazon Polly (Kajal, neural, `hi-IN` / `en-IN`) |

The full design (data model, API, a sequence diagram, security) is in **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

## Built on AWS

![Kaam Ki Baat architecture on AWS](docs/architecture.png)

| Service | Used for |
|---|---|
| **Amazon Bedrock** | Notice extraction with `qwen.qwen3-next-80b-a3b-instruct` via Bedrock's OpenAI-compatible endpoint (`bedrock-mantle`), SigV4-signed with normal AWS credentials |
| AWS Lambda | Runs the pipeline, serves jobs and calendar files (4 functions, Python 3.13) |
| Amazon S3 | Uploaded exports (deleted right after processing), digest audio (7 days) |
| Amazon DynamoDB | Jobs, notices, digests (7-day TTL) |
| Amazon API Gateway | HTTP API for the web app |
| AWS Amplify Hosting | React web app (Gen 3) |
| AWS SAM | Infrastructure as code |
| Amazon Polly | Spoken digest in Hindi and English (Kajal, neural) |

The browser uploads the chat straight to S3, and that upload starts the `process_export` Lambda. It runs the
pipeline, calls Bedrock and Polly, and saves the results in DynamoDB while the page checks back every couple of
seconds. Very long chats are trimmed to the last 30 days so a job always finishes in time, and if something does go
wrong the page says what happened in plain English or Hindi. More detail in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#7-reliability-and-limits).


## Getting started

**Requirements:** Python 3.12+, AWS credentials with access to Bedrock (`bedrock-mantle:CreateInference`
in `us-east-1`; AWS's managed policy `AmazonBedrockMantleInferenceAccess` covers it).

```bash
git clone https://github.com/BhanuPraharsha/Kaam-Ki-Baat.git
cd Kaam-Ki-Baat
python -m venv .venv && source .venv/bin/activate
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
# 1. Backend: S3 + 4 Lambdas + DynamoDB + HTTP API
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
| `LLM_PARALLEL` | `4` | Model calls in flight at once |
| `LLM_TIMEOUT` | `120` | Seconds before one model call is given up |
| `ANALYSE_DAYS` | `30` | Only messages from the last N days (whole days) go to the model |
| `MAX_CANDIDATES` | `2000` | At most this many messages (the newest) go to the model, so a job stays well inside the 10-minute Lambda limit |
| `DIGEST_HORIZON_HOURS` | `48` | How far ahead the digest looks |
| `DIGEST_LIMIT` | `6` | Maximum lines in the digest |
| `LLM_CACHE_DIR` | unset | Development only: reuse model answers for identical prompts |

## Sample data and testing

- `data/samples/society_dec.txt` — 400-message synthetic December chat (Android export format). All names, flats and numbers are invented. Regenerate with `python scripts/make_sample_chat.py`.
- `data/samples/society_dec.labels.json` — the 10 notices a correct system should find, including repeats, a cancellation, a postponement and the expected digest items.
- `data/samples/eval/` — 13 more made-up chats with answer keys (plus UTF-16 and .zip copies of one, to test file handling), used for the [accuracy](#accuracy) test.
- `backend/tests/` — 333 unit tests: parser formats and encodings, pre-filter, anonymiser, Hinglish and Devanagari date phrases, day ranges, merge rules (including *"AGM postponed must not cancel the Christmas party"*), quote → message lookup, digest rendering and timeline (old notices stay out), calendar files, spoken text, scoring, Lambda handlers (job claim, stuck jobs, readable errors, input validation).
- `scripts/smoke_test.py <ApiUrl>` — checks the deployed API: bad input → 400/404, S3 refuses files over 5 MB, a non-WhatsApp file and a broken zip fail with a readable message, CORS preflight, calendar `?n=` checks, and one full run on the zipped sample.

### Accuracy

We score the app against chats where we wrote down the right answers first. All numbers are from live runs on
Amazon Bedrock, not cached answers.

#### 1. Test suite: 13 chats, 131 notices

These chats are meant to be hard. They come from different kinds of groups (societies in Delhi, Noida, Mumbai,
Bengaluru, Chennai and Jaipur, a hostel, a school parents group, an office building) and mix English, Hinglish and
Hindi. They include updates, cancellations, reposts, tower-only notices, date ranges and deadlines, plus thousands of
ordinary messages: questions, rumours, complaints, ads and greetings. We ran them through the deployed app the same
way the website does (`python scripts/evaluate_suite.py --api <ApiUrl>`).

| Precision | Recall | Category | Date | Cancelled / updated | Tower or area | Digest (right / complete) |
|---|---|---|---|---|---|---|
| 77% | **94%** | 92% | 79% | 94% | 97% | 94% / 76% |

Recall was about the same in all three languages (93–94%).

#### 2. The original sample chat

`python scripts/evaluate.py --markdown` runs the whole pipeline on `data/samples/society_dec.txt` and scores it
against its labels.

| Metric | Result |
|---|---|
| Notices found (recall) | **100%** (10 of 10) |
| Notices that are real (precision) | **77%** (10 of 13) |
| Correct category / date / status / area | 100% / 100% / 100% / 100% |
| Digest: right items shown (precision / recall) | 83% / 100% |
| Noise removed before the model | 54% of messages, no labelled notice lost (14/14) |
| Every source quote found in the chat | 100% (no notice without evidence) |
| Time | 20.6 s for 400 messages |

Live run on 2026-12-19. Results vary a little between runs (a second run gave 83% precision).

**Real chats never go in the repository.** `data/private/`, `.env` files and the model cache are git-ignored.

## Repository layout

```
backend/
  template.yaml   AWS SAM: S3, Lambda, DynamoDB, HTTP API
  src/kkb/        core engine (parser, prefilter, anonymise, extractor, dates, merge, digest, pipeline, cli)
  src/handlers/   Lambda entry points: create_upload, process_export, get_job, get_calendar
  tests/          pytest unit tests
  .env.example    configuration template
web/              React + Vite + TypeScript upload page (Amplify Gen 3: amplify.jsonc)
data/samples/     synthetic sample chat + labels; eval/ = 13-chat accuracy suite
docs/             ARCHITECTURE.md, architecture diagram, screenshot, WRITEUP.md
scripts/          sample and eval-corpus generators, e2e_upload.py, smoke_test.py (deployed API checks),
                  evaluate.py (one chat), evaluate_suite.py (all chats, local or through the API)
```
