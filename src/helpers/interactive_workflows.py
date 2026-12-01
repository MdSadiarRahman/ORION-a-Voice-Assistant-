"""
VoiceMate Systematic Interactive Workflows (DSM Architecture).
Provides stateful multi-turn sessions with slot-filling, search-bar editing,
disambiguation, result ranking, and safety confirmation gates for:
- Google Search (Chrome)
- WhatsApp (Desktop & Web)
- Telegram (Desktop, Web & tg:// deep links)
Coordinated alongside YouTubeWorkflowManager through FeatureWorkflowHub.
"""
from dataclasses import dataclass, field
import re
import time
from typing import Any, Dict, List, Optional
import webbrowser

from src.helpers.app_helper import AppHelper
from src.helpers.contact_helper import ContactHelper
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.search_helper import SearchHelper
from src.helpers.sms_helper import SmsHelper
from src.helpers.web_research_helper import WebResearchHelper
from src.helpers.workflow_utils import (
    OPEN_ACTION_VERBS,
    extract_ordinal_index,
    has_gmail_mention,
    has_google_mention,
    has_youtube_mention,
    is_affirmative,
    is_assistant_status_echo,
    is_negative,
    normalize_digits_lower,
    select_ranked_item,
    strip_fillers,
)
from src.helpers.gmail_workflow import GmailWorkflow
from src.helpers.youtube_workflow import YouTubeWorkflowManager
from src.helpers.dynamic_workspace_workflow import DynamicNavigationHelper, DynamicWorkspaceWorkflow


_GLOBAL_BARGE_IN_GUARDS = (
    "সময় কত", "সময় কত", "তারিখ কত", "চার্জ কত", "ব্যাটারি", "battery",
    "আবহাওয়া", "আবহাওয়া", "weather", "দাম কত", "price", "pdf", "পিডিএফ", ".docx",
    "ফাইল খুঁজে", "ডকুমেন্ট", "অ্যাসাইনমেন্ট", "assignment",
    "টাইপিং মোড", "টাইপ করা শুরু", "typing mode", "start typing",
    "নোটপ্যাড", "notepad", "ক্যালকুলেটর", "calculator", "gmail", "জিমেইল",
    "কল করো", "ফোন করো", "স্ক্রিনশট", "screenshot",
)


# ─────────────────────────────────────────────────────────────────────────────
# 1. Google Search Chrome Interactive Workflow
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class GoogleWorkflowState:
    active: bool = False
    last_query: str = ""
    last_search_bar_text: str = ""
    last_results: List[Dict[str, str]] = field(default_factory=list)
    current_result: Optional[Dict[str, str]] = None
    last_updated: float = 0.0

    def reset(self) -> None:
        self.active = False
        self.last_query = ""
        self.last_search_bar_text = ""
        self.last_results = []
        self.current_result = None
        self.last_updated = 0.0


