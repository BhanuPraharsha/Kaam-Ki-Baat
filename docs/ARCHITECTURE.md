# Kaam Ki Baat — Architecture

> **The 3 messages that matter in a 400-message group.**
> Upload a WhatsApp society-group export, get back the few notices that actually affect you
> (water cuts, power cuts, GRAP/smog restrictions, school timing changes, society events, payment
> deadlines) as a short digest, with correct dates, in English and Hindi.

Built for **WeMakeDevs Winter Hacks 2026** (AWS Builder Center), Dec 17–20, 2026.

---

## 1. Problem and winter framing

A resident in a Gurugram society misses *"kal subah 10 se 2 paani nahi aayega"* because it sat between
200 good-morning and Merry-Christmas forwards in the residents' WhatsApp group.

Winter makes this worse on both sides:

| More noise | More notices that matter |
|---|---|
| Christmas, New Year, Lohri greetings | GRAP stage changes (construction bans, school closures) |
| Daily good-morning forwards, fog photos | School timing changes for fog / cold waves |
| "Happy winter" stickers and videos | Water and power cuts, DG/geyser/PNG maintenance |
| | Society Christmas / New Year events with RSVP or payment deadlines |

**Primary user:** a resident (often an elderly parent) who wants to know *what affects me and when*,
without reading the group.

---

## 2. Scope and phases

We build a **working prototype first**, then add one feature at a time. Each phase ends in something
demoable and committed.

| Phase | Deliverable | Status |
|---|---|---|
| **P0 — Core engine** | `kkb chat.txt` turns a WhatsApp export into a digest on the terminal. Parser, pre-filter, anonymiser, Bedrock extraction, date resolver, merge, digest. | ✅ |
| **P1 — Cloud prototype** | React page on Amplify: upload export → see digest + notice cards. S3 + Lambda + DynamoDB behind API Gateway, deployed with SAM. | ✅ |
| **P2 — Calendar** | "Add to calendar" `.ics` per notice and for the whole digest. | ✅ |
| **P3 — Hindi voice** | Polly (Kajal, `hi-IN`) reads the digest aloud; audio player on the page. | ✅ |
| **P4 — Evaluation** | Labelled synthetic chat; precision / recall / date-accuracy numbers in the README. | ✅ |
| **P5 — Telegram bot (live)** | Bot in a Telegram group stores messages; EventBridge Scheduler sends an 8 PM IST digest (text + audio). | ⬜ |
| **P6 — Polish** | Architecture diagram image, demo video, writeup. | ⬜ |

**Cut order if time runs out:** P5 → P3 → P2. P0 + P1 is the product; never cut it.

---

## 3. System context

```mermaid
flowchart LR
    R([Resident]) -- "uploads WhatsApp export (.txt / .zip)" --> W[Kaam Ki Baat web app]
    W -- "3-line digest, notice cards, .ics, Hindi audio" --> R
    W -- "anonymised candidate messages" --> B[(Amazon Bedrock<br/>Qwen3-Next)]
    W -- "digest text" --> P[(Amazon Polly)]
    TG([Telegram group]) -. "P5: live messages" .-> W
    W -. "P5: 8 PM digest" .-> TG
```

---

## 4. Architecture (target, end of P5)

```mermaid
flowchart TB
    subgraph Client
        UI["React app<br/>(AWS Amplify Hosting)"]
    end

    subgraph API["Amazon API Gateway (HTTP API)"]
        U1["POST /uploads"]
        U2["GET /jobs/{id}"]
        U3["POST /telegram/webhook (P5)"]
    end

    subgraph Compute["AWS Lambda (Python 3.13)"]
        L1["create_upload<br/>presigned S3 URL + job"]
        L2["process_export<br/>parse → filter → extract → merge → digest"]
        L3["get_job<br/>status + results"]
        L4["telegram_ingest (P5)"]
        L5["send_digest (P5)"]
    end

    S3[("Amazon S3<br/>uploads/ (1-day expiry)<br/>audio/")]
    DDB[("Amazon DynamoDB<br/>single table: kkb")]
    BR["Amazon Bedrock (bedrock-mantle)<br/>Qwen3-Next 80B-A3B"]
    PL["Amazon Polly<br/>Kajal hi-IN (P3)"]
    SCH["EventBridge Scheduler<br/>cron 20:00 IST (P5)"]

    UI --> U1 --> L1
    L1 --> DDB
    L1 -- presigned PUT URL --> UI
    UI -- PUT file --> S3
    S3 -- ObjectCreated event --> L2
    L2 --> BR
    L2 --> PL
    L2 --> DDB
    L2 --> S3
    UI -- poll --> U2 --> L3 --> DDB
    U3 --> L4 --> DDB
    SCH --> L5
    L5 --> DDB
    L5 --> BR
    L5 --> PL
```

