"""
VoiceMate Pragmatic Utterance Disambiguator (Control-Plane vs. Content-Plane).

Resolves "use vs mention" ambiguity around "পাঠাও" / "send" in voice typing
and WhatsApp/Telegram messaging workflows so that dictated requests like
"আমার জন্য একটা গাড়ি পাঠাও" ("send a car for me") are treated as message
content rather than triggering the assistant's own Send/Enter command.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

_BENGALI_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# Unambiguous standalone control phrases where user commands VoiceMate to dispatch now
_CONTROL_SEND_PHRASES = {
    "পাঠাও", "পাঠিয়ে দাও", "পাঠিয়ে দাও", "পাঠায় দাও", "পাঠায় দাও", "পাঠান",
    "এখন পাঠাও", "এখন পাঠিয়ে দাও", "এখন পাঠিয়ে দাও",
    "মেসেজ পাঠাও", "মেসেজটা পাঠাও", "মেসেজটি পাঠাও",
    "মেসেজ পাঠিয়ে দাও", "মেসেজ পাঠিয়ে দাও", "মেসেজটা পাঠিয়ে দাও", "মেসেজটি পাঠিয়ে দাও",
    "মেসেজ সেন্ড করো", "মেসেজটা সেন্ড করো", "মেসেজটি সেন্ড করো", "মেসেজ সেন্ড কর",
    "খসড়া পাঠাও", "খসড়া পাঠাও", "টাইপ করা মেসেজ পাঠাও", "টাইপ করাটা পাঠাও",
    "সেন্ড করো", "সেন্ড কর", "হ্যাঁ পাঠাও", "হ্যাঁ মেসেজ পাঠাও", "হ্যাঁ পাঠিয়ে দাও",
    "হ্যাঁ পাঠিয়ে দাও", "ঠিক আছে পাঠাও", "ওকে পাঠাও", "জ্বি পাঠাও", "জি পাঠাও",
    "pathao", "pathiye dao", "ekhon pathao", "message pathao", "send koro", "sent koro",
    "send it", "sent it", "send now", "sent now", "send message", "send the message", "send this message",
    "ইমেইল পাঠাও", "ইমেইলটা পাঠাও", "ইমেইল সেন্ড করো", "জিমেইল পাঠাও", "জিমেইলটা পাঠাও", "জিমেইল সেন্ড করো",
    "send email", "send gmail", "send draft", "click send", "hit send", "submit message",
    "yes send", "yes send it", "ok send", "okay send", "confirm send",
}

# Pure polar confirmation words (valid inside explicit confirm_send slots, never standalone in Typing Mode)
_CONTROL_CONFIRM_PHRASES = {
    "yes", "y", "ok", "okay", "sure", "confirm", "proceed", "do it",
    "হ্যাঁ", "হাঁ", "হা", "জি", "জ্বি", "ঠিক আছে", "করো", "হুম",
    "ha", "haa", "ji", "thik ache", "koro",
}

_CANCEL_PHRASES = {
    "no", "n", "cancel", "stop", "abort", "don't send", "dont send", "never mind",
    "না", "নাহ", "বাদ দাও", "থাক", "লাগবে না", "দরকার নেই", "ক্যানসেল", "বন্ধ করো",
    "পাঠিও না", "পাঠিয়ো না", "পাঠাতে হবে না", "na", "bad dao", "thak", "cancel koro",
}

# Meta-referents for the message itself (as opposed to real-world objects requested from a contact)
_META_MESSAGE_NOUNS = {
    "মেসেজ", "মেসেজটা", "মেসেজটি", "খসড়া", "খসড়া", "লেখাটা", "লেখাটি", "বার্তা",
    "ইমেইল", "ইমেইলটা", "ইমেইলটি", "জিমেইল", "জিমেইলটা",
    "এটা", "এইটা", "এসএমএস", "message", "msg", "text", "draft", "sms", "it", "this", "email", "gmail", "mail",
}

# Beneficiary markers that indicate the speaker is asking a human contact to send something to someone
_BENEFICIARY_MARKERS = (
    "আমার জন্য", "আমাদের জন্য", "আমাকে", "আমাদেরকে", "আমাদের", "ওকে", "তাকে",
    "স্যারকে", "ম্যামকে", "বাসায়", "বাসায়", "অফিসে", "এখানে", "ঠিকানায়", "ঠিকানায়",
    "send me", "send us", "send him", "send her", "send them", "for me", "to me", "for us",
)

# Common physical/digital transitive nouns that signal message content rather than assistant meta-control
_CONTENT_OBJECT_NOUNS = {
    "গাড়ি", "গাড়ি", "কার", "বাইক", "সিএনজি", "রিকশা", "রিক্সা", "অটো", "উবার",
    "ট্যাক্সি", "বাস", "ট্রাক", "এম্বুলেন্স", "অ্যাম্বুলেন্স", "পার্সেল", "খাবার", "পানি",
    "চা", "কফি", "ওষুধ", "টাকা", "পয়সা", "পয়সা", "বিকাশ", "নগদ", "রকেট",
    "ফাইল", "ডকুমেন্ট", "পিডিএফ", "ছবি", "পিক", "ভিডিও", "বই", "নোট", "নোটস", "কাগজ",
    "রিসিট", "রিপোর্ট", "লিংক", "লিঙ্ক", "লোকেশন", "নম্বর", "নাম্বার", "ঠিকানা", "পাসওয়ার্ড",
    "পাসওয়ার্ড", "ওটিপি", "কোড", "লোক", "ডাক্তার", "কেউ", "একজন", "ড্রাইভার", "কপি",
    "car", "bike", "cab", "taxi", "uber", "vehicle", "ambulance", "parcel", "food",
    "money", "cash", "taka", "bkash", "nagad", "file", "pdf", "doc", "document",
    "photo", "pic", "picture", "image", "video", "book", "notes", "report", "receipt",
    "link", "location", "address", "number", "password", "otp", "code", "driver", "someone",
}

_SENSITIVE_SEND_VERBS = (
    "পাঠাও", "পাঠিয়ে দাও", "পাঠিয়ে দাও", "পাঠায় দাও", "পাঠায় দাও", "পাঠান",
    "সেন্ড করো", "সেন্ড কর", "pathao", "pathiye dao", "send",
)

_PUNCT_TRAILER_RE = re.compile(
    r"^(.+?)(?:[,।;!]+\s*|\s+(?:তারপর|এরপর|এবার)\s+)"
    r"((?:মেসেজ(?:টা|টি)?\s+)?(?:পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও|সেন্ড\s*করো)|"
    r"(?:এখন\s+(?:পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও))|"
    r"(?:send\s+(?:now|it|message|this))|(?:(?:click|hit)\s+send))$",
    flags=re.IGNORECASE,
)

_EXPLICIT_TRAILER_RE = re.compile(
    r"^(.+?)\s+"
    r"((?:মেসেজ(?:টা|টি)\s+(?:পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও|সেন্ড\s*করো))|"
    r"(?:সেন্ড\s*করো)|"
    r"(?:এখন\s+(?:পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও))|"
    r"(?:send\s+(?:now|message))|(?:(?:click|hit)\s+send))$",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class SendClassification:
    mode: str        # "control_send" | "control_confirm" | "dictate_and_send" | "dictate_content" | "cancel"
    content: str
    reason: str
    confidence: float


def _clean_norm(text: str) -> str:
    s = (text or "").translate(_BENGALI_DIGITS).lower().strip()
    s = re.sub(r"[।?!.,;:\"']+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _has_send_verb(norm: str) -> bool:
    return any(
        re.search(rf"(^|\s){re.escape(v)}($|\s)", norm)
        for v in _SENSITIVE_SEND_VERBS
    )


def _has_non_meta_content_signals(norm: str) -> Optional[str]:
    """
    Checks syntactic and semantic cues proving "পাঠাও"/"send" refers to an object inside the
    message ("আমার জন্য একটা গাড়ি পাঠাও") rather than the assistant's Send button.
    Returns reason string if detected, else None.
    """
    if any(b in norm for b in _BENEFICIARY_MARKERS):
        return "beneficiary_pronoun_in_content"

    tokens = norm.split()
    # Explicit determiner/quantifier/possessive right before non-meta noun + send verb
    # e.g. "একটা গাড়ি পাঠাও", "আমার চশমা পাঠাও", "two cars send"
    det_match = re.search(
        r"(?:^|\s)(?:একটা|একটি|একজন|দুইটা|দুটো|কিছু|কোনো|নতুন|আমার|আমাদের|তোমার|আপনার|ওই|এই|a|an|the|my|our|some)\s+"
        r"([\w\u0980-\u09FF]+)\s+(?:পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও|সেন্ড\s*করো|send)",
        norm,
    )
    if det_match:
        noun_tok = det_match.group(1)
        if noun_tok not in _META_MESSAGE_NOUNS and noun_tok not in {"এখন", "জলদি", "দ্রুত", "আগে", "পরে"}:
            return f"determiner_object_phrase:{noun_tok}"

    # Non-meta object nouns anywhere alongside send verb without explicit control frame
    for obj in _CONTENT_OBJECT_NOUNS:
        if re.search(rf"(^|[^\w\u0980-\u09FF]){re.escape(obj)}($|[^\w\u0980-\u09FF])", norm):
            return f"content_object_noun:{obj}"

    # Longer declarative/request sentence >= 3 tokens ending in bare "পাঠাও"/"send" without meta word
    has_meta_noun = any(m in tokens for m in ("মেসেজ", "মেসেজটা", "মেসেজটি", "খসড়া", "খসড়া", "message", "draft", "sms"))
    if (
        len(tokens) >= 3
        and not has_meta_noun
        and (norm.endswith(" পাঠাও") or norm.endswith(" পাঠিয়ে দাও") or norm.endswith(" পাঠিয়ে দাও") or norm.endswith(" send"))
    ):
        return "multi_word_clause_without_meta_target"

    return None


def classify_send_utterance(
    raw_text: str,
    *,
    allow_bare_send_word: bool = False,
) -> SendClassification:
    """
    Classifies an utterance during voice typing or guided WhatsApp/Telegram messaging.
    - allow_bare_send_word=False (Typing Mode): lone "send" stays typed text ("send ").
    - allow_bare_send_word=True (Draft confirm_send slot): lone "send" confirms dispatch.
    """
    raw = (raw_text or "").strip()
    if not raw:
        return SendClassification("dictate_content", "", "empty", 1.0)

    norm = _clean_norm(raw)
    if not norm:
        return SendClassification("dictate_content", raw, "punctuation_only", 1.0)

    # 1. Explicit cancel / negative check first
    if norm in _CANCEL_PHRASES or any(
        tok in norm
        for tok in ("বাদ দাও", "ক্যানসেল", "cancel", "পাঠিও না", "পাঠিয়ো না", "দরকার নেই", "লাগবে না", "dont send", "don't send")
    ):
        return SendClassification("cancel", raw, "negative_control", 0.96)

    # 2. Pure polar confirmations ("হ্যাঁ", "yes", "ok", "confirm")
    if allow_bare_send_word and (
        norm in _CONTROL_CONFIRM_PHRASES
        or any(norm.startswith(p + " ") for p in ("হ্যাঁ", "হাঁ", "জ্বি", "জি", "yes", "ok", "sure"))
        and not _has_non_meta_content_signals(norm)
    ):
        return SendClassification("control_confirm", raw, "explicit_confirmation", 0.96)

    # 3. Bare "send"/"sent" behavior depends on active mode (preserves dictated English words in Typing Mode)
    if norm in {"send", "sent"}:
        if allow_bare_send_word:
            return SendClassification("control_send", raw, "bare_send_in_confirm_slot", 0.95)
        return SendClassification("dictate_content", raw, "bare_send_word_in_dictation", 0.90)

    # 4. Standalone meta control phrases ("পাঠাও", "মেসেজ পাঠাও", "সেন্ড করো", "send now")
    if norm in _CONTROL_SEND_PHRASES:
        return SendClassification("control_send", raw, "exact_meta_send_command", 0.98)

    # 5. If sentence does not involve a send verb at all -> normal content
    if not _has_send_verb(norm):
        return SendClassification("dictate_content", raw, "no_send_verb", 0.95)

    # 6. Check unambiguous content-plane signals FIRST ("আমার জন্য একটা গাড়ি পাঠাও", etc.)
    content_reason = _has_non_meta_content_signals(norm)
    if content_reason:
        # Only split into dictate+send if an explicit pause/delimiter separates dictated content from command
        punct_m = _PUNCT_TRAILER_RE.match(raw.strip())
        if punct_m:
            body = punct_m.group(1).strip(" ,।;-")
            if body:
                return SendClassification("dictate_and_send", body, "explicit_punctuated_meta_trailer", 0.92)
        return SendClassification("dictate_content", raw, content_reason, 0.94)

    # 7. Check explicit dictate + send trailer without non-meta collision
    # e.g. "আমি ৫ মিনিটে আসছি, মেসেজ পাঠাও" or "আমি ৫ মিনিটে আসছি মেসেজটা পাঠাও"
    punct_m = _PUNCT_TRAILER_RE.match(raw.strip()) or _EXPLICIT_TRAILER_RE.match(raw.strip())
    if punct_m:
        body = punct_m.group(1).strip(" ,।;-")
        if body:
            return SendClassification("dictate_and_send", body, "explicit_meta_trailer", 0.92)

    # Safe default: never prematurely trigger Send when intent is unclear
    return SendClassification("dictate_content", raw, "safe_content_default", 0.78)


def looks_like_content_request_with_send(raw_text: str) -> bool:
    """
    Returns True when an utterance uses "পাঠাও"/"send" in an everyday request sentence
    (e.g. "আমার জন্য একটা গাড়ি পাঠাও") rather than addressing VoiceMate's messaging UI.
    """
    norm = _clean_norm(raw_text)
    if not _has_send_verb(norm):
        return False
    return _has_non_meta_content_signals(norm) is not None
