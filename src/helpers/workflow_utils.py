"""
Shared deterministic primitives for VoiceMate interactive feature workflows
(YouTube, Google Search, WhatsApp, Telegram).
Centralizes ordinal/title selection, text normalization, and confirmation checks.
"""
from difflib import SequenceMatcher
import re
from typing import Dict, List, Optional, Sequence

_BENGALI_DIGITS_MAP = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

_ORDINAL_WORDS = {
    "প্রথম": 1, "১ম": 1, "1ম": 1, "এক": 1, "first": 1, "1st": 1, "prothom": 1,
    "দ্বিতীয়": 2, "দ্বিতীয়": 2, "২য়": 2, "২য়": 2, "2য়": 2, "2য়": 2, "second": 2, "2nd": 2, "ditiyo": 2,
    "তৃতীয়": 3, "তৃতীয়": 3, "৩য়": 3, "৩য়": 3, "3য়": 3, "3য়": 3, "third": 3, "3rd": 3, "tritiyo": 3,
    "চতুর্থ": 4, "৪র্থ": 4, "4র্থ": 4, "fourth": 4, "4th": 4, "choturtho": 4,
    "পঞ্চম": 5, "৫ম": 5, "5ম": 5, "fifth": 5, "5th": 5, "ponchom": 5,
    "ষষ্ঠ": 6, "৬ষ্ঠ": 6, "6ষ্ঠ": 6, "sixth": 6, "6th": 6,
}

_AFFIRMATIVE_TOKENS = {
    "yes", "y", "ok", "okay", "sure", "confirm", "send", "send it", "do it", "proceed",
    "হ্যাঁ", "হাঁ", "হা", "জি", "জ্বি", "ঠিক আছে", "করো", "পাঠাও", "পাঠিয়ে দাও", "পাঠিয়ে দাও",
    "সেন্ট করো", "হুম", "ha", "haa", "ji", "pathao", "thik ache", "koro",
}

_NEGATIVE_TOKENS = {
    "no", "n", "cancel", "stop", "abort", "don't send", "dont send", "never mind",
    "না", "নাহ", "বাদ দাও", "থাক", "লাগবে না", "দরকার নেই", "ক্যানসেল", "বন্ধ করো",
    "পাঠিও না", "পাঠিয়ো না", "পাঠাতে হবে না", "na", "bad dao", "thak", "cancel koro",
}


def normalize_digits_lower(text: str) -> str:
    """Translates Bengali digits to ASCII and lowercases/strips whitespace."""
    return (text or "").translate(_BENGALI_DIGITS_MAP).lower().strip()


def strip_fillers(text: str, words: Sequence[str]) -> str:
    """Removes boundary-aligned filler words cleanly without corrupting surrounding tokens."""
    cleaned = (text or "").strip()
    for word in sorted(set(words), key=len, reverse=True):
        pattern = rf"(^|[^\w\u0980-\u09FF]){re.escape(word)}($|[^\w\u0980-\u09FF])"
        cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(" ,.|:-")


def is_affirmative(text: str) -> bool:
    norm = normalize_digits_lower(text)
    return norm in _AFFIRMATIVE_TOKENS or any(
        norm.startswith(tok + " ") or norm.endswith(" " + tok)
        for tok in ("হ্যাঁ", "হাঁ", "পাঠাও", "পাঠিয়ে দাও", "পাঠিয়ে দাও", "yes", "confirm", "send")
    )


def is_negative(text: str) -> bool:
    norm = normalize_digits_lower(text)
    return norm in _NEGATIVE_TOKENS or any(
        tok in norm
        for tok in ("বাদ দাও", "ক্যানসেল", "cancel", "পাঠিও না", "দরকার নেই", "লাগবে না", "অ্যাবরট")
    )