### Why asynchronous upload processing
API Gateway HTTP APIs time out at 30 s. A 400-message export can take longer than that once Bedrock is involved.
So the browser uploads straight to S3 with a **presigned POST** (it enforces the 5 MB limit, which a presigned PUT
cannot), the S3 event triggers `process_export` (10 min Lambda timeout), and the page polls `GET /jobs/{id}` every
2 s until the job is `DONE`. While it runs, `process_export` writes a `progress` field (stage, messages kept,
Bedrock chunks done) so the page shows real progress. Bedrock chunks run 4 at a time (`LLM_PARALLEL`): the
400-message sample takes about 23 s end to end in Lambda.

`process_export` never raises: a bad export is stored as `FAILED` with a readable message, and Lambda retries are
off, so a broken file is not processed three times. The raw upload is deleted as soon as the job finishes.

---

## 5. Processing pipeline (the core engine)

All of this lives in one plain Python package, `kkb`, which the Lambdas import. The same code runs
locally via the CLI (P0) and in Lambda (P1+).

```mermaid
flowchart LR
    A["Raw export<br/>.txt / .zip"] --> B["1. Parse<br/>messages with timestamps"]
    B --> C["2. Pre-filter<br/>rules drop obvious noise"]
    C --> D["3. Anonymise<br/>names → Resident N, phones masked"]
    D --> E["4. Extract (Bedrock)<br/>notice schema JSON"]
    E --> F["5. Resolve and validate dates<br/>anchored to message time, IST"]
    F --> G["6. Merge<br/>repeats, updates, cancellations"]
    G --> H["7. Digest<br/>top notices for next 48 h, EN + HI"]
```

### 5.1 Parse (`kkb/parser.py`)
WhatsApp exports differ by platform and phone locale. We support both common shapes:

```
Android: 17/12/26, 9:15 am - Sharma Ji (C-402): Kal subah 10 se 2 paani band rahega
iOS:     [17/12/26, 9:15:32 AM] Sharma Ji (C-402): Kal subah 10 se 2 paani band rahega
```

- Date is treated as `DD/MM/YY` or `DD/MM/YYYY` (Indian locale); the timezone is fixed to `Asia/Kolkata`.
- Lines that don't start with a timestamp are continuations of the previous message (multi-line notices).
- System lines (`Messages and calls are end-to-end encrypted`, `X added Y`, `X left`) become `system` messages.
- `.zip` exports: read the single `*.txt` inside, ignore media.
- Output: `Message(id, ts, sender, text, is_system, is_media)`.

### 5.2 Pre-filter (`kkb/prefilter.py`)
Cheap rules that drop most of the chat before any LLM call (saves cost and time, and keeps a measurable "noise removed" number for the demo):

- `<Media omitted>`, `This message was deleted`, `null`, sticker or emoji-only messages
- Greeting patterns: good morning/night, *suprabhat*, Merry Christmas, Happy New Year/Lohri, *Jai Shri Ram*, etc., **when the message is short and has no notice keywords**
- **Notice keywords override the drop rules** (water/paani, bijli/power, cut, band, maintenance, GRAP, school, holiday/chutti, meeting, payment/dues, last date, kal, parso, tomorrow, time patterns like `10 se 2`, `10-2`, `10 am`)
- Output: `kept` and `dropped` with a reason for each; both are stored for transparency.

### 5.3 Anonymise (`kkb/anonymise.py`)
Before anything leaves for Bedrock:
- Sender names → `Resident 1..N` (stable within a job). Flat/tower tokens like `C-402` are **kept**, because they tell us which block a notice affects.
- Indian phone numbers (`+91…`, 10-digit), emails and UPI IDs → `[phone]`, `[email]`, `[upi]`.
- The name map never leaves the Lambda and is not stored.

