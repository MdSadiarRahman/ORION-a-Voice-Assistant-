"""
VoiceMate Laptop Agent - Desktop Automation Helper Module.
Provides desktop accessibility, keyboard typing, scrolling,
shortcut execution, and window management on Windows.
"""
import ctypes
import time
import subprocess
from typing import List, Optional

# Windows virtual key codes
VK_BACK = 0x08
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12       # ALT
VK_ESCAPE = 0x1B
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_A = 0x41
VK_D = 0x44
VK_Z = 0x5A
VK_F4 = 0x73
VK_LWIN = 0x5B       # Left Windows Key
VK_PRIOR = 0x21      # Page Up
VK_NEXT = 0x22       # Page Down
VK_OEM_2 = 0xBF      # '/' on standard US keyboard

SW_RESTORE = 9
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_WHEEL = 0x0800

class DesktopAutomationHelper:
    """
    Provides accessibility gestures, scrolling, typing, sending,
    and window controls on Windows Desktop.
    """
    _last_clipboard_text: str = ""

    @staticmethod
    def _send_key_event(vk_code: int, keyup: bool = False):
        try:
            flags = KEYEVENTF_KEYUP if keyup else 0
            ctypes.windll.user32.keybd_event(vk_code, 0, flags, 0)
        except Exception:
            pass

    @classmethod
    def press_key_combination(cls, *vk_codes):
        for vk in vk_codes:
            cls._send_key_event(vk, keyup=False)
        time.sleep(0.05)
        for vk in reversed(vk_codes):
            cls._send_key_event(vk, keyup=True)

    @classmethod
    def go_home(cls):
        """Minimizes all windows to show the Desktop (Win + D)."""
        cls.press_key_combination(VK_LWIN, VK_D)

    @classmethod
    def scroll_up(cls, clicks: int = 4):
        """Scrolls up active window/page."""
        try:
            import pyautogui
            pyautogui.scroll(clicks * 100)
            return
        except Exception:
            pass

        try:
            wheel_delta = 120 * clicks
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, wheel_delta, 0)
        except Exception:
            pass

    @classmethod
    def scroll_down(cls, clicks: int = 4):
        """Scrolls down active window/page."""
        try:
            import pyautogui
            pyautogui.scroll(-clicks * 100)
            return
        except Exception:
            pass

        try:
            wheel_delta = -120 * clicks
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, wheel_delta, 0)
        except Exception:
            pass

    @classmethod
    def focus_and_open_keyboard(cls):
        """Focuses active input field."""
        pass

    @classmethod
    def set_clipboard_text(cls, text: str) -> bool:
        """Sets clipboard text using pyperclip, Windows ctypes, or in-memory fallback."""
        cls._last_clipboard_text = text

        try:
            import pyperclip
            pyperclip.copy(text)
            return True
        except Exception:
            pass

        try:
            GMEM_MOVEABLE = 0x0002
            CF_UNICODETEXT = 13
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p

            if user32.OpenClipboard(0):
                user32.EmptyClipboard()
                encoded = text.encode('utf-16le') + b'\x00\x00'
                h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                if h_mem:
                    p_mem = kernel32.GlobalLock(h_mem)
                    if p_mem:
                        ctypes.memmove(p_mem, encoded, len(encoded))
                        kernel32.GlobalUnlock(h_mem)
                        user32.SetClipboardData(CF_UNICODETEXT, h_mem)
                user32.CloseClipboard()
                return True
        except Exception:
            pass

        return True

    @classmethod
    def append_text(cls, text: str) -> bool:
        """
        Types Bengali / English text into active window using clipboard paste (Ctrl + V).
        """
        if not text:
            return False

        if cls.set_clipboard_text(text):
            time.sleep(0.05)
            # Send Ctrl + V
            cls.press_key_combination(VK_CONTROL, ord('V'))
            return True
        else:
            try:
                import pyautogui
                pyautogui.typewrite(text)
                return True
            except Exception:
                return False

    @classmethod
    def click_send(cls) -> bool:
        """Simulates Enter / Send key."""
        cls._send_key_event(VK_RETURN, keyup=False)
        time.sleep(0.05)
        cls._send_key_event(VK_RETURN, keyup=True)
        return True

    @classmethod
    def delete_last_word(cls, count: int = 1) -> bool:
        """Deletes the last word(s) using Ctrl + Backspace."""
        for _ in range(max(1, count)):
            cls.press_key_combination(VK_CONTROL, VK_BACK)
            time.sleep(0.05)
        return True

    @classmethod
    def undo_last(cls) -> bool:
        """Undoes the last pasted phrase/sentence using Ctrl + Z."""
        cls.press_key_combination(VK_CONTROL, VK_Z)
        return True

    @classmethod
    def clear_all_text(cls) -> bool:
        """Selects all text in the active input box and deletes it (Ctrl + A, Backspace)."""
        cls.press_key_combination(VK_CONTROL, VK_A)
        time.sleep(0.05)
        cls._send_key_event(VK_BACK, keyup=False)
        time.sleep(0.03)
        cls._send_key_event(VK_BACK, keyup=True)
        return True

    @classmethod
    def close_current_app(cls) -> str:
        """Closes current active window using Alt + F4."""
        try:
            cls.press_key_combination(VK_MENU, VK_F4)
            return "বর্তমান উইন্ডো বন্ধ করা হয়েছে"
        except Exception:
            return "উইন্ডো বন্ধ করা সম্ভব হয়নি"

    @classmethod
    def _send_vk_tap(cls, vk_code: int, hold_sec: float = 0.04) -> None:
        """Presses and releases a single virtual key."""
        cls._send_key_event(vk_code, keyup=False)
        time.sleep(hold_sec)
        cls._send_key_event(vk_code, keyup=True)

    @classmethod
    def focus_window_by_title(cls, title_keywords: List[str]) -> bool:
        """Brings the highest-priority visible window matching any title keyword to the foreground."""
        if not title_keywords:
            return False
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            matches = []  # (priority_index, hwnd)

            enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            lowered_kws = [kw.lower() for kw in title_keywords if kw]

            def callback(hwnd, _lparam):
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.lower()
                for idx, kw in enumerate(lowered_kws):
                    if kw in title:
                        matches.append((idx, hwnd))
                        break
                return True

            user32.EnumWindows(enum_proc(callback), 0)
            if not matches:
                return False

            matches.sort(key=lambda item: item[0])
            target_hwnd = matches[0][1]

            if user32.IsIconic(target_hwnd):
                user32.ShowWindow(target_hwnd, SW_RESTORE)

            fg_hwnd = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
            cur_tid = kernel32.GetCurrentThreadId()
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            try:
                user32.BringWindowToTop(target_hwnd)
                ok = bool(user32.SetForegroundWindow(target_hwnd))
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
            time.sleep(0.08)
            return ok
        except Exception:
            return False

    @classmethod
    def _slash_vk(cls) -> int:
        """Resolves the active keyboard layout virtual key for '/'."""
        try:
            scan = ctypes.windll.user32.VkKeyScanW(ord("/"))
            vk = scan & 0xFF
            if vk and vk != 0xFF:
                return vk
        except Exception:
            pass
        return VK_OEM_2

    @classmethod
    def focus_youtube_search_bar(cls) -> bool:
        """Focuses the Chrome/YouTube window and activates YouTube's search box via '/'."""
        focused = cls.focus_window_by_title(["youtube", "google chrome", "chrome"])
        if not focused:
            return False
        # Exit fullscreen overlay if open, then press YouTube's '/' shortcut to focus search bar
        cls._send_vk_tap(VK_ESCAPE)
        time.sleep(0.05)
        cls._send_vk_tap(cls._slash_vk())
        time.sleep(0.08)
        return True

    @classmethod
    def clear_youtube_search_bar(cls) -> bool:
        """Focuses Chrome YouTube search bar and clears any existing query text."""
        if not cls.focus_youtube_search_bar():
            return False
        cls.clear_all_text()
        return True

    @classmethod
    def type_in_youtube_search_bar(
        cls, text: str, clear_first: bool = True, submit: bool = True
    ) -> bool:
        """Focuses Chrome YouTube search bar, optionally clears it, pastes query text, and submits."""
        if not text:
            return False
        if not cls.focus_youtube_search_bar():
            return False
        if clear_first:
            cls.clear_all_text()
            time.sleep(0.05)
        if not cls.append_text(text):
            return False
        if submit:
            time.sleep(0.06)
            cls.click_send()
        return True

    @classmethod
    def youtube_player_shortcut(cls, action: str) -> bool:
        """Sends native YouTube keyboard shortcuts to the active Chrome YouTube window."""
        if not cls.focus_window_by_title(["youtube", "google chrome", "chrome"]):
            return False
        key_map = {
            "play_pause": (ord("K"),),
            "mute": (ord("M"),),
            "fullscreen": (ord("F"),),
            "theater": (ord("T"),),
            "captions": (ord("C"),),
            "seek_forward": (ord("L"),),
            "seek_backward": (ord("J"),),
            "next": (VK_SHIFT, ord("N")),
            "previous": (VK_SHIFT, ord("P")),
            "back": (VK_MENU, VK_LEFT),
        }
        combo = key_map.get(action)
        if not combo:
            return False
        if len(combo) == 1:
            cls._send_vk_tap(combo[0])
        else:
            cls.press_key_combination(*combo)
        return True

    @classmethod
    def focus_google_search_bar(cls) -> bool:
        """Focuses Chrome/Google window and jumps to Google's search box via '/'."""
        focused = cls.focus_window_by_title(["google", "google chrome", "chrome"])
        if not focused:
            return False
        cls._send_vk_tap(cls._slash_vk())
        time.sleep(0.08)
        return True

    @classmethod
    def clear_google_search_bar(cls) -> bool:
        """Focuses Chrome Google search bar and clears existing text."""
        if not cls.focus_google_search_bar():
            return False
        cls.clear_all_text()
        return True

    @classmethod
    def type_in_google_search_bar(
        cls, text: str, clear_first: bool = True, submit: bool = True
    ) -> bool:
        """Focuses Chrome Google search bar, optionally clears it, pastes query text, and submits."""
        if not text:
            return False
        if not cls.focus_google_search_bar():
            return False
        if clear_first:
            cls.clear_all_text()
            time.sleep(0.05)
        if not cls.append_text(text):
            return False
        if submit:
            time.sleep(0.06)
            cls.click_send()
        return True

    @classmethod
    def chrome_page_action(cls, action: str, find_text: str = "") -> bool:
        """Executes Chrome page/tab navigation and in-page find shortcuts."""
        if not cls.focus_window_by_title(["google", "google chrome", "chrome"]):
            return False
        combos = {
            "back": (VK_MENU, VK_LEFT),
            "forward": (VK_MENU, VK_RIGHT),
            "refresh": (VK_CONTROL, ord("R")),
            "new_tab": (VK_CONTROL, ord("T")),
            "address_bar": (VK_CONTROL, ord("L")),
        }
        if action == "find_in_page":
            cls.press_key_combination(VK_CONTROL, ord("F"))
            time.sleep(0.08)
            if find_text:
                cls.clear_all_text()
                cls.append_text(find_text)
                time.sleep(0.05)
                cls.click_send()
            return True
        combo = combos.get(action)
        if not combo:
            return False
        cls.press_key_combination(*combo)
        return True

    @classmethod
    def _focus_messaging_search(cls, channel: str) -> bool:
        """Focuses WhatsApp or Telegram window and opens its chat/contact search bar."""
        if channel == "whatsapp":
            if not cls.focus_window_by_title(["whatsapp"]):
                return False
            # WhatsApp Desktop uses Ctrl+F for chat search; works cleanly across Desktop & focused search UI
            cls.press_key_combination(VK_CONTROL, ord("F"))
            time.sleep(0.1)
            return True
        if channel == "telegram":
            if not cls.focus_window_by_title(["telegram"]):
                return False
            # Esc returns to main chat list; Ctrl+F focuses search bar
            cls._send_vk_tap(VK_ESCAPE)
            time.sleep(0.06)
            cls.press_key_combination(VK_CONTROL, ord("F"))
            time.sleep(0.1)
            return True
        return False

    @classmethod
    def search_in_messaging_app(
        cls, channel: str, query: str, clear_first: bool = True, open_chat: bool = False
    ) -> bool:
        """Searches a contact or chat inside WhatsApp or Telegram window."""
        if not cls._focus_messaging_search(channel):
            return False
        if clear_first:
            cls.clear_all_text()
            time.sleep(0.05)
        if query and not cls.append_text(query):
            return False
        if open_chat:
            time.sleep(0.15)
            cls.click_send()
        return True

    @classmethod
    def clear_messaging_search(cls, channel: str) -> bool:
        """Clears the search box inside WhatsApp or Telegram."""
        if not cls._focus_messaging_search(channel):
            return False
        cls.clear_all_text()
        return True

    @classmethod
    def send_text_in_messaging_app(
        cls, channel: str, text: str, clear_first: bool = False, submit: bool = True
    ) -> bool:
        """Types (and optionally sends) text into the active chat input box of WhatsApp or Telegram."""
        if not cls.focus_window_by_title([channel]):
            return False
        if clear_first:
            cls.clear_all_text()
            time.sleep(0.05)
        if text and not cls.append_text(text):
            return False
        if submit:
            time.sleep(0.06)
            cls.click_send()
        return True

    @classmethod
    def messaging_shortcut(cls, channel: str, action: str) -> bool:
        """Sends verified navigation/search shortcuts inside WhatsApp or Telegram."""
        if not cls.focus_window_by_title([channel]):
            return False
        if action == "escape":
            cls._send_vk_tap(VK_ESCAPE)
            return True
        if action == "clear_box":
            cls.clear_all_text()
            return True
        if channel == "telegram" and action == "contacts":
            cls.press_key_combination(VK_CONTROL, ord("J"))
            return True
        if action == "find_in_chat":
            if channel == "whatsapp":
                cls.press_key_combination(VK_CONTROL, VK_SHIFT, ord("F"))
            else:
                cls.press_key_combination(VK_CONTROL, ord("F"))
            return True
        return False