def extract_ordinal_index(text: str, total_items: int) -> Optional[int]:
    """Extracts 0-based index from Bengali/Banglish/English ordinals without hijacking numbers in titles."""
    if total_items <= 0 or not (text or "").strip():
        return None
    norm = normalize_digits_lower(text)

    if any(w in norm for w in ("শেষেরটা", "শেষের", "last one", "last result", "last video", "the last")):
        return total_items - 1

    tokens = re.findall(r"[\w\u0980-\u09FF#]+", norm)
    for tok in tokens:
        if tok in _ORDINAL_WORDS:
            idx = _ORDINAL_WORDS[tok]
            if 1 <= idx <= total_items:
                return idx - 1

    ordinal_filler = {
        "play", "open", "select", "pick", "choose", "show", "video", "result", "link",
        "contact", "site", "website", "page", "person", "ta", "ti", "jon", "no", "number",
        "প্লে", "ওপেন", "খোলো", "খুলো", "দেখাও", "করো", "করুন", "চালাও", "বাজাও",
        "ভিডিও", "ভিডিওটা", "ভিডিওটি", "রেজাল্ট", "লিংক", "ওয়েবসাইট", "ওয়েবসাইট",
        "কন্টাক্ট", "জন", "জনকে", "নম্বর", "নাম্বার", "নং", "টা", "টি", "ওটা", "এটা",
    }
    ordinal_match = re.search(
        r"(?:^|\s|#)(?:number\s*|no\.?\s*|video\s*|result\s*)?([1-9])\s*(?:st|nd|rd|th|নম্বর|নাম্বার|নং|তম|জন)?(?=\s|$|টা|টি|জন|ভিডিও|রেজাল্ট|লিংক)",
        norm,
    )
    if ordinal_match:
        has_ordinal_context = (
            bool(re.search(r"(#|number|no\.?|st|nd|rd|th|নম্বর|নাম্বার|নং|তম|ভিডিও|রেজাল্ট|লিংক|কন্টাক্ট|জন|video|result|link|contact)", norm))
            or all(t in ordinal_filler or t.isdigit() for t in tokens)
        )
        if has_ordinal_context:
            idx = int(ordinal_match.group(1))
            if 1 <= idx <= total_items:
                return idx - 1

    return None


def select_ranked_item(
    items: List[Dict[str, str]],
    selector: str,
    label_keys: Sequence[str] = ("title", "name"),
    extra_cleanup: Sequence[str] = (),
    threshold: float = 0.38,
) -> Optional[Dict[str, str]]:
    """
    Matches an item from a ranked result/contact list by ordinal index
    or keyword/fuzzy similarity against title/name fields.
    """
    if not items or not (selector or "").strip():
        return None

    ord_idx = extract_ordinal_index(selector, len(items))
    if ord_idx is not None:
        return items[ord_idx]

    norm = normalize_digits_lower(selector)
    cleanup_phrases = [
        "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী", "title অনুযায়ী", "title অনুযায়ী",
        "টাইটেলের ভিডিওটা", "টাইটেলের ভিডিও", "টাইটেলের", "যে ভিডিওর টাইটেলে",
        "অনুযায়ী", "অনুযায়ী", "play video titled", "play by title",
        "play video", "open result", "open link", "open site", "open website",
        "প্লে করো", "প্লে করুন", "চালাও", "বাজাও", "ওপেন করো", "খোলো", "খুলো",
        "দেখাও", "ভিডিওটা", "ভিডিওটি", "ভিডিও", "রেজাল্ট", "লিংক", "টাইটেল",
        "title", "video", "result", "link", "play", "open", "titled",
        "নাম্বার", "নম্বর", "ওটা", "এটা", "আছে",
    ] + list(extra_cleanup)

    clean_sel = norm
    for phrase in cleanup_phrases:
        clean_sel = clean_sel.replace(phrase, " ")
    clean_sel = re.sub(r"\s+", " ", clean_sel).strip() or norm

    sel_tokens = set(re.findall(r"[\w\u0980-\u09FF]+", clean_sel))
    best_item: Optional[Dict[str, str]] = None
    best_score = 0.0

    for item in items:
        label = " ".join(str(item.get(k, "")).strip() for k in label_keys if item.get(k)).strip()
        if not label:
            continue
        label_norm = normalize_digits_lower(label)
        label_tokens = set(re.findall(r"[\w\u0980-\u09FF]+", label_norm))
        score = 0.0
        if clean_sel == label_norm:
            score += 3.0
        elif clean_sel in label_norm:
            score += 1.6
        if sel_tokens and label_tokens:
            overlap = len(sel_tokens & label_tokens) / len(sel_tokens)
            score += overlap * 1.2
        score += SequenceMatcher(None, clean_sel, label_norm).ratio() * 0.7

        if score > best_score:
            best_score = score
            best_item = item

    if best_item and best_score >= threshold:
        return best_item
    return None