### 5.4 Extract with Bedrock (`kkb/extractor.py`)
- **Endpoint:** Bedrock's **OpenAI-compatible endpoint, `bedrock-mantle`** (`https://bedrock-mantle.us-east-1.api.aws/v1/chat/completions`), signed with SigV4 using the normal AWS credentials (the Lambda's IAM role; no API key).
  > **Why not the Converse API?** New accounts can start with 0 Bedrock quota on the classic runtime endpoint. Ours did: every `Converse` call returned *"Operation not allowed"* and AWS declined a quota increase. The `bedrock-mantle` endpoint serves the same Bedrock model catalog with separate quotas, and works on this account. The code keeps a `bedrock-converse` provider for accounts where the classic endpoint is open.
- **Model:** `BEDROCK_MODEL_ID`, default **`qwen.qwen3-next-80b-a3b-instruct`** (Qwen3-Next, mixture-of-experts with ~3B active parameters: cheap and fast, good Hindi/Hinglish).
  | Model | 400-message test chat | Notes |
  |---|---|---|
  | `qwen.qwen3-next-80b-a3b-instruct` | 54 s, digest 6/6 correct | **Default.** Best Hindi. |
  | `qwen.qwen3-32b` | 75 s, digest 6/6 after the cancellation guard (§5.6) | It once invented a cancellation |
- **Batching:** candidate messages are sent in chronological chunks (`LLM_CHUNK_SIZE`, 40 for Bedrock) with their IDs and timestamps.
- **Structured output:** `response_format: json_schema` with the notice schema below. The code still validates every field (unknown IDs, bad enums, bad dates are dropped or coerced); a chunk that fails is retried once, then skipped and logged. `temperature = 0` for repeatable output.

**Notice schema (one per notice found):**

| Field | Type | Notes |
|---|---|---|
| `category` | enum | `water`, `power`, `gas`, `lift`, `maintenance`, `air_quality_grap`, `school`, `event`, `payment`, `security`, `other` |
| `kind` | enum | `announcement`, `update`, `cancellation`, `reminder` |
| `title_en` | string | ≤ 80 chars, e.g. "Water supply off, 10 AM–2 PM" |
| `title_hi` | string | Hindi (Devanagari) version |
| `time_phrase` | string | Exact words from the message, e.g. `kal subah 10 se 2` |
| `start_local` / `end_local` | string \| null | Model's reading, `YYYY-MM-DDTHH:MM`, IST |
| `all_day` | bool | |
| `affected_area` | string \| null | e.g. `Tower C`, `all towers` |
| `action_required` | string \| null | e.g. "Store water tonight", "Pay ₹500 by 22 Dec" |
| `quotes` | string[] | 5–12 exact words from each source message; code turns them into `source_message_ids` |
| `confidence` | number 0–1 | |

The prompt includes **the anchor time of each message** and today's date, and instructs: *greetings,
jokes, forwards and opinions are not notices; a notice must be something a resident may need to act on
or plan around.*

**Sources come from quotes, not message numbers.** The model never sees message ids. Messages are sent as
`[timestamp] sender: text`, and every notice returns `quotes`: 5–12 exact words from each message it comes from.
Code finds those messages (`extractor.locate`): exact match after normalising case, spacing and punctuation
(a repost matches every copy), or, for a small slip, the one message holding at least 80% of the quote's words.
Quotes under 4 words are ignored, and a notice whose quotes match no message is dropped: nothing in the chat
backs it up. *Why:* the P4 evaluation showed the model copying neighbouring message numbers (a GRAP circular
cited a "winter sale" ad; "AGM postponed" cited an unrelated message, so the postponement was not read as a
cancellation). Asking for ids and repairing them afterwards was more code and still missed cases.

### 5.5 Resolve and validate dates (`kkb/dates.py`)
The LLM reads the phrase. **Code decides the final date.**

