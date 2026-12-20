# Kaam Ki Baat — Architecture

Kaam Ki Baat turns a housing society's WhatsApp group export into the few notices that matter for the next two
days: water and power cuts, lift work, pollution rules, school timing changes, events and payment deadlines. Each
notice has the right date and time, and the whole list comes in English and Hindi, as a voice note, and as calendar
events.

It is fully serverless on AWS: a React site on Amplify, Lambda functions behind API Gateway, S3 and DynamoDB for
storage, Amazon Bedrock to read the messages and Amazon Polly to speak the result. The whole backend is one AWS SAM
template.

![Kaam Ki Baat architecture on AWS](architecture.png)

---

## 1. Design principles

- **The AI reads. Code decides.** Amazon Bedrock turns messy Hinglish and Hindi into structured notices. Plain,
  tested code has the final say on the things that hurt most if they're wrong: which message a notice came from,
  what date "kal subah 10 se 2" means, and whether something was really cancelled.
- **Private before anything leaves.** Names, phone numbers, UPI IDs and emails are redacted before a single message
  is sent to the model. The raw chat is deleted as soon as it's processed.
- **Only news.** The digest shows what's coming up or just changed, not rules that have been in force for weeks.
- **Never stuck, never silent.** Every job ends as either done or failed, with a reason the resident can read in
  English or Hindi.

---

## 2. How a request flows

```mermaid
sequenceDiagram
    autonumber
    actor U as Resident
    participant W as Web app (Amplify)
    participant A as API Gateway
    participant C as create_upload
    participant S as S3
    participant P as process_export
    participant B as Bedrock
    participant L as Polly
    participant D as DynamoDB
    participant G as get_job

    U->>W: choose WhatsApp export (.txt / .zip)
    W->>A: POST /uploads
    A->>C: invoke
    C->>D: new job (PENDING)
    C-->>W: jobId + presigned S3 POST (≤ 5 MB)
    W->>S: upload the file directly
    S-->>P: ObjectCreated event
    P->>D: claim job: PENDING → PROCESSING
    P->>P: parse → filter → redact
    par 4 chunks at a time
        P->>B: extract notices (JSON schema)
        B-->>P: notices + exact quotes
    end
    P->>P: find sources → check dates → merge → digest
    P->>L: speak digest (hi-IN, en-IN)
    P->>S: MP3s
    P->>D: notices + digest, DONE
    P->>S: delete the raw chat
    loop every 2 s until DONE / FAILED
        W->>A: GET /jobs/{id}
        A->>G: invoke
        G->>D: read job
        G-->>W: progress, then results + audio links
    end
    W-->>U: 2-day digest, notice cards, Listen, Add to calendar
```

**Why asynchronous?** An HTTP API request times out after 30 seconds, and reading a long chat with an LLM can take
longer. So the browser uploads straight to S3 with a presigned POST (which also lets S3 enforce the 5 MB limit),
the upload event starts `process_export` (up to 10 minutes), and the page polls the job. While the job runs,
`process_export` writes a progress field (stage, messages kept, chunks done), so the page shows real progress. The
400-message sample finishes in about 20 seconds.

---

## 3. The pipeline

All the logic lives in one plain Python package, `kkb`, which the Lambda imports. The same code runs on a laptop
through the `kkb` command line tool, so everything can be tested without AWS.

```mermaid
flowchart LR
    A["WhatsApp export<br/>.txt / .zip"] --> B["Parse"]
    B --> C["Filter noise"]
    C --> D["Redact"]
    D --> E["Extract<br/>Amazon Bedrock"]
    E --> F["Check dates"]
    F --> G["Merge"]
    G --> H["Digest<br/>EN + HI"]
    H --> I["Voice · Calendar"]
```

### 3.1 Parse (`parser.py`)

The parser reads the formats WhatsApp actually produces:

```
Android: 17/12/26, 9:15 am - Sharma Ji (C-402): Kal subah 10 se 2 paani band rahega
iOS:     [17/12/26, 9:15:32 AM] Sharma Ji (C-402): Kal subah 10 se 2 paani band rahega
```

- Android and iOS layouts, 12 h and 24 h clocks, and day-first or month-first dates (detected from the data).
- Multi-line messages, system lines, media placeholders, and `.zip` exports.
- UTF-8 and UTF-16, for a chat re-saved in Windows Notepad.
- Times are in India Standard Time.
- Only the last 30 days of the chat are passed on: older messages can't change the next two days, and this keeps
  even a huge export inside the Lambda time limit.