class GoogleSearchWorkflow:
    """Stateful Chrome Google Search workflow (type, clear, replace, rank, open, summarize)."""

    def __init__(self, state: Optional[GoogleWorkflowState] = None):
        self.state = state if state is not None else GoogleWorkflowState()

    @property
    def is_active(self) -> bool:
        return bool(self.state.active)

    def reset(self) -> None:
        self.state.reset()

    @classmethod
    def parse_command(
        cls,
        raw_text: str,
        is_active: bool = False,
        has_results: bool = False,
    ) -> Optional[Dict[str, Any]]:
        text = (raw_text or "").strip()
        if not text:
            return None

        norm = normalize_digits_lower(text)

        # Keep Gmail/Drive/Maps/YouTube/WhatsApp/Telegram separate from Google Search workflow
        if any(
            w in norm
            for w in (
                "gmail", "জিমেইল", "google mail", "maps", "ম্যাপ", "drive", "ড্রাইভ",
                "whatsapp", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ", "telegram", "টেলিগ্রাম",
            )
        ):
            return None
        has_google = has_google_mention(norm)
        if not has_google and has_youtube_mention(norm):
            return None
        if not has_google and any(g in norm for g in _GLOBAL_BARGE_IN_GUARDS):
            return None
        has_search_bar = any(
            w in norm for w in ("search bar", "search box", "সার্চ বার", "সার্চবার", "সার্চ বক্স", "সার্চবারে")
        )
        has_chrome_or_browser = any(w in norm for w in ("chrome", "ক্রোম", "browser", "ব্রাউজার"))

        # 1. Exit Google workflow
        if any(
            p in norm
            for p in ("গুগল থেকে বের হও", "গুগল বন্ধ করো", "exit google", "close google", "google bondho")
        ):
            return {"action": "exit_google", "close_window": any(w in norm for w in ("বন্ধ", "close", "bondho"))}

        # 2. Clear and replace Google search bar
        if is_active or has_google or (has_search_bar and "youtube" not in norm and "ইউটিউব" not in norm):
            replace_match = re.search(
                r"(?:(?:google|গুগল(?:ের)?)\s*)?(?:(?:সার্চ\s*বার(?:ের)?|search\s*bar)\s*(?:এর\s*)?)?"
                r"(?:এটা|ওটা|আগের\s*(?:লেখা|সার্চ)|সব)?\s*"
                r"(?:মুছে(?:\s*ফেলে)?|ক্লিয়ার\s*করে|ক্লিয়ার\s*করে|clear\s*(?:করে|kore|and)?|বাদ\s*দিয়ে|সরিয়ে|সরিয়ে)"
                r"\s+(?:(?:type|write|search(?:\s+for)?)\s+)?(.+?)"
                r"(?:\s+(?:লেখো|লিখো|লিখ|সার্চ\s*করো|search\s*করো|search\s*koro|type\s*করো|দাও|করো|likho|koro))?$",
                text,
                flags=re.IGNORECASE,
            )
            if replace_match:
                candidate = strip_fillers(
                    replace_match.group(1),
                    [
                        "google", "গুগল", "গুগলে", "গুগলের", "search bar", "সার্চ বার",
                        "সার্চ বারে", "নতুন করে", "আবার", "লেখো", "লিখো", "সার্চ করো",
                        "search করো", "দাও", "করো", "likho", "koro", "type", "write", "search",
                    ],
                )
                if candidate and candidate.lower() not in {"ফেলো", "দাও", "সব", "লেখা", "all", "bar", "সার্চ বার"}:
                    submit = not any(w in norm for w in ("শুধু লেখো", "এন্টার দিও না", "don't search", "only type"))
                    return {"action": "replace_search", "query": candidate, "submit": submit}

        # 3. Clear Google search bar
        clear_kws = (
            "মুছে ফেলো", "মুছে দাও", "মুছো", "ক্লিয়ার করো", "ক্লিয়ার করো",
            "clear search bar", "clear google search", "clear search", "muche felo",
        )
        if (is_active or has_google) and (
            any(k in norm for k in clear_kws)
            or (
                any(w in norm for w in ("মুছে", "clear", "ক্লিয়ার", "ক্লিয়ার", "খালি"))
                and any(w in norm for w in ("search", "সার্চ", "বার", "বক্স", "bar", "box"))
            )
        ):
            return {"action": "clear_search"}

        # 4. In-page Find / Browser Navigation while active
        if is_active:
            find_match = re.search(
                r"(?:পেজ(?:ের)?\s*(?:ভেতর(?:ে)?|মধ্যে)|পৃষ্ঠা(?:র)?\s*(?:ভেতর(?:ে)?|মধ্যে)|in\s*page|find\s+in\s+page)\s*(.+)$",
                text,
                flags=re.IGNORECASE,
            )
            if find_match:
                ft = strip_fillers(find_match.group(1), ["খুঁজো", "খুঁজুন", "সার্চ", "করো", "find", "search"])
                if ft:
                    return {"action": "page_find", "query": ft}

            for triggers, nav_act in (
                (("আগের পেজ", "পিছনে যাও", "back", "go back"), "back"),
                (("পরের পেজ", "সামনে যাও", "forward"), "forward"),
                (("রিফ্রেশ", "রিলোড", "refresh", "reload"), "refresh"),
                (("নতুন ট্যাব", "new tab"), "new_tab"),
            ):
                if any(t in norm for t in triggers):
                    return {"action": "page_control", "control": nav_act}

        # 5. Summarize result(s)
        if (is_active or has_google) and any(
            w in norm for w in ("সারাংশ", "বিস্তারিত", "summarize", "summary", "ডিটেইলস", "পড়ে বলো", "পড়ে বলো")
        ):
            return {"action": "summarize_result", "selector": text}

        # 6. List cached results
        if (is_active or has_google) and any(
            p in norm for p in ("কি কি রেজাল্ট", "কী কী রেজাল্ট", "রেজাল্টগুলো", "লিস্ট দেখাও", "show results", "list results")
        ):
            return {"action": "list_results"}

        # 7. Open result by title or ordinal
        has_result_noun = any(w in norm for w in ("রেজাল্ট", "লিংক", "ওয়েবসাইট", "ওয়েবসাইট", "সাইট", "পেজ", "result", "link", "website", "site", "টাইটেল", "title"))
        has_open_action = bool(re.search(r"\b(?:open|click|visit)\b", norm)) or any(
            w in norm for w in ("খোলো", "খুলো", "ওপেন", "দেখাও", "যাও")
        )
        has_ordinal = bool(
            re.search(
                r"(?:^|\s|#)(?:[1-9]\s*(?:নম্বর|নাম্বার|নং|st|nd|rd|th|তম)?\s*(?:রেজাল্ট|লিংক|সাইট|টা|টি|result|link)?|"
                r"(?:প্রথম|দ্বিতীয়|দ্বিতীয়|তৃতীয়|তৃতীয়|চতুর্থ|পঞ্চম|শেষেরটা|first|second|third|fourth|fifth))",
                norm,
            )
        )
        if (is_active or has_google) and (has_result_noun or (is_active and has_ordinal)) and (has_open_action or has_ordinal):
            sel = strip_fillers(
                text,
                [
                    "google", "গুগল", "গুগলে", "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী", "title অনুযায়ী",
                    "রেজাল্টটা", "রেজাল্টটি", "রেজাল্ট", "লিংকটা", "লিংকটি", "লিংক", "ওয়েবসাইটটা",
                    "ওয়েবসাইটটা", "ওয়েবসাইট", "ওয়েবসাইট", "সাইটটা", "সাইট", "ওপেন করো", "ওপেন",
                    "খোলো", "খুলো", "দেখাও", "যাও", "open", "click", "visit", "করো", "দাও",
                ],
            )
            if sel:
                return {"action": "open_result", "selector": sel}

        # 8. Write / search in Google search bar (explicit search-bar marker OR active search)
        if (has_google and has_search_bar) or (
            is_active and any(w in norm for w in ("search bar", "সার্চ বার", "সার্চবার", "সার্চ", "search", "লেখো", "লিখো", "খুঁজো", "দেখাও"))
        ):
            submit = not any(w in norm for w in ("শুধু লেখো", "শুধু লিখো", "এন্টার দিও না", "don't search", "only type"))
            m = re.search(r"(?:search\s*bar|সার্চ\s*বার|সার্চবার)\s*(?:এ|তে|in|on|e)?\s+(.+)$", text, flags=re.IGNORECASE)
            cand = m.group(1) if m else text
            query = strip_fillers(
                cand,
                [
                    "google", "গুগল", "গুগলে", "গুগলের", "chrome", "ক্রোম", "ক্রোমে", "browser",
                    "ব্রাউজার", "ব্রাউজারে", "search bar", "সার্চ বার", "সার্চ বারে", "সার্চবার",
                    "সার্চ", "search", "লেখো", "লিখো", "লিখ", "টাইপ", "type", "write", "খুঁজো",
                    "খুঁজুন", "দেখাও", "করে", "দাও", "করো", "করুন", "খুলে", "যাও", "শুধু",
                    "এন্টার দিও না", "likho", "koro", "a", "e", "এ", "তে", "এর", "in", "on", "for",
                ],
            )
            if query:
                return {"action": "search_bar_type", "query": query, "submit": submit}
            if has_search_bar and any(w in norm for w in ("যাও", "ক্লিক", "focus")):
                return {"action": "focus_search_bar"}

        # 9. Enter Chrome Google workflow explicitly
        open_verbs = OPEN_ACTION_VERBS
        if has_google and any(v in norm for v in open_verbs) and not any(s in norm for s in ("সার্চ", "search", "খুঁজো")):
            leftover = strip_fillers(
                text,
                [
                    "google", "গুগল", "গুগলে", "chrome", "ক্রোম", "ক্রোমে", "browser",
                    "ব্রাউজার", "ব্রাউজারে", "এ", "তে", "দিয়ে", "দিয়ে", "গিয়ে", "গিয়ে",
                    "in", "on", "to", "আমাকে", "আমার", "দাও", "করো", "করুন", "app", "অ্যাপ",
                ] + list(open_verbs),
            )
            if not leftover or has_chrome_or_browser or len(norm.split()) <= 5:
                return {"action": "open_google"}

        return None

    def format_results_summary(self, query: str, snippets: List[Dict[str, str]]) -> str:
        if not snippets:
            return f"গুগলে '{query}' সার্চ করা হয়েছে।"
        lines = [f"গুগলে '{query}' সার্চ করা হয়েছে। শীর্ষ রেজাল্টগুলো:"]
        for i, item in enumerate(snippets[:5], start=1):
            item["index"] = str(i)
            title = item.get("title", "")
            snippet = (item.get("snippet") or "")[:95]
            lines.append(f"{i}. {title}" + (f" — {snippet}..." if snippet else ""))
        lines.append("কোন নম্বর বা টাইটেলের রেজাল্ট খুলবো (অথবা 'সারাংশ বলো' / 'মুছে ফেলো' বলুন)?")
        return "\n".join(lines)

    def execute_command(
        self, raw_text: str, is_active: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        effective_active = self.state.active if is_active is None else is_active
        parsed = self.parse_command(raw_text, is_active=effective_active, has_results=bool(self.state.last_results))
        if not parsed:
            return None

        action = parsed["action"]
        self.state.last_updated = time.time()

        if action == "open_google":
            self.state.reset()
            opened = bool(webbrowser.open("https://www.google.com"))
            self.state.active = opened
            self.state.last_updated = time.time()
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": opened,
                "reply": (
                    "ক্রোম ব্রাউজারে গুগল খোলা হয়েছে। এখন বলতে পারেন: 'সার্চ বারে ... লেখো', "
                    "'মুছে ফেলো', অথবা রেজাল্টের নম্বর/টাইটেল বলে ওয়েবসাইট খুলতে পারেন।"
                    if opened
                    else "ক্রোম ব্রাউজার গুগল খুলতে পারেনি।"
                ),
            }

        if action == "focus_search_bar":
            if not self.state.active:
                webbrowser.open("https://www.google.com")
                self.state.active = True
            DesktopAutomationHelper.focus_google_search_bar()
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": True,
                "reply": "গুগলের সার্চ বার ফোকাস করা হয়েছে। কী সার্চ করবো বলুন?",
            }

        if action == "clear_search":
            if not self.state.active:
                webbrowser.open("https://www.google.com")
                self.state.active = True
            DesktopAutomationHelper.clear_google_search_bar()
            self.state.last_search_bar_text = ""
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": True,
                "reply": "গুগলের সার্চ বারের লেখা মুছে ফেলা হয়েছে। নতুন কী খুঁজবো বলুন?",
            }

        if action in ("search_bar_type", "replace_search"):
            query = parsed["query"]
            submit = bool(parsed.get("submit", True))
            was_active = self.state.active
            self.state.active = True
            self.state.last_search_bar_text = query

            typed = False
            if was_active:
                typed = DesktopAutomationHelper.type_in_google_search_bar(
                    query, clear_first=True, submit=submit
                )

            if not submit:
                if not typed:
                    webbrowser.open("https://www.google.com")
                    time.sleep(0.4)
                    DesktopAutomationHelper.type_in_google_search_bar(query, clear_first=True, submit=False)
                return {
                    "handled": True,
                    "channel": "google",
                    "action": action,
                    "success": True,
                    "query": query,
                    "reply": f"গুগল সার্চ বারে '{query}' লেখা হয়েছে। সার্চ করতে 'সার্চ করো' অথবা মুছতে 'মুছে ফেলো' বলুন।",
                }

            if not typed:
                SearchHelper.search_in_google(query)

            snippets = WebResearchHelper.fetch_web_snippets(query, max_results=5)
            for idx, item in enumerate(snippets, start=1):
                item["index"] = str(idx)
            self.state.last_query = query
            if snippets:
                self.state.last_results = snippets
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": True,
                "query": query,
                "results": snippets,
                "reply": self.format_results_summary(query, snippets),
            }

        if action == "list_results":
            if not self.state.last_results and self.state.last_query:
                self.state.last_results = WebResearchHelper.fetch_web_snippets(self.state.last_query, max_results=5)
            if not self.state.last_results:
                return {
                    "handled": True,
                    "channel": "google",
                    "action": action,
                    "success": False,
                    "reply": "এখনও কোনো গুগল সার্চ রেজাল্ট তালিকা নেই। আগে কিছু সার্চ করুন।",
                }
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": True,
                "results": self.state.last_results,
                "reply": self.format_results_summary(self.state.last_query or "Google", self.state.last_results),
            }

        if action == "open_result":
            selector = parsed["selector"]
            if not self.state.last_results and self.state.last_query:
                self.state.last_results = WebResearchHelper.fetch_web_snippets(self.state.last_query, max_results=5)
            chosen = select_ranked_item(self.state.last_results, selector, label_keys=("title", "snippet"))
            if not chosen:
                fresh = WebResearchHelper.fetch_web_snippets(selector, max_results=5)
                if fresh:
                    for idx, item in enumerate(fresh, start=1):
                        item["index"] = str(idx)
                    self.state.last_query = selector
                    self.state.last_results = fresh
                    chosen = select_ranked_item(fresh, selector, label_keys=("title", "snippet")) or fresh[0]
            if not chosen or not chosen.get("url"):
                return {
                    "handled": True,
                    "channel": "google",
                    "action": action,
                    "success": False,
                    "reply": f"দুঃখিত, '{selector}' অনুযায়ী কোনো গুগল রেজাল্ট পাওয়া যায়নি।",
                }
            opened = bool(webbrowser.open(chosen["url"]))
            self.state.current_result = chosen
            self.state.active = True
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": opened,
                "result": chosen,
                "reply": f"'{chosen['title']}' ওয়েবসাইটটি ক্রোম ব্রাউজারে খোলা হয়েছে।"
                if opened
                else "ব্রাউজার লিংকটি খুলতে পারেনি।",
            }

        if action == "summarize_result":
            sel = parsed.get("selector", "")
            chosen = select_ranked_item(self.state.last_results, sel, label_keys=("title",)) if self.state.last_results else None
            if chosen:
                return {
                    "handled": True,
                    "channel": "google",
                    "action": action,
                    "success": True,
                    "reply": f"{chosen['title']}: {chosen.get('snippet', '')}",
                }
            q = self.state.last_query or sel
            ans = WebResearchHelper.search_and_answer(q) if q else "আগে কিছু গুগলে সার্চ করুন।"
            return {"handled": True, "channel": "google", "action": action, "success": True, "reply": ans}

        if action == "page_find":
            ok = DesktopAutomationHelper.chrome_page_action("find_in_page", find_text=parsed["query"])
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": ok,
                "reply": f"ওয়েবপেজের ভেতরে '{parsed['query']}' খোঁজা হচ্ছে।"
                if ok
                else "ক্রোম উইন্ডো ফোকাস পাওয়া যায়নি।",
            }

        if action == "page_control":
            ctrl = parsed["control"]
            ok = DesktopAutomationHelper.chrome_page_action(ctrl)
            msgs = {
                "back": "আগের পেজে ফিরে যাওয়া হয়েছে।",
                "forward": "পরের পেজে যাওয়া হয়েছে।",
                "refresh": "পেজটি রিফ্রেশ করা হয়েছে।",
                "new_tab": "নতুন ক্রোম ট্যাব খোলা হয়েছে।",
            }
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": ok,
                "reply": msgs.get(ctrl, "ব্রাউজার অ্যাকশন সম্পন্ন হয়েছে。") if ok else "ক্রোম উইন্ডো ফোকাস পাওয়া যায়নি।",
            }

        if action == "exit_google":
            self.state.active = False
            if parsed.get("close_window"):
                DesktopAutomationHelper.close_current_app()
            return {
                "handled": True,
                "channel": "google",
                "action": action,
                "success": True,
                "reply": "গুগল সার্চ ওয়ার্কফ্লো থেকে বের হওয়া হয়েছে।",
            }

        return None