1. A small deterministic Hinglish resolver parses `time_phrase` relative to the **source message's
   timestamp**:
   - Days: `aaj`, `kal` (= tomorrow for notices), `parso`, weekdays (`somvar`…`ravivar`, Mon…Sun), `25 Dec`, `25/12`
   - Parts of day: `subah` (morning), `dopahar` (afternoon), `shaam` (evening), `raat` (night)
   - Ranges: `10 se 2`, `10-2`, `10 to 2`, `10 baje tak` (a bare `2` after a morning start means 2 PM)
2. Compare with the model's `start_local`/`end_local`:
   - Both agree → `date_status = confirmed`
   - Only one produced a value → use it, `date_status = inferred`
   - They disagree, or the end is before the start, or the date is more than 30 days from the message → `date_status = needs_review`; the UI shows a "check the original message" badge with the source text.

### 5.6 Merge (`kkb/merge.py`)
- Notices are grouped by `(category, affected_area, start date)`.
- Repeats (same notice reposted) → one notice; all source IDs are kept.
- `kind = update` → newest values win; the history is kept.
- `kind = cancellation` → the matched notice gets `status = cancelled` (shown with a strikethrough, never silently removed).
- **A cancellation needs proof in the source text.** The model's `kind = cancellation` only counts if the original message says so (cancel, postpone, radd, रद्द, …); otherwise it is downgraded to a reminder. Conversely, a message that does say "cancelled" is treated as a cancellation even if the model called it an announcement. Wrongly telling residents a water cut is off is the worst error this app can make.
- **A cancellation must match the right event:** same day, or a shared subject word ("AGM", "IGL"). Without this, "AGM postponed" once cancelled the Christmas party.
- **Areas are compared as sets of towers** ("Tower A and Tower B" = "A, B"); places like "Clubhouse" or "Society-wide" mean the whole society.

### 5.7 Digest (`kkb/digest.py`)
- **As-of time:** the last message's timestamp (for exports) or now (live, P5).
- Every notice gets a **timeline** relative to the as-of time: `upcoming`, `ongoing` (in effect now), `past`, or
  `undated` (no date, posted in the last 7 days; older undated notices count as `past`). The web page groups the
  list by it.
- Picks upcoming notices that start in the **next 48 hours** (payment deadlines: next 7 days), and ongoing ones
  **only if they are news**: posted in the last 3 days, started in the last 24 hours, or a short (≤ 7 day) event
  that ends within the horizon. At most `DIGEST_LIMIT` (6), sorted by start time.
  *Why:* a long chat (7,000+ messages) once put "Dahi portion reduced from 1 Nov" (posted 30 Oct, in force
  until 31 Dec) into the 2-day digest of 17 Dec. A rule that has been in force for weeks is not news.
- Multi-day windows read as ranges ("Sun 01 Nov – Thu 31 Dec", "1 नवंबर से 31 दिसंबर तक"); 00:00–23:59 reads as the day.
- Rendered from templates (no free text from the LLM): English and Hindi lines, e.g.
  `कल (18 दिसं) सुबह 10–2 बजे: टावर C में पानी बंद — रात में पानी भर लें`.
- Stats for the UI: `total messages → kept by filter → notices → in digest`.

### 5.8 Calendar (`kkb/ics.py`, P2)
- RFC 5545 `.ics`, times in UTC (no VTIMEZONE needed), all-day and multi-day events as `VALUE=DATE`.
- Reminder (`VALARM`): **9 PM the night before** for morning events (store water, charge phones), 6 PM the day
  before for all-day items, otherwise 2 hours before. Cancelled notices are left out.
- Lines folded at 75 octets without splitting a UTF-8 character (Hindi titles).
- `GET /jobs/{id}/calendar.ics` gives every notice still ahead; `?n=<index>` gives one; `?lang=hi` Hindi text.
  The page also offers a Google Calendar link built in the browser.

### 5.9 Voice (`kkb/voice.py`, P3)
- `speech_text()` rewrites the digest lines for listening: ordinals ("पहली बात", "First"), no dashes or
  brackets, "10 AM–2 PM" → "10 AM to 2 PM", "Fri 18 Dec" → "Friday 18 December"; trimmed to Polly's 3,000
  characters by dropping whole items.
- Amazon Polly, voice **Kajal** (neural, bilingual): `hi-IN` and `en-IN` MP3s made in parallel at the end of
  `process_export`, stored at `audio/<jobId>/<lang>.mp3` (S3 lifecycle: 7 days). `get_job` returns presigned
  URLs (6 h). A Polly failure is logged and the job still finishes without audio.

