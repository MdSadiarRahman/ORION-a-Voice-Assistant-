"""
VoiceMate Email & Gmail Helper Module.
Handles spoken email normalization (English/Bangla/Banglish), Gmail web compose URLs,
optional SMTP delivery when credentials are present, and Chrome Compose dispatch.
"""
from email.message import EmailMessage
import os
import re
import smtplib
from typing import Optional, Tuple
import urllib.parse
import webbrowser

from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.workflow_utils import normalize_digits_lower

_DIRECT_EMAIL_RE = re.compile(
    r"([A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"
)
_STRICT_EMAIL_RE = re.compile(
    r"^[a-z0-9][a-z0-9._%+-]*@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}$"
)

_SPOKEN_AT_RE = re.compile(
    r"\s*(?:অ্যাট\s*দ্য\s*রেট\s*(?:অফ)?|এট\s*দ্য\s*রেট\s*(?:অফ)?|"
    r"at\s+the\s+rate\s+(?:of\s+)?|অ্যাট|এট|@|"
    r"\bat\b(?=\s+(?:gmail|জিমেইল|google\s*mail|yahoo|ইয়াহু|ইয়াইহু|outlook|hotmail|icloud|proton|live|edu|org|net)))\s*",
    flags=re.IGNORECASE,
)

_DOMAIN_WORDS = (
    (r"(?:গুগল\s*মেইল|জিমেইল|জি\s*মেইল|g\s*mail)", "gmail"),
    (r"(?:ইয়াহু|ইয়াহু)", "yahoo"),
    (r"(?:আউটলুক)", "outlook"),
    (r"(?:হটমেইল)", "hotmail"),
    (r"(?:ডট\s*কম|dot\s*com)", ".com"),
    (r"(?:ডট\s*নেট|dot\s*net)", ".net"),
    (r"(?:ডট\s*ওআরজি|dot\s*org)", ".org"),
    (r"(?:ডট\s*এডু|dot\s*edu)", ".edu"),
    (r"(?:ডট\s*বিডি|dot\s*bd)", ".bd"),
    (r"(?:\s*ডট\s*|\s*\bdot\b\s*)", "."),
    (r"(?:\s*আন্ডারস্কোর\s*|\s*\bunderscore\b\s*)", "_"),
    (r"(?:\s*(?:হাইফেন|ড্যাশ)\s*|\s*\b(?:hyphen|dash)\b\s*)", "-"),
)


