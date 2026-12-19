"""Remove personal data before anything leaves for an LLM.

Names become "Resident N"; flat/tower tokens like C-402 are kept because they tell us
which block a notice affects. Phone numbers, emails and UPI IDs are masked.
"""

from __future__ import annotations

import re
from dataclasses import replace

from .models import Message

_UPI = re.compile(r"\b[\w.\-]{2,}@(ok\w+|ybl|paytm|upi|apl|ibl|axl|axisbank|icici|sbi|hdfcbank)\b", re.I)
_EMAIL = re.compile(r"\b[\w.+\-]+@[\w\-]+\.[\w.\-]+\b")
# Indian numbers in the ways people type them: mobiles with an optional +91 / 0091 / 91 / 0 prefix and any single
# space or dash between digits (98765 43210, 987-654-3210, 098765 43210), and landlines with an STD code
# (0124-4567890, (011) 2345 6789, +91 124 4567890). Dates (17/12/2026), times and prices do not have this shape.
_SEP = r"[\s\-]?"
_PHONE = re.compile(
    rf"(?<![\d+])(?:"
    rf"(?:(?:\+|00)?91{_SEP}|0)?[6-9](?:{_SEP}\d){{9}}"  # mobile
    rf"|(?:(?:\+|00)?91{_SEP}\(?0?|\(?0)[1-9]\d{{1,3}}\)?{_SEP}\d(?:{_SEP}\d){{5,7}}"  # landline
    rf")(?!\d)"
)
_MENTION_NUM = re.compile(r"@\+?\d[\d\s]{8,}")
_FLAT = re.compile(r"\b([A-Z]{1,2}\s?-?\s?\d{2,4}|tower\s+[A-Z]|block\s+[A-Z])\b", re.I)


def mask_text(text: str) -> str:
    text = _UPI.sub("[upi]", text)
    text = _EMAIL.sub("[email]", text)
    text = _MENTION_NUM.sub("@[phone]", text)
    text = _PHONE.sub("[phone]", text)
    return text


class Anonymiser:
    def __init__(self) -> None:
        self._names: dict[str, str] = {}

    def alias(self, sender: str) -> str:
        if not sender:
            return ""
        if sender not in self._names:
            n = len(self._names) + 1
            flat = _FLAT.search(sender)
            label = f"Resident {n}"
            if flat and not _PHONE.fullmatch(sender.strip()):
                label += f" ({flat.group(1).upper()})"
            self._names[sender] = label
        return self._names[sender]

    def _replace_names(self, text: str) -> str:
        # Longest names first so "Sharma Ji C-402" wins over "Sharma Ji".
        for name in sorted(self._names, key=len, reverse=True):
            bare = re.sub(r"\s*\(.*?\)\s*$", "", name).strip()
            for candidate in {name, bare}:
                if len(candidate) >= 4 and not _PHONE.fullmatch(candidate):
                    text = re.sub(re.escape(candidate), self._names[name], text, flags=re.I)
        return text

    def apply(self, messages: list[Message]) -> list[Message]:
        for m in messages:
            self.alias(m.sender)
        out = []
        for m in messages:
            text = mask_text(self._replace_names(m.text))
            out.append(replace(m, sender=self.alias(m.sender), text=text))
        return out