---

## 6. Data model (DynamoDB single table `kkb`)

| PK | SK | Attributes |
|---|---|---|
| `JOB#<jobId>` | `META` | `status` (`PENDING`/`PROCESSING`/`DONE`/`FAILED`), `progress`, `created_at`, `updated_at` (heartbeat), `file_key`, `stats`, `as_of`, `digest_en`, `digest_hi`, `digest_lines_en/hi`, `audio_keys` (P3), `error`, `error_code`, `ttl` |
| `JOB#<jobId>` | `NOTICE#<nnnn>` | notice fields (§5.4) + `date_status`, `status`, `timeline`, `n`, `sources` (anonymised text) |
| `GROUP#<chatId>` (P5) | `MSG#<ts>#<msgId>` | Telegram message, `ttl` = 7 days |
| `GROUP#<chatId>` (P5) | `NOTICE#<id>` | live notices for that group |

- On-demand capacity (free-tier friendly).
- `ttl` on all job items: deleted automatically after 7 days. The raw upload in S3 expires after 1 day (lifecycle rule).

---

## 7. API

| Method | Path | Body / response | Lambda |
|---|---|---|---|
| `POST` | `/uploads` | `{filename}` → `{jobId, uploadUrl}` | `create_upload` |
| `GET` | `/jobs/{jobId}` | → `{status, progress?, error?, error_code?, stats, digest_en, digest_hi, notices[], audio?: {hi, en}}` | `get_job` |
| `GET` | `/jobs/{jobId}/calendar.ics[?n=&lang=]` | → `text/calendar` | `get_calendar` |
| `POST` | `/telegram/webhook` (P5) | Telegram update; verified by the secret-token header | `telegram_ingest` |

CORS: the `AllowedOrigin` template parameter (default `*`: the API uses no cookies or credentials, so this only
lets any page read public job results by id). Set it to the Amplify domain to lock it down.

Errors: bad input → `400`, unknown job → `404`. A failed job has `status: FAILED`, an English `error` and an
`error_code` (`not_whatsapp`, `bad_zip`, `no_chat_in_zip`, `too_large`, `ai_unavailable`, `timeout`,
`upload_missing`, `internal`) that the page translates.

---

## 8. Sequence: upload to digest (P1)

```mermaid
sequenceDiagram
    autonumber
    actor U as Resident
    participant W as React (Amplify)
    participant A as API Gateway
    participant C as create_upload
    participant S as S3
    participant P as process_export
    participant B as Bedrock
    participant D as DynamoDB
    participant G as get_job

    U->>W: choose WhatsApp export
    W->>A: POST /uploads
    A->>C: invoke
    C->>D: put JOB#id META (PENDING)
    C-->>W: jobId + presigned POST (≤ 5 MB)
    W->>S: POST file
    S-->>P: ObjectCreated event
    P->>D: claim: PENDING → PROCESSING (conditional, so a repeated event is ignored)
    P->>P: parse → pre-filter → anonymise
    loop chunks of ~60 candidates
        P->>B: extract notices (JSON schema)
        B-->>P: notices JSON
    end
    P->>P: resolve dates → merge → digest
    P->>D: put notices + digest, status DONE
    loop every 2 s until DONE
        W->>A: GET /jobs/{id}
        A->>G: invoke
        G->>D: query JOB#id
        G-->>W: status + results
    end
    W-->>U: 3-line digest + notice cards
```

---

## 9. Repository layout

