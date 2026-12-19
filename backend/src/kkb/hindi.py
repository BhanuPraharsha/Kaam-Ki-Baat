"""Read Hindi written in Devanagari with the same rules as Hinglish.

`romanise("कल सुबह १० से २ पानी बंद")` -> "kal subah 10 se 2 paani band". Only a small vocabulary is mapped:
the words the date resolver and the pre-filter already know in Hinglish (days, parts of day, "se/tak/baje",
weekdays, months, and the pre-filter's signal words). Every other word is left as it is. Used only for those
two cross-checks; the model always sees the original text.
"""

from __future__ import annotations

import re
import unicodedata

_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_WORDS = {
    # days and parts of day
    "आज": "aaj", "कल": "kal", "परसों": "parso", "परसो": "parso", "अभी": "abhi",
    "सुबह": "subah", "सुबहा": "subah", "सवेरे": "savere", "दोपहर": "dopahar", "शाम": "shaam", "रात": "raat",
    "से": "se", "तक": "tak", "बजे": "baje", "बजकर": "baje", "बज": "baje",
    # weekdays
    "सोमवार": "somvar", "मंगलवार": "mangalvar", "बुधवार": "budhvar", "गुरुवार": "guruvar",
    "बृहस्पतिवार": "guruvar", "शुक्रवार": "shukravar", "शनिवार": "shanivar", "रविवार": "ravivar", "इतवार": "itvaar",
    # months
    "जनवरी": "january", "फरवरी": "february", "मार्च": "march", "अप्रैल": "april", "मई": "may", "जून": "june",
    "जुलाई": "july", "अगस्त": "august", "सितंबर": "september", "सितम्बर": "september", "अक्टूबर": "october",
    "अक्तूबर": "october", "नवंबर": "november", "नवम्बर": "november", "दिसंबर": "december", "दिसम्बर": "december",
    # pre-filter signal words (same meaning as the Hinglish/English list in prefilter.py)
    "पानी": "paani", "सप्लाई": "supply", "टैंक": "tank", "टैंकर": "tanker", "बिजली": "bijli", "लाइट": "light",
    "कटौती": "cut", "बंद": "band", "मरम्मत": "repair", "लिफ्ट": "lift", "जनरेटर": "generator", "गैस": "gas",
    "प्रदूषण": "pollution", "स्कूल": "school", "छुट्टी": "chhutti", "समय": "timing", "मीटिंग": "meeting",
    "बैठक": "meeting", "सूचना": "notice", "नोटिस": "notice", "जरूरी": "zaroori", "आवश्यक": "important",
    "भुगतान": "payment", "शुल्क": "charges", "रुपये": "rs", "रुपए": "rs", "कार्यक्रम": "event", "पार्टी": "party",
    "पंजीकरण": "registration", "सुरक्षा": "security", "गार्ड": "guard", "पार्किंग": "parking",
    "रद्द": "cancelled", "स्थगित": "postponed", "रिमाइंडर": "reminder",
}
_DEVANAGARI_WORD = re.compile(r"[ऀ-ॿ]+")


def romanise(text: str) -> str:
    if not _DEVANAGARI_WORD.search(text):
        return text
    # Drop the nukta so "फ़रवरी" and "फरवरी" match; NFD splits precomposed nukta letters first.
    text = unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).replace("़", ""))
    text = text.translate(_DIGITS)
    # Pad with spaces so "10बजे" becomes "10 baje", not "10baje".
    return _DEVANAGARI_WORD.sub(lambda m: f" {_WORDS[m.group()]} " if m.group() in _WORDS else m.group(), text)
