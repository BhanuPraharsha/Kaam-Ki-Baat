"""Turn candidate messages into structured notices with an LLM.

Providers (set LLM_PROVIDER):
  bedrock  - Amazon Bedrock via its OpenAI-compatible endpoint (bedrock-mantle), SigV4-signed.
             BEDROCK_MODEL_ID (default qwen.qwen3-next-80b-a3b-instruct), BEDROCK_REGION (default us-east-1). Production.
  bedrock-converse - Amazon Bedrock Converse API (for models served there).
  none     - returns nothing (lets the rest of the pipeline run without any model).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Protocol

from . import IST
from .models import CATEGORIES, KINDS, Message, Notice

log = logging.getLogger(__name__)

TOOL_NAME = "record_notices"

NOTICE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "notices": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": list(CATEGORIES)},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "title_en": {"type": "string", "description": "At most 8 words, English"},
                    "title_hi": {"type": "string", "description": "Same title in natural Hindi (Devanagari)"},
                    "time_phrase": {
                        "type": "string",
                        "description": "Exact words from the message that say when, e.g. 'kal subah 10 se 2'. Empty if none.",
                    },
                    "start": {"type": "string", "description": "YYYY-MM-DDTHH:MM in IST, or empty"},
                    "end": {"type": "string", "description": "YYYY-MM-DDTHH:MM in IST, or empty"},
                    "all_day": {"type": "boolean"},
                    "affected_area": {"type": "string", "description": "Tower/block/flats affected; empty if whole society"},
                    "action_en": {"type": "string", "description": "What a resident should do, short English; empty if nothing"},
                    "action_hi": {"type": "string", "description": "Same action in Hindi; empty if nothing"},
                    "quotes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "One short exact quote (5-12 words, copied character for character) from "
                        "EACH message this notice comes from",
                    },
                    "confidence": {"type": "number"},
                },
                "required": [
                    "category",
                    "kind",
                    "title_en",
                    "title_hi",
                    "time_phrase",
                    "start",
                    "end",
                    "all_day",
                    "affected_area",
                    "action_en",
                    "action_hi",
                    "quotes",
                    "confidence",
                ],
            },
        }
    },
    "required": ["notices"],
}

SYSTEM_PROMPT = """You read messages from a residents' WhatsApp group of a housing society in India \
(English, Hindi and Hinglish) and pick out NOTICES.

A notice is information a resident may need to act on or plan around:
- water, power, gas or lift interruptions; maintenance or repair work
- rules and restrictions (GRAP stages, construction bans, parking rules)
- school closures or timing changes
- society events with a date, RSVP or contribution; meetings (RWA, AGM)
- payment deadlines (maintenance dues, event contributions)
- security alerts that ask residents to do something

NOT notices: greetings and festival wishes, good-morning forwards, jokes, quotes, general news \
with no local action, opinions, complaints ("guard was sleeping", "light is broken"), questions \
("when does vacation start?"), requests for help or recommendations, lost-and-found, chit-chat. \
A notice is ANNOUNCED by someone (office, RWA, committee, a resident passing on a circular); a \
complaint or question is not a notice even if it mentions water, lift or security.

Categories:
- water: water supply / tank cleaning      - power: electricity, DG backup
- gas: PNG / IGL / gas safety checks       - lift: lifts and elevators
- maintenance: other repair or upkeep work - air_quality_grap: GRAP stages, pollution rules, construction bans
- school: school closures or timings       - event: parties, festivals, meetings (AGM, RWA)
- payment: dues, fees, contributions        - security: security alerts and gate rules
- other: anything else that is still a real notice

Rules:
1. One notice per real-world event. If the same event is posted several times, output it once.
2. quotes: for EVERY message the notice comes from (including reposts, reminders, updates), copy 5-12 \
consecutive words from that message exactly as written, in the original language and spelling. Never \
translate, fix or shorten words inside a quote. The quotes are used to find the original messages.
3. If a later message changes an earlier notice, output it as kind "update"; if it calls it off, as \
kind "cancellation". Keep the same category and affected_area as the original.
4. time_phrase: copy the exact words from the message that say WHEN, in the original language \
(e.g. "kal subah 10 se 2", "24 Dec shaam 7 baje"). Empty string if the message gives no time.
5. start / end: your reading of the time, relative to THAT message's own timestamp, in IST, as \
YYYY-MM-DDTHH:MM. In a notice, "kal" means tomorrow. "10 se 2" means 10:00 to 14:00. For a whole \
day use THH:MM = T00:00 and all_day true. Empty strings if unknown.
6. Keep titles short and plain. title_hi must be natural Hindi in Devanagari.
7. confidence: 0.0-1.0, how sure you are this is a real notice.
8. If there are no notices, return an empty list.