```
Kaam-Ki-Baat/
├── backend/
│   ├── template.yaml            # AWS SAM: API, Lambdas, S3, DynamoDB (+ Scheduler in P5)
│   ├── samconfig.toml
│   ├── src/
│   │   ├── kkb/                 # core engine (pure Python, runs locally and in Lambda)
│   │   │   ├── models.py        # dataclasses: Message, Notice, Digest
│   │   │   ├── parser.py
│   │   │   ├── prefilter.py
│   │   │   ├── anonymise.py
│   │   │   ├── extractor.py     # Bedrock call + schema
│   │   │   ├── dates.py
│   │   │   ├── merge.py
│   │   │   ├── digest.py        # timeline + selection + EN/HI rendering
│   │   │   ├── ics.py           # calendar files (P2)
│   │   │   ├── voice.py         # spoken digest, Amazon Polly (P3)
│   │   │   ├── evaluate.py      # scoring against hand labels (P4)
│   │   │   ├── pipeline.py      # runs steps 1–7
│   │   │   └── cli.py           # python -m kkb.cli chat.txt
│   │   └── handlers/            # thin Lambda entry points (no extra dependencies: boto3 is in Lambda)
│   │       ├── common.py        # DynamoDB table, Decimal conversion, JSON responses
│   │       ├── create_upload.py # POST /uploads -> job + presigned S3 POST
│   │       ├── process_export.py# S3 event -> pipeline -> Polly audio -> DynamoDB
│   │       ├── get_job.py       # GET /jobs/{id} (+ presigned audio URLs)
│   │       └── get_calendar.py  # GET /jobs/{id}/calendar.ics
│   └── tests/                   # pytest: parser, prefilter, dates, merge, digest, handlers (no AWS needed)
├── web/                         # React + Vite + TypeScript, hosted on Amplify Gen 3
│   ├── amplify.jsonc            # Amplify app "kaam-ki-baat": npm ci, npm run build, dist/, SPA fallback
│   ├── public/samples/          # copy of the sample chat for the "try a sample" button
│   └── src/
│       ├── api.ts               # POST /uploads, S3 upload, GET /jobs polling; types
│       ├── i18n.ts              # every UI string in English and Hindi
│       ├── format.ts            # IST dates, "Today/Tomorrow", category icons
│       ├── App.tsx              # upload -> progress -> results; ?job=<id> links
│       └── components/          # Upload, Working, Results, NoticeCard
├── scripts/
│   ├── make_sample_chat.py      # regenerates the synthetic chat
│   ├── e2e_upload.py            # end-to-end check of the deployed API
│   └── evaluate.py              # P4: accuracy on a labelled chat
├── data/
│   ├── samples/                 # synthetic December society chat (committed)
│   └── private/                 # real exports — git-ignored, never committed
├── docs/
│   └── ARCHITECTURE.md
└── README.md
```

---

## 10. AWS services and why each one is here

| Service | Role | Phase | Free-tier / cost note |
|---|---|---|---|
| **Amazon Bedrock** (Qwen3-Next 80B-A3B via `bedrock-mantle`) | Turns noisy Hinglish messages into structured notices | P0 | Open-weight MoE model, low per-token price; only the ~45% of messages left after the pre-filter are sent. Covered by credits. |
| **AWS Lambda** | All compute (Python 3.13) | P1 | 1M requests/month always free |
| **Amazon API Gateway** (HTTP API) | Public API for the web app and Telegram webhook | P1 | Low cost; covered by credits |
| **Amazon S3** | Uploads (1-day expiry) and generated audio | P1 | Negligible |
| **Amazon DynamoDB** | Jobs, notices, live group messages | P1 | 25 GB always free |
| **AWS Amplify Hosting** | Hosts the React app from GitHub | P1 | Small build/hosting cost; covered by credits |
| **AWS SAM / CloudFormation** | Infrastructure as code, one-command deploy | P1 | Free |
| **Amazon Polly** | Hindi voice digest (Kajal, neural) | P3 | Per-character pricing; covered by credits |
| **Amazon EventBridge Scheduler** | 8 PM IST daily digest | P5 | 14M invocations/month free |
| **Amazon CloudWatch Logs** | Debugging; shown briefly in the demo | P1 | Free tier |

---

## 11. Security and privacy

