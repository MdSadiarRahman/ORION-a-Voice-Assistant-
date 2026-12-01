"""
Shared deterministic primitives for VoiceMate interactive feature workflows
(YouTube, Google Search, WhatsApp, Telegram).
Centralizes ordinal/title selection, text normalization, and confirmation checks.
"""
from difflib import SequenceMatcher
import re
from typing import Dict, List, Optional, Sequence
import unicodedata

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
    """Normalizes Unicode NFC, translates Bengali digits to ASCII, and lowercases/strips whitespace."""
    return unicodedata.normalize("NFC", text or "").translate(_BENGALI_DIGITS_MAP).lower().strip()


def strip_fillers(text: str, words: Sequence[str]) -> str:
    """Removes boundary-aligned filler words cleanly without corrupting surrounding tokens."""
    cleaned = (text or "").strip()
    for word in sorted(set(words), key=len, reverse=True):
        pattern = rf"(^|[^\w\u0980-\u09FF]){re.escape(word)}($|[^\w\u0980-\u09FF])"
        cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(" ,.|:-")


def is_affirmative(text: str) -> bool:
    norm = normalize_digits_lower(text)
    if not norm or is_negative(text):
        return False
    from src.intelligence.pragmatic_send_classifier import classify_send_utterance

    cls_res = classify_send_utterance(text, allow_bare_send_word=True)
    if cls_res.mode in ("control_send", "control_confirm"):
        return True
    if norm in _AFFIRMATIVE_TOKENS:
        return True
    return any(
        norm.startswith(tok + " ")
        for tok in ("হ্যাঁ", "হাঁ", "জ্বি", "জি", "yes", "ok", "okay", "sure", "confirm")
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
        tok_stem = re.sub(r"(?:টাতে|টিতে|টা|টি)$", "", tok)
        if tok_stem and tok_stem in _ORDINAL_WORDS:
            idx = _ORDINAL_WORDS[tok_stem]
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


OPEN_ACTION_VERBS = (
    "খোলো", "খুলো", "খুলে দাও", "খুলে দিন", "খুলে", "ওপেন", "open",
    "চালু", "যাও", "নিয়ে যাও", "নিয়ে যাও", "চলো", "go to", "launch",
    "kholo", "khulo", "khule", "jao", "chalu",
)

_YOUTUBE_MENTION_RE = re.compile(r"(?:youtube|youtub|you\s*tube|ইউটিউব)", re.IGNORECASE)
_GOOGLE_MENTION_RE = re.compile(r"(?:google|গুগল)", re.IGNORECASE)
_GMAIL_MENTION_RE = re.compile(r"(?:gmail|g\s*mail|জিমেইল|গুগল\s*মেইল|ইমেইল|ই-মেইল|\bemail\b)", re.IGNORECASE)
_STANDALONE_UTILITY_TRIGGERS = (
    "সময় কত", "সময় কত", "কয়টা বাজে", "কয়টা বাজে", "what time", "current time",
    "তারিখ কত", "আজকের তারিখ", "আজকে কি বার", "আজকে কী বার", "what date", "today's date",
    "চার্জ কত", "ব্যাটারি কত", "battery level", "battery status", "charge koto",
    "আবহাওয়া", "আবহাওয়া", "weather", "abohawa",
    "দাম কত", "price koto", "dam koto", "compare price",
    "অ্যাসাইনমেন্ট সলভ", "assignment solve",
    "টাইপিং মোড", "টাইপ করা শুরু", "typing mode", "start typing",
    "স্ক্রিনশট", "screenshot", "কল করো", "ফোন করো", "মেসেজ পাঠাও",
)
_STANDALONE_APP_ALIASES = (
    "youtube", "youtub", "you tube", "ইউটিউব",
    "google", "গুগল", "gmail", "জিমেইল", "maps", "ম্যাপ", "drive", "ড্রাইভ",
    "whatsapp", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ", "telegram", "টেলিগ্রাম",
    "facebook", "ফেসবুক", "messenger", "ম্যাসেঞ্জার", "notepad", "নোটপ্যাড",
    "calculator", "ক্যালকুলেটর", "camera", "ক্যামেরা", "chrome", "ক্রোম",
    "edge", "microsoft edge", "এজ", "firefox", "ফায়ারফক্স", "ফায়ারফক্স",
    "brave", "ব্রেভ", "daraz", "দারাজ", "github", "গিটহাব",
    "wikipedia", "উইকিপিডিয়া", "উইকিপিডিয়া", "amazon", "অ্যামাজন",
    "linkedin", "লিঙ্কডইন", "reddit", "stackoverflow", "chatgpt",
    "bing", "duckduckgo", "chaldal", "চালডাল", "bikroy", "বিক্রয়", "বিক্রয়",
    "this pc", "my computer", "দিস পিসি", "file explorer", "ফাইল এক্সপ্লোরার",
    "downloads", "ডাউনলোডস", "desktop", "ডেস্কটপ", "documents", "ডকুমেন্টস",
    "settings", "সেটিংস", "vscode", "spotify", "discord", "word", "excel",
)


def has_youtube_mention(text: str) -> bool:
    """Returns True when text mentions YouTube (including Banglish/STT 'youtub')."""
    return bool(_YOUTUBE_MENTION_RE.search(normalize_digits_lower(text)))


def has_google_mention(text: str) -> bool:
    """Returns True when text mentions Google Search (excluding Gmail/Maps/Drive)."""
    norm = normalize_digits_lower(text)
    if any(w in norm for w in ("gmail", "জিমেইল", "google mail", "গুগল মেইল", "maps", "ম্যাপ", "drive", "ড্রাইভ")):
        return False
    return bool(_GOOGLE_MENTION_RE.search(norm))


def has_gmail_mention(text: str) -> bool:
    """Returns True when text mentions Gmail or Email."""
    return bool(_GMAIL_MENTION_RE.search(normalize_digits_lower(text)))


def is_search_prompt_cancellation(text: str) -> bool:
    """Returns True when user cancels an awaiting search/topic prompt."""
    norm = normalize_digits_lower(text)
    if not norm:
        return False
    return is_negative(norm) or norm in {
        "কিছু না", "কিচ্ছু না", "nothing", "skip", "never mind", "nevermind", "না থাক", "থাক লাগবে না",
    }


_ASSISTANT_STATUS_ECHO_PATTERNS = (
    "চালু করা হচ্ছে", "ওপেন করা হচ্ছে", "খোলা হয়েছে", "খোলা হয়েছে",
    "সার্চ করা হচ্ছে", "ক্যালিব্রেট করা হয়েছে", "ক্যালিব্রেট করা হয়েছে",
    "বন্ধ করা হয়েছে", "বন্ধ করা হয়েছে", "বের হওয়া হয়েছে", "বের হওয়া হয়েছে",
    "chalu kora hocche", "chalu kora hosse", "open kora hocche", "open kora hosse",
    "khola hoyeche", "khola hoise", "search kora hocche", "search kora hosse",
    "অ্যাসিস্ট্যান্ট কথা বলছে", "আমি আপনার কথা শুনছি", "ভয়েস মেট সক্রিয় আছে", "ভয়েস মেট সক্রিয় আছে",
)


def is_assistant_status_echo(text: str) -> bool:
    """
    Returns True if text is clearly VoiceMate's own passive/progressive status announcement
    heard back through microphone speaker feedback (e.g. 'whatsapp চালু করা হচ্ছে').
    """
    norm = normalize_digits_lower(text)
    if not norm:
        return False
    return any(p in norm for p in _ASSISTANT_STATUS_ECHO_PATTERNS)


def parse_scroll_command(text: str) -> Optional[str]:
    """
    Classifies English, Bengali, and Banglish vertical navigation commands into:
      'scroll_up', 'scroll_down', 'page_up', 'page_down', 'go_top', or 'go_bottom'
    while avoiding collisions with price ranges, volume, phrasal verbs, or power commands.
    """
    norm = normalize_digits_lower(text)
    if not norm:
        return None

    # Guard against product price ranges ("50000 টাকার নিচে"), volume, or power controls
    if any(
        bad in norm
        for bad in (
            "taka", "টাকা", "price", "দাম", "laptop", "ল্যাপটপ", "phone", "ফোন",
            "budget", "compare", "cheapest", "volume", "sound", "ভলিউম", "সাউন্ড",
            "আওয়াজ", "আওয়াজ", "shut down", "shutdown", "restart",
        )
    ):
        return None

    clean = re.sub(r"[,।.!?]+", " ", norm)
    clean = re.sub(r"\s+", " ", clean).strip()
    words = clean.split()
    if not words:
        return None

    scroll_verbs = ("scroll", "scrol", "schrool", "skrol", "স্ক্রল", "page", "পেজ")
    has_scroll_verb = any(v in clean for v in scroll_verbs)
    word_set = set(words)

    if len(words) <= 6 or has_scroll_verb:
        # Top / Bottom absolute jumps
        if any(
            m in clean
            for m in (
                "go to top", "scroll to top", "top e jao", "top e jau", "top of page",
                "একদম উপরে", "একদম শুরুতে", "পেজের শুরুতে", "শুরুতে যাও",
            )
        ):
            return "go_top"
        if any(
            m in clean
            for m in (
                "go to bottom", "scroll to bottom", "bottom e jao", "bottom e jau", "bottom of page",
                "একদম নিচে", "একদম শেষে", "পেজের শেষে", "শেষে যাও",
            )
        ):
            return "go_bottom"

        # Page Up / Page Down jumps
        if any(m in clean for m in ("page up", "pgup", "pg up", "পেজ আপ", "এক পেজ উপরে")):
            return "page_up"
        if any(m in clean for m in ("page down", "pgdn", "pg down", "পেজ ডাউন", "এক পেজ নিচে")):
            return "page_down"

        # Scroll Up / Scroll Down smooth wheel steps
        if any(m in clean for m in ("scroll up", "scrol up", "schrool up", "skrol up", "স্ক্রল আপ")):
            return "scroll_up"
        if any(m in clean for m in ("scroll down", "scrol down", "schrool down", "skrol down", "স্ক্রল ডাউন")):
            return "scroll_down"

        # Avoid hijacking local folder navigation ("উপরে ফোল্ডারে যাও" / "parent folder")
        if word_set & {"folder", "ফোল্ডার", "ফোল্ডারে"}:
            return None

        # Unambiguous Bengali & Banglish directional words (work with prefixes/suffixes like "aktu niche jau")
        if word_set & {"upore", "upor", "upre", "উপরে", "উপর", "উঠো", "utho"}:
            return "scroll_up"
        if word_set & {"niche", "nichhe", "nich", "নিচে", "নিচ", "নামো", "namo"}:
            return "scroll_down"

        # Strict check for English bare "up"/"down" (only standalone or paired with move/go/scroll/polite words)
        allowed_eng_wrappers = {
            "up", "down", "go", "move", "little", "a", "bit", "please", "pls",
            "koro", "kore", "korun", "karo", "করো", "করুন", "যান", "যাও",
            "scroll", "scrol", "schrool", "skrol", "page", "chrome", "edge", "firefox", "youtube", "google",
        }
        if "up" in word_set and word_set.issubset(allowed_eng_wrappers):
            return "scroll_up"
        if "down" in word_set and word_set.issubset(allowed_eng_wrappers):
            return "scroll_down"

        joined = clean.replace(" ", "")
        if any(tok in joined for tok in ("pageup", "পেজআপ")):
            return "page_up"
        if any(tok in joined for tok in ("pagedown", "পেজডাউন")):
            return "page_down"
        if any(tok in joined for tok in ("scrollup", "uporejau", "uporejao", "উপরেযাও")):
            return "scroll_up"
        if any(tok in joined for tok in ("scrolldown", "nichejau", "nichejao", "নিচেযাও")):
            return "scroll_down"

    return None


def is_standalone_command_barge_in(text: str) -> bool:
    """
    Returns True if text is clearly a standalone top-level command (new app,
    channel switch, system query, typing mode) rather than a short plain search query.
    """
    if parse_scroll_command(text) is not None:
        return True
    norm = normalize_digits_lower(text)
    if not norm:
        return False
    if any(t in norm for t in _STANDALONE_UTILITY_TRIGGERS):
        return True
    if any(
        p in norm
        for p in (
            "this pc", "my computer", "দিস পিসি", "file explorer", "ফাইল এক্সপ্লোরার",
            "kon kon window", "কোন কোন উইন্ডো", "ট্যাবে যাও", "উইন্ডোতে যাও",
            "tab e jao", "window e jao", "title onujai", "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী",
        )
    ):
        return True
    if re.search(r"(?:^|\s)[a-z]\s*(?:drive|ড্রাইভ|ড্রাইভে)(?:\s|$)", norm):
        return True
    if re.search(r"(?:folder|ফোল্ডার|ফোল্ডারে|downloads|ডাউনলোডস|desktop|ডেস্কটপ|documents|ডকুমেন্টস)", norm) and any(
        v in norm for v in OPEN_ACTION_VERBS + ("ঢুকো", "ঢোকো", "dhuko", "dhoko")
    ):
        return True
    has_app = any(alias in norm for alias in _STANDALONE_APP_ALIASES)
    has_action = any(
        v in norm
        for v in OPEN_ACTION_VERBS + ("ঢুকো", "ঢোকো", "dhuko", "dhoko", "বন্ধ", "close", "exit", "বের হও", "সার্চ", "search")
    )
    if has_app and has_action:
        return True
    if has_youtube_mention(norm) and norm.strip() in {"youtube", "youtub", "you tube", "ইউটিউব"}:
        return True
    if has_google_mention(norm) and norm.strip() in {"google", "গুগল"}:
        return True
    return False