class EmailHelper:
    """Provides spoken email normalization, Gmail Chrome compose, and optional SMTP dispatch."""

    @classmethod
    def normalize_spoken_email(
        cls, raw_text: str, allow_missing_at: bool = False
    ) -> Optional[str]:
        """
        Extracts and normalizes a spoken or typed email address across Bangla, Banglish, and English.
        Examples:
          - "rahim@gmail.com" -> "rahim@gmail.com"
          - "sadiar at the rate gmail dot com" -> "sadiar@gmail.com"
          - "tanvir এট জিমেইল ডট কম" -> "tanvir@gmail.com"
        """
        text = normalize_digits_lower(raw_text)
        if not text:
            return None

        # Strip surrounding punctuation/Bengali case particles around whitespace edges
        cleaned = re.sub(
            r"^(?:তার|আমার|প্রাপক(?:ের)?|ইমেইল(?:\s*অ্যাড্রেস|\s*ঠিকানা)?|জিমেইল(?:\s*অ্যাড্রেস|\s*ঠিকানা)?|"
            r"email|gmail|address|to|send\s+to|পাঠাও|হলো|হল)\s*[:\-]?\s*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        cleaned = re.sub(
            r"\s+(?:এ|তে|কে|ঠিকানায়|ঠিকানায়|অ্যাড্রেসে|ইমেইলে|জিমেইলে|প্লিজ|please)$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip(" ,.|:-")

        # 1. Direct standard email substring (including spaces right around @ / .)
        compact_sym = re.sub(r"\s*([@.])\s*", r"\1", cleaned)
        direct = _DIRECT_EMAIL_RE.search(compact_sym)
        if direct:
            candidate = direct.group(1).lower()
            if _STRICT_EMAIL_RE.fullmatch(candidate):
                return candidate

        # 2. Spoken Bengali / English symbol normalization ("at gmail dot com")
        spoken = _SPOKEN_AT_RE.sub("@", cleaned)
        for pat, repl in _DOMAIN_WORDS:
            spoken = re.sub(pat, repl, spoken, flags=re.IGNORECASE)

        if "@" not in spoken and allow_missing_at:
            # Handle STT dropping "at": e.g. "rahim gmail.com" or "rahim gmail com"
            m_dom = re.match(
                r"^([a-z0-9._\s+-]+?)\s+(gmail|yahoo|outlook|hotmail|icloud)(?:\s*\.?\s*(com|net|org|edu|bd))?$",
                spoken,
                flags=re.IGNORECASE,
            )
            if m_dom:
                local_guess = re.sub(r"\s+", "", m_dom.group(1))
                dom_name = m_dom.group(2).lower()
                tld = (m_dom.group(3) or "com").lower()
                spoken = f"{local_guess}@{dom_name}.{tld}"

        if "@" not in spoken:
            return None

        local_part, domain_part = spoken.split("@", 1)
        # Keep valid local characters and collapse spoken spacing
        local_clean = re.sub(r"\s+", "", local_part)
        local_clean = re.sub(r"[^a-z0-9._%+-]", "", local_clean).strip(".")

        domain_clean = re.sub(r"\s+", "", domain_part)
        domain_clean = re.sub(r"[^a-z0-9.-]", "", domain_clean).strip(".-")
        if domain_clean in {"gmail", "yahoo", "outlook", "hotmail", "icloud"}:
            domain_clean = f"{domain_clean}.com"

        candidate = f"{local_clean}@{domain_clean}"
        if _STRICT_EMAIL_RE.fullmatch(candidate):
            return candidate
        return None

    @staticmethod
    def extract_subject_and_body(text: str) -> Tuple[str, str]:
        """Extracts optional explicit Subject + Body, or derives a concise default Subject."""
        raw = (text or "").strip()
        subj_match = re.match(
            r"^(?:সাবজেক্ট|বিষয়|বিষয়|subject)\s*[:\-]?\s*(.+?)\s+"
            r"(?:এবং\s+|আর\s+)?(?:মেসেজ|বডি|বার্তা|body|message|msg)\s*[:\-]?\s*(.+)$",
            raw,
            flags=re.IGNORECASE,
        )
        if subj_match:
            subject = subj_match.group(1).strip(" ,.|:-") or "Message via VoiceMate"
            body = subj_match.group(2).strip(" ,.|:-")
            return subject[:90], body

        words = raw.split()
        if len(words) >= 3:
            snippet = " ".join(words[:6]).strip(" ,.|:-।?!")
            subject = snippet[:48] + ("..." if len(snippet) > 48 else "")
        else:
            subject = "Message via VoiceMate"
        return subject, raw

    @staticmethod
    def build_gmail_compose_url(to_email: str, subject: str = "", body: str = "") -> str:
        """Builds a Chrome-ready Gmail Web Compose URL pre-populated with To, Subject, and Body."""
        params = urllib.parse.urlencode(
            {
                "view": "cm",
                "fs": "1",
                "to": (to_email or "").strip(),
                "su": (subject or "").strip(),
                "body": (body or "").strip(),
            }
        )
        return f"https://mail.google.com/mail/?{params}"

    @staticmethod
    def open_gmail_inbox() -> bool:
        """Opens Gmail Web inbox in the user's browser."""
        try:
            return bool(webbrowser.open("https://mail.google.com"))
        except Exception:
            return False

    @classmethod
    def open_gmail_compose(cls, to_email: str, subject: str = "", body: str = "") -> Tuple[bool, str]:
        """Opens Gmail Web Compose with recipient, subject, and draft message filled in."""
        url = cls.build_gmail_compose_url(to_email=to_email, subject=subject, body=body)
        try:
            opened = bool(webbrowser.open(url))
            return opened, url
        except Exception:
            return False, url

    @staticmethod
    def _smtp_credentials() -> Tuple[str, str]:
        sender = (os.getenv("VOICEMATE_GMAIL_ADDRESS") or os.getenv("GMAIL_ADDRESS") or "").strip()
        app_pw = (
            os.getenv("VOICEMATE_GMAIL_APP_PASSWORD")
            or os.getenv("GMAIL_APP_PASSWORD")
            or ""
        ).strip()
        return sender, app_pw

    @classmethod
    def is_smtp_configured(cls) -> bool:
        sender, app_pw = cls._smtp_credentials()
        return bool(sender and app_pw)

    @classmethod
    def send_via_smtp(cls, to_email: str, subject: str, body: str) -> Tuple[bool, str]:
        """Dispatches email directly via Gmail SMTP SSL when App Password credentials are configured."""
        sender, app_pw = cls._smtp_credentials()
        if not sender or not app_pw:
            return False, "SMTP credentials configured নেই।"
        try:
            msg = EmailMessage()
            msg["From"] = sender
            msg["To"] = to_email
            msg["Subject"] = subject or "Message via VoiceMate"
            msg.set_content(body or "")

            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=12) as server:
                server.login(sender, app_pw)
                server.send_message(msg)
            return True, f"'{to_email}' ঠিকানায় Gmail SMTP-এর মাধ্যমে ইমেইল পাঠানো হয়েছে।"
        except Exception as exc:
            return False, f"SMTP দিয়ে ইমেইল পাঠানো যায়নি: {exc}"

    @classmethod
    def send_email(cls, to_email: str, subject: str, body: str) -> Tuple[bool, str, str]:
        """
        Dispatches email:
        1. Uses Gmail SMTP directly if configured in environment.
        2. Otherwise triggers Gmail Compose native Send shortcut (Ctrl+Enter) in Chrome.
        Returns: (dispatched, method, message)
        """
        if cls.is_smtp_configured():
            ok, msg = cls.send_via_smtp(to_email, subject, body)
            if ok:
                return True, "smtp", msg

        sent_in_chrome = DesktopAutomationHelper.send_gmail_compose()
        if sent_in_chrome:
            return (
                True,
                "chrome_compose",
                f"ক্রোম জিমেইলে '{to_email}' ঠিকানায় মেসেজটি পাঠানোর নির্দেশ (Ctrl+Enter) দেওয়া হয়েছে।",
            )
        return (
            False,
            "chrome_compose",
            f"ক্রোম জিমেইল উইন্ডোটি ফোকাস পাওয়া যায়নি; '{to_email}'-এর কম্পোজ পেজ খোলা আছে, অনুগ্রহ করে Send ক্লিক করুন।",
        )
