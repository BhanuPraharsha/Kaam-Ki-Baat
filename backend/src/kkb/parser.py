"""Parse WhatsApp chat exports (Android and iOS formats, .txt or .zip)."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime

from . import IST
from .errors import JobError
from .models import Message

# Invisible marks WhatsApp sprinkles into exports.
_INVISIBLE = "‎‏‪‫‬﻿"
_SPACE = r"[   ]"

# 17/12/26, 9:15 am - Name: text        (Android)
_ANDROID = re.compile(
    rf"^(\d{{1,2}})[/.-](\d{{1,2}})[/.-](\d{{2,4}}),{_SPACE}+(\d{{1,2}}):(\d{{2}})(?::(\d{{2}}))?"
    rf"{_SPACE}*([ap]\.?{_SPACE}?m\.?)?{_SPACE}+-{_SPACE}+(.*)$",
    re.IGNORECASE,
)
# [17/12/26, 9:15:32 AM] Name: text     (iOS)
_IOS = re.compile(
    rf"^\[(\d{{1,2}})[/.-](\d{{1,2}})[/.-](\d{{2,4}}),{_SPACE}+(\d{{1,2}}):(\d{{2}})(?::(\d{{2}}))?"
    rf"{_SPACE}*([ap]\.?{_SPACE}?m\.?)?\]{_SPACE}+(.*)$",
    re.IGNORECASE,
)

_MEDIA = re.compile(
    r"^(<media omitted>|<attached: .*>|(image|video|audio|sticker|gif|document|contact card) omitted"
    r"|.*\.(jpg|jpeg|png|webp|mp4|opus|pdf) \(file attached\))$",
    re.IGNORECASE,
)


def _strip(s: str) -> str:
    return s.translate({ord(c): None for c in _INVISIBLE})


# A 5 MB zip can expand to gigabytes. 25 MB of text is ~200k messages and parses in well under 1 GB of memory.
MAX_UNZIPPED_BYTES = 25 * 1024 * 1024


def _text_encoding(data: bytes) -> str:
    """utf-8 unless the bytes are UTF-16 (a chat re-saved in Windows Notepad), with or without a BOM."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    head = data[:2000]
    if len(head) >= 4:
        # ASCII-heavy UTF-16 has a zero in every other byte; UTF-8 text never contains zero bytes.
        if head[1::2].count(0) > len(head) // 4:
            return "utf-16-le"
        if head[0::2].count(0) > len(head) // 4:
            return "utf-16-be"
    return "utf-8-sig"


def _decode(data: bytes | str, filename: str | None) -> str:
    if isinstance(data, str):
        return data
    if (filename or "").lower().endswith(".zip") or data[:2] == b"PK":
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise JobError("bad_zip", "This .zip file could not be opened. Export the chat again from WhatsApp.") from None
        with zf:
            txts = [n for n in zf.namelist() if n.lower().endswith(".txt") and not n.startswith("__MACOSX/")]
            if not txts:
                raise JobError("no_chat_in_zip", "This .zip has no chat .txt file inside. Use WhatsApp's Export chat option.")
            # The chat file is the largest .txt in the archive.
            info = max((zf.getinfo(n) for n in txts), key=lambda i: i.file_size)
            if info.file_size > MAX_UNZIPPED_BYTES:
                raise JobError("too_large", "The chat inside this .zip is too large. Export a shorter period of the chat.")
            try:
                data = zf.read(info)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError):  # corrupt, encrypted, odd compression
                raise JobError("bad_zip", "This .zip file could not be opened. Export the chat again from WhatsApp.") from None
    return data.decode(_text_encoding(data), errors="replace")


def _header(line: str):
    m = _ANDROID.match(line) or _IOS.match(line)
    return m.groups() if m else None


def _day_first(headers) -> bool:
    """Indian exports are DD/MM; switch to MM/DD only if the data proves it."""
    firsts = [int(h[0]) for h in headers]
    seconds = [int(h[1]) for h in headers]
    if any(f > 12 for f in firsts):
        return True
    if any(s > 12 for s in seconds):
        return False
    return True


def _to_dt(h, day_first: bool) -> datetime:
    a, b, y, hh, mm, ss, ampm = h[:7]
    day, month = (int(a), int(b)) if day_first else (int(b), int(a))
    year = int(y)
    if year < 100:
        year += 2000
    hour = int(hh)
    if ampm:
        pm = ampm.lower().startswith("p")
        if pm and hour != 12:
            hour += 12
        if not pm and hour == 12:
            hour = 0
    return datetime(year, month, day, hour, int(mm), int(ss or 0), tzinfo=IST)


def parse_export(data: bytes | str, filename: str | None = None) -> list[Message]:
    text = _decode(data, filename)
    lines = [_strip(l.rstrip("\r")) for l in text.split("\n")]

    # First pass: group lines into (header groups, body lines).
    entries: list[tuple[tuple, list[str]]] = []
    for line in lines:
        h = _header(line)
        if h:
            entries.append((h, [h[7]]))
        elif entries:
            entries[-1][1].append(line)
        # lines before the first header are ignored

    day_first = _day_first([h for h, _ in entries])
    messages: list[Message] = []
    for i, (h, body) in enumerate(entries, start=1):
        ts = _to_dt(h, day_first)
        first, rest = body[0], body[1:]
        # "Sender: text" — the sender part never contains ": " in practice.
        sender, sep, msg = first.partition(": ")
        if not sep:
            messages.append(Message(i, ts, "", first.strip(), is_system=True))
            continue
        full = "\n".join([msg, *rest]).strip()
        is_media = bool(_MEDIA.match(full))
        messages.append(Message(i, ts, sender.strip(), full, is_media=is_media))
    return messages
