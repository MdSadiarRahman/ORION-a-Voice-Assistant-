"""
VoiceMate Interactive Chrome YouTube Workflow Controller.
Manages stateful Chrome/Playwright YouTube sessions:
1. Opening YouTube in Chrome and activating workflow memory
2. Focusing, typing into, clearing, and replacing YouTube's search bar
3. Extracting top search video titles and playing exact videos by title or ordinal
4. In-browser YouTube player shortcut controls (fullscreen, seek, mute, pause, next)
"""
from dataclasses import dataclass, field
import importlib.util
import re
import time
from typing import Any, Dict, List, Optional

from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.media_controller import MediaController
from src.helpers.search_helper import SearchHelper
from src.helpers.workflow_utils import (
    OPEN_ACTION_VERBS,
    has_youtube_mention,
    is_search_prompt_cancellation,
    is_standalone_command_barge_in,
    normalize_digits_lower,
    strip_fillers,
)


@dataclass
class YouTubeWorkflowState:
    """Stateful memory for an active Chrome/YouTube session."""

    active: bool = False
    awaiting_query: bool = False
    browser: str = "chrome"
    last_query: str = ""
    last_search_bar_text: str = ""
    last_results: List[Dict[str, str]] = field(default_factory=list)
    current_video: Optional[Dict[str, str]] = None
    is_playing: bool = False
    last_updated: float = 0.0

    def reset(self) -> None:
        self.active = False
        self.awaiting_query = False
        self.last_query = ""
        self.last_search_bar_text = ""
        self.last_results = []
        self.current_video = None
        self.is_playing = False
        self.last_updated = 0.0


