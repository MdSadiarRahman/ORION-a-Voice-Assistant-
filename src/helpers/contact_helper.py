"""
VoiceMate Laptop Agent - Contact Helper Module.
Manages contact lookup, phone dialing, and address book for the laptop agent.
"""
import json
import os
import re
import webbrowser
from typing import Optional, Tuple, List, Dict
from config import CONTACTS_FILE

class ContactHelper:
    @classmethod
    def _load_contacts(cls) -> List[Dict[str, str]]:
        if not os.path.exists(CONTACTS_FILE):
            return []
        try:
            with open(CONTACTS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    @classmethod
    def _save_contacts(cls, contacts: List[Dict[str, str]]) -> bool:
        try:
            with open(CONTACTS_FILE, "w", encoding="utf-8") as f:
                json.dump(contacts, f, ensure_ascii=False, indent=2)
            return True
        except Exception:
            return False

    @classmethod
    def get_all_contacts(cls) -> List[Dict[str, str]]:
        return cls._load_contacts()

    @classmethod
    def add_contact(cls, name: str, phone: str = "", relation: str = "", email: str = "") -> bool:
        contacts = cls._load_contacts()
        contacts.append({"name": name, "phone": phone, "relation": relation, "email": email})
        return cls._save_contacts(contacts)

    @staticmethod
    def _contains_word(text: str, word: str) -> bool:
        pattern = rf"(^|[^\w\u0980-\u09FF]){re.escape(word)}($|[^\w\u0980-\u09FF])"
        return bool(re.search(pattern, text, re.IGNORECASE))

    @classmethod
    def get_phone_number_by_name(cls, name_to_search: str) -> Optional[str]:
        """
        Finds phone number by contact name.
        Matches exact, substring, or discrete word match.
        """
        query_name = name_to_search.lower().strip()
        if not query_name:
            return None

        contacts = cls._load_contacts()
        for contact in contacts:
            c_name = contact.get("name", "").lower().strip()
            phone = contact.get("phone", "").strip()

            # ১. সরাসরি মিল থাকলে
            if c_name == query_name:
                return phone

            # ২. কন্টাক্ট নামের ভেতরে সার্চ করা নাম থাকলে
            if query_name in c_name:
                return phone

            # ৩. সার্চ করা নামের ভেতরে কন্টাক্ট নাম স্বতন্ত্র শব্দ হিসেবে থাকলে
            if cls._contains_word(query_name, c_name):
                return phone

        return None

    @classmethod
    def get_phone_number_by_last_digits(cls, last_digits: str) -> Optional[Tuple[str, str]]:
        """
        Finds contact by last digits of phone number.
        Returns (name, number) or None.
        """
        digits = re.sub(r"[^0-9]", "", last_digits)
        if not digits:
            return None

        contacts = cls._load_contacts()
        for contact in contacts:
            name = contact.get("name", "")
            raw_phone = contact.get("phone", "")
            clean_number = re.sub(r"[^0-9]", "", raw_phone)
            if clean_number.endswith(digits):
                return (name, raw_phone)

        return None

    @classmethod
    def find_matching_contacts(cls, query: str) -> List[Dict[str, str]]:
        """
        Finds all saved contacts matching a name, relation, or phone digits,
        ranked from exact match to partial/word match (enables disambiguation).
        """
        clean_q = (query or "").lower().strip()
        if not clean_q:
            return []

        digits_q = re.sub(r"[^0-9]", "", clean_q)
        scored: List[Tuple[int, Dict[str, str]]] = []
        for idx, contact in enumerate(cls._load_contacts()):
            name = (contact.get("name") or "").strip()
            relation = (contact.get("relation") or "").strip()
            phone = (contact.get("phone") or "").strip()
            email = (contact.get("email") or "").strip()
            tg_user = (contact.get("telegram") or contact.get("username") or "").strip()
            name_low = name.lower()
            rel_low = relation.lower()
            email_low = email.lower()
            phone_digits = re.sub(r"[^0-9]", "", phone)

            score = 0
            if name_low == clean_q or (rel_low and rel_low == clean_q):
                score = 100
            elif email_low and email_low == clean_q:
                score = 98
            elif digits_q and len(digits_q) >= 3 and phone_digits.endswith(digits_q):
                score = 95
            elif email_low and clean_q and clean_q in email_low:
                score = 88
            elif clean_q and (clean_q in name_low or (rel_low and clean_q in rel_low)):
                score = 80
            elif name_low and cls._contains_word(clean_q, name_low):
                score = 70
            elif tg_user and clean_q.lstrip("@") == tg_user.lower().lstrip("@"):
                score = 95

            if score > 0:
                detail = email or phone
                entry = {
                    "index": str(len(scored) + 1),
                    "name": name or phone or email,
                    "title": f"{name} ({detail})" if detail else name,
                    "phone": phone,
                    "email": email,
                    "relation": relation,
                    "telegram": tg_user,
                }
                scored.append((score, entry))

        scored.sort(key=lambda item: (-item[0], item[1]["name"].lower()))
        results: List[Dict[str, str]] = []
        for i, (_, entry) in enumerate(scored, start=1):
            entry["index"] = str(i)
            results.append(entry)
        return results

    @classmethod
    def make_call(cls, number: str, name: str) -> str:
        """
        Initiates call using Windows tel: URI handler (Phone Link, Skype, etc.)
        """
        clean_number = re.sub(r"[^0-9+]", "", number)
        try:
            webbrowser.open(f"tel:{clean_number}")
            if name == number:
                return f"{number} নাম্বারে কল করা হচ্ছে"
            else:
                return f"{name} কে কল করা হচ্ছে"
        except Exception:
            return f"{name} এর নাম্বারে কল করা সম্ভব হয়নি"
