"""
VoiceMate Systematic Interactive Gmail Workflow (DSM Architecture).
Supports guided multi-turn Gmail operations in Chrome:
1. "open gmail" / "জিমেইল খোলো" -> opens Gmail & asks whether user wants to send an email
2. Confirmation ("হ্যাঁ") -> asks for recipient Gmail address or contact name
3. Recipient resolution -> accepts typed/spoken emails ("sadiar at gmail dot com") or saved contacts
4. Prompt & draft -> asks what to write, opens pre-filled Gmail Compose in Chrome, asks to send
5. Confirmation ("send" / "sent" / "পাঠাও" / "হ্যাঁ") -> sends via SMTP (if configured) or Chrome Ctrl+Enter,
   with safe edit/cancel/barge-in handling so subsequent commands never stay trapped.
"""
from dataclasses import dataclass, field
import re
import time
from typing import Any, Dict, List, Optional

from src.helpers.contact_helper import ContactHelper
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.email_helper import EmailHelper
from src.helpers.workflow_utils import (
    OPEN_ACTION_VERBS,
    extract_ordinal_index,
    has_gmail_mention,
    has_google_mention,
    has_youtube_mention,
    is_affirmative,
    is_negative,
    is_search_prompt_cancellation,
    is_standalone_command_barge_in,
    normalize_digits_lower,
    select_ranked_item,
    strip_fillers,
)
from src.intelligence.pragmatic_send_classifier import (
    classify_send_utterance,
    looks_like_content_request_with_send,
)


@dataclass
class GmailWorkflowState:
    active: bool = False
    awaiting_slot: str = ""  # "", "confirm_compose", "disambiguation", "recipient", "message", "confirm_send", "ambiguous_send"
    recipient_name: str = ""
    recipient_email: str = ""
    disambiguation_candidates: List[Dict[str, str]] = field(default_factory=list)
    draft_subject: str = ""
    draft_body: str = ""
    pending_content_candidate: str = ""
    compose_opened: bool = False
    last_updated: float = 0.0

    def reset(self) -> None:
        self.active = False
        self.awaiting_slot = ""
        self.recipient_name = ""
        self.recipient_email = ""
        self.disambiguation_candidates = []
        self.draft_subject = ""
        self.draft_body = ""
        self.pending_content_candidate = ""
        self.compose_opened = False
        self.last_updated = 0.0