# ─────────────────────────────────────────────────────────────────────────────
# 2. WhatsApp & Telegram Systematic Messaging Workflow (DSM Parameterized)
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class MessagingWorkflowState:
    channel: str  # "whatsapp" | "telegram"
    active: bool = False
    awaiting_slot: str = ""  # "", "disambiguation", "recipient", "message", "confirm_send", "ambiguous_send"
    search_query: str = ""
    recipient_name: str = ""
    recipient_phone: str = ""
    recipient_username: str = ""
    disambiguation_candidates: List[Dict[str, str]] = field(default_factory=list)
    draft_message: str = ""
    pending_content_candidate: str = ""
    last_updated: float = 0.0

    def reset(self) -> None:
        self.active = False
        self.awaiting_slot = ""
        self.search_query = ""
        self.recipient_name = ""
        self.recipient_phone = ""
        self.recipient_username = ""
        self.disambiguation_candidates = []
        self.draft_message = ""
        self.pending_content_candidate = ""
        self.last_updated = 0.0


class MessagingWorkflow:
    """
    Systematic multi-turn interactive workflow for WhatsApp and Telegram:
    - Channel launch & contact/chat search bar control (Ctrl+F / Esc -> Ctrl+F)
    - Contact resolution & numbered disambiguation
    - Guided slot-filling (recipient -> message -> draft preview & safety confirmation)
    - Draft editing (clear, replace, append) & native/web dispatch
    """

    _CHANNEL_META = {
        "whatsapp": {
            "bn": "হোয়াটসঅ্যাপ",
            "aliases": ("whatsapp", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ"),
            "app_target": "whatsapp",
        },
        "telegram": {
            "bn": "টেলিগ্রাম",
            "aliases": ("telegram", "টেলিগ্রাম"),
            "app_target": "telegram",
        },
    }

    def __init__(self, channel: str):
        if channel not in self._CHANNEL_META:
            raise ValueError(f"Unsupported messaging channel: {channel}")
        self.channel = channel
        self.state = MessagingWorkflowState(channel=channel)

    @property
    def is_active(self) -> bool:
        return bool(self.state.active)

    @property
    def bn_name(self) -> str:
        return self._CHANNEL_META[self.channel]["bn"]

    def reset(self) -> None:
        self.state.reset()

    def _mentions_self_channel(self, norm: str) -> bool:
        return any(a in norm for a in self._CHANNEL_META[self.channel]["aliases"])

    def _mentions_other_channel(self, norm: str) -> bool:
        for ch, meta in self._CHANNEL_META.items():
            if ch != self.channel and any(a in norm for a in meta["aliases"]):
                return True
        return has_youtube_mention(norm) or has_google_mention(norm) or has_gmail_mention(norm)

    def parse_command(
        self, raw_text: str, is_active: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        text = (raw_text or "").strip()
        if not text:
            return None

        active = self.state.active if is_active is None else is_active
        norm = normalize_digits_lower(text)

        # Preserve Playwright explicit test route: "হোয়াটসঅ্যাপ ওয়েব ওপেন করো"
        if self.channel == "whatsapp" and ("হোয়াটসঅ্যাপ ওয়েব" in norm or "হোয়াটসঅ্যাপ ওয়েব" in norm or "whatsapp web" in norm):
            if not any(w in norm for w in ("search bar", "সার্চ বার", "মেসেজ", "message", "খুঁজো", "লিখো", "লেখো", "পাঠাও")):
                return None

        if self._mentions_other_channel(norm) and not self._mentions_self_channel(norm):
            return None
        if not self._mentions_self_channel(norm) and any(g in norm for g in _GLOBAL_BARGE_IN_GUARDS):
            return None

        has_ch = self._mentions_self_channel(norm)
        if not has_ch and not active:
            return None

        # 1. Explicit exit
        if any(
            p in norm
            for p in (
                f"{self.bn_name} থেকে বের হও", f"{self.bn_name} বন্ধ করো",
                f"exit {self.channel}", f"close {self.channel}", f"{self.channel} bondho",
            )
        ) or (active and norm in {"বের হও", "exit workflow", "বন্ধ করো"}):
            return {
                "action": "exit",
                "close_window": any(w in norm for w in ("বন্ধ", "close", "bondho")),
            }

        # 2. Active awaiting slots (disambiguation -> recipient -> confirm_send -> message)
        if active and self.state.awaiting_slot in ("disambiguation", "recipient", "message") and is_negative(text):
            return {"action": "cancel_draft"}

        if active and self.state.awaiting_slot == "disambiguation" and not has_ch:
            return {"action": "resolve_disambiguation", "text": text}

        if active and self.state.awaiting_slot == "ambiguous_send":
            from src.intelligence.pragmatic_send_classifier import classify_send_utterance

            if is_negative(text):
                return {"action": "cancel_draft"}
            if any(w in norm for w in ("যোগ", "সাথে", "append", "add")):
                return {"action": "resolve_ambiguous_append"}
            if any(w in norm for w in ("বদল", "নতুন", "সেট", "হ্যাঁ নতুন", "replace", "set new", "use new")):
                return {"action": "resolve_ambiguous_replace"}
            cls_amb = classify_send_utterance(text, allow_bare_send_word=True)
            if cls_amb.mode in ("control_send", "control_confirm") or "আগেরটা" in norm or "previous" in norm:
                self.state.pending_content_candidate = ""
                return {"action": "confirm_send"}
            # User spoke yet another full sentence -> ask again safely without accidental send
            return {"action": "disambiguate_send_vs_content", "text": text}

        if active and self.state.awaiting_slot == "confirm_send":
            from src.intelligence.pragmatic_send_classifier import (
                classify_send_utterance,
                looks_like_content_request_with_send,
            )

            cls_res = classify_send_utterance(text, allow_bare_send_word=True)
            if cls_res.mode in ("control_send", "control_confirm"):
                return {"action": "confirm_send"}
            if cls_res.mode == "cancel" or is_negative(text):
                return {"action": "cancel_draft"}
            # Replace draft inline: "এটা মুছে ... লেখো"
            rep = self._extract_replace_text(text)
            if rep:
                return {"action": "replace_draft", "text": rep}
            if any(w in norm for w in ("মুছে ফেলো", "মেসেজ মুছো", "মুছো", "ক্লিয়ার", "clear")):
                return {"action": "clear_draft"}
            add_match = re.search(r"(?:সাথে|আরো|আরও|এন্ড|যোগ\s*করে)\s+(.+?)(?:\s+(?:যোগ\s*করো|লিখো|লেখো|দাও))?$", text, flags=re.IGNORECASE)
            if add_match:
                extra = strip_fillers(add_match.group(1), ["যোগ করো", "লিখো", "লেখো", "দাও"])
                if extra:
                    return {"action": "append_draft", "text": extra}
            if self.state.draft_message and looks_like_content_request_with_send(text) and not has_ch:
                return {"action": "disambiguate_send_vs_content", "text": text}

        # 3. Search bar clear / replace inside WhatsApp or Telegram
        has_search_bar = any(w in norm for w in ("search bar", "সার্চ বার", "সার্চবার", "সার্চ বক্স", "সার্চ"))
        rep_txt = self._extract_replace_text(text)
        if rep_txt and (has_ch or active):
            if self.state.draft_message and not has_search_bar:
                return {"action": "replace_draft", "text": rep_txt}
            return {"action": "replace_search", "query": rep_txt}

        clear_kws = ("মুছে ফেলো", "মুছে দাও", "ক্লিয়ার করো", "ক্লিয়ার করো", "clear search", "search bar clear", "muche felo")
        if (has_ch or active) and (
            any(k in norm for k in clear_kws)
            or (any(w in norm for w in ("মুছে", "মুছো", "clear")) and any(w in norm for w in ("বার", "বক্স", "bar", "search", "মেসেজ", "message", "লেখা")))
        ):
            if ("মেসেজ" in norm or "message" in norm or (self.state.draft_message and not has_search_bar)):
                return {"action": "clear_draft"}
            return {"action": "clear_search"}

        # 4. In-chat search / contacts shortcut
        if active and any(w in norm for w in ("চ্যাটের ভেতর", "চ্যাটে খুঁজো", "find in chat", "মেসেজের ভেতর")):
            q = strip_fillers(text, ["চ্যাটের ভেতর", "চ্যাটে", "মেসেজের ভেতর", "find in chat", "খুঁজো", "খুঁজুন", "সার্চ", "করো"])
            return {"action": "find_in_chat", "query": q}
        if self.channel == "telegram" and (has_ch or active) and any(w in norm for w in ("কন্টাক্ট লিস্ট", "contacts list", "open contacts")):
            return {"action": "open_contacts"}

        # 5. Direct Telegram @username / t.me deep link
        if self.channel == "telegram":
            user_match = re.search(r"(?:@|t\.me/)([A-Za-z0-9_]{4,32})", text)
            if user_match and not any(w in norm for w in ("মেসেজ", "message", "পাঠাও", "বলো")):
                return {"action": "open_username", "username": user_match.group(1)}

        # 6. Search contact/chat in search bar
        has_msg_intent = any(w in norm for w in ("মেসেজ", "message", "sms", "এসএমএস", "পাঠাও", "পাঠিয়ে", "পাঠিয়ে", "লিখো", "লেখো", "বলো", "send", "msg"))
        has_search_verb = any(w in norm for w in ("খুঁজো", "খুঁজুন", "খুঁজে বের", "সার্চ", "search", "find"))
        if (has_ch or active) and (has_search_verb or (has_search_bar and not has_msg_intent)):
            q = self._clean_search_query(text)
            if q:
                return {"action": "search_contact_in_app", "query": q}

        # 7. Slot answer when awaiting recipient or message
        if active and self.state.awaiting_slot == "recipient" and not has_ch:
            return {"action": "fill_recipient", "text": text}
        if active and self.state.awaiting_slot == "message" and not has_ch and not has_search_verb:
            return {"action": "fill_message", "text": text}

        # 8. Compose / start messaging flow ("হোয়াটসঅ্যাপে আব্বুকে মেসেজ পাঠাও ...")
        if (has_ch or active) and has_msg_intent:
            from src.intelligence.pragmatic_send_classifier import looks_like_content_request_with_send

            recipient, msg_body = self._extract_recipient_and_message(text)
            if (
                active
                and not has_ch
                and not recipient
                and not msg_body
                and looks_like_content_request_with_send(text)
            ):
                return {"action": "capture_content_draft", "text": text}
            if active and not has_ch and looks_like_content_request_with_send(text) and not any(
                k in norm for k in ("মেসেজ", "message", "sms", "এসএমএস", "বলো", "লিখো", "লেখো")
            ) and not recipient:
                return {"action": "capture_content_draft", "text": text}
            return {
                "action": "compose_message",
                "recipient": recipient,
                "message": msg_body,
            }

        # 9. Explicit Enter / Open channel
        open_verbs = OPEN_ACTION_VERBS
        if has_ch and (any(v in norm for v in open_verbs) or norm in self._CHANNEL_META[self.channel]["aliases"]):
            return {"action": "open_channel"}

        return None

    @staticmethod
    def _extract_replace_text(text: str) -> str:
        m = re.search(
            r"(?:(?:সার্চ\s*বার(?:ের)?|search\s*bar|মেসেজ|এটা|ওটা|আগেরটা)\s*)?"
            r"(?:মুছে(?:\s*ফেলে)?|ক্লিয়ার\s*করে|ক্লিয়ার\s*করে|clear\s*(?:করে|kore|and)?|বদলে)"
            r"\s+(.+?)(?:\s+(?:লেখো|লিখো|লিখ|সার্চ\s*করো|খুঁজো|দাও|করো|likho|koro))?$",
            text,
            flags=re.IGNORECASE,
        )
        if not m:
            return ""
        cand = strip_fillers(
            m.group(1),
            ["নতুন করে", "আবার", "লেখো", "লিখো", "সার্চ করো", "খুঁজো", "দাও", "করো", "likho", "koro"],
        )
        if cand.lower() in {"ফেলো", "দাও", "সব", "লেখা", "all"}:
            return ""
        return cand

    def _clean_search_query(self, text: str) -> str:
        m = re.search(r"(?:search\s*bar|সার্চ\s*বার|সার্চবার)\s*(?:এ|তে|e|in)?\s+(.+)$", text, flags=re.IGNORECASE)
        cand = m.group(1) if m else text
        return strip_fillers(
            cand,
            list(self._CHANNEL_META[self.channel]["aliases"])
            + [
                "হোয়াটসঅ্যাপে", "হোয়াটসঅ্যাপে", "হোয়াটসঅ্যাপের", "হোয়াটসঅ্যাপের",
                "টেলিগ্রামে", "টেলিগ্রামের", "এর", "এ", "তে", "কে",
                "search bar", "সার্চ বার", "সার্চ বারে", "সার্চবার", "চ্যাট", "chat",
                "খুঁজো", "খুঁজুন", "খুঁজে দাও", "সার্চ", "search", "find",
                "লেখো", "লিখো", "করো", "দাও", "likho", "koro",
            ],
        )

    def _extract_recipient_and_message(self, text: str) -> tuple[str, str]:
        cleaned = strip_fillers(
            text,
            list(self._CHANNEL_META[self.channel]["aliases"])
            + [
                "হোয়াটসঅ্যাপে", "হোয়াটসঅ্যাপে", "হোয়াটসঅ্যাপের", "হোয়াটসঅ্যাপের",
                "টেলিগ্রামে", "টেলিগ্রামের", "মাধ্যমে", "দিয়ে", "দিয়ে", "থেকে", "in", "on", "via",
            ],
        )

        # Pattern 1: "<recipient> কে বলো/মেসেজ দাও <msg>"
        bn_split = re.match(
            r"^(.+?)(?:\s+কে|কে)\s+(?:একটা\s+|একটি\s+)?(?:মেসেজ|এসএমএস|message|msg|sms)?\s*"
            r"(?:পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও|দাও|লিখো|লেখো|বলো|সেন্ড\s*করো|send(?:\s*করো)?)\s*(.*)$",
            cleaned,
            flags=re.IGNORECASE,
        )
        if bn_split:
            rec = bn_split.group(1).strip()
            msg_raw = (bn_split.group(2) or "").strip(" ,.|:-")
            # Strip only leading complementizers ("যে", "বলবা", "লিখবা") without corrupting trailing verbs like "পাঠাও" inside message content!
            msg = re.sub(r"^(?:যে|বলে|বলবা|লিখবা)\s+", "", msg_raw, flags=re.IGNORECASE).strip(" ,.|:-")
            return rec, msg

        # Pattern 1b: "<recipient> কে <content ending with send>" (e.g., "করিমকে আমার জন্য একটা গাড়ি পাঠাও")
        from src.intelligence.pragmatic_send_classifier import looks_like_content_request_with_send

        if looks_like_content_request_with_send(cleaned):
            rec_match = re.match(r"^([^\s]+(?:\s+[^\s]+)?)\s*কে\s+(.+)$", cleaned)
            if rec_match and rec_match.group(1).strip().lower() not in {
                "আমা", "আমাদের", "তোমা", "তোমাদের", "আপনা", "আপনাদের", "তা", "তাদের", "ও", "ওদের", "যাকে", "কাকে",
            }:
                return rec_match.group(1).strip(), rec_match.group(2).strip()
            return "", ""

        # Pattern 2: "মেসেজ পাঠাও <recipient> <msg>" or "send message to <recipient> saying <msg>"
        en_split = re.match(
            r"^(?:send\s+(?:a\s+)?(?:message|msg)\s+to|message)\s+([A-Za-z0-9_@.+ -]+?)(?:\s+(?:saying|that|:)\s+(.+))?$",
            cleaned,
            flags=re.IGNORECASE,
        )
        if en_split:
            return en_split.group(1).strip(), (en_split.group(2) or "").strip()

        # Pattern 3: bare prompt ("মেসেজ পাঠাও")
        leftover = strip_fillers(
            cleaned,
            ["মেসেজ", "একটা", "একটি", "এসএমএস", "message", "msg", "sms", "পাঠাও", "দাও", "করো", "লিখো", "লেখো", "send"],
        )
        return leftover, ""

    def _present_confirmation_or_next_slot(self) -> str:
        rec = self.state.recipient_name or self.state.recipient_username or self.state.recipient_phone
        if not rec:
            self.state.awaiting_slot = "recipient"
            return f"{self.bn_name}-এ কাকে মেসেজ পাঠাতে চান (নাম, নম্বর বা @ইউজারনেম বলুন)?"
        if not self.state.draft_message:
            self.state.awaiting_slot = "message"
            return f"{self.bn_name}-এ {rec}-কে কী মেসেজ লিখবেন বলুন?"
        self.state.awaiting_slot = "confirm_send"
        return (
            f"{self.bn_name} প্রাপক: {rec}\n"
            f"খসড়া মেসেজ: \"{self.state.draft_message}\"\n"
            "পাঠাতে 'পাঠাও' বলুন, বদলাতে 'মুছে <নতুন মেসেজ> লেখো', অথবা বাদ দিতে 'বাদ দাও' বলুন।"
        )

    def _assign_recipient(self, query: str) -> Optional[str]:
        """Resolves recipient; returns a disambiguation prompt string if ambiguous, else None."""
        q = (query or "").strip()
        if not q:
            return None

        if self.channel == "telegram" and q.startswith("@"):
            self.state.recipient_name = q
            self.state.recipient_username = q.lstrip("@")
            self.state.recipient_phone = ""
            self.state.disambiguation_candidates = []
            return None

        digits = re.sub(r"[^0-9]", "", q)
        if len(digits) >= 10:
            self.state.recipient_name = q
            self.state.recipient_phone = digits
            self.state.disambiguation_candidates = []
            return None

        matches = ContactHelper.find_matching_contacts(q)
        if len(matches) == 1:
            c = matches[0]
            self.state.recipient_name = c["name"]
            self.state.recipient_phone = c.get("phone", "")
            self.state.recipient_username = c.get("telegram", "")
            self.state.disambiguation_candidates = []
            return None
        if len(matches) > 1:
            self.state.disambiguation_candidates = matches[:5]
            self.state.awaiting_slot = "disambiguation"
            lines = [f"{self.bn_name}-এ '{q}' নামে একাধিক কন্টাক্ট পাওয়া গেছে:"]
            for m in self.state.disambiguation_candidates:
                lines.append(f"{m['index']}. {m['title']}")
            lines.append("কোন নম্বরকে পাঠাবেন বলুন (যেমন: '১ নম্বর')?")
            return "\n".join(lines)

        # Not in saved address book: keep raw name so search-in-app works seamlessly
        self.state.recipient_name = q
        self.state.recipient_phone = ""
        self.state.disambiguation_candidates = []
        return None

    def _dispatch_message(self) -> Dict[str, Any]:
        msg = self.state.draft_message
        rec = self.state.recipient_name or self.state.recipient_username or self.state.recipient_phone
        ok = False
        detail = ""

        if self.channel == "whatsapp":
            if self.state.recipient_phone:
                ok, detail = SmsHelper.open_whatsapp_chat(
                    phone_number=self.state.recipient_phone,
                    message=msg,
                    prefer_desktop=True,
                )
            else:
                # Try searching chat by recipient name in active WhatsApp window & pasting message
                DesktopAutomationHelper.search_in_messaging_app("whatsapp", rec, clear_first=True, open_chat=True)
                ok = DesktopAutomationHelper.send_text_in_messaging_app("whatsapp", msg, clear_first=False, submit=True)
                if not ok:
                    ok, detail = SmsHelper.open_whatsapp_chat(message=msg)
        else:
            if self.state.recipient_username or self.state.recipient_phone:
                ok, detail = SmsHelper.open_telegram_target(
                    username=self.state.recipient_username,
                    phone_number=self.state.recipient_phone,
                    message=msg,
                    prefer_desktop=True,
                )
            else:
                DesktopAutomationHelper.search_in_messaging_app("telegram", rec, clear_first=True, open_chat=True)
                ok = DesktopAutomationHelper.send_text_in_messaging_app("telegram", msg, clear_first=False, submit=True)
                if not ok:
                    ok, detail = SmsHelper.open_telegram_target(message=msg)

        sent_text = msg
        self.state.draft_message = ""
        self.state.pending_content_candidate = ""
        self.state.awaiting_slot = ""
        return {
            "handled": True,
            "channel": self.channel,
            "action": "send_message",
            "success": ok,
            "recipient": rec,
            "message": sent_text,
            "target": detail,
            "reply": (
                f"{self.bn_name}-এ {rec}-এর কাছে মেসেজটি পাঠানো/প্রস্তুত করা হয়েছে: \"{sent_text}\""
                if ok
                else f"{self.bn_name}-এ মেসেজটি পাঠানো যায়নি।"
            ),
        }

    def execute_command(
        self, raw_text: str, is_active: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        parsed = self.parse_command(raw_text, is_active=is_active)
        if not parsed:
            return None

        action = parsed["action"]
        self.state.last_updated = time.time()

        if action == "open_channel":
            res = AppHelper.open_app(self._CHANNEL_META[self.channel]["app_target"])
            self.state.active = True
            self.state.awaiting_slot = ""
            ok = "খুঁজে পাওয়া যায়নি" not in res and "অনুমতি" not in res
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": ok,
                "reply": (
                    f"{self.bn_name} খোলা হয়েছে। এখন বলতে পারেন: 'সার্চ বারে ... লেখো', "
                    "'<নাম>-কে মেসেজ পাঠাও', বা 'সার্চ বার মুছে ফেলো'।"
                    if ok
                    else res
                ),
            }

        if action == "open_username":
            username = parsed["username"]
            self.state.active = True
            self.state.recipient_name = f"@{username}"
            self.state.recipient_username = username
            ok, uri = SmsHelper.open_telegram_target(username=username)
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": ok,
                "reply": f"টেলিগ্রামে @{username} চ্যাট/চ্যানেল খোলা হয়েছে।"
                if ok
                else f"@{username} খোলা যায়নি।",
            }

        if action in ("search_contact_in_app", "replace_search"):
            q = parsed["query"]
            if not self.state.active:
                AppHelper.open_app(self._CHANNEL_META[self.channel]["app_target"])
                self.state.active = True
            self.state.search_query = q
            DesktopAutomationHelper.search_in_messaging_app(self.channel, q, clear_first=True, open_chat=False)
            matches = ContactHelper.find_matching_contacts(q)
            self.state.disambiguation_candidates = matches[:5]
            if matches:
                names = ", ".join(m["title"] for m in matches[:3])
                reply = (
                    f"{self.bn_name} সার্চ বারে '{q}' খোঁজা হয়েছে। সেভড কন্টাক্ট: {names}। "
                    "মেসেজ লিখতে চাইলে বলুন, বা সার্চ বার মুছতে 'মুছে ফেলো' বলুন।"
                )
            else:
                reply = f"{self.bn_name} সার্চ বারে '{q}' লেখা হয়েছে। চ্যাট খোলার পর মেসেজ বা 'মুছে ফেলো' বলতে পারেন।"
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "query": q,
                "contacts": matches,
                "reply": reply,
            }

        if action == "clear_search":
            self.state.active = True
            self.state.search_query = ""
            DesktopAutomationHelper.clear_messaging_search(self.channel)
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": f"{self.bn_name}-এর সার্চ বারের লেখা মুছে ফেলা হয়েছে। নতুন কাকে খুঁজবো?",
            }

        if action == "find_in_chat":
            q = parsed["query"]
            self.state.active = True
            DesktopAutomationHelper.messaging_shortcut(self.channel, "find_in_chat")
            if q:
                DesktopAutomationHelper.append_text(q)
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": f"{self.bn_name} চ্যাটের ভেতর '{q}' খোঁজা হচ্ছে।" if q else f"{self.bn_name} চ্যাট সার্চ চালু হয়েছে।",
            }

        if action == "open_contacts":
            self.state.active = True
            DesktopAutomationHelper.messaging_shortcut("telegram", "contacts")
            return {
                "handled": True,
                "channel": "telegram",
                "action": action,
                "success": True,
                "reply": "টেলিগ্রাম কন্টাক্ট লিস্ট খোলা হয়েছে।",
            }

        if action == "compose_message":
            self.state.active = True
            rec_raw = parsed.get("recipient", "")
            msg_body = parsed.get("message", "")
            if msg_body:
                self.state.draft_message = msg_body
            if rec_raw:
                disamb = self._assign_recipient(rec_raw)
                if disamb:
                    return {
                        "handled": True,
                        "channel": self.channel,
                        "action": "disambiguation",
                        "success": True,
                        "candidates": self.state.disambiguation_candidates,
                        "reply": disamb,
                    }
            return {
                "handled": True,
                "channel": self.channel,
                "action": "slot_prompt",
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "resolve_disambiguation":
            chosen = select_ranked_item(
                self.state.disambiguation_candidates,
                parsed["text"],
                label_keys=("name", "title"),
            )
            if not chosen:
                return {
                    "handled": True,
                    "channel": self.channel,
                    "action": action,
                    "success": False,
                    "reply": "দয়া করে তালিকা থেকে সঠিক নম্বরটি (যেমন: '১ নম্বর' বা নাম) বলুন।",
                }
            self.state.recipient_name = chosen["name"]
            self.state.recipient_phone = chosen.get("phone", "")
            self.state.recipient_username = chosen.get("telegram", "")
            self.state.disambiguation_candidates = []
            self.state.awaiting_slot = ""
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "fill_recipient":
            disamb = self._assign_recipient(parsed["text"])
            if disamb:
                return {
                    "handled": True,
                    "channel": self.channel,
                    "action": "disambiguation",
                    "success": True,
                    "candidates": self.state.disambiguation_candidates,
                    "reply": disamb,
                }
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "fill_message":
            self.state.draft_message = parsed["text"].strip()
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "replace_draft":
            self.state.draft_message = parsed["text"].strip()
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "append_draft":
            self.state.draft_message = f"{self.state.draft_message} {parsed['text'].strip()}".strip()
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "clear_draft":
            self.state.draft_message = ""
            DesktopAutomationHelper.messaging_shortcut(self.channel, "clear_box")
            self.state.awaiting_slot = "message"
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": "খসড়া মেসেজটি মুছে ফেলা হয়েছে। নতুন কী মেসেজ লিখবেন বলুন?",
            }

        if action == "cancel_draft":
            self.state.draft_message = ""
            self.state.pending_content_candidate = ""
            self.state.awaiting_slot = ""
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": f"{self.bn_name} মেসেজ পাঠানো বাতিল করা হয়েছে।",
            }

        if action == "disambiguate_send_vs_content":
            cand = parsed["text"].strip()
            self.state.pending_content_candidate = cand
            self.state.awaiting_slot = "ambiguous_send"
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": (
                    f"সতর্কতা — আপনি কি আগের খসড়া (\"{self.state.draft_message}\") পাঠাতে চান, "
                    f"নাকি \"{cand}\" নতুন মেসেজ হিসেবে লিখতে চান?\n"
                    "• নতুনটা মেসেজ বানাতে 'বদলে দাও' বলুন\n"
                    "• আগের সাথে যোগ করতে 'যোগ করো' বলুন\n"
                    "• আগের খসড়াটিই পাঠাতে 'মেসেজ পাঠাও' বা 'হ্যাঁ' বলুন।"
                ),
            }

        if action == "resolve_ambiguous_replace":
            cand = (self.state.pending_content_candidate or "").strip()
            self.state.pending_content_candidate = ""
            if cand:
                self.state.draft_message = cand
            return {
                "handled": True,
                "channel": self.channel,
                "action": "replace_draft",
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "resolve_ambiguous_append":
            cand = (self.state.pending_content_candidate or "").strip()
            self.state.pending_content_candidate = ""
            if cand:
                self.state.draft_message = f"{self.state.draft_message} {cand}".strip()
            return {
                "handled": True,
                "channel": self.channel,
                "action": "append_draft",
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "capture_content_draft":
            self.state.active = True
            self.state.pending_content_candidate = ""
            self.state.draft_message = parsed["text"].strip()
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": self._present_confirmation_or_next_slot(),
            }

        if action == "confirm_send":
            return self._dispatch_message()

        if action == "exit":
            self.state.reset()
            if parsed.get("close_window"):
                DesktopAutomationHelper.close_current_app()
            return {
                "handled": True,
                "channel": self.channel,
                "action": action,
                "success": True,
                "reply": f"{self.bn_name} ওয়ার্কফ্লো থেকে বের হওয়া হয়েছে।",
            }

        return None


# ─────────────────────────────────────────────────────────────────────────────
# 3. Unified FeatureWorkflowHub Coordinator
# ─────────────────────────────────────────────────────────────────────────────


class FeatureWorkflowHub:
    """
    Coordinates stateful multi-turn workflows across YouTube, Gmail, Google Search,
    WhatsApp, and Telegram with smooth context switching and zero overlap.
    """

    def __init__(self, youtube_workflow: Optional[YouTubeWorkflowManager] = None):
        self.youtube = youtube_workflow or YouTubeWorkflowManager()
        self.gmail = GmailWorkflow()
        self.google = GoogleSearchWorkflow()
        self.whatsapp = MessagingWorkflow("whatsapp")
        self.telegram = MessagingWorkflow("telegram")
        self.workspace = DynamicWorkspaceWorkflow()
        self.active_channel: Optional[str] = None

    def _workflows(self) -> Dict[str, Any]:
        return {
            "youtube": self.youtube,
            "gmail": self.gmail,
            "google": self.google,
            "whatsapp": self.whatsapp,
            "telegram": self.telegram,
            "workspace": self.workspace,
        }

    def get_active_channel(self) -> Optional[str]:
        if self.youtube.is_active:
            return "youtube"
        for ch, wf in (
            ("gmail", self.gmail),
            ("google", self.google),
            ("whatsapp", self.whatsapp),
            ("telegram", self.telegram),
            ("workspace", self.workspace),
        ):
            if wf.is_active:
                return ch
        return self.active_channel

    def reset(self) -> None:
        self.active_channel = None
        for wf in self._workflows().values():
            wf.reset()

    def _activate_only(self, target_channel: str) -> None:
        self.active_channel = target_channel
        for ch, wf in self._workflows().items():
            if ch != target_channel:
                wf.reset()

    def activate_channel_context(
        self, channel: str, query: str = "", results: Optional[List[Dict[str, str]]] = None
    ) -> None:
        """Synchronizes workflow state when another command handler launches a channel."""
        self._activate_only(channel)
        if channel == "youtube":
            self.youtube.state.active = True
            self.youtube.state.awaiting_query = False
            if query:
                self.youtube.state.last_query = query
                self.youtube.state.last_search_bar_text = query
                self.youtube.state.last_results = list(results) if results is not None else []
            elif results:
                self.youtube.state.last_results = list(results)
        elif channel == "google":
            self.google.state.active = True
            if query:
                self.google.state.last_query = query
                self.google.state.last_search_bar_text = query
                self.google.state.last_results = list(results) if results is not None else []
            elif results:
                self.google.state.last_results = list(results)
        elif channel in ("whatsapp", "telegram"):
            wf = self.whatsapp if channel == "whatsapp" else self.telegram
            wf.state.active = True
        elif channel == "gmail":
            self.gmail.state.active = True
        elif channel == "workspace":
            self.workspace.state.active = True

    @classmethod
    def detect_stateless_workflow(cls, raw_text: str) -> Optional[str]:
        """Determines whether a standalone command should enter a systematic workflow."""
        if is_assistant_status_echo(raw_text):
            return None
        if YouTubeWorkflowManager.parse_command(raw_text, is_active=False) is not None:
            return "youtube"
        if GmailWorkflow().parse_command(raw_text, is_active=False) is not None:
            return "gmail"
        if GoogleSearchWorkflow.parse_command(raw_text, is_active=False) is not None:
            return "google"
        if MessagingWorkflow("whatsapp").parse_command(raw_text, is_active=False) is not None:
            return "whatsapp"
        if MessagingWorkflow("telegram").parse_command(raw_text, is_active=False) is not None:
            return "telegram"
        if DynamicWorkspaceWorkflow.parse_command(raw_text, is_active=False) is not None:
            return "workspace"
        return None

    def execute_command(
        self, raw_text: str, allow_stateless: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Routes a command cleanly:
        1. Explicit target-channel mention or switch (e.g. 'টেলিগ্রাম খোলো' while in Chrome)
        2. Currently active workflow follow-up
        3. Stateless workflow entry trigger (when allow_stateless=True)
        """
        norm = normalize_digits_lower(raw_text)
        if is_assistant_status_echo(raw_text):
            return None

        workflows = self._workflows()
        current_active = self.get_active_channel()

        # Prioritize explicit channel switch if another workflow was active
        explicit_order: List[str] = []
        has_explicit_other_browser = (
            DynamicNavigationHelper.resolve_browser_from_text(norm) in {"edge", "firefox", "brave"}
        )
        has_explicit_nav_override = (
            has_explicit_other_browser
            or any(
                w in norm
                for w in (
                    "tab e jao", "window e jao", "ট্যাবে যাও", "উইন্ডোতে যাও",
                    "this pc", "দিস পিসি", "my computer", "মাই কম্পিউটার",
                    "kon kon window khola", "কি কি উইন্ডো খোলা", "কী কী উইন্ডো খোলা",
                )
            )
            or bool(DynamicWorkspaceWorkflow._extract_drive_letter(norm))
            or bool(DynamicWorkspaceWorkflow._extract_special_folder_key(norm))
        )
        if has_explicit_nav_override:
            explicit_order.append("workspace")

        if has_youtube_mention(norm):
            explicit_order.append("youtube")
        if has_gmail_mention(norm):
            explicit_order.append("gmail")
        if has_google_mention(norm):
            explicit_order.append("google")
        if any(w in norm for w in ("whatsapp", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ")):
            explicit_order.append("whatsapp")
        if any(w in norm for w in ("telegram", "টেলিগ্রাম")):
            explicit_order.append("telegram")

        if "workspace" not in explicit_order:
            ws_stateless = DynamicWorkspaceWorkflow.parse_command(raw_text, is_active=False)
            if ws_stateless:
                ws_act = ws_stateless.get("action")
                ws_ctrl = ws_stateless.get("control")
                keep_current_for_tab_or_title = (
                    current_active in {"google", "youtube"}
                    and (
                        (ws_act == "browser_control" and ws_ctrl in {"new_tab", "refresh"} and not ws_stateless.get("browser"))
                        or ws_act == "open_by_title"
                    )
                )
                if not keep_current_for_tab_or_title and ws_act in {
                    "open_platform", "platform_search", "open_browser", "browser_web_search",
                    "open_local_entry", "explorer_parent", "list_windows", "switch_window",
                    "browser_control", "address_bar_go", "open_this_pc", "open_drive",
                    "open_special_folder", "open_by_title",
                }:
                    explicit_order.append("workspace")

        for ch in explicit_order:
            wf = workflows[ch]
            res = wf.execute_command(raw_text, is_active=(ch == current_active or wf.is_active))
            if res and res.get("handled"):
                res.setdefault("channel", ch)
                if wf.is_active:
                    self._activate_only(ch)
                elif ch == self.active_channel:
                    self.active_channel = None
                return res

        if current_active and current_active in workflows:
            wf = workflows[current_active]
            res = wf.execute_command(raw_text, is_active=True)
            if res and res.get("handled"):
                res.setdefault("channel", current_active)
                if not wf.is_active:
                    self.active_channel = None
                return res
            if hasattr(wf.state, "awaiting_query") and wf.state.awaiting_query:
                wf.state.awaiting_query = False
            if hasattr(wf.state, "awaiting_slot") and wf.state.awaiting_slot == "confirm_compose":
                wf.state.awaiting_slot = ""

        if allow_stateless:
            for ch in ("youtube", "gmail", "google", "whatsapp", "telegram", "workspace"):
                wf = workflows[ch]
                res = wf.execute_command(raw_text, is_active=False)
                if res and res.get("handled"):
                    res.setdefault("channel", ch)
                    if wf.is_active:
                        self._activate_only(ch)
                    return res

        return None