class YouTubeWorkflowManager:
    """Parses and executes self-intelligent multi-step Chrome YouTube workflow commands."""

    _NON_YOUTUBE_GUARD_WORDS = (
        "google", "গুগল", "weather", "আবহাওয়া", "আবহাওয়া", "সময়", "সময়", "তারিখ",
        "চার্জ", "ব্যাটারি", "battery", "দাম", "price", "pdf", "পিডিএফ", ".docx",
        "ডকুমেন্ট", "document", "ফাইল", "file", "অ্যাসাইনমেন্ট", "assignment",
        "টাইপিং মোড", "টাইপ করা শুরু", "typing mode", "start typing",
        "notepad", "নোটপ্যাড", "calculator", "ক্যালকুলেটর", "gmail", "জিমেইল",
        "কল করো", "ফোন করো", "মেসেজ পাঠাও", "sms", "স্ক্রিনশট", "screenshot",
        "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ", "whatsapp", "টেলিগ্রাম", "telegram",
        "ফেসবুক", "facebook", "maps", "ম্যাপ", "drive", "ড্রাইভ",
    )

    def __init__(self, state: Optional[YouTubeWorkflowState] = None):
        self.state = state if isinstance(state, YouTubeWorkflowState) else YouTubeWorkflowState()

    @property
    def is_active(self) -> bool:
        return bool(self.state.active)

    def reset(self) -> None:
        self.state.reset()

    @staticmethod
    def _playwright_available() -> bool:
        try:
            return importlib.util.find_spec("playwright.sync_api") is not None
        except Exception:
            return False

    @classmethod
    def _strip_fillers(cls, text: str, words: List[str]) -> str:
        return strip_fillers(text, words)

    @classmethod
    def parse_command(
        cls,
        raw_text: str,
        is_active: bool = False,
        has_results: bool = False,
        awaiting_query: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Detects interactive YouTube workflow actions and returns a structured dict:
          {"action": str, "query": str, "selector": str, "submit": bool, "control": str}
        Returns None when the utterance belongs to another capability.
        """
        text = (raw_text or "").strip()
        if not text:
            return None

        norm = normalize_digits_lower(text)

        has_yt = has_youtube_mention(norm)
        has_search_bar = any(
            w in norm
            for w in (
                "search bar", "searchbox", "search box", "সার্চ বার", "সার্চবার",
                "সার্চ বক্স", "সার্চবারে",
            )
        )
        has_chrome_or_browser = any(
            w in norm for w in ("chrome", "ক্রোম", "browser", "ব্রাউজার")
        )

        # Avoid hijacking explicit non-YouTube domains or unrelated top-level commands
        if not has_yt:
            if any(gw in norm for gw in cls._NON_YOUTUBE_GUARD_WORDS):
                return None
            if awaiting_query and is_standalone_command_barge_in(text):
                return None

        # 1. Explicit exit/close YouTube workflow
        exit_phrases = (
            "ইউটিউব থেকে বের হও", "ইউটিউব বন্ধ করো", "ইউটিউব ক্লোজ করো",
            "exit youtube", "close youtube", "stop youtube workflow", "youtube bondho",
        )
        if any(p in norm for p in exit_phrases) or (
            is_active and norm in {"বন্ধ করো", "বের হও", "exit workflow"}
        ):
            close_window = any(w in norm for w in ("বন্ধ", "ক্লোজ", "close", "bondho"))
            return {"action": "exit_youtube", "close_window": close_window}

        # 2. Clear and replace search bar: "সার্চ বার মুছে ... লেখো / সার্চ করো"
        if is_active or has_yt:
            replace_match = re.search(
                r"(?:(?:youtube|ইউটিউব(?:ের)?)\s*)?(?:(?:সার্চ\s*বার(?:ের)?|search\s*bar)\s*(?:এর\s*)?)?"
                r"(?:এটা|ওটা|আগের\s*(?:লেখা|সার্চ)|সব)?\s*"
                r"(?:মুছে(?:\s*ফেলে)?|ক্লিয়ার\s*করে|ক্লিয়ার\s*করে|clear\s*(?:করে|kore|and)?|বাদ\s*দিয়ে|সরিয়ে|সরিয়ে)"
                r"\s+(?:(?:type|write|search(?:\s+for)?)\s+)?(.+?)"
                r"(?:\s+(?:লেখো|লিখো|লিখ|সার্চ\s*করো|search\s*করো|search\s*koro|type\s*করো|দাও|করো|likho|koro))?$",
                text,
                flags=re.IGNORECASE,
            )
            if replace_match:
                candidate_q = replace_match.group(1).strip()
                candidate_q = cls._strip_fillers(
                    candidate_q,
                    [
                        "youtube", "ইউটিউব", "ইউটিউবে", "ইউটিউবের", "search bar",
                        "সার্চ বার", "সার্চ বারে", "সার্চবার", "নতুন করে", "আবার",
                        "লেখো", "লিখো", "সার্চ করো", "search করো", "দাও", "করো",
                        "likho", "koro", "type", "write", "search",
                    ],
                )
                # Ensure "মুছে ফেলো" doesn't capture "ফেলো" as query text
                if candidate_q and candidate_q.lower() not in {
                    "ফেলো", "দাও", "সব", "লেখা", "all", "everything", "box", "bar",
                    "search bar", "সার্চ বার",
                }:
                    submit = not any(
                        w in norm
                        for w in ("শুধু লেখো", "শুধু লিখো", "এন্টার দিও না", "don't search", "only type")
                    )
                    return {
                        "action": "replace_search",
                        "query": candidate_q,
                        "submit": submit,
                    }

        # 3. Clear search bar only
        clear_kws = (
            "মুছে ফেলো", "মুছে দাও", "মুছো", "ক্লিয়ার করো", "ক্লিয়ার করো",
            "খালি করো", "clear search bar", "clear the search", "clear youtube search",
            "erase search", "search bar clear", "muche felo", "muche dao",
        )
        if (is_active or has_yt) and (
            any(kw in norm for kw in clear_kws)
            or (
                any(w in norm for w in ("মুছে", "clear", "ক্লিয়ার", "ক্লিয়ার", "খালি", "erase"))
                and any(w in norm for w in ("search", "সার্চ", "বার", "বক্স", "bar", "box", "লেখা", "text"))
            )
        ):
            return {"action": "clear_search"}

        # 4. In-Chrome YouTube player controls while active (check BEFORE play/title selection so "resume playback" etc. never misroute)
        if is_active and not has_search_bar:
            control_map = (
                (("ফুলস্ক্রিন", "বড় স্ক্রিন", "বড় স্ক্রিন", "fullscreen", "full screen"), "fullscreen"),
                (("থিয়েটার", "থিয়েটার", "theater mode", "cinema mode"), "theater"),
                (("ক্যাপশন", "সাবটাইটেল", "captions", "subtitle"), "captions"),
                (("10 সেকেন্ড আগে", "১০ সেকেন্ড আগে", "সামনে যাও", "ফরোয়ার্ড", "ফরোয়ার্ড", "skip forward", "forward", "এগিয়ে দাও", "এগিয়ে দাও"), "seek_forward"),
                (("10 সেকেন্ড পিছে", "১০ সেকেন্ড পিছে", "পিছে যাও", "পেছনে যাও", "রিওয়াইন্ড", "রিওয়াইন্ড", "rewind", "skip back", "পিছিয়ে"), "seek_backward"),
                (("পরের ভিডিও", "নেক্সট ভিডিও", "next video"), "next"),
                (("আগের ভিডিও", "আগের পেজে", "previous video", "go back"), "previous"),
                (("আনমিউট", "unmute", "মিউট", "mute", "সাউন্ড বন্ধ"), "mute"),
                (("পজ", "থামাও", "pause", "আবার চালাও", "resume playback", "resume", "রিজিউম"), "play_pause"),
            )
            for triggers, control_name in control_map:
                if any(t in norm for t in triggers):
                    return {"action": "player_control", "control": control_name}

        # 5. Play by title or ordinal index
        has_title_marker = any(
            w in norm
            for w in (
                "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী", "title অনুযায়ী", "title অনুযায়ী",
                "টাইটেলের", "টাইটেলে", "play video titled", "play by title", "by title",
            )
        )
        has_ordinal_marker = bool(
            re.search(
                r"(?:^|\s|#)(?:[1-9]\s*(?:নম্বর|নাম্বার|নং|st|nd|rd|th|তম)?\s*(?:ভিডিও|টা|টি|video)?|"
                r"(?:প্রথম|দ্বিতীয়|দ্বিতীয়|তৃতীয়|তৃতীয়|চতুর্থ|পঞ্চম|ষষ্ঠ|শেষেরটা|first|second|third|fourth|fifth|prothom|ditiyo|tritiyo))",
                norm,
            )
        )
        has_play_verb = bool(
            re.search(r"\b(?:play|chalao|bajao)\b", norm)
            or any(w in norm for w in ("প্লে", "চালাও", "চালু করো", "বাজাও", "দেখাও"))
        )
        has_video_noun = any(w in norm for w in ("ভিডিও", "ভিডিওটা", "ভিডিওটি", "video", "টাইটেল", "title"))
        is_song_request = any(w in norm for w in ("গান", "সং", "music", "song")) and not has_title_marker and not has_ordinal_marker

        # Explicit title play works anytime; ordinal/video/cached-result play works when active
        if has_title_marker or (is_active and has_ordinal_marker and (has_play_verb or "ওপেন" in norm or len(norm.split()) <= 4)):
            selector = cls._extract_video_selector(text)
            if selector:
                return {"action": "play_by_selection", "selector": selector}

        if is_active and (has_play_verb or ("ওপেন করো" in norm and has_video_noun)) and not has_search_bar and not is_song_request:
            if has_title_marker or has_ordinal_marker or has_video_noun or has_results:
                selector = cls._extract_video_selector(text)
                if selector:
                    return {"action": "play_by_selection", "selector": selector}

        # 6. List fetched search results again
        if (is_active or has_yt) and any(
            p in norm
            for p in (
                "কি কি ভিডিও", "কী কী ভিডিও", "ভিডিও লিস্ট", "টাইটেলগুলো", "লিস্ট দেখাও",
                "রেজাল্ট দেখাও", "show results", "list videos", "what videos",
            )
        ):
            return {"action": "list_results"}

        # 7. Focus/type/search in YouTube Search Bar
        if has_search_bar and (is_active or has_yt):
            submit = not any(
                w in norm
                for w in (
                    "শুধু লেখো", "শুধু লিখো", "শুধু টাইপ", "এন্টার দিও না",
                    "সার্চ করিও না", "don't search", "only type", "without enter",
                )
            )
            extracted_q = cls._extract_search_bar_query(text)
            if extracted_q:
                return {
                    "action": "search_bar_type",
                    "query": extracted_q,
                    "submit": submit,
                }
            if any(w in norm for w in ("যাও", "ক্লিক", "focus", "সিলেক্ট", "select")):
                return {"action": "focus_search_bar"}

        # 8. Active YouTube workflow natural follow-up search or write
        if is_active and any(
            w in norm for w in ("সার্চ", "search", "খুঁজো", "খুঁজুন", "লেখো", "লিখো", "লিখ", "টাইপ", "দেখাও", "likho")
        ):
            # Ignore pure YouTube player controls handled above
            if not any(
                c in norm
                for c in ("ফুলস্ক্রিন", "বড় স্ক্রিন", "fullscreen", "বড় স্ক্রিন", "থিয়েটার", "theater")
            ):
                submit = not any(
                    w in norm
                    for w in ("শুধু লেখো", "শুধু লিখো", "এন্টার দিও না", "don't search", "only type")
                )
                extracted_q = cls._extract_search_bar_query(text)
                if extracted_q:
                    return {
                        "action": "search_bar_type",
                        "query": extracted_q,
                        "submit": submit,
                    }

        # 9. Enter Chrome YouTube workflow explicitly
        open_verbs = OPEN_ACTION_VERBS
        non_open_actions = (
            "সার্চ", "search", "খুঁজো", "খুঁজুন", "প্লে", "play", "চালাও", "বাজাও", "শোনাও", "গান", "song",
        )
        if has_yt and any(v in norm for v in open_verbs) and not any(na in norm for na in non_open_actions):
            leftover = cls._strip_fillers(
                text,
                [
                    "youtube", "youtub", "you tube", "ইউটিউব", "ইউটিউবে", "ইউটিউবের",
                    "chrome", "ক্রোম", "ক্রোমে", "browser", "ব্রাউজার", "ব্রাউজারে", "এ", "এর", "তে",
                    "দিয়ে", "দিয়ে", "গিয়ে", "গিয়ে", "in", "on", "to", "with",
                    "আমারে", "আমাকে", "আমার", "please", "দাও", "করো", "করুন", "app", "অ্যাপ",
                ]
                + list(open_verbs),
            )
            if not leftover or has_chrome_or_browser or len(norm.split()) <= 6:
                return {"action": "open_chrome_youtube"}

        # 10. Active prompt awaiting user's next plain search query after opening YouTube
        if is_active and awaiting_query:
            if is_search_prompt_cancellation(text):
                return {"action": "cancel_awaiting_query"}
            if not (has_chrome_or_browser and any(w in norm for w in ("সার্চ", "search", "খুঁজো", "খুঁজুন"))):
                extracted_q = cls._extract_prompt_query(text)
                if extracted_q:
                    return {
                        "action": "search_bar_type",
                        "query": extracted_q,
                        "submit": True,
                        "from_awaiting_query": True,
                    }

        return None

    @classmethod
    def _extract_prompt_query(cls, raw_text: str) -> str:
        """Cleans conversational framing from a direct search-topic reply without stripping query prepositions."""
        strip_words = [
            "youtube", "youtub", "you tube", "ইউটিউব", "ইউটিউবে", "ইউটিউবের",
            "সার্চ করো", "সার্চ করুন", "সার্চ", "খুঁজে দাও", "খুঁজো", "খুঁজুন",
            "দেখাও", "দাও", "বলো", "আমি", "আমার", "please", "search for", "search",
        ]
        cleaned = cls._strip_fillers(raw_text, strip_words)
        return cleaned or (raw_text or "").strip(" ,.|:-")

    @classmethod
    def _extract_search_bar_query(cls, raw_text: str) -> str:
        text = (raw_text or "").strip()
        # Try targeted capture between search bar marker and trailing verb
        patterns = [
            r"(?:search\s*bar|সার্চ\s*বার|সার্চবার|সার্চ\s*বক্স)\s*(?:এ|তে|এতে|in|on|a|e)?\s+(.+)$",
            r"(?:youtube|youtub|ইউটিউব(?:ে|ের)?)\s+(?:খুলে\s+)?(?:search|সার্চ)\s*(?:করো|করুন)?\s+(.+)$",
        ]
        candidate = text
        for pat in patterns:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if m:
                candidate = m.group(1).strip()
                break

        strip_words = [
            "youtube", "youtub", "you tube", "ইউটিউব", "ইউটিউবে", "ইউটিউবের", "chrome", "ক্রোম", "ক্রোমে",
            "browser", "ব্রাউজার", "ব্রাউজারে", "search bar", "searchbox", "search box",
            "সার্চ বার", "সার্চ বারে", "সার্চবার", "সার্চ বক্স", "সার্চ", "search",
            "লেখো", "লিখো", "লিখ", "টাইপ", "type", "write", "enter", "খুঁজো", "খুঁজুন",
            "দেখাও", "নতুন করে", "করে", "দাও", "করো", "করুন", "খুলে", "khulo", "kholo", "যাও",
            "এন্টার দিও না", "শুধু", "likho", "koro", "a", "e", "এ", "তে", "এর", "ইন", "in", "for", "on",
        ]
        return cls._strip_fillers(candidate, strip_words)

    @classmethod
    def _extract_video_selector(cls, raw_text: str) -> str:
        text = (raw_text or "").strip()
        strip_words = [
            "youtube", "ইউটিউব", "ইউটিউবে", "ইউটিউবের", "ক্রোম", "chrome",
            "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী", "title অনুযায়ী", "title অনুযায়ী",
            "যে ভিডিওর টাইটেলে", "যে ভিডিওর", "টাইটেলের", "টাইটেলে", "টাইটেল", "title",
            "ভিডিওটা", "ভিডিওটি", "ভিডিও", "video", "অনুযায়ী", "অনুযায়ী",
            "প্লে করো", "প্লে করুন", "প্লে", "play", "titled", "by title",
            "চালাও", "চালু করো", "বাজাও", "দেখাও", "ওপেন করো", "ওটা", "এটা",
            "করো", "দাও", "আছে", "থেকে",
        ]
        return cls._strip_fillers(text, strip_words)

    def _ensure_chrome_youtube_open(self) -> bool:
        """Marks YouTube session active and opens YouTube in Chrome if not yet active."""
        self.state.last_updated = time.time()
        if not self.state.active:
            opened = SearchHelper.open_youtube_in_chrome("https://www.youtube.com")
            self.state.active = True
            self.state.browser = "chrome"
            return opened
        return True

    def format_results_summary(self, query: str, videos: List[Dict[str, str]]) -> str:
        """Formats top YouTube video titles for voice & GUI chat clarity."""
        if not videos:
            return (
                f"ইউটিউব সার্চ বারে '{query}' লিখে সার্চ করা হয়েছে, "
                "তবে এই মুহূর্তে আলাদা ভিডিও টাইটেল তালিকা আনা যায়নি।"
            )
        lines = [
            f"ইউটিউবে '{query}' সার্চ করা হয়েছে। পাওয়া ভিডিও টাইটেলগুলো:",
        ]
        for item in videos[:5]:
            idx = item.get("index", "")
            title = item.get("title", "")
            channel = f" — {item['channel']}" if item.get("channel") else ""
            lines.append(f"{idx}. {title}{channel}")
        lines.append("কোন টাইটেল বা নম্বর অনুযায়ী ভিডিও প্লে করবো বলুন (অথবা 'মুছে ফেলো' বলুন)।")
        return "\n".join(lines)

    def execute_command(
        self, raw_text: str, is_active: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Parses and runs the matching Chrome/Playwright YouTube workflow step.
        Returns dict {"handled": True, "action": str, "reply": str, ...} or None.
        """
        effective_active = self.state.active if is_active is None else is_active
        parsed = self.parse_command(
            raw_text,
            is_active=effective_active,
            has_results=bool(self.state.last_results),
            awaiting_query=bool(effective_active and self.state.awaiting_query),
        )
        if not parsed:
            if self.state.awaiting_query:
                self.state.awaiting_query = False
            return None

        action = parsed["action"]
        self.state.last_updated = time.time()
        if action not in {"open_chrome_youtube", "focus_search_bar", "clear_search"}:
            self.state.awaiting_query = False

        if action == "open_chrome_youtube":
            self.state.reset()
            opened = SearchHelper.open_youtube_in_chrome("https://www.youtube.com")
            self.state.browser = "chrome"
            self.state.last_updated = time.time()
            if not opened:
                return {
                    "handled": True,
                    "action": action,
                    "success": False,
                    "reply": "ক্রোম ব্রাউজারে ইউটিউব খোলা যায়নি।",
                }
            self.state.active = True
            self.state.awaiting_query = True
            return {
                "handled": True,
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": "ক্রোম ব্রাউজারে ইউটিউব খোলা হয়েছে। আপনি ইউটিউবে কী সার্চ করতে চান?",
            }

        if action == "cancel_awaiting_query":
            return {
                "handled": True,
                "action": action,
                "success": True,
                "reply": "ঠিক আছে, ইউটিউব সার্চ বাতিল করা হয়েছে। বলুন এখন কী করতে পারি?",
            }

        if action == "focus_search_bar":
            self._ensure_chrome_youtube_open()
            self.state.awaiting_query = True
            DesktopAutomationHelper.focus_youtube_search_bar()
            return {
                "handled": True,
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": "ইউটিউবের সার্চ বার ফোকাস করা হয়েছে। কী লিখবো বা সার্চ করবো বলুন?",
            }

        if action == "clear_search":
            self._ensure_chrome_youtube_open()
            self.state.awaiting_query = True
            DesktopAutomationHelper.clear_youtube_search_bar()
            if self._playwright_available():
                from src.playwright_agent.playwright_controller import PlaywrightController

                if PlaywrightController._music_worker is not None and PlaywrightController._music_worker.is_alive():
                    PlaywrightController.clear_youtube_search_bar()
            self.state.last_search_bar_text = ""
            return {
                "handled": True,
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": "ইউটিউবের সার্চ বারের লেখা মুছে ফেলা হয়েছে। নতুন কী সার্চ করবো বলুন?",
            }

        if action in ("search_bar_type", "replace_search"):
            query = parsed["query"]
            submit = bool(parsed.get("submit", True))
            from_awaiting_query = bool(parsed.get("from_awaiting_query", False))
            clear_first = True

            was_active = self.state.active
            self.state.active = True
            self.state.browser = "chrome"
            self.state.last_search_bar_text = query

            # For explicit search-bar edits type into active Chrome YouTube search bar;
            # for direct prompt replies open the exact YouTube search URL cleanly to avoid tab bleed.
            typed_in_chrome = False
            if was_active and (not from_awaiting_query or not submit):
                typed_in_chrome = DesktopAutomationHelper.type_in_youtube_search_bar(
                    query, clear_first=clear_first, submit=submit
                )

            if not submit:
                if not typed_in_chrome:
                    SearchHelper.open_youtube_in_chrome("https://www.youtube.com")
                    time.sleep(0.4)
                    DesktopAutomationHelper.type_in_youtube_search_bar(
                        query, clear_first=True, submit=False
                    )
                return {
                    "handled": True,
                    "action": action,
                    "success": True,
                    "query": query,
                    "reply": f"ইউটিউবের সার্চ বারে '{query}' লেখা হয়েছে। সার্চ করতে চাইলে 'সার্চ করো' অথবা মুছতে 'মুছে ফেলো' বলুন।",
                }

            # If Chrome window wasn't focused/open yet, open results directly in Chrome so the user sees them
            if not typed_in_chrome:
                SearchHelper.search_in_youtube(query)

            # Sync Playwright persistent worker if active
            if self._playwright_available():
                from src.playwright_agent.playwright_controller import PlaywrightController

                if PlaywrightController._music_worker is not None and PlaywrightController._music_worker.is_alive():
                    pw_res = PlaywrightController.search_youtube_and_list(query, clear_first=clear_first, limit=5)
                    if pw_res.get("results"):
                        self.state.last_query = query
                        self.state.last_results = pw_res["results"]
                        return {
                            "handled": True,
                            "action": action,
                            "success": True,
                            "query": query,
                            "results": pw_res["results"],
                            "reply": self.format_results_summary(query, pw_res["results"]),
                        }

            videos = SearchHelper.search_youtube_videos(query, limit=5)
            self.state.last_query = query
            if videos:
                self.state.last_results = videos
            return {
                "handled": True,
                "action": action,
                "success": True,
                "query": query,
                "results": videos,
                "reply": self.format_results_summary(query, videos),
            }

        if action == "list_results":
            if not self.state.last_results and self.state.last_query:
                self.state.last_results = SearchHelper.search_youtube_videos(
                    self.state.last_query, limit=5
                )
            if not self.state.last_results:
                return {
                    "handled": True,
                    "action": action,
                    "success": False,
                    "reply": "এখনও কোনো ভিডিও সার্চ রেজাল্ট নেই। আগে সার্চ বারে কিছু সার্চ করতে বলুন।",
                }
            return {
                "handled": True,
                "action": action,
                "success": True,
                "results": self.state.last_results,
                "reply": self.format_results_summary(
                    self.state.last_query or "YouTube", self.state.last_results
                ),
            }

        if action == "play_by_selection":
            selector = parsed["selector"]
            self.state.active = True
            self.state.browser = "chrome"

            if not self.state.last_results and self.state.last_query:
                self.state.last_results = SearchHelper.search_youtube_videos(
                    self.state.last_query, limit=5
                )

            selected = SearchHelper.select_youtube_video(self.state.last_results, selector)
            if not selected:
                # Intelligent fallback: search YouTube directly for the requested video title
                fresh_results = SearchHelper.search_youtube_videos(selector, limit=5)
                if fresh_results:
                    self.state.last_query = selector
                    self.state.last_results = fresh_results
                    selected = (
                        SearchHelper.select_youtube_video(fresh_results, selector)
                        or fresh_results[0]
                    )

            if not selected:
                return {
                    "handled": True,
                    "action": action,
                    "success": False,
                    "reply": f"দুঃখিত, '{selector}' টাইটেল অনুযায়ী কোনো ইউটিউব ভিডিও খুঁজে পাওয়া যায়নি।",
                }

            watch_url = selected["url"]
            title = selected["title"]
            opened = SearchHelper.open_youtube_in_chrome(watch_url)
            if not opened:
                return {
                    "handled": True,
                    "action": action,
                    "success": False,
                    "reply": f"ক্রোম ব্রাউজার '{title}' ভিডিওটি খুলতে পারেনি।",
                }

            self.state.current_video = selected
            self.state.is_playing = True
            MediaController._current_title = title
            MediaController._current_url = watch_url
            return {
                "handled": True,
                "action": action,
                "success": True,
                "video": selected,
                "reply": f"টাইটেল অনুযায়ী '{title}' ভিডিওটি ক্রোম ব্রাউজারে প্লে করা হচ্ছে।",
            }

        if action == "player_control":
            control = parsed["control"]
            sent = DesktopAutomationHelper.youtube_player_shortcut(control)
            control_replies = {
                "fullscreen": "ইউটিউব ভিডিও ফুলস্ক্রিন/নরমাল স্ক্রিন করা হয়েছে।",
                "theater": "থিয়েটার মোড পরিবর্তন করা হয়েছে।",
                "captions": "সাবটাইটেল/ক্যাপশন টগল করা হয়েছে।",
                "mute": "ইউটিউব প্লেয়ারের সাউন্ড মিউট/আনমিউট করা হয়েছে।",
                "play_pause": "ভিডিও প্লে/পজ করা হয়েছে।",
                "seek_forward": "ভিডিও ১০ সেকেন্ড সামনে নেওয়া হয়েছে।",
                "seek_backward": "ভিডিও ১০ সেকেন্ড পেছনে নেওয়া হয়েছে।",
                "next": "পরের ভিডিওতে যাওয়া হয়েছে।",
                "previous": "আগের ভিডিও/পেজে ফিরে যাওয়া হয়েছে।",
            }
            if control == "play_pause":
                self.state.is_playing = not self.state.is_playing
            return {
                "handled": True,
                "action": action,
                "success": sent,
                "reply": control_replies.get(control, "ইউটিউব কন্ট্রোল প্রয়োগ করা হয়েছে।")
                if sent
                else "ক্রোম ইউটিউব উইন্ডোটি ফোকাস পাওয়া যায়নি।",
            }

        if action == "exit_youtube":
            self.state.reset()
            if parsed.get("close_window"):
                DesktopAutomationHelper.close_current_app()
            return {
                "handled": True,
                "action": action,
                "success": True,
                "reply": "ইউটিউব ওয়ার্কফ্লো থেকে বের হওয়া হয়েছে।",
            }

        return None
