"""
VoiceMate Laptop Agent - SMS and Messaging Helper Module.
Handles WhatsApp & Telegram deep linking, desktop protocol launch, and web messaging on Windows.
"""
import os
import re
from typing import Tuple
import urllib.parse
import webbrowser


class SmsHelper:
    @staticmethod
    def normalize_phone(phone_number: str) -> str:
        """Normalizes Bangladeshi and international phone numbers to digits."""
        clean_number = re.sub(r"[^0-9]", "", phone_number or "")
        if clean_number.startswith("0"):
            clean_number = "88" + clean_number
        return clean_number

    @classmethod
    def send_sms(cls, phone_number: str, message: str) -> str:
        """Sends message to given phone number via WhatsApp Web / API link."""
        clean_number = cls.normalize_phone(phone_number)
        encoded_msg = urllib.parse.quote(message or "")
        wa_url = f"https://api.whatsapp.com/send?phone={clean_number}&text={encoded_msg}"
        try:
            webbrowser.open(wa_url)
            return f"{phone_number} নাম্বারে মেসেজ পাঠানোর জন্য উইন্ডো খোলা হয়েছে।"
        except Exception:
            return "মেসেজ পাঠানো সম্ভব হয়নি।"

    @classmethod
    def open_whatsapp_chat(
        cls,
        phone_number: str = "",
        message: str = "",
        prefer_desktop: bool = False,
    ) -> Tuple[bool, str]:
        """
        Opens a WhatsApp chat (via desktop whatsapp:// protocol or api.whatsapp.com fallback)
        with optional prefilled text.
        """
        clean_number = cls.normalize_phone(phone_number) if phone_number else ""
        encoded_msg = urllib.parse.quote(message or "")
        query_parts = []
        if clean_number:
            query_parts.append(f"phone={clean_number}")
        if encoded_msg:
            query_parts.append(f"text={encoded_msg}")
        qs = "&".join(query_parts)

        if prefer_desktop and qs:
            uri = f"whatsapp://send?{qs}"
            try:
                if hasattr(os, "startfile"):
                    os.startfile(uri)
                    return True, uri
            except Exception:
                pass

        web_url = f"https://api.whatsapp.com/send?{qs}" if qs else "https://web.whatsapp.com"
        try:
            opened = bool(webbrowser.open(web_url))
            return opened, web_url
        except Exception:
            return False, web_url

    @classmethod
    def open_telegram_target(
        cls,
        username: str = "",
        phone_number: str = "",
        message: str = "",
        prefer_desktop: bool = True,
    ) -> Tuple[bool, str]:
        """
        Opens a Telegram chat/channel/bot by @username or phone using tg://resolve
        or https://t.me / https://web.telegram.org fallback.
        """
        clean_user = (username or "").strip().lstrip("@")
        clean_phone = cls.normalize_phone(phone_number) if phone_number else ""

        desktop_uri = ""
        web_url = "https://web.telegram.org"

        if clean_user:
            desktop_uri = f"tg://resolve?domain={urllib.parse.quote(clean_user)}"
            if message:
                desktop_uri += f"&text={urllib.parse.quote(message)}"
            web_url = f"https://t.me/{urllib.parse.quote(clean_user)}"
        elif clean_phone:
            desktop_uri = f"tg://resolve?phone={clean_phone}"
            if message:
                desktop_uri += f"&text={urllib.parse.quote(message)}"
        elif message:
            encoded = urllib.parse.quote(message)
            desktop_uri = f"tg://msg?text={encoded}"
            web_url = f"https://t.me/share/url?url=&text={encoded}"

        if prefer_desktop and desktop_uri:
            try:
                if hasattr(os, "startfile"):
                    os.startfile(desktop_uri)
                    return True, desktop_uri
            except Exception:
                pass

        try:
            opened = bool(webbrowser.open(web_url))
            return opened, web_url
        except Exception:
            return False, web_url

    @staticmethod
    def can_send_sms() -> bool:
        return True