### 3.2 Filter noise (`prefilter.py`)

Cheap rules drop about half the chat before any model call: greetings ("good morning", "suprabhat", festive wishes),
media, deleted messages, emoji-only messages and bare links. Anything that might be a notice is always kept:
words like *paani, bijli, band, kal, school, dues*, the same words in Devanagari (*कल पानी बंद*), or a time like
*10 se 2*. Recall matters more than precision here, because the model makes the final call.

### 3.3 Redact (`anonymise.py`)

Before anything is sent to Bedrock:

| What residents wrote | What the model sees |
|---|---|
| **Rajesh Malhotra (Secretary):** …call karein 98110 23456, UPI rwa.greenvalley@okhdfcbank | **Resident 1:** …call karein [phone], UPI [upi] |
| **+91 98765 43210:** Thanks Rajesh Malhotra ji! Flat C-402 mein bhi? | **Resident 2:** Thanks Resident 1 ji! Flat C-402 mein bhi? |

- Senders become "Resident N", and their names are replaced inside messages too.
- Mobile and landline numbers in any common format, UPI IDs and emails are masked.
- Flat and tower numbers are kept on purpose: they're how the app knows a cut only affects Tower A.
- The name map never leaves the Lambda.

### 3.4 Extract with Amazon Bedrock (`extractor.py`)