class GmailWorkflow:
    """Interactive multi-turn Gmail compose & send workflow synchronized with Chrome Gmail."""

    _OTHER_CHANNELS = (
        "whatsapp", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ",
        "telegram", "টেলিগ্রাম",
    )

    _NON_GMAIL_GUARDS = (
        "সময় কত", "সময় কত", "তারিখ কত", "চার্জ কত", "ব্যাটারি", "battery",
        "আবহাওয়া", "আবহাওয়া", "weather", "দাম কত", "price", "pdf", "পিডিএফ", ".docx",
        "ফাইল খুঁজে", "ডকুমেন্ট", "অ্যাসাইনমেন্ট", "assignment",
        "টাইপিং মোড", "টাইপ করা শুরু", "typing mode", "start typing",
        "নোটপ্যাড", "notepad", "ক্যালকুলেটর", "calculator",
        "কল করো", "ফোন করো", "স্ক্রিনশট", "screenshot",
    )

    def __init__(self, state: Optional[GmailWorkflowState] = None):
        self.state = state if isinstance(state, GmailWorkflowState) else GmailWorkflowState()

    @property
    def is_active(self) -> bool:
        return bool(self.state.active)

    def reset(self) -> None:
        self.state.reset()

    @staticmethod
    def _mentions_self(norm: str) -> bool:
        return has_gmail_mention(norm) or EmailHelper.normalize_spoken_email(norm) is not None

    @classmethod
    def _mentions_other_channel(cls, norm: str) -> bool:
        return (
            has_youtube_mention(norm)
            or has_google_mention(norm)
            or any(c in norm for c in cls._OTHER_CHANNELS)
        )

    @staticmethod
    def _extract_replace_text(text: str) -> str:
        m = re.search(
            r"(?:(?:মেসেজ|ইমেইল|জিমেইল|বডি|সাবজেক্ট|এটা|ওটা|আগেরটা)\s*)?"
            r"(?:মুছে(?:\s*ফেলে)?|ক্লিয়ার\s*করে|ক্লিয়ার\s*করে|clear\s*(?:করে|kore|and)?|বদলে)"
            r"\s+(.+?)(?:\s+(?:লেখো|লিখো|লিখ|দাও|করো|likho|koro))?$",
            text,
            flags=re.IGNORECASE,
        )
        if not m:
            return ""
        cand = strip_fillers(m.group(1), ["নতুন করে", "আবার", "লেখো", "লিখো", "দাও", "করো", "likho", "koro"])
        return "" if cand.lower() in {"ফেলো", "দাও", "সব", "লেখা", "all"} else cand

    @classmethod
    def _extract_recipient_and_message(cls, text: str) -> tuple[str, str]:
        direct_email = EmailHelper.normalize_spoken_email(text)
        cleaned = strip_fillers(
            text,
            [
                "gmail", "জিমেইল", "জিমেইলে", "জিমেইলের", "google mail", "ইমেইল", "ইমেইলে",
                "ই-মেইল", "email", "mail", "মাধ্যমে", "দিয়ে", "দিয়ে", "থেকে", "এ", "in", "on", "via",
            ],
        )

        # Pattern with explicit recipient divider: "<recipient> কে <verb> <msg>"
        bn_split = re.match(
            r"^(.+?)(?:\s+কে|কে)\s+(?:একটা\s+|একটি\s+)?(?:মেসেজ|ইমেইল|জিমেইল|ই-মেইল|message|email|gmail|msg)?\s*"
            r"(?:পাঠাও|পাঠিয়ে\s*দাও|পাঠিয়ে\s*দাও|দাও|লিখো|লেখো|বলো|সেন্ড\s*করো|send(?:\s*করো)?|sent)\s*(.*)$",
            cleaned,
            flags=re.IGNORECASE,
        )
        if bn_split:
            rec = bn_split.group(1).strip()
            msg_raw = (bn_split.group(2) or "").strip(" ,.|:-")
            msg = re.sub(r"^(?:যে|বলে|বলবা|লিখবা)\s+", "", msg_raw, flags=re.IGNORECASE).strip(" ,.|:-")
            return (direct_email or rec), msg

        if direct_email:
            # Remove the direct email substring + connectors to inspect if user also spoke the message inline
            leftover = re.sub(re.escape(direct_email), " ", text, flags=re.IGNORECASE)
            leftover = strip_fillers(
                leftover,
                [
                    "gmail", "জিমেইল", "জিমেইলে", "ইমেইল", "ইমেইলে", "email", "mail", "to", "এ", "কে", "তে",
                    "মেসেজ", "message", "পাঠাও", "পাঠিয়ে দাও", "পাঠিয়ে দাও", "সেন্ড করো", "send", "sent",
                    "লিখো", "লেখো", "বলো", "দাও", "করো", "একটা", "একটি",
                ],
            )
            return direct_email, leftover

        leftover = strip_fillers(
            cleaned,
            [
                "মেসেজ", "একটা", "একটি", "message", "msg", "পাঠাও", "পাঠিয়ে দাও", "পাঠিয়ে দাও",
                "পাঠাতে", "চাই", "চায়", "দাও", "করো", "করতে", "লিখো", "লেখো", "send", "sent",
            ],
        )
        return leftover, ""

    def parse_command(
        self, raw_text: str, is_active: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        text = (raw_text or "").strip()
        if not text:
            return None

        active = self.state.active if is_active is None else is_active
        norm = normalize_digits_lower(text)
        has_self = self._mentions_self(norm)

        if self._mentions_other_channel(norm) and not has_self:
            return None
        if not has_self and any(g in norm for g in self._NON_GMAIL_GUARDS):
            return None
        if active and self.state.awaiting_slot and not has_self and is_standalone_command_barge_in(text):
            return None

        if not has_self and not active:
            return None

        # 1. Explicit exit
        if any(
            p in norm
            for p in (
                "জিমেইল থেকে বের হও", "জিমেইল বন্ধ করো", "ইমেইল থেকে বের হও",
                "exit gmail", "close gmail", "gmail bondho",
            )
        ) or (active and norm in {"বের হও", "exit workflow", "বন্ধ করো"}):
            return {"action": "exit_gmail", "close_window": any(w in norm for w in ("বন্ধ", "close", "bondho"))}

        has_send_intent = any(
            w in norm for w in ("মেসেজ", "message", "পাঠাও", "পাঠিয়ে", "পাঠিয়ে", "সেন্ড", "send", "sent", "লিখো", "লেখো", "কম্পোজ", "compose")
        )
        is_explicit_open = (
            (has_gmail_mention(norm) and any(v in norm for v in OPEN_ACTION_VERBS) and not has_send_intent)
            or norm in {"gmail", "google mail", "জিমেইল", "গুগল মেইল"}
        )
        if is_explicit_open:
            return {"action": "open_gmail"}

        # 2. Active slots (allow emails containing "gmail" cleanly in recipient/confirm slots!)
        if active and self.state.awaiting_slot == "confirm_compose":
            if is_search_prompt_cancellation(text):
                return {"action": "decline_compose"}
            direct_or_spoken = EmailHelper.normalize_spoken_email(text, allow_missing_at=True)
            if direct_or_spoken:
                return {"action": "fill_recipient", "text": direct_or_spoken}
            want_compose_words = ("চাই", "চায়", "পাঠাতে চাই", "পাঠাবো", "হ্যাঁ", "হাঁ", "জি", "জ্বি", "yes", "ok", "okay", "sure")
            if is_affirmative(text) or any(w in norm for w in want_compose_words):
                return {"action": "ask_recipient"}
            if ContactHelper.find_matching_contacts(text):
                return {"action": "fill_recipient", "text": text}
            return {"action": "ask_recipient"}

        if active and self.state.awaiting_slot in ("disambiguation", "recipient", "message") and is_search_prompt_cancellation(text):
            return {"action": "cancel_draft"}

        if active and self.state.awaiting_slot == "disambiguation":
            return {"action": "resolve_disambiguation", "text": text}

        if active and self.state.awaiting_slot == "ambiguous_send":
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
            return {"action": "disambiguate_send_vs_content", "text": text}

        if active and self.state.awaiting_slot == "confirm_send":
            cls_res = classify_send_utterance(text, allow_bare_send_word=True)
            if cls_res.mode in ("control_send", "control_confirm"):
                return {"action": "confirm_send"}
            if cls_res.mode == "cancel" or is_negative(text):
                return {"action": "cancel_draft"}
            rep = self._extract_replace_text(text)
            if rep:
                return {"action": "replace_draft", "text": rep}
            if any(w in norm for w in ("মুছে ফেলো", "মেসেজ মুছো", "মুছো", "ক্লিয়ার", "clear")):
                return {"action": "clear_draft"}
            add_match = re.search(
                r"(?:সাথে|আরো|আরও|এন্ড|যোগ\s*করে)\s+(.+?)(?:\s+(?:যোগ\s*করো|লিখো|লেখো|দাও))?$",
                text,
                flags=re.IGNORECASE,
            )
            if add_match:
                extra = strip_fillers(add_match.group(1), ["যোগ করো", "লিখো", "লেখো", "দাও"])
                if extra:
                    return {"action": "append_draft", "text": extra}
            if self.state.draft_body and looks_like_content_request_with_send(text) and not has_gmail_mention(norm):
                return {"action": "disambiguate_send_vs_content", "text": text}

        if active and self.state.awaiting_slot == "recipient":
            return {"action": "fill_recipient", "text": text}

        if active and self.state.awaiting_slot == "message":
            return {"action": "fill_message", "text": text}

        # 3. Inline compose / send trigger ("gmail এ rahim@gmail.com কে পাঠাও হ্যালো")
        if (has_self or active) and has_send_intent:
            recipient, msg_body = self._extract_recipient_and_message(text)
            return {
                "action": "compose_gmail",
                "recipient": recipient,
                "message": msg_body,
            }

        return None

    def _assign_recipient(self, query: str) -> Optional[str]:
        """Resolves recipient to email address; returns prompt/error text if clarification is needed."""
        q = (query or "").strip()
        if not q:
            self.state.awaiting_slot = "recipient"
            return "কোন জিমেইল ঠিকানা বা নাম পাঠাতে চান বলুন।"

        email = EmailHelper.normalize_spoken_email(q, allow_missing_at=True)
        if email:
            self.state.recipient_email = email
            self.state.recipient_name = email
            self.state.disambiguation_candidates = []
            return None

        matches = ContactHelper.find_matching_contacts(q)
        email_matches = [m for m in matches if (m.get("email") or "").strip()]
        if len(email_matches) == 1:
            c = email_matches[0]
            self.state.recipient_name = c["name"]
            self.state.recipient_email = c["email"]
            self.state.disambiguation_candidates = []
            return None
        if len(email_matches) > 1:
            self.state.disambiguation_candidates = email_matches[:5]
            self.state.awaiting_slot = "disambiguation"
            lines = [f"জিমেইলে '{q}' নামে একাধিক কন্টাক্ট পাওয়া গেছে:"]
            for m in self.state.disambiguation_candidates:
                lines.append(f"{m['index']}. {m['title']}")
            lines.append("কোন নম্বরকে পাঠাবেন বলুন (যেমন: '১ নম্বর')?")
            return "\n".join(lines)

        if matches:
            self.state.awaiting_slot = "recipient"
            name = matches[0]["name"]
            return f"'{name}' কন্টাক্টে কোনো ইমেইল সেভ করা নেই। অনুগ্রহ করে তার সম্পূর্ণ জিমেইল ঠিকানা বলুন (যেমন name@gmail.com)।"

        self.state.awaiting_slot = "recipient"
        return "সম্পূর্ণ জিমেইল ঠিকানাটি বলুন (যেমন rahim@gmail.com বা 'rahim at gmail dot com') অথবা সেভ করা কন্টাক্টের নাম বলুন।"

    def _present_compose_or_next_slot(self, open_compose: bool = True) -> tuple[str, bool]:
        """Advances Gmail slots or opens Chrome Compose preview + asks to send."""
        if not self.state.recipient_email:
            self.state.awaiting_slot = "recipient"
            return "কার কাছে জিমেইল পাঠাবেন? তার জিমেইল ঠিকানা বা নাম বলুন।", True

        rec_disp = (
            f"{self.state.recipient_name} ({self.state.recipient_email})"
            if self.state.recipient_name and self.state.recipient_name != self.state.recipient_email
            else self.state.recipient_email
        )

        if not self.state.draft_body:
            self.state.awaiting_slot = "message"
            return f"ঠিক আছে, {rec_disp}-এর জিমেইলে কী লিখতে চান? মেসেজটি বলুন।", True

        if open_compose:
            opened, _ = EmailHelper.open_gmail_compose(
                to_email=self.state.recipient_email,
                subject=self.state.draft_subject,
                body=self.state.draft_body,
            )
            self.state.compose_opened = opened

        self.state.awaiting_slot = "confirm_send"
        reply = (
            f"জিমেইল কম্পোজ বক্সে '{rec_disp}'-এর জন্য মেসেজটি লেখা হয়েছে: "
            f"\"{self.state.draft_body}\"। পাঠাতে চাইলে 'পাঠাও' বা 'send' বলুন "
            "(পরিবর্তন করতে 'মুছে ... লেখো' বা বাতিল করতে 'না' বলুন)।"
        )
        return reply, True

    def execute_command(
        self, raw_text: str, is_active: Optional[bool] = None
    ) -> Optional[Dict[str, Any]]:
        effective_active = self.state.active if is_active is None else is_active
        parsed = self.parse_command(raw_text, is_active=effective_active)
        if not parsed:
            if self.state.awaiting_slot:
                self.state.awaiting_slot = ""
            return None

        action = parsed["action"]
        self.state.last_updated = time.time()

        if action == "open_gmail":
            self.state.reset()
            opened = EmailHelper.open_gmail_inbox()
            if not opened:
                return {
                    "handled": True,
                    "channel": "gmail",
                    "action": action,
                    "success": False,
                    "reply": "ব্রাউজারে জিমেইল খোলা যায়নি।",
                }
            self.state.active = True
            self.state.awaiting_slot = "confirm_compose"
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": "জিমেইল খোলা হয়েছে। আপনি কি কাউকে কোনো জিমেইল পাঠাতে চান?",
            }

        if action == "decline_compose":
            self.state.awaiting_slot = ""
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "reply": "ঠিক আছে, কোনো জিমেইল পাঠানো হচ্ছে না।",
            }

        if action == "ask_recipient":
            self.state.active = True
            self.state.awaiting_slot = "recipient"
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": "কার কাছে জিমেইল পাঠাতে চান? তার জিমেইল ঠিকানা বা নাম বলুন।",
            }

        if action == "compose_gmail":
            self.state.active = True
            rec = (parsed.get("recipient") or "").strip()
            msg = (parsed.get("message") or "").strip()
            if rec:
                prompt = self._assign_recipient(rec)
                if prompt:
                    return {
                        "handled": True,
                        "channel": "gmail",
                        "action": "recipient_clarification",
                        "success": True,
                        "awaiting_input": True,
                        "reply": prompt,
                    }
            if msg:
                subj, body = EmailHelper.extract_subject_and_body(msg)
                self.state.draft_subject = subj
                self.state.draft_body = body
            reply, awaiting = self._present_compose_or_next_slot(open_compose=bool(msg))
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "resolve_disambiguation":
            cands = self.state.disambiguation_candidates
            idx = extract_ordinal_index(parsed["text"], len(cands))
            chosen = (
                cands[idx]
                if idx is not None
                else select_ranked_item(cands, parsed["text"], label_keys=("name", "email", "relation"), threshold=0.4)
            )
            if not chosen:
                return {
                    "handled": True,
                    "channel": "gmail",
                    "action": action,
                    "success": False,
                    "awaiting_input": True,
                    "reply": "দুঃখিত, কোন কন্টাক্ট বুঝতে পারিনি। '১ নম্বর' বা '২ নম্বর' বলুন।",
                }
            self.state.recipient_name = chosen.get("name", "")
            self.state.recipient_email = chosen.get("email", "")
            self.state.disambiguation_candidates = []
            reply, awaiting = self._present_compose_or_next_slot(open_compose=bool(self.state.draft_body))
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "fill_recipient":
            self.state.active = True
            prompt = self._assign_recipient(parsed["text"])
            if prompt:
                return {
                    "handled": True,
                    "channel": "gmail",
                    "action": "recipient_clarification",
                    "success": True,
                    "awaiting_input": True,
                    "reply": prompt,
                }
            reply, awaiting = self._present_compose_or_next_slot(open_compose=bool(self.state.draft_body))
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "fill_message":
            subj, body = EmailHelper.extract_subject_and_body(parsed["text"])
            self.state.draft_subject = subj
            self.state.draft_body = body
            reply, awaiting = self._present_compose_or_next_slot(open_compose=True)
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "replace_draft":
            subj, body = EmailHelper.extract_subject_and_body(parsed["text"])
            self.state.draft_subject = subj
            self.state.draft_body = body
            reply, awaiting = self._present_compose_or_next_slot(open_compose=True)
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "append_draft":
            combined = f"{self.state.draft_body} {parsed['text'].strip()}".strip()
            _, body = EmailHelper.extract_subject_and_body(combined)
            self.state.draft_body = body
            reply, awaiting = self._present_compose_or_next_slot(open_compose=True)
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "clear_draft":
            self.state.draft_body = ""
            self.state.awaiting_slot = "message"
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": "জিমেইল খসড়া মেসেজটি মুছে ফেলা হয়েছে। নতুন কী লিখবেন বলুন?",
            }

        if action == "cancel_draft":
            self.state.draft_subject = ""
            self.state.draft_body = ""
            self.state.pending_content_candidate = ""
            self.state.awaiting_slot = ""
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "reply": "জিমেইল মেসেজ পাঠানো বাতিল করা হয়েছে।",
            }

        if action == "disambiguate_send_vs_content":
            cand = parsed["text"].strip()
            self.state.pending_content_candidate = cand
            self.state.awaiting_slot = "ambiguous_send"
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "awaiting_input": True,
                "reply": (
                    f"সতর্কতা — আপনি কি আগের জিমেইল খসড়া (\"{self.state.draft_body}\") পাঠাতে চান, "
                    f"নাকি \"{cand}\" নতুন মেসেজ হিসেবে লিখতে চান?\n"
                    "• নতুনটা বানাতে 'বদলে দাও' বলুন\n"
                    "• আগের সাথে যোগ করতে 'যোগ করো' বলুন\n"
                    "• আগের খসড়াটিই পাঠাতে 'মেসেজ পাঠাও' বা 'হ্যাঁ' বলুন।"
                ),
            }

        if action == "resolve_ambiguous_replace":
            cand = (self.state.pending_content_candidate or "").strip()
            self.state.pending_content_candidate = ""
            if cand:
                subj, body = EmailHelper.extract_subject_and_body(cand)
                self.state.draft_subject = subj
                self.state.draft_body = body
            reply, awaiting = self._present_compose_or_next_slot(open_compose=True)
            return {
                "handled": True,
                "channel": "gmail",
                "action": "replace_draft",
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "resolve_ambiguous_append":
            cand = (self.state.pending_content_candidate or "").strip()
            self.state.pending_content_candidate = ""
            if cand:
                self.state.draft_body = f"{self.state.draft_body} {cand}".strip()
            reply, awaiting = self._present_compose_or_next_slot(open_compose=True)
            return {
                "handled": True,
                "channel": "gmail",
                "action": "append_draft",
                "success": True,
                "awaiting_input": awaiting,
                "reply": reply,
            }

        if action == "confirm_send":
            to_email = self.state.recipient_email
            subj = self.state.draft_subject or "Message via VoiceMate"
            body = self.state.draft_body
            if not to_email or not body:
                reply, awaiting = self._present_compose_or_next_slot(open_compose=False)
                return {
                    "handled": True,
                    "channel": "gmail",
                    "action": action,
                    "success": False,
                    "awaiting_input": awaiting,
                    "reply": reply,
                }
            ok, method, msg = EmailHelper.send_email(to_email=to_email, subject=subj, body=body)
            self.state.reset()
            return {
                "handled": True,
                "channel": "gmail",
                "action": "send_email",
                "success": ok,
                "method": method,
                "recipient": to_email,
                "subject": subj,
                "message": body,
                "reply": msg,
            }

        if action == "exit_gmail":
            self.state.reset()
            if parsed.get("close_window"):
                DesktopAutomationHelper.close_current_app()
            return {
                "handled": True,
                "channel": "gmail",
                "action": action,
                "success": True,
                "reply": "জিমেইল ওয়ার্কফ্লো থেকে বের হওয়া হয়েছে।",
            }

        return None
