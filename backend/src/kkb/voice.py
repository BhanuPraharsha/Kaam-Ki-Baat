"""Spoken digest with Amazon Polly (voice Kajal, neural; she speaks both hi-IN and en-IN).

speech_text() builds the spoken version from the digest's notices (digest.spoken_en / spoken_hi), not by
rewriting the written lines; synthesize() calls Polly and returns MP3 bytes.
"""

from __future__ import annotations

import os

from .digest import Digest, spoken_en, spoken_hi

VOICE = os.environ.get("POLLY_VOICE", "Kajal")
POLLY_MAX_CHARS = 3000  # SynthesizeSpeech limit for plain text

_HI_ORDINALS = ["पहली", "दूसरी", "तीसरी", "चौथी", "पाँचवीं", "छठी", "सातवीं", "आठवीं"]
_EN_ORDINALS = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth"]


def speech_text(digest: Digest, lang: str = "hi") -> str:
    days = digest.horizon_hours // 24
    if lang == "hi":
        if not digest.items:
            return f"काम की बात। अगले {days} दिनों में कोई ज़रूरी सूचना नहीं है।"
        parts = [f"काम की बात। अगले {days} दिनों की {len(digest.items)} ज़रूरी बातें।"]
        for i, n in enumerate(digest.items):
            parts.append(f"{_HI_ORDINALS[i] if i < len(_HI_ORDINALS) else str(i + 1)} बात: {spoken_hi(n, digest.as_of)}")
        tail = "पूरी सूची ऐप में देखें।"
    else:
        if not digest.items:
            return f"Kaam Ki Baat. Nothing important in the next {days} days."
        count = len(digest.items)
        parts = [f"Kaam Ki Baat. {count} thing{'s' if count != 1 else ''} for the next {days} days."]
        for i, n in enumerate(digest.items):
            parts.append(f"{_EN_ORDINALS[i] if i < len(_EN_ORDINALS) else str(i + 1)}: {spoken_en(n, digest.as_of)}")
        tail = "See the full list in the app."
    # Stay under Polly's limit by dropping items from the end, never by cutting a sentence.
    while len(" ".join([*parts, tail])) > POLLY_MAX_CHARS and len(parts) > 1:
        parts.pop()
    return " ".join([*parts, tail])


def synthesize(text: str, lang: str = "hi", client=None) -> bytes:
    """MP3 bytes for `text`. Polly runs in AWS_REGION (Kajal neural is available in ap-south-1)."""
    if client is None:
        import boto3  # lazily, so tests run without AWS

        client = boto3.client("polly")
    resp = client.synthesize_speech(
        Engine="neural",
        VoiceId=VOICE,
        LanguageCode="hi-IN" if lang == "hi" else "en-IN",
        OutputFormat="mp3",
        Text=text,
        TextType="text",
    )
    return resp["AudioStream"].read()