- **Model:** `qwen.qwen3-next-80b-a3b-instruct`, a mixture-of-experts model (about 3B of its 80B parameters active per
  token, so it's quick and cheap) that handled our Hindi and Hinglish test chats well. It's called through
  Bedrock's OpenAI-compatible endpoint (`bedrock-mantle`) and signed with the
  Lambda's IAM role, so there's no API key.
- **Batching:** messages go in chronological chunks of 40, with four chunks in flight at once. Each call has a
  120-second timeout and one retry.
- **Structured output:** a JSON schema at `temperature = 0`. The code still validates every field.

Each notice comes back as:

| Field | Meaning |
|---|---|
| `category` | water, power, gas, lift, maintenance, air quality, school, event, payment, security, other |
| `kind` | announcement, update, cancellation or reminder |
| `title_en`, `title_hi` | short title in English and Hindi |
| `time_phrase` | the exact words that say when, e.g. `kal subah 10 se 2` |
| `start`, `end`, `all_day` | the model's own reading of the time |
| `affected_area` | e.g. `Tower C`; empty means everyone |
| `action_en`, `action_hi` | what to do, e.g. "Store water tonight" |
| `quotes` | 5–12 exact words from each message the notice came from |
| `confidence` | 0–1 |

**Evidence, not message numbers.** The model never sees message IDs. It has to quote a few exact words from each
source message, and code finds those messages in the chat: an exact match ignoring case and punctuation (so every
repost is found), or the single message that holds at least 80% of the quote's words. A notice whose quotes match
nothing is dropped, because nothing in the chat backs it up. We chose this after testing showed that models asked
for message numbers sometimes copy a neighbouring number: a pollution circular once pointed at a "winter sale" ad.

### 3.5 Check dates (`dates.py`, `hindi.py`)

The model reads the phrase; code decides the date. A deterministic resolver works out the time relative to *when
the message was sent*:

- **Days:** *aaj, kal, parso*, weekdays (*somvar…ravivar*, Mon…Sun), *25 Dec*, *25/12*.
- **Parts of the day:** *subah, dopahar, shaam, raat*.
- **Ranges:** *10 se 2* (a bare 2 after a morning start is 2 PM), *raat 11 se subah 5*, *20 se 31 Dec*, *31 Dec
  tak*.
- **Devanagari:** the same words in Hindi (*कल सुबह १० से २*), mapped to the vocabulary above.

The resolver's answer is compared with the model's:
- **Confirmed** when they agree.
- **Inferred** when only one of them has an answer.
- **Needs review** when they disagree or the result makes no sense (ends before it starts, or is weeks away). The
  page then shows "check the original message".

### 3.6 Merge (`merge.py`)

- **Reposts** of the same notice become one, keeping every source message.
- **Updates:** the newest values win, and the history is kept.
- **Cancellations** mark the matching notice as cancelled. It's shown struck through, never silently removed.
- **A cancellation needs proof:** it only counts if the original message actually says *cancel, postpone, radd,
  रद्द…*. Wrongly telling a building that the water cut is off is the worst mistake this app can make.
- **A cancellation must match the right event:** same day, or a shared subject such as "AGM" or "IGL". "AGM
  postponed" must not cancel the Christmas party.
- **Areas are compared as sets of towers**, so "Tower A and Tower B" is the same as "A, B".

### 3.7 Digest (`digest.py`)

- Each notice gets a place on a timeline relative to the last message in the chat:
  - **coming up**;
  - **in effect now**;
  - **earlier**;
  - **undated** (no date given, but posted recently).
- The 2-day digest takes what starts in the next 48 hours (payment deadlines up to 7 days ahead), plus things in
  effect now only if they're news: posted in the last 3 days, started in the last 24 hours, or a short event that
  ends within the 48 hours. At most 6 items, in time order; if more qualify, upcoming items win, then
  cancellations, then deadlines.
- Lines are rendered from templates, not free model text:

  `कल (18 दिसं) सुबह 10–2 बजे: टावर C में पानी बंद — रात में पानी भर लें`.

### 3.8 Voice (`voice.py`)

The digest is rewritten for listening: "first", "second", full day names, no dashes or brackets. Amazon Polly's
neural voice **Kajal** then speaks it in Hindi (`hi-IN`) and English (`en-IN`). Both MP3s are made in parallel and
stored in S3 for 7 days, and the page gets short-lived links to them. If Polly fails, the job still finishes,
without audio.

### 3.9 Calendar (`ics.py`)

- Standard `.ics` files that work with Google, Apple and Outlook calendars, in English or Hindi.
- Every notice can be added on its own, or all upcoming ones at once.
- Morning events get a reminder at **9 PM the night before** (time to store water), all-day events at 6 PM the
  day before, and everything else 2 hours before.
- Long Hindi titles are folded without breaking a character.

---

## 4. Data model

One DynamoDB table, `kkb`, on demand. Every item expires after 7 days (TTL).

| PK | SK | Holds |
|---|---|---|
| `JOB#<jobId>` | `META` | `status` (PENDING / PROCESSING / DONE / FAILED), `progress`, `created_at`, `updated_at`, `stats`, `as_of`, `digest_en`, `digest_hi`, digest lines, audio keys, `error`, `error_code` |
| `JOB#<jobId>` | `NOTICE#<nnnn>` | one notice: the fields above plus `date_status`, `status` (active / updated / cancelled), `timeline`, and its redacted source messages |

---

## 5. API

| Method | Path | Returns | Lambda |
|---|---|---|---|
| `POST` | `/uploads` | `{filename}` → `{jobId, upload: {url, fields}}`, a presigned S3 POST | `create_upload` |
| `GET` | `/jobs/{jobId}` | status and progress; when done, stats, digest (EN + HI), notices and audio links | `get_job` |
| `GET` | `/jobs/{jobId}/calendar.ics` | all upcoming notices; `?n=<index>` for one, `?lang=hi` for Hindi | `get_calendar` |

Bad input returns `400`, and an unknown or expired job returns `404`. A failed job carries a readable `error` and
an `error_code` (`not_whatsapp`, `bad_zip`, `too_large`, `ai_unavailable`, `timeout`, …) that the page shows in
the user's language.

---

## 6. Security and privacy

- **Redaction before the model** (section 3.3). Only redacted text is sent to Bedrock, stored, or shown as "original
  messages" on the page.
- **The raw chat lives for seconds.**
  - It goes into a private, encrypted S3 bucket (all public access blocked).
  - The upload link is presigned, expires in 5 minutes, and accepts one `.txt` or `.zip` of up to 5 MB.
  - The chat is deleted the moment processing ends, and a 1-day lifecycle rule is the backstop.
- **Everything expires:** job results after 7 days (DynamoDB TTL) and voice notes after 7 days (S3 lifecycle).
- **No secrets in code.** Lambda calls Bedrock and Polly with its IAM role (SigV4). Each function has only the
  permissions it needs: read or write on its own table and bucket, `bedrock-mantle:CreateInference`, or
  `polly:SynthesizeSpeech`.
- **No accounts.** Results are reached through a random, unguessable job ID in the link.
- **Synthetic data only** in the repository and the demo.

---

## 7. Reliability and limits

| Risk | How it's handled |
|---|---|
| Very large upload | S3 rejects anything over 5 MB. A `.zip` may expand to at most 25 MB of text, so zip bombs are refused; peak memory at that size is about 0.5 GB of the 1 GB Lambda. |
| Long chat runs past the time limit | Only the last 30 days, and at most 2,000 messages after filtering, go to the model. The page says when older messages were skipped. |
| Slow or failing model | Each call has a 120 s timeout and one retry, and no new call starts in the last 150 s of the run. The job finishes with what was read, and the page warns if part of the chat was skipped. If the model never answers, the job fails clearly instead of showing an empty digest. |
| Lambda crashes mid-job | The job's `updated_at` acts as a heartbeat. A job silent for 12 minutes is reported as failed, and an upload that never arrived is reported after 20 minutes. |
| S3 delivers the same event twice | A conditional DynamoDB update claims the job (PENDING → PROCESSING), so it's processed once. Retries are off. |
| Internal errors leaking to users | Only messages written for users are shown; anything else becomes a friendly "something went wrong". |
| Phone loses signal while waiting | The page retries quietly and keeps the `?job=` link, so a reload picks up where it left off. |
| Cost and abuse | API throttling (10 requests/s, burst 20), and at most about 50 model calls per upload. |

---

## 8. Why these AWS services

| Service | Role | Why |
|---|---|---|
| **Amazon Bedrock** | Reads the chat, returns structured notices | Managed access to a strong open-weight model with good Hindi, no servers, pay per token; only the filtered half of the chat is sent |
| **AWS Lambda** | All compute (Python 3.13, arm64) | Uploads are bursty; nothing runs between uploads |
| **Amazon S3** | Uploads and voice notes | Presigned POST keeps big files off the API and enforces the size limit; lifecycle rules delete data automatically |
| **Amazon DynamoDB** | Jobs, notices, digests | Single-table, on-demand, TTL for automatic cleanup |
| **Amazon API Gateway** | HTTP API for the web app | Simple routing, CORS and throttling |
| **Amazon Polly** | Hindi and English voice notes | The neural Kajal voice speaks both languages naturally |
| **AWS Amplify Hosting** | The React web app | Builds and hosts the site with one command |
| **AWS SAM** | Infrastructure as code | The entire backend in one `template.yaml`, deployed with `sam deploy` |
| **Amazon CloudWatch** | Logs | Every Bedrock call logs its token usage |

The app runs in **ap-south-1 (Mumbai)**, close to its users. Bedrock is called in **us-east-1**.

---

## 9. Configuration

Set as Lambda environment variables in `template.yaml`, or in `backend/.env` for local runs.

| Variable | Default | Meaning |
|---|---|---|
| `BEDROCK_MODEL_ID` | `qwen.qwen3-next-80b-a3b-instruct` | Model used for extraction |
| `BEDROCK_REGION` | `us-east-1` | Region of the Bedrock endpoint |
| `LLM_PROVIDER` | `bedrock` | `bedrock` (OpenAI-compatible endpoint), `bedrock-converse`, or `none` |
| `LLM_CHUNK_SIZE` / `LLM_PARALLEL` | `40` / `4` | Messages per model call, calls in flight |
| `LLM_TIMEOUT` | `120` | Seconds per model call |
| `ANALYSE_DAYS` / `MAX_CANDIDATES` | `30` / `2000` | How much of a long chat is read |
| `DIGEST_LIMIT` | `6` | Items in the 2-day digest |
| `POLLY_VOICE` | `Kajal` | Voice for the audio digest |
| `VITE_API_URL` | — | API URL for the web app (an Amplify variable) |

---

## 10. Deploying

Requirements: an AWS account with Bedrock access (`bedrock-mantle:CreateInference` in `us-east-1`), the AWS CLI,
the AWS SAM CLI, Python 3.12+ and Node.js 22+.

```bash
# Backend: S3, 4 Lambdas, DynamoDB, HTTP API (stack "kkb", ap-south-1)
cd backend
sam build && sam deploy                       # prints ApiUrl
python ../scripts/smoke_test.py <ApiUrl>      # checks error handling, limits, CORS and one full run

# Web app on AWS Amplify (run these from web/)
cd ../web
aws amplifygen3 create                        # app "kaam-ki-baat", from amplify.jsonc
aws amplifygen3 var set VITE_API_URL <ApiUrl> -e production
aws amplifygen3 deploy -e production
```

Useful afterwards:
- **Logs:** `sam logs --stack-name kkb -n ProcessExportFunction --tail`.
- **Accuracy test through the deployed app:** `python scripts/evaluate_suite.py --api <ApiUrl>`.
- **Lock down CORS:** to allow only the live site, deploy with
  `sam deploy --parameter-overrides AllowedOrigin=https://kaam-ki-baat.amplify.app`.