Always answer by calling the record_notices tool."""


def format_messages(messages: list[Message]) -> str:
    lines = []
    for m in messages:
        text = " / ".join(part.strip() for part in m.text.splitlines() if part.strip())
        ts = m.ts.astimezone(IST).strftime("%a %d %b %Y, %H:%M")
        lines.append(f"[{ts}] {m.sender}: {text}")
    return "\n".join(lines)


def build_user_prompt(messages: list[Message]) -> str:
    return (
        "Messages (format: [timestamp IST] sender: text):\n\n"
        + format_messages(messages)
        + "\n\nExtract the notices."
    )


class Provider(Protocol):
    name: str

    def call(self, system: str, user: str) -> list[dict]: ...


class BedrockProvider:
    """Classic Bedrock Converse API (blocked on this account for now; kept for when it opens)."""

    name = "bedrock-converse"

    def __init__(self, model_id: str | None = None, region: str | None = None):
        import boto3  # imported lazily so tests run without AWS

        self.model_id = model_id or os.environ["BEDROCK_MODEL_ID"]
        self.client = boto3.client("bedrock-runtime", region_name=region or os.environ.get("AWS_REGION"))

    def call(self, system: str, user: str) -> list[dict]:
        resp = self.client.converse(
            modelId=self.model_id,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            toolConfig={
                "tools": [
                    {
                        "toolSpec": {
                            "name": TOOL_NAME,
                            "description": "Record the notices found in the messages.",
                            "inputSchema": {"json": NOTICE_SCHEMA},
                        }
                    }
                ],
                "toolChoice": {"tool": {"name": TOOL_NAME}},
            },
            inferenceConfig={"maxTokens": 4000, "temperature": 0},
        )
        usage = resp.get("usage", {})
        log.info("bedrock tokens in=%s out=%s", usage.get("inputTokens"), usage.get("outputTokens"))
        for block in resp["output"]["message"]["content"]:
            if "toolUse" in block:
                return block["toolUse"]["input"].get("notices", [])
        # Some models answer in text; accept JSON there too.
        text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
        return _json_notices(text)


_JSON_ONLY = "Answer with a single JSON object that matches the schema. No other text."


class BedrockMantleProvider:
    """Amazon Bedrock through its OpenAI-compatible endpoint (bedrock-mantle), signed with SigV4.

    Uses the normal AWS credentials (IAM role in Lambda, profile/env locally). No API key needed.
    """

    name = "bedrock"

    def __init__(self, model: str | None = None, region: str | None = None):
        import boto3  # lazily, so tests run without AWS

        self.region = region or os.environ.get("BEDROCK_REGION", "us-east-1")
        self.base = f"https://bedrock-mantle.{self.region}.api.aws/v1"
        self.model = model or os.environ.get("BEDROCK_MODEL_ID", "qwen.qwen3-next-80b-a3b-instruct")
        self._session = boto3.Session(region_name=self.region)

    def _post(self, url: str, body: dict) -> dict:
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        data = json.dumps(body).encode()
        req = AWSRequest(method="POST", url=url, data=data, headers={"Content-Type": "application/json"})
        SigV4Auth(self._session.get_credentials(), "bedrock-mantle", self.region).add_auth(req)
        r = urllib.request.Request(url, data=data, headers=dict(req.headers), method="POST")
        try:
            with urllib.request.urlopen(r, timeout=float(os.environ.get("LLM_TIMEOUT", 120))) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"bedrock-mantle {e.code}: {e.read().decode()[:300]}") from e

    def call(self, system: str, user: str) -> list[dict]:
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 4000,
            "messages": [
                {"role": "system", "content": system.replace("Always answer by calling the record_notices tool.", _JSON_ONLY)},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_schema", "json_schema": {"name": TOOL_NAME, "schema": NOTICE_SCHEMA}},
        }
        out = self._post(f"{self.base}/chat/completions", body)
        usage = out.get("usage", {})
        log.info("bedrock tokens in=%s out=%s", usage.get("prompt_tokens"), usage.get("completion_tokens"))
        return _json_notices(out["choices"][0]["message"].get("content") or "")


class NoProvider:
    name = "none"

    def call(self, system: str, user: str) -> list[dict]:
        return []


def _json_notices(text: str) -> list[dict]:
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("model returned no JSON")
    return json.loads(text[start : end + 1]).get("notices", [])


def make_provider(name: str | None = None) -> Provider:
    name = (name or os.environ.get("LLM_PROVIDER", "bedrock")).lower()
    if name == "bedrock":
        return BedrockMantleProvider()
    if name == "bedrock-converse":
        return BedrockProvider()
    if name == "none":
        return NoProvider()
    raise ValueError(f"unknown LLM_PROVIDER {name!r}")


# ---------------------------------------------------------------------------
# Cleaning model output into Notice objects
# ---------------------------------------------------------------------------


def _parse_dt(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", ""))
    except ValueError:
        return None
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


def _s(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def clean_notice(raw: dict, valid_ids: set[int]) -> Notice | None:
    if not isinstance(raw, dict):
        return None
    ids = [int(i) for i in raw.get("source_message_ids") or [] if str(i).lstrip("#").isdigit()]
    ids = [i for i in ids if i in valid_ids]
    title = _s(raw.get("title_en"))
    if not ids or not title:
        return None
    category = _s(raw.get("category")).lower()
    kind = _s(raw.get("kind")).lower()
    try:
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5
    return Notice(
        category=category if category in CATEGORIES else "other",
        kind=kind if kind in KINDS else "announcement",
        title_en=title[:120],
        title_hi=_s(raw.get("title_hi"))[:120] or title[:120],
        time_phrase=_s(raw.get("time_phrase")),
        start=None,
        end=None,
        all_day=bool(raw.get("all_day")),
        affected_area=_s(raw.get("affected_area")) or None,
        action_en=_s(raw.get("action_en")) or None,
        action_hi=_s(raw.get("action_hi")) or None,
        source_message_ids=sorted(set(ids)),
        confidence=confidence,
        model_start=_parse_dt(raw.get("start")),
        model_end=_parse_dt(raw.get("end")),
    )


def _cached_call(provider: Provider, system: str, user: str) -> list[dict]:
    """Dev only: set LLM_CACHE_DIR to reuse model answers for identical prompts."""
    cache_dir = os.environ.get("LLM_CACHE_DIR")
    if not cache_dir:
        return provider.call(system, user)
    import hashlib
    from pathlib import Path

    model = getattr(provider, "model", getattr(provider, "model_id", ""))
    key = hashlib.sha256(f"{provider.name}|{model}|{system}|{user}".encode()).hexdigest()[:24]
    path = Path(cache_dir) / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    out = provider.call(system, user)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False))
    return out


_CANCEL = re.compile(
    r"\b(cancel\w*|call(ed)?\s+off|postpone\w*|radd|reschedul\w*|nahi\s+ho(ga|gi)|stand\s+withdrawn)\b"
    r"|रद्द|स्थगित",
    re.I,
)


# Words, with Devanagari vowel signs kept inside the word (plain \\w would split "पानी" at the matra).
_TOKEN = re.compile(r"[\w\u0900-\u097F]+")


def _norm(text: str) -> str:
    return " ".join(_TOKEN.findall(text.lower()))


def locate(quotes: list[str], messages: list[Message]) -> tuple[list[int], int]:
    """Message ids the quotes come from, and how many quotes matched no message.

    The model never sees message numbers (they are easy to mis-copy); it quotes the text and code finds it.
    Exact match after normalising case, spaces and punctuation; a quote found in several messages (a repost)
    links all of them. Fallback for small slips (a dropped word, a fixed typo): the one message containing at
    least 80% of the quote's words.
    """
    normed = {m.id: _norm(m.text) for m in messages}
    words = {i: set(t.split()) for i, t in normed.items()}
    found: set[int] = set()
    missing = 0
    for q in quotes or []:
        nq = _norm(q) if isinstance(q, str) else ""
        if len(nq.split()) < 4:  # "kal subah" would match half the chat
            missing += bool(nq)
            continue
        exact = [i for i, t in normed.items() if nq in t]
        if exact:
            found.update(exact)
            continue
        qw = set(nq.split())
        score = {i: len(qw & w) / len(qw) for i, w in words.items()}
        best = sorted(score.items(), key=lambda kv: kv[1], reverse=True)[:2]
        if best and best[0][1] >= 0.8 and (len(best) == 1 or best[1][1] < best[0][1]):
            found.add(best[0][0])
        else:
            missing += 1
            log.info("quote not found in chunk: %r", q)
    return sorted(found), missing


def _fix_kind(n: Notice, texts: dict[int, str]) -> None:
    """The source text, not the model, decides whether something was cancelled.

    - Small models often label a real cancellation as a plain announcement -> upgrade it.
    - Models also invent cancellations ("Reminder: water cut tomorrow" -> "postponed") -> downgrade it,
      because wrongly telling residents a water cut is off is the worst error this app can make.
    """
    src = " ".join(texts.get(i, "") for i in n.source_message_ids)
    says_cancel = bool(_CANCEL.search(src))
    if n.kind == "cancellation" and not says_cancel:
        log.info("ignoring unsupported cancellation %r (msgs %s)", n.title_en, n.source_message_ids)
        n.kind = "reminder"
    elif n.kind != "cancellation" and says_cancel:
        n.kind = "cancellation"


def _extract_chunk(chunk: list[Message], provider: Provider, n: int, deadline: float | None = None) -> list[dict] | None:
    for attempt in (1, 2):
        if deadline is not None and time.monotonic() > deadline:
            log.warning("chunk %s skipped: out of time", n)
            return None
        try:
            return _cached_call(provider, SYSTEM_PROMPT, build_user_prompt(chunk))
        except Exception as e:  # noqa: BLE001 - one bad chunk must not kill the job
            log.warning("chunk %s attempt %s failed: %s", n, attempt, e)
    return None


def extract_notices(
    messages: list[Message],
    provider: Provider,
    chunk_size: int = 40,
    min_confidence: float = 0.4,
    parallel: int | None = None,
    on_chunk: Callable[[int, int], None] | None = None,
    deadline: float | None = None,
) -> tuple[list[Notice], dict]:
    """Run the model over messages in chunks. Returns (notices, stats).

    Chunks are independent, so up to `parallel` (env LLM_PARALLEL, default 4) run at once; results are
    still combined in chronological order. `on_chunk(done, total)` reports progress. No new model call starts
    after `deadline` (a time.monotonic() value); those chunks count as failed, so a slow model ends the job with
    what it has instead of running into the Lambda time limit.
    """
    parallel = max(1, parallel or int(os.environ.get("LLM_PARALLEL", 4)))
    chunks = [messages[i : i + chunk_size] for i in range(0, len(messages), chunk_size)]
    stats = {"chunks": len(chunks), "failed_chunks": 0, "raw_notices": 0, "unlocated_quotes": 0,
             "unlocated_notices": 0, "seconds": 0.0}
    t0 = time.monotonic()
    results: list[list[dict] | None] = [None] * len(chunks)
    done = 0
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = {pool.submit(_extract_chunk, c, provider, i + 1, deadline): i for i, c in enumerate(chunks)}
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
            done += 1
            if on_chunk:
                on_chunk(done, len(chunks))

    notices: list[Notice] = []
    for chunk, raw in zip(chunks, results):
        if raw is None:
            stats["failed_chunks"] += 1
            continue
        stats["raw_notices"] += len(raw)
        valid = {m.id for m in chunk}
        texts = {m.id: m.text for m in chunk}
        for r in raw:
            if not isinstance(r, dict):
                continue
            ids, missing = locate(r.get("quotes"), chunk)
            stats["unlocated_quotes"] += missing
            if not ids:  # nothing in the chat backs this notice up
                stats["unlocated_notices"] += 1
                log.info("dropping notice with no locatable quote: %r", r.get("title_en"))
                continue
            n = clean_notice({**r, "source_message_ids": ids}, valid)
            if n and n.confidence >= min_confidence:
                _fix_kind(n, texts)
                notices.append(n)
    stats["seconds"] = round(time.monotonic() - t0, 1)
    return notices, stats
