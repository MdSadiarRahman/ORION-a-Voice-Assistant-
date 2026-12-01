"""
VoiceMate Dynamic Cross-Platform, Multi-Browser, Window & Local PC Workspace Controller.

Capabilities:
  1. Multi-browser & multi-platform navigation (Chrome, Edge, Firefox, Brave;
     Daraz, Facebook, GitHub, Wikipedia, Amazon, LinkedIn, Reddit, StackOverflow, Spotify, ChatGPT, etc.)
     with stateful slot filling ("<platform> khulo" -> asks what to search -> searches on that platform).
  2. Universal in-page / browser controls ("search bar e ... lekho", "address bar e ...",
     "page down/up", "go to top/bottom", "next/prev/new/close tab", "zoom in/out", "find in page").
  3. Dynamic desktop window/tab focus & title-based selection ("title onujai <name> open",
     "<name> window/tab e jao", open-window listing).
  4. Dynamic Windows PC & File Explorer navigation ("this pc dhuko", "d drive e dhuko",
     "downloads/desktop/documents khulo", "<folder> folder e dhuko", "<file> file khulo",
     ordinal index selection, parent folder navigation, and Explorer live search).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil
import string
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.parse
import webbrowser

from config import DOCS_DIR
from src.document_intelligence.file_search import DEFAULT_EXCLUDED_DIRS, FileSearchEngine
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.workflow_utils import (
    OPEN_ACTION_VERBS,
    extract_ordinal_index,
    has_gmail_mention,
    has_google_mention,
    has_youtube_mention,
    is_search_prompt_cancellation,
    is_standalone_command_barge_in,
    normalize_digits_lower,
    parse_scroll_command,
    select_ranked_item,
    strip_fillers,
)


_BROWSER_SPECS: Dict[str, Dict[str, Any]] = {
    "chrome": {
        "display": "Google Chrome",
        "titles": ["google chrome", "chrome"],
        "exes": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ],
        "which": "chrome",
    },
    "edge": {
        "display": "Microsoft Edge",
        "titles": ["microsoft edge", "edge"],
        "exes": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "which": "msedge",
    },
    "firefox": {
        "display": "Mozilla Firefox",
        "titles": ["mozilla firefox", "firefox"],
        "exes": [
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
        ],
        "which": "firefox",
    },
    "brave": {
        "display": "Brave Browser",
        "titles": ["brave"],
        "exes": [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        ],
        "which": "brave",
    },
}

_BROWSER_ALIASES: Dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "ক্রোম": "chrome",
    "edge": "edge",
    "msedge": "edge",
    "microsoft edge": "edge",
    "এজ": "edge",
    "মাইক্রোসফট এজ": "edge",
    "firefox": "firefox",
    "mozilla": "firefox",
    "mozilla firefox": "firefox",
    "ফায়ারফক্স": "firefox",
    "ফায়ারফক্স": "firefox",
    "brave": "brave",
    "ব্রেভ": "brave",
}

_PLATFORMS: Dict[str, Dict[str, Any]] = {
    "daraz": {
        "bn": "দারাজ",
        "home": "https://www.daraz.com.bd",
        "search": "https://www.daraz.com.bd/catalog/?q={q}",
        "aliases": ("daraz", "দারাজ", "দারাজে", "দারাজের"),
    },
    "facebook": {
        "bn": "ফেসবুক",
        "home": "https://www.facebook.com",
        "search": "https://www.facebook.com/search/top/?q={q}",
        "aliases": ("facebook", "fb", "ফেসবুক", "ফেসবুকে", "ফেসবুকের"),
    },
    "github": {
        "bn": "গিটহাব",
        "home": "https://github.com",
        "search": "https://github.com/search?q={q}",
        "aliases": ("github", "গিটহাব", "গিটহাবে", "গিটহাবের"),
    },
    "wikipedia": {
        "bn": "উইকিপিডিয়া",
        "home": "https://en.wikipedia.org",
        "search": "https://en.wikipedia.org/wiki/Special:Search?search={q}",
        "aliases": ("wikipedia", "wiki", "উইকিপিডিয়া", "উইকিপিডিয়া", "উইকিপিডিয়ায়", "উইকি"),
    },
    "amazon": {
        "bn": "অ্যামাজন",
        "home": "https://www.amazon.com",
        "search": "https://www.amazon.com/s?k={q}",
        "aliases": ("amazon", "অ্যামাজন", "অ্যামাজনে"),
    },
    "linkedin": {
        "bn": "লিঙ্কডইন",
        "home": "https://www.linkedin.com",
        "search": "https://www.linkedin.com/search/results/all/?keywords={q}",
        "aliases": ("linkedin", "লিঙ্কডইন", "লিঙ্কডইনে"),
    },
    "twitter": {
        "bn": "এক্স",
        "home": "https://x.com",
        "search": "https://x.com/search?q={q}",
        "aliases": ("twitter", "টুইটার", "টুইটারে"),
    },
    "reddit": {
        "bn": "রেডিট",
        "home": "https://www.reddit.com",
        "search": "https://www.reddit.com/search/?q={q}",
        "aliases": ("reddit", "রেডিট", "রেডিটে"),
    },
    "stackoverflow": {
        "bn": "স্ট্যাকওভারফ্লো",
        "home": "https://stackoverflow.com",
        "search": "https://stackoverflow.com/search?q={q}",
        "aliases": ("stackoverflow", "stack overflow", "স্ট্যাকওভারফ্লো"),
    },
    "bikroy": {
        "bn": "বিক্রয়",
        "home": "https://bikroy.com",
        "search": "https://bikroy.com/en/ads/bangladesh?query={q}",
        "aliases": ("bikroy", "বিক্রয়", "বিক্রয়"),
    },
    "chaldal": {
        "bn": "চালডাল",
        "home": "https://chaldal.com",
        "search": "https://chaldal.com/search/{q}",
        "aliases": ("chaldal", "চালডাল", "চালডালে"),
    },
    "bing": {
        "bn": "বিং",
        "home": "https://www.bing.com",
        "search": "https://www.bing.com/search?q={q}",
        "aliases": ("bing", "বিং", "বিংয়ে"),
    },
    "duckduckgo": {
        "bn": "ডাকডাকগো",
        "home": "https://duckduckgo.com",
        "search": "https://duckduckgo.com/?q={q}",
        "aliases": ("duckduckgo", "ডাকডাকগো"),
    },
    "spotify": {
        "bn": "স্পটিফাই",
        "home": "https://open.spotify.com",
        "search": "https://open.spotify.com/search/{q}",
        "aliases": ("spotify", "স্পটিফাই", "স্পটিফাইয়ে"),
    },
    "chatgpt": {
        "bn": "চ্যাটজিপিটি",
        "home": "https://chatgpt.com",
        "search": "https://chatgpt.com/?q={q}",
        "aliases": ("chatgpt", "gpt", "চ্যাটজিপিটি", "চ্যাটজিপিটিতে"),
    },
    "maps": {
        "bn": "গুগল ম্যাপস",
        "home": "https://maps.google.com",
        "search": "https://www.google.com/maps/search/{q}",
        "aliases": ("google maps", "maps", "ম্যাপ", "ম্যাপস", "ম্যাপে"),
    },
    "drive": {
        "bn": "গুগল ড্রাইভ",
        "home": "https://drive.google.com",
        "search": "https://drive.google.com/drive/search?q={q}",
        "aliases": ("google drive", "গুগল ড্রাইভ"),
    },
}

_BENGALI_DRIVE_LETTERS: Dict[str, str] = {
    "সি": "C", "c": "C",
    "ডি": "D", "d": "D",
    "ই": "E", "e": "E",
    "এফ": "F", "f": "F",
    "জি": "G", "g": "G",
    "এইচ": "H", "h": "H",
}

_SPECIAL_FOLDERS: Dict[str, Tuple[str, ...]] = {
    "downloads": ("downloads", "download", "ডাউনলোড", "ডাউনলোডস"),
    "desktop": ("desktop", "ডেস্কটপ"),
    "documents": ("documents", "my documents", "ডকুমেন্টস", "ডকুমেন্ট"),
    "pictures": ("pictures", "photos", "পিকচার্স"),
    "music": ("music", "মিউজিক"),
    "videos": ("videos", "ভিডিওজ"),
}

_LOCAL_NAV_VERBS = (
    "dhuko", "dhukte", "dhukun", "dhuk", "open", "launch", "khulo", "kholo",
    "jao", "jau", "dekhao", "show", "browse", "enter", "visit", "view", "প্লিজ",
    "ঢুকো", "ঢুকুন", "ঢুকতে", "খোলো", "খুলো", "যাও", "যান", "দেখাও", "ওপেন",
)

_SEARCH_VERBS = (
    "search", "সার্চ", "খুঁজো", "খুঁজুন", "খুঁজে", "খুঁজতে",
    "দেখাও", "লেখো", "লিখো", "লিখ", "likho", "lekho", "likhun", "lekhun",
)

_ACTION_FILLER_WORDS = (
    "সার্চ", "search", "খুঁজো", "খুঁজুন", "খুঁজে", "খুঁজতে", "দেখাও",
    "লেখো", "লিখো", "লিখ", "টাইপ", "type", "write", "enter",
    "lekho", "lekhun", "likho", "likhun",
    "দাও", "করো", "করুন", "আমাকে", "আমার", "দিয়ে", "দিয়ে", "গিয়ে", "গিয়ে", "করে",
    "koro", "kore", "korun", "dao", "please", "pls", "আবার", "নতুন করে",
    "শুধু লেখো", "শুধু লিখো", "এন্টার দিও না", "don't search", "only type",
    "browser", "ব্রাউজার", "ব্রাউজারে",
    "এ", "তে", "এর", "য়ে", "e", "er", "te", "a", "in", "on", "for", "with", "into",
)


class DynamicNavigationHelper:
    """Handles cross-browser launch, live open-window focus, and Windows Explorer / PC navigation."""

    @staticmethod
    def resolve_browser_from_text(norm: str) -> Optional[str]:
        for alias in sorted(_BROWSER_ALIASES.keys(), key=len, reverse=True):
            if re.search(rf"(^|[^\w\u0980-\u09FF]){re.escape(alias)}($|[^\w\u0980-\u09FF])", norm):
                return _BROWSER_ALIASES[alias]
        return None

    @staticmethod
    def open_url_in_browser(url: str, browser: Optional[str] = None) -> bool:
        key = _BROWSER_ALIASES.get((browser or "").lower().strip(), (browser or "").lower().strip())
        if key and key in _BROWSER_SPECS:
            spec = _BROWSER_SPECS[key]
            for exe in spec["exes"]:
                if os.path.isfile(exe):
                    try:
                        subprocess.Popen([exe, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return True
                    except Exception:
                        pass
            which_cmd = shutil.which(spec["which"])
            if which_cmd:
                try:
                    subprocess.Popen([which_cmd, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return True
                except Exception:
                    pass
        try:
            return bool(webbrowser.open(url))
        except Exception:
            return False

    @staticmethod
    def list_available_drives() -> List[Dict[str, Any]]:
        drives: List[Dict[str, Any]] = []
        for idx, letter in enumerate(string.ascii_uppercase, start=1):
            p = Path(f"{letter}:\\")
            try:
                if p.exists():
                    drives.append({
                        "index": str(len(drives) + 1),
                        "title": f"{letter}: ড্রাইভ ({letter}:\\)",
                        "path": str(p),
                        "is_dir": True,
                        "type": "ড্রাইভ",
                    })
            except OSError:
                continue
        return drives

    @staticmethod
    def resolve_special_folder(folder_key: str) -> Optional[Path]:
        home = Path.home()
        title_name = folder_key.title()
        candidates = [
            home / title_name,
            home / "OneDrive" / title_name,
        ]
        if folder_key == "documents" and DOCS_DIR.exists():
            candidates.append(DOCS_DIR)
        for p in candidates:
            try:
                if p.exists() and p.is_dir():
                    return p
            except OSError:
                continue
        return None

    @staticmethod
    def open_this_pc() -> Tuple[bool, List[Dict[str, Any]]]:
        try:
            subprocess.Popen(["explorer.exe", "shell:MyComputerFolder"])
            opened = True
        except Exception:
            opened = False
        items = DynamicNavigationHelper.list_available_drives()
        return opened, items

    @staticmethod
    def open_path_in_explorer(path: Path) -> bool:
        target = str(path)
        try:
            if path.is_dir():
                subprocess.Popen(["explorer.exe", target])
            else:
                os.startfile(target)
            return True
        except Exception:
            try:
                os.startfile(target)
                return True
            except Exception:
                return False

    @staticmethod
    def list_directory_items(directory: Path, limit: int = 40) -> List[Dict[str, Any]]:
        entries: List[Tuple[bool, str, Path]] = []
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("$") or name.lower() in {"system volume information", "pagefile.sys", "hiberfil.sys", "swapfile.sys"}:
                        continue
                    try:
                        is_dir = entry.is_dir()
                    except OSError:
                        is_dir = False
                    entries.append((is_dir, name, Path(entry.path)))
        except OSError:
            return []

        entries.sort(key=lambda item: (not item[0], item[1].lower()))
        items: List[Dict[str, Any]] = []
        for idx, (is_dir, name, p) in enumerate(entries[:limit], start=1):
            items.append({
                "index": str(idx),
                "title": name,
                "path": str(p),
                "is_dir": is_dir,
                "type": "ফোল্ডার" if is_dir else "ফাইল",
            })
        return items

    @staticmethod
    def find_local_entry(
        query: str,
        active_dir: Optional[str] = None,
        prefer_dir: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        clean_q = (query or "").strip().strip("\"'`")
        if not clean_q:
            return None
        q_lower = clean_q.lower()

        # Direct explicit path check
        try:
            p = Path(clean_q)
            if p.exists():
                return {
                    "title": p.name or str(p),
                    "path": str(p),
                    "is_dir": p.is_dir(),
                    "type": "ফোল্ডার" if p.is_dir() else "ফাইল",
                }
        except OSError:
            pass

        candidates: List[Dict[str, Any]] = []

        # 1. Search current active directory immediately (fast path)
        if active_dir and active_dir != "THIS_PC":
            cur_path = Path(active_dir)
            if cur_path.is_dir():
                active_candidates = DynamicNavigationHelper.list_directory_items(cur_path, limit=120)
                if prefer_dir is True:
                    pool = [c for c in active_candidates if c["is_dir"]]
                elif prefer_dir is False:
                    pool = [c for c in active_candidates if not c["is_dir"]]
                else:
                    pool = active_candidates
                matched_here = select_ranked_item(pool, clean_q, label_keys=("title",)) or (
                    select_ranked_item(active_candidates, clean_q, label_keys=("title",)) if prefer_dir is not None else None
                )
                if matched_here:
                    return matched_here
                candidates.extend(active_candidates)

        # 2. Check drives + common user folders + shallow drive roots (fast, bounded depth)
        roots: List[Path] = []
        for key in ("desktop", "downloads", "documents"):
            sp = DynamicNavigationHelper.resolve_special_folder(key)
            if sp:
                roots.append(sp)
        if DOCS_DIR.exists():
            roots.append(DOCS_DIR)
        for drv in DynamicNavigationHelper.list_available_drives():
            roots.append(Path(drv["path"]))

        seen_paths = {c["path"].lower() for c in candidates}
        for root in roots:
            for item in DynamicNavigationHelper.list_directory_items(root, limit=60):
                low = item["path"].lower()
                if low not in seen_paths:
                    seen_paths.add(low)
                    candidates.append(item)
                # Inspect one subdirectory level for folders matching partial tokens
                if item["is_dir"] and item["title"].lower() not in DEFAULT_EXCLUDED_DIRS and len(candidates) < 400:
                    for sub in DynamicNavigationHelper.list_directory_items(Path(item["path"]), limit=25):
                        slow = sub["path"].lower()
                        if slow not in seen_paths:
                            seen_paths.add(slow)
                            candidates.append(sub)

        if prefer_dir is True:
            dir_only = [c for c in candidates if c["is_dir"]]
            matched = select_ranked_item(dir_only, clean_q, label_keys=("title",))
            if matched:
                return matched
        elif prefer_dir is False:
            file_only = [c for c in candidates if not c["is_dir"]]
            matched = select_ranked_item(file_only, clean_q, label_keys=("title",))
            if matched:
                return matched

        matched = select_ranked_item(candidates, clean_q, label_keys=("title",))
        if matched:
            return matched

        # 3. Deep authorized search via FileSearchEngine when searching for files
        if prefer_dir is not True:
            try:
                results = FileSearchEngine().search(q_lower, search_content=False, max_results=3)
                if results:
                    top = results[0]
                    return {
                        "title": top.filename,
                        "path": str(top.path),
                        "is_dir": False,
                        "type": "ফাইল",
                    }
            except Exception:
                pass
        return None


@dataclass
class DynamicWorkspaceState:
    active: bool = False
    mode: str = ""  # "", "web", "explorer"
    active_browser: str = "chrome"
    active_platform: str = ""
    awaiting_slot: str = ""  # "", "platform_query"
    last_query: str = ""
    current_dir: str = ""
    last_items: List[Dict[str, Any]] = field(default_factory=list)
    last_updated: float = 0.0

    def reset(self) -> None:
        self.active = False
        self.mode = ""
        self.active_platform = ""
        self.awaiting_slot = ""
        self.last_query = ""
        self.current_dir = ""
        self.last_items = []
        self.last_updated = 0.0


class DynamicWorkspaceWorkflow:
    """
    Universal stateful controller enabling interactive cross-browser, cross-platform,
    title-based window/item switching, and Windows File Explorer / Drive navigation.
    """

    def __init__(self, state: Optional[DynamicWorkspaceState] = None):
        self.state = state if state is not None else DynamicWorkspaceState()

    @property
    def is_active(self) -> bool:
        return bool(self.state.active)

    def reset(self) -> None:
        self.state.reset()

    @staticmethod
    def _detect_platform(norm: str) -> Optional[str]:
        for key, cfg in _PLATFORMS.items():
            for alias in cfg["aliases"]:
                if re.search(rf"(^|[^\w\u0980-\u09FF]){re.escape(alias)}($|[^\w\u0980-\u09FF])", norm):
                    return key
        return None

    @staticmethod
    def _has_platform_preposition(norm: str, platform_key: str) -> bool:
        aliases = _PLATFORMS[platform_key]["aliases"]
        for alias in aliases:
            if alias.endswith(("ে", "ের", "য়", "তে")) and re.search(rf"{re.escape(alias)}(?:$|\s)", norm):
                return True
            if re.search(rf"\b{re.escape(alias)}\s+(?:e|er|te|in|on)\b", norm):
                return True
        return False

    @staticmethod
    def _extract_drive_letter(norm: str) -> Optional[str]:
        m = re.search(r"\b([a-z])\s*(?::\\?(?=\s|$)|drive|ড্রাইভ(?:ে|ের)?)\b", norm)
        if m:
            return m.group(1).upper()
        m_rev = re.search(r"\bdrive\s+([a-z])\b", norm)
        if m_rev:
            return m_rev.group(1).upper()
        for bn_ltr, en_ltr in _BENGALI_DRIVE_LETTERS.items():
            if not bn_ltr.isascii() and re.search(rf"(?:^|\s){re.escape(bn_ltr)}\s*ড্রাইভ", norm):
                return en_ltr
        return None

    @staticmethod
    def _extract_special_folder_key(norm: str) -> Optional[str]:
        for key, aliases in _SPECIAL_FOLDERS.items():
            for alias in aliases:
                if re.search(rf"(^|[^\w\u0980-\u09FF]){re.escape(alias)}($|[^\w\u0980-\u09FF])", norm):
                    return key
        return None

    @classmethod
    def parse_command(
        cls,
        raw_text: str,
        is_active: bool = False,
        mode: str = "",
        awaiting_slot: str = "",
        has_items: bool = False,
        total_items: int = 0,
    ) -> Optional[Dict[str, Any]]:
        text = (raw_text or "").strip()
        if not text:
            return None
        norm = normalize_digits_lower(text)

        # Defer cleanly to dedicated channels when they own the mention (unless explicit browser/window control)
        has_explicit_other_browser = DynamicNavigationHelper.resolve_browser_from_text(norm) in {"edge", "firefox", "brave"}
        if not has_explicit_other_browser and (has_youtube_mention(norm) or has_gmail_mention(norm) or has_google_mention(norm)):
            if not any(w in norm for w in ("tab e jao", "window e jao", "ট্যাবে যাও", "উইন্ডোতে যাও")):
                return None

        # Avoid overriding pricing/document QA/product/browser-agent requests
        if any(w in norm for w in ("দাম কত", "price", "prices", "অ্যাসাইনমেন্ট", "assignment")):
            if "folder" not in norm and "ফোল্ডার" not in norm and "dhuko" not in norm and "ঢুকো" not in norm:
                return None
        if any(
            w in norm
            for w in (
                "browser agent", "web agent", "ব্রাউজার এজেন্ট", "playwright",
                "অটোমেশন করো", "স্ক্রিনশট", "screenshot", "ডকলিং", "docling",
            )
        ):
            return None

        # 1. Exit workspace workflow
        if is_active and any(
            p in norm
            for p in ("exit explorer", "close explorer", "exit workspace", "ওয়ার্কফ্লো থেকে বের হও", "এক্সপ্লোরার বন্ধ করো")
        ):
            return {"action": "exit_workspace", "close_window": "বন্ধ" in norm or "close" in norm}

        # 2. List open desktop windows / list directory items
        if any(
            p in norm
            for p in (
                "open windows list", "list open windows", "kon kon window khola",
                "কি কি উইন্ডো খোলা", "কী কী উইন্ডো খোলা", "খোলা উইন্ডোগুলো",
            )
        ):
            return {"action": "list_windows"}

        if is_active and mode == "explorer" and any(
            p in norm for p in ("list files", "show files", "কি কি ফাইল", "কী কী ফাইল", "ফোল্ডার দেখাও", "কি কি আছে")
        ):
            return {"action": "list_dir"}

        # 3. Go to parent folder / Back in Explorer
        if any(
            p in norm
            for p in (
                "parent folder", "up folder", "upore folder", "আগের ফোল্ডার",
                "উপরে ফোল্ডারে যাও", "উপরের ফোল্ডারে", "folder back", "explorer back",
            )
        ) or (is_active and mode == "explorer" and norm in {"back", "back jao", "পিছনে যাও", "ব্যাকে যাও"}):
            return {"action": "explorer_parent"}

        # 4. This PC / My Computer
        if any(
            p in norm
            for p in ("this pc", "my computer", "দিস পিসি", "মাই কম্পিউটার")
        ) and any(v in norm for v in _LOCAL_NAV_VERBS + ("this", "দিস", "পিসি", "কম্পিউটার")):
            return {"action": "open_this_pc"}

        # 5. Drive navigation ("d drive e dhuko", "ডি ড্রাইভে ঢুকো", "c drive open")
        drive_letter = cls._extract_drive_letter(norm)
        if drive_letter and any(v in norm for v in _LOCAL_NAV_VERBS + ("drive", "ড্রাইভ", "ড্রাইভে")):
            return {"action": "open_drive", "drive": drive_letter}

        # 6. Special user folders ("downloads e dhuko", "desktop khulo", "documents e jao")
        special_key = cls._extract_special_folder_key(norm)
        if (
            special_key
            and norm not in {"show desktop", "ডেস্কটপ দেখাও"}
            and any(v in norm for v in _LOCAL_NAV_VERBS)
            and not any(bad in norm for bad in ("উত্তর", "answer", "সলভ", "solve", "pdf", ".docx"))
        ):
            return {"action": "open_special_folder", "folder_key": special_key}

        # 7. Title-based window/tab/item open & explicit window switching
        has_title_marker = any(
            w in norm
            for w in (
                "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী", "title অনুযায়ী", "title অনুযায়ী",
                "title onujai", "title anujayi", "by title",
            )
        )
        if has_title_marker:
            sel = strip_fillers(
                text,
                [
                    "টাইটেল অনুযায়ী", "টাইটেল অনুযায়ী", "title অনুযায়ী", "title অনুযায়ী",
                    "title onujai", "title anujayi", "by title", "অনুযায়ী", "অনুযায়ী",
                    "কাজ করো", "ওপেন করো", "ওপেন", "খোলো", "খুলো", "ঢুকো", "যাও",
                    "open koro", "open", "dhuko", "jao", "jau", "koro", "করে দাও",
                ],
            )
            if sel:
                return {"action": "open_by_title", "selector": sel}

        # Window / browser tab switching by title: "<name> tab e jao" / "<name> window e jao"
        win_switch = re.search(
            r"^(.+?)\s+(?:window|উইন্ডো|উইন্ডোতে|tab|ট্যাব|ট্যাবে)\s*(?:e|এ|তে|in|on)?\s*(?:jao|jau|যাও|যান|switch(?:\s*koro)?|সুইচ\s*করো|আনো|খোলো|open)?$",
            text,
            flags=re.IGNORECASE,
        )
        if win_switch and not any(w in norm for w in ("নতুন ট্যাব", "new tab", "পরের ট্যাব", "next tab", "আগের ট্যাব", "previous tab", "close tab", "ট্যাব বন্ধ")):
            target_title = win_switch.group(1).strip()
            if target_title and len(target_title.split()) <= 5:
                return {"action": "switch_window", "query": target_title}

        # 8. Enter local folder / open local file ("ai folder e dhuko", "notes.pdf file khulo", "voicemate folder open")
        has_folder_word = any(w in norm for w in ("folder", "ফোল্ডার", "ফোল্ডারে", "ডিরেক্টরি", "directory"))
        has_file_word = any(w in norm for w in ("file", "ফাইল", "ফাইলে", "ফাইলটি", "ফাইলটা"))
        has_enter_verb = any(
            re.search(rf"(^|[^\w\u0980-\u09FF]){re.escape(v)}($|[^\w\u0980-\u09FF])", norm)
            for v in ("dhuko", "dhukun", "dhukte", "ঢুকো", "ঢুকুন", "ঢুকতে", "open", "khulo", "kholo", "খোলো", "খুলো", "যাও", "jao", "jau", "ক্লিক")
        )
        # Skip if it's a Document Q&A / local search phrase (already owned by CommandProcessor)
        is_doc_qa_or_find = any(w in norm for w in ("উত্তর", "answer", "পড়ো", "পড়ো", "read", "খুঁজে দাও", "খুঁজো", "সামারি", "summarize"))
        if (has_folder_word or (has_file_word and not is_doc_qa_or_find) or (is_active and mode == "explorer" and has_enter_verb)) and has_enter_verb:
            n_items = total_items if total_items > 0 else (10 if has_items else 0)
            ord_idx = extract_ordinal_index(norm, n_items) if (is_active and has_items and n_items > 0) else None
            if ord_idx is not None:
                return {"action": "open_ordinal_item", "index": ord_idx}
            cleaned = strip_fillers(
                text,
                [
                    "folder", "ফোল্ডার", "ফোল্ডারে", "ফোল্ডারটা", "ফোল্ডারটি",
                    "file", "ফাইল", "ফাইলে", "ফাইলটা", "ফাইলটি", "ডিরেক্টরি",
                    "dhuko", "dhukun", "dhukte", "open koro", "open", "khulo", "kholo",
                    "jao", "jau", "ঢুকো", "ঢুকুন", "ঢুকতে", "খোলো", "খুলো", "ওপেন",
                    "যাও", "যান", "ভেতরে", "মধ্যে", "এ", "তে", "এর", "e", "te", "in", "into", "করো", "দাও",
                ],
            )
            if cleaned:
                prefer_dir: Optional[bool] = True if has_folder_word else (False if has_file_word else None)
                return {"action": "open_local_entry", "query": cleaned, "prefer_dir": prefer_dir}

        # Direct "<anything> e dhuko" even without the word "folder" (when not a known web/chat app)
        dhuko_match = re.search(r"^(.+?)\s+(?:e|এ|তে|te)?\s*(?:dhuko|dhukun|ঢুকো|ঢুকুন)$", text, flags=re.IGNORECASE)
        if dhuko_match:
            cand = strip_fillers(dhuko_match.group(1), ["এ", "তে", "e", "te", "folder", "ফোল্ডার"])
            if cand and cls._detect_platform(cand.lower()) is None:
                return {"action": "open_local_entry", "query": cand, "prefer_dir": None}

        # 9. Universal browser tab/address/zoom/find/search-bar controls
        browser_key = DynamicNavigationHelper.resolve_browser_from_text(norm)
        has_search_bar = any(w in norm for w in ("search bar", "search box", "সার্চ বার", "সার্চবার", "সার্চ বক্স", "সার্চবারে"))
        has_address_bar = any(w in norm for w in ("address bar", "url bar", "অ্যাড্রেস বার", "অ্যাড্রেস বারে", "ইউআরএল বার"))

        if has_address_bar:
            addr_m = re.search(r"(?:address\s*bar|url\s*bar|অ্যাড্রেস\s*বার|ইউআরএল\s*বার)\s*(?:এ|তে|এতে|in|on|e)?\s+(.+)$", text, flags=re.IGNORECASE)
            raw_addr = addr_m.group(1) if addr_m else text
            addr_q = strip_fillers(
                raw_addr,
                ["address bar", "url bar", "অ্যাড্রেস বার", "অ্যাড্রেস বারে", "ইউআরএল বার"] + list(OPEN_ACTION_VERBS) + list(_ACTION_FILLER_WORDS),
            )
            if addr_q:
                return {"action": "address_bar_go", "query": addr_q, "browser": browser_key}

        if has_search_bar:
            sb_fillers = ["search bar", "search box", "সার্চ বার", "সার্চ বারে", "সার্চবার", "সার্চ বক্স"] + list(_ACTION_FILLER_WORDS)
            if any(w in norm for w in ("মুছে", "muche", "mucho", "clear", "ক্লিয়ার", "ক্লিয়ার", "খালি", "khali", "erase")):
                q_after = strip_fillers(
                    text,
                    sb_fillers + [
                        "মুছে ফেলো", "মুছে দাও", "মুছে", "muche felo", "muche dao", "muche", "mucho",
                        "ফেলো", "felo", "felun", "ক্লিয়ার", "ক্লিয়ার", "clear", "খালি", "khali", "erase",
                    ],
                )
                if not q_after or q_after.lower() in {"সব", "ফেলো", "felo", "felun", "দাও", "dao", "বার", "box"}:
                    return {"action": "clear_search_bar", "browser": browser_key}
            q_m = re.search(r"(?:search\s*bar|সার্চ\s*বার|সার্চবার|সার্চ\s*বক্স)\s*(?:এ|তে|এতে|in|on|a|e)?\s+(.+)$", text, flags=re.IGNORECASE)
            cand = q_m.group(1) if q_m else text
            search_q = strip_fillers(cand, sb_fillers)
            submit = not any(w in norm for w in ("শুধু লেখো", "শুধু লিখো", "এন্টার দিও না", "don't search", "only type"))
            if search_q:
                return {"action": "universal_search_bar", "query": search_q, "submit": submit, "browser": browser_key}

        for triggers, b_ctrl in (
            (("নতুন ট্যাব", "new tab"), "new_tab"),
            (("ট্যাব বন্ধ", "close tab", "tab close", "tab bondho"), "close_tab"),
            (("পরের ট্যাব", "নেক্সট ট্যাব", "next tab"), "next_tab"),
            (("আগের ট্যাব", "প্রিভিয়াস ট্যাব", "previous tab", "prev tab"), "prev_tab"),
            (("জুম ইন", "zoom in", "বড় করো পেজ", "জুম বাড়ান", "জুম বাড়াও"), "zoom_in"),
            (("জুম আউট", "zoom out", "ছোট করো পেজ", "জুম কমাও"), "zoom_out"),
            (("জুম রিসেট", "zoom reset", "reset zoom"), "zoom_reset"),
            (("রিফ্রেশ", "রিলোড", "refresh", "reload"), "refresh"),
        ):
            if any(t in norm for t in triggers):
                return {"action": "browser_control", "control": b_ctrl, "browser": browser_key}

        find_match = re.search(
            r"(?:পেজ(?:ের)?\s*(?:ভেতর(?:ে)?|মধ্যে)|পৃষ্ঠা(?:র)?\s*(?:ভেতর(?:ে)?|মধ্যে)|find\s+in\s+page|in\s+page)\s+(.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if find_match and (is_active or browser_key is not None or cls._detect_platform(norm) is not None):
            find_q = strip_fillers(find_match.group(1), list(_ACTION_FILLER_WORDS) + ["find"])
            if find_q:
                return {"action": "find_in_page", "query": find_q, "browser": browser_key}

        # 10. Multi-platform search & open (Daraz, Facebook, GitHub, Wikipedia, Amazon, etc.)
        platform_key = cls._detect_platform(norm)
        has_search_verb = any(w in norm for w in _SEARCH_VERBS)
        has_open_verb = any(v in norm for v in OPEN_ACTION_VERBS)

        if platform_key:
            # Keep "chrome daraz search koro" (without platform preposition) working as Google search fallback
            has_preposition = cls._has_platform_preposition(norm, platform_key)
            is_chrome_google_phrase = (
                browser_key == "chrome"
                and has_search_verb
                and not has_preposition
            )
            if not is_chrome_google_phrase:
                aliases = list(_PLATFORMS[platform_key]["aliases"])
                strip_list = aliases + list(OPEN_ACTION_VERBS) + list(_BROWSER_ALIASES.keys()) + list(_ACTION_FILLER_WORDS)
                extracted_q = strip_fillers(text, strip_list)
                if has_search_verb and extracted_q:
                    return {
                        "action": "platform_search",
                        "platform": platform_key,
                        "query": extracted_q,
                        "browser": browser_key,
                    }
                if has_open_verb and not extracted_q:
                    return {
                        "action": "open_platform",
                        "platform": platform_key,
                        "browser": browser_key,
                    }
                if extracted_q and (has_preposition or is_active):
                    return {
                        "action": "platform_search",
                        "platform": platform_key,
                        "query": extracted_q,
                        "browser": browser_key,
                    }

        # 11. Explicit non-Chrome browser open ("edge khulo", "firefox open koro", "edge e <q> search koro")
        if browser_key in {"edge", "firefox", "brave"}:
            if has_search_verb:
                q_clean = strip_fillers(
                    text,
                    list(_BROWSER_ALIASES.keys()) + list(OPEN_ACTION_VERBS) + list(_ACTION_FILLER_WORDS),
                )
                if q_clean:
                    return {"action": "browser_web_search", "browser": browser_key, "query": q_clean}
            if has_open_verb:
                return {"action": "open_browser", "browser": browser_key}

        # 12. Follow-up when awaiting a platform search query ("daraz khulo" -> user replies "wireless mouse")
        if is_active and awaiting_slot == "platform_query":
            if is_search_prompt_cancellation(text):
                return {"action": "cancel_prompt"}
            if not is_standalone_command_barge_in(text):
                q_clean = strip_fillers(text, ["সার্চ করো", "search", "দাও", "দেখাও", "please", "koro", "kore"])
                if q_clean:
                    return {"action": "platform_search_followup", "query": q_clean}

        # 13. Follow-up when active in generic workspace platform
        if is_active and mode == "web" and has_search_verb:
            q_clean = strip_fillers(text, list(_ACTION_FILLER_WORDS))
            if q_clean:
                return {"action": "active_web_search", "query": q_clean}

        # Ordinal open inside Explorer when active
        if is_active and mode == "explorer" and has_items:
            n_items = total_items if total_items > 0 else 10
            ord_idx = extract_ordinal_index(norm, n_items)
            if ord_idx is not None:
                return {"action": "open_ordinal_item", "index": ord_idx}

        return None

    def execute_command(self, raw_text: str, is_active: bool = False) -> Optional[Dict[str, Any]]:
        parsed = self.parse_command(
            raw_text,
            is_active=is_active or self.state.active,
            mode=self.state.mode,
            awaiting_slot=self.state.awaiting_slot,
            has_items=bool(self.state.last_items),
            total_items=len(self.state.last_items),
        )
        if not parsed:
            return None

        action = parsed["action"]
        self.state.last_updated = time.time()
        if parsed.get("browser"):
            self.state.active_browser = parsed["browser"]

        if action == "exit_workspace":
            if parsed.get("close_window"):
                DesktopAutomationHelper.close_current_app()
            self.reset()
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": "ওয়ার্কস্পেস থেকে বের হওয়া হয়েছে।"}

        if action == "cancel_prompt":
            self.state.awaiting_slot = ""
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": "ঠিক আছে। আর কীভাবে সাহায্য করতে পারি?"}

        if action == "list_windows":
            wins = DesktopAutomationHelper.list_open_windows()
            titles = [t for _, t in wins if "voicemate ai" not in t.lower()][:8]
            if not titles:
                return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": "বর্তমানে অন্য কোনো খোলা উইন্ডো পাওয়া যায়নি।"}
            summary = " | ".join(f"{i+1}. {t[:45]}" for i, t in enumerate(titles))
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": f"খোলা উইন্ডোগুলো: {summary}"}

        if action == "open_this_pc":
            opened, items = DynamicNavigationHelper.open_this_pc()
            self.state.active = True
            self.state.mode = "explorer"
            self.state.current_dir = "THIS_PC"
            self.state.last_items = items
            self.state.awaiting_slot = ""
            drv_names = ", ".join(it["title"] for it in items[:5])
            reply = f"This PC খোলা হয়েছে। ড্রাইভসমূহ: {drv_names}। কোন ড্রাইভ বা ফোল্ডারে ঢুকবেন বলুন।" if drv_names else "This PC খোলা হয়েছে।"
            return {"handled": True, "channel": "workspace", "action": action, "success": opened, "reply": reply}

        if action == "open_drive":
            letter = parsed["drive"]
            drv_path = Path(f"{letter}:\\")
            if not drv_path.exists():
                return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": f"আপনার পিসিতে {letter}: ড্রাইভ পাওয়া যায়নি।"}
            return self._enter_directory_response(drv_path, action)

        if action == "open_special_folder":
            key = parsed["folder_key"]
            folder_path = DynamicNavigationHelper.resolve_special_folder(key)
            if not folder_path:
                return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": f"'{key}' ফোল্ডারটি খুঁজে পাওয়া যায়নি।"}
            return self._enter_directory_response(folder_path, action)

        if action == "explorer_parent":
            cur = self.state.current_dir
            if cur and cur != "THIS_PC":
                p = Path(cur)
                if p.parent == p:
                    return self.execute_command("this pc dhuko", is_active=True)
                return self._enter_directory_response(p.parent, action)
            DesktopAutomationHelper.browser_page_action("parent_folder", browser_titles=["explorer", "file explorer", "this pc"])
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": "উপরের ফোল্ডারে যাওয়া হয়েছে।"}

        if action == "list_dir":
            if self.state.current_dir == "THIS_PC":
                items = DynamicNavigationHelper.list_available_drives()
            elif self.state.current_dir:
                items = DynamicNavigationHelper.list_directory_items(Path(self.state.current_dir))
            else:
                items = []
            self.state.last_items = items
            if not items:
                return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": "এই ফোল্ডারে কোনো ফাইল বা ফোল্ডার দেখা যাচ্ছে না।"}
            preview = " | ".join(f"{it['index']}. {it['title']} ({it['type']})" for it in items[:8])
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": f"বর্তমান ফোল্ডারে রয়েছে: {preview}"}

        if action == "open_ordinal_item":
            idx = parsed["index"]
            if 0 <= idx < len(self.state.last_items):
                chosen = self.state.last_items[idx]
                return self._open_local_item_response(chosen, action)
            return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": f"তালিকায় {idx + 1} নম্বর আইটেমটি নেই।"}

        if action == "open_local_entry":
            item = DynamicNavigationHelper.find_local_entry(
                parsed["query"],
                active_dir=self.state.current_dir or None,
                prefer_dir=parsed.get("prefer_dir"),
            )
            if not item:
                return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": f"দুঃখিত, '{parsed['query']}' নামে কোনো ফোল্ডার বা ফাইল পাওয়া যায়নি।"}
            return self._open_local_item_response(item, action)

        if action == "open_by_title":
            sel = parsed["selector"]
            if self.state.mode == "explorer" and self.state.last_items:
                item = select_ranked_item(self.state.last_items, sel, label_keys=("title",))
                if item:
                    return self._open_local_item_response(item, action)
            win_title = DesktopAutomationHelper.focus_matching_window(sel)
            if win_title:
                return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": f"'{win_title}' উইন্ডোতে যাওয়া হয়েছে।"}
            local_item = DynamicNavigationHelper.find_local_entry(sel, active_dir=self.state.current_dir or None)
            if local_item:
                return self._open_local_item_response(local_item, action)
            return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": f"'{sel}' টাইটেল অনুযায়ী কোনো খোলা উইন্ডো বা ফাইল পাওয়া যায়নি।"}

        if action == "switch_window":
            win_title = DesktopAutomationHelper.focus_matching_window(parsed["query"])
            if win_title:
                return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": f"'{win_title}' উইন্ডোতে যাওয়া হয়েছে।"}
            return {"handled": True, "channel": "workspace", "action": action, "success": False, "reply": f"'{parsed['query']}' নামে কোনো খোলা উইন্ডো পাওয়া যায়নি।"}

        if action == "address_bar_go":
            q = parsed["query"].strip()
            target_url = q if (q.startswith(("http://", "https://")) or ("." in q and " " not in q)) else f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
            titles = _BROWSER_SPECS.get(self.state.active_browser, _BROWSER_SPECS["chrome"])["titles"]
            ok = DesktopAutomationHelper.browser_page_action("navigate_url", find_text=target_url, browser_titles=titles, submit=True)
            if not ok:
                DynamicNavigationHelper.open_url_in_browser(target_url, browser=self.state.active_browser)
            self.state.active = True
            self.state.mode = "web"
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": f"অ্যাড্রেস বারে '{q}' চালু করা হয়েছে।"}

        if action == "clear_search_bar":
            if self.state.mode == "explorer":
                DesktopAutomationHelper.browser_page_action("explorer_search", browser_titles=["explorer", "this pc", "file explorer"])
                DesktopAutomationHelper.clear_all_text()
            else:
                titles = _BROWSER_SPECS.get(self.state.active_browser, _BROWSER_SPECS["chrome"])["titles"]
                DesktopAutomationHelper.browser_page_action("clear_search_bar", browser_titles=titles)
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": "সার্চ বার মুছে ফেলা হয়েছে।"}

        if action == "universal_search_bar":
            q = parsed["query"]
            submit = parsed.get("submit", True)
            if self.state.mode == "explorer":
                ok = DesktopAutomationHelper.browser_page_action(
                    "explorer_search_type",
                    find_text=q,
                    browser_titles=["explorer", "this pc", "file explorer"],
                    submit=submit,
                )
                self.state.last_query = q
                return {"handled": True, "channel": "workspace", "action": action, "success": ok, "reply": f"এক্সপ্লোরার সার্চ বারে '{q}' লেখা হয়েছে।"}
            titles = _BROWSER_SPECS.get(self.state.active_browser, _BROWSER_SPECS["chrome"])["titles"]
            ok = DesktopAutomationHelper.browser_page_action(
                "type_search_bar",
                find_text=q,
                browser_titles=titles,
                submit=submit,
            )
            if not ok and self.state.active_platform in _PLATFORMS and submit:
                search_url = _PLATFORMS[self.state.active_platform]["search"].format(q=urllib.parse.quote_plus(q))
                DynamicNavigationHelper.open_url_in_browser(search_url, browser=self.state.active_browser)
            self.state.active = True
            self.state.mode = "web"
            self.state.last_query = q
            self.state.awaiting_slot = ""
            return {"handled": True, "channel": "workspace", "action": action, "success": True, "reply": f"সার্চ বারে '{q}' {'লিখে সার্চ করা হয়েছে' if submit else 'লেখা হয়েছে'}।"}

        if action == "find_in_page":
            q = parsed["query"]
            titles = _BROWSER_SPECS.get(self.state.active_browser, _BROWSER_SPECS["chrome"])["titles"]
            ok = DesktopAutomationHelper.browser_page_action("find_in_page", find_text=q, browser_titles=titles, submit=True)
            return {"handled": True, "channel": "workspace", "action": action, "success": ok, "reply": f"পেজের ভেতরে '{q}' খোঁজা হচ্ছে।"}

        if action == "browser_control":
            ctrl = parsed["control"]
            titles = _BROWSER_SPECS.get(self.state.active_browser, _BROWSER_SPECS["chrome"])["titles"]
            ok = DesktopAutomationHelper.browser_page_action(ctrl, browser_titles=titles)
            msgs = {
                "new_tab": "নতুন ট্যাব খোলা হয়েছে।",
                "close_tab": "বর্তমান ট্যাবটি বন্ধ করা হয়েছে।",
                "next_tab": "পরের ট্যাবে যাওয়া হয়েছে।",
                "prev_tab": "আগের ট্যাবে ফিরে যাওয়া হয়েছে।",
                "zoom_in": "পেজ জুম ইন করা হয়েছে।",
                "zoom_out": "পেজ জুম আউট করা হয়েছে।",
                "zoom_reset": "পেজের জুম রিসেট করা হয়েছে।",
                "refresh": "পেজটি রিফ্রেশ করা হয়েছে।",
            }
            return {"handled": True, "channel": "workspace", "action": action, "success": ok, "reply": msgs.get(ctrl, "ব্রাউজার কমান্ড সম্পন্ন হয়েছে।")}

        if action == "open_browser":
            b_key = parsed["browser"]
            spec = _BROWSER_SPECS[b_key]
            opened = DynamicNavigationHelper.open_url_in_browser("https://www.google.com", browser=b_key)
            self.state.active = True
            self.state.mode = "web"
            self.state.active_browser = b_key
            self.state.active_platform = ""
            self.state.awaiting_slot = "platform_query"
            return {
                "handled": True,
                "channel": "workspace",
                "action": action,
                "success": opened,
                "awaiting_input": True,
                "reply": f"{spec['display']} খোলা হয়েছে। কী সার্চ করতে চান?",
            }

        if action == "browser_web_search":
            b_key = parsed["browser"]
            q = parsed["query"]
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
            opened = DynamicNavigationHelper.open_url_in_browser(url, browser=b_key)
            self.state.active = True
            self.state.mode = "web"
            self.state.active_browser = b_key
            self.state.last_query = q
            self.state.awaiting_slot = ""
            return {"handled": True, "channel": "workspace", "action": action, "success": opened, "reply": f"{_BROWSER_SPECS[b_key]['display']}-এ '{q}' সার্চ করা হচ্ছে।"}

        if action == "open_platform":
            p_key = parsed["platform"]
            cfg = _PLATFORMS[p_key]
            opened = DynamicNavigationHelper.open_url_in_browser(cfg["home"], browser=self.state.active_browser)
            self.state.active = True
            self.state.mode = "web"
            self.state.active_platform = p_key
            self.state.awaiting_slot = "platform_query"
            return {
                "handled": True,
                "channel": "workspace",
                "action": action,
                "success": opened,
                "awaiting_input": True,
                "reply": f"{cfg['bn']} খোলা হয়েছে। এখানে কী সার্চ বা দেখতে চান?",
            }

        if action in {"platform_search", "platform_search_followup", "active_web_search"}:
            p_key = parsed.get("platform") or self.state.active_platform
            q = parsed["query"]
            if p_key and p_key in _PLATFORMS:
                cfg = _PLATFORMS[p_key]
                url = cfg["search"].format(q=urllib.parse.quote_plus(q))
                opened = DynamicNavigationHelper.open_url_in_browser(url, browser=self.state.active_browser)
                self.state.active = True
                self.state.mode = "web"
                self.state.active_platform = p_key
                self.state.last_query = q
                self.state.awaiting_slot = ""
                return {"handled": True, "channel": "workspace", "action": action, "success": opened, "reply": f"{cfg['bn']}-এ '{q}' সার্চ করা হচ্ছে।"}
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
            opened = DynamicNavigationHelper.open_url_in_browser(url, browser=self.state.active_browser)
            self.state.active = True
            self.state.mode = "web"
            self.state.last_query = q
            self.state.awaiting_slot = ""
            return {"handled": True, "channel": "workspace", "action": action, "success": opened, "reply": f"'{q}' সার্চ করা হচ্ছে।"}

        return None

    def _enter_directory_response(self, folder_path: Path, action: str) -> Dict[str, Any]:
        opened = DynamicNavigationHelper.open_path_in_explorer(folder_path)
        items = DynamicNavigationHelper.list_directory_items(folder_path)
        self.state.active = True
        self.state.mode = "explorer"
        self.state.current_dir = str(folder_path)
        self.state.last_items = items
        self.state.awaiting_slot = ""
        name = folder_path.name or str(folder_path)
        top_preview = ", ".join(it["title"] for it in items[:4])
        if top_preview:
            reply = f"'{name}' ফোল্ডারে ঢোকা হয়েছে। ভেতরে রয়েছে: {top_preview}।"
        else:
            reply = f"'{name}' ফোল্ডারে ঢোকা হয়েছে।"
        return {"handled": True, "channel": "workspace", "action": action, "success": opened, "reply": reply}

    def _open_local_item_response(self, item: Dict[str, Any], action: str) -> Dict[str, Any]:
        path = Path(item["path"])
        if item.get("is_dir") or path.is_dir():
            return self._enter_directory_response(path, action)
        opened = DynamicNavigationHelper.open_path_in_explorer(path)
        self.state.active = True
        self.state.mode = "explorer"
        if path.parent.exists():
            self.state.current_dir = str(path.parent)
        self.state.awaiting_slot = ""
        return {
            "handled": True,
            "channel": "workspace",
            "action": action,
            "success": opened,
            "reply": f"'{item['title']}' ফাইলটি খোলা হয়েছে।" if opened else f"'{item['title']}' খোলা যায়নি।",
        }