- **No raw names or phone numbers reach Bedrock** (§5.3). Real chat exports live only in `data/private/` (git-ignored) or in S3 for at most 1 day.
- The S3 bucket blocks all public access; uploads only through short-lived (5 min) presigned URLs, limited to `.txt`/`.zip` and 5 MB.
- Least-privilege IAM per Lambda (SAM policy templates: `DynamoDBCrudPolicy`, `S3ReadPolicy`, plus `bedrock-mantle:CreateInference` on `arn:aws:bedrock-mantle:us-east-1:<account>:project/*` (the action in AWS's `AmazonBedrockMantleInferenceAccess` policy) and `polly:SynthesizeSpeech` only where needed).
- Telegram webhook (P5) is checked with `X-Telegram-Bot-Api-Secret-Token`; the bot token lives in SSM Parameter Store, never in the repo.
- Prototype has no login; job IDs are random UUIDs. The README states this limitation.

### 11.1 Limits and failure handling

| Risk | Guard |
|---|---|
| Huge upload | S3 presigned POST `content-length-range` ≤ 5 MB; a `.zip` may expand to at most 25 MB of text (zip bomb) — measured 0.5 GB peak memory on the 1 GB Lambda |
| Long chat runs past the 10-min Lambda limit | only the last `ANALYSE_DAYS` (30) whole days, at most `MAX_CANDIDATES` (2000) newest messages, go to the model; the page says when older ones were skipped |
| Slow or failing model | 120 s per call (`LLM_TIMEOUT`), 2 tries per chunk; no new call starts in the last 150 s of the Lambda run; the job finishes with what was read and the page warns; if every chunk failed the job is `FAILED` (`ai_unavailable`), never an empty "nothing important" digest |
| Lambda crash / timeout leaves a job `PROCESSING` | heartbeat `updated_at` on every progress write; `get_job` reports `FAILED` (`timeout`) after 12 min of silence, and a never-uploaded `PENDING` job after 20 min |
| S3 delivers the event twice | conditional claim `PENDING → PROCESSING` in DynamoDB; Lambda retries off; a queued event older than 5 min is dropped |
| Raw errors shown to users | only `JobError` messages (written for users) are shown; anything else is "Something went wrong" + `internal` |
| Flaky mobile network while polling | the page retries (8 misses in a row) and keeps the `?job=` link; only a 4xx sends the user back to upload |
| Cost / abuse | HTTP API throttling (10 rps, burst 20); each upload costs at most 50 model calls (`MAX_CANDIDATES` / 40) |

---

## 12. Configuration

| Name | Where | Default |
|---|---|---|
| `AWS_REGION` | Lambda env / your shell | chosen in setup step 3 |
| `BEDROCK_MODEL_ID` | Lambda env / `.env` | `qwen.qwen3-next-80b-a3b-instruct` |
| `BEDROCK_REGION` | Lambda env / `.env` | `us-east-1` (bedrock-mantle region; the rest of the stack stays in `ap-south-1`) |
| `LLM_PROVIDER` | Lambda env / `.env` | `bedrock` |
| `TABLE_NAME` | Lambda env (from SAM) | `kkb` |
| `UPLOAD_BUCKET` | Lambda env (from SAM) | generated |
| `DIGEST_HORIZON_HOURS` | Lambda env | `48` |
| `LLM_TIMEOUT` | Lambda env | `120` (seconds per model call) |
| `ANALYSE_DAYS` | Lambda env | `30` |
| `MAX_CANDIDATES` | Lambda env | `2000` |
| `VITE_API_URL` | Amplify env var / `web/.env.local` | API Gateway URL from `sam deploy` output |

---

## 13. AWS setup runbook 


### Step 1 — Install tools
```bash
# AWS CLI v2 is already installed (~/.local/bin/aws). Check it:
aws --version

# AWS SAM CLI: builds and deploys the backend from template.yaml
pipx install aws-sam-cli        # or: pip install --user aws-sam-cli
sam --version
```

### Step 2 — Sign in to your AWS account from the CLI
```bash
aws configure sso            # recommended (IAM Identity Center)
# or, for a personal account with an IAM user's access key:
aws configure                # enter key, secret, region (step 3), output = json

aws sts get-caller-identity  # prints your account ID and ARN: confirms the CLI is signed in
```
Don't use the root user's access keys. If you only have root, create an IAM user with `AdministratorAccess` for the hackathon, and delete it afterwards.

### Step 3 — Region
The app stack (Lambda, S3, DynamoDB, API Gateway) lives in **`ap-south-1` (Mumbai)**. Bedrock calls go to
the `bedrock-mantle` endpoint in **`us-east-1`** (see §5.4 for why).
```bash
aws configure set region ap-south-1
```

### Step 4 — Set a budget alarm (protects your credits)
```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws budgets create-budget --account-id "$ACCOUNT_ID" \
  --budget '{"BudgetName":"kkb-hackathon","BudgetLimit":{"Amount":"20","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST"}' \
  --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":50,"ThresholdType":"PERCENTAGE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"<your-email>"}]}]'
```
This emails you when spending passes $10 in a month (50 % of a $20 budget).

### Step 5 — Smoke-test Bedrock
```bash
cd backend
kkb ../data/samples/society_dec.txt --provider bedrock -v   # full pipeline on the sample chat
```
You should see `INFO bedrock tokens in=… out=…` lines and a 6-line digest. To see other models in the
Bedrock catalog (any of them can be tried with `BEDROCK_MODEL_ID=<id>`):
```bash
aws bedrock list-foundation-models --region us-east-1 --by-provider qwen --query 'modelSummaries[].modelId'
```
If the classic API ever opens for your account (`aws bedrock-runtime converse … ` stops saying *Operation not
allowed*), `LLM_PROVIDER=bedrock-converse` uses it instead.

### Step 6 — P1 backend deploy (SAM)
```bash
cd backend
sam build                    # copies src/ (kkb + handlers); no extra dependencies, boto3 is in Lambda
sam deploy                   # stack "kkb" in ap-south-1 (settings in samconfig.toml)
python ../scripts/e2e_upload.py <ApiUrl>   # same flow as the web page, prints the digest
```
The outputs print `ApiUrl`. It goes into `VITE_API_URL`. Logs: `sam logs --stack-name kkb -n ProcessExportFunction --tail`.

Once the site has its Amplify URL, CORS can be narrowed from `*` to it:
`sam deploy --parameter-overrides AllowedOrigin=https://kaam-ki-baat.amplify.app` (local `npm run dev` then needs `*` again).

### Step 7 — Web app on AWS Amplify Gen 3 (CLI)
Run every `aws amplifygen3` command **from `web/`**: it uploads and builds the current folder and takes the app name
from the `amplify.jsonc` there. Run from the repo root, `create` makes a second app named after the folder
(`winterhacks`) and writes a root `amplify.jsonc`, and `deploy` fails with
`npm error enoent Could not read package.json` (it happened once; fix: delete that `amplify.jsonc`,
`aws amplifygen3 app delete --app winterhacks --yes`, then redo the steps below from `web/`).
```bash
cd web
aws amplifygen3 app list                     # checks credentials
aws amplifygen3 create                       # reads amplify.jsonc: app "kaam-ki-baat", Vite build, output dist/
aws amplifygen3 var set VITE_API_URL <ApiUrl> -e preview -e production   # inlined at build time
aws amplifygen3 deploy                       # uploads web/, builds on Amplify, prints the preview URL
aws amplifygen3 deploy -e production         # once preview looks right
```
`deploy` uploads the folder as it is on disk (minus `.gitignore`d paths) and runs `npm ci && npm run build`
on Amplify. To redeploy on every push instead: `aws amplifygen3 app edit --git . --git-branch main`.

P2 (calendar) and P3 (Polly) need no extra setup: `sam build && sam deploy` adds the calendar Lambda, the Polly
permission and the audio lifecycle rule. Kajal (neural) is available in `ap-south-1`. To hear it locally:
`kkb ../data/samples/society_dec.txt --audio ../out`.

**Taking the site down** (keeps the backend): from `web/`, `aws amplifygen3 app delete --app kaam-ki-baat --yes`.
To bring it back, repeat Step 7.

Steps for P5 (Telegram, Scheduler, SSM) will be added to this runbook when we get there.

---

## 14. Hackathon compliance checklist

- [ ] All project code committed **after Dec 17, 08:00 IST**; commit small and often.
- [ ] AWS visible **in the demo video**: SAM deploy output, Lambda/DynamoDB console, CloudWatch log of a Bedrock call, Polly audio.
- [ ] Public GitHub repo; README with this diagram, setup steps and limitations.
- [ ] Demo video ≤ 3 min on YouTube (public/unlisted), checked in a signed-out browser.
- [ ] Writeup: problem, build, where AWS fits, **AI coding tools used** (Claude Code).
- [ ] Only anonymised or synthetic chats appear in the repo and video.
- [ ] Submitted before Sun Dec 20, 23:59 IST (aim for 20:00).
