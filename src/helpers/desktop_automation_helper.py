"""
VoiceMate Laptop Agent - Desktop Automation Helper Module.
Provides desktop accessibility, keyboard typing, scrolling,
shortcut execution, and window management on Windows.
"""
import ctypes
import ctypes.wintypes as wintypes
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
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_TAB = 0x09
VK_0 = 0x30
VK_A = 0x41
VK_D = 0x44
VK_E = 0x45
VK_L = 0x4C
VK_W = 0x57
VK_Z = 0x5A
VK_F4 = 0x73
VK_LWIN = 0x5B       # Left Windows Key
VK_PRIOR = 0x21      # Page Up
VK_NEXT = 0x22       # Page Down
VK_OEM_PLUS = 0xBB   # '=' / '+'
VK_OEM_MINUS = 0xBD  # '-'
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
    def _get_window_title(cls, hwnd: int) -> str:
        if not hwnd:
            return ""
        try:
            user32 = ctypes.windll.user32
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value
        except Exception:
            return ""

    @classmethod
    def _send_wheel_win32(cls, delta_ticks: int) -> bool:
        """Dispatches smooth discrete MOUSEEVENTF_WHEEL steps via 64-bit safe Win32 SendInput."""
        class _MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_uint16),
                ("wScan", ctypes.c_uint16),
                ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

        class _INPUT(ctypes.Structure):
            _fields_ = [("type", ctypes.c_uint32), ("union", _INPUTUNION)]

        steps = max(1, abs(int(delta_ticks)))
        sign = 1 if delta_ticks > 0 else -1
        delta_u32 = ctypes.c_uint32((120 * sign) & 0xFFFFFFFF).value
        user32 = ctypes.windll.user32

        sent_any = False
        for _ in range(steps):
            inp = _INPUT(
                type=0,
                union=_INPUTUNION(
                    mi=_MOUSEINPUT(
                        dx=0,
                        dy=0,
                        mouseData=delta_u32,
                        dwFlags=MOUSEEVENTF_WHEEL,
                        time=0,
                        dwExtraInfo=0,
                    )
                ),
            )
            try:
                if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) > 0:
                    sent_any = True
                else:
                    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta_u32, 0)
            except Exception:
                try:
                    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta_u32, 0)
                except Exception:
                    pass
            if steps > 1:
                time.sleep(0.012)
        return sent_any

    @classmethod
    def _scroll_vertical(cls, signed_clicks: int, target_titles: Optional[List[str]] = None) -> bool:
        """
        Scrolls the active desktop/browser content vertically.
        Ensures the mouse wheel hits the target window's scrollable content area
        even if the cursor was resting on the taskbar, titlebar, or VoiceMate HUD.
        """
        user32 = ctypes.windll.user32
        fg_hwnd = 0
        try:
            fg_hwnd = user32.GetForegroundWindow()
            fg_title = cls._get_window_title(fg_hwnd).lower()
            if target_titles and ("voicemate" in fg_title or not fg_hwnd):
                if cls.focus_window_by_title(target_titles):
                    fg_hwnd = user32.GetForegroundWindow()
        except Exception:
            fg_hwnd = 0

        old_pt = wintypes.POINT()
        moved_cursor = False
        has_valid_rect = False
        try:
            if fg_hwnd:
                rect = wintypes.RECT()
                if user32.GetWindowRect(fg_hwnd, ctypes.byref(rect)):
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if w > 120 and h > 120:
                        has_valid_rect = True
                        if user32.GetCursorPos(ctypes.byref(old_pt)):
                            pt_hwnd = user32.WindowFromPoint(old_pt)
                            pt_root = user32.GetAncestor(pt_hwnd, 2) if pt_hwnd else 0  # GA_ROOT = 2
                            fg_root = user32.GetAncestor(fg_hwnd, 2) or fg_hwnd
                            # Avoid titlebar/tabbar/address-bar strip at top 110px and outer frame edges
                            in_content = (
                                pt_root == fg_root
                                and (rect.left + 20) <= old_pt.x <= (rect.right - 20)
                                and (rect.top + 110) <= old_pt.y <= (rect.bottom - 24)
                            )
                            if not in_content:
                                cx = (rect.left + rect.right) // 2
                                cy = min(rect.bottom - 40, max(rect.top + 140, (rect.top + rect.bottom) // 2))
                                if user32.SetCursorPos(cx, cy):
                                    moved_cursor = True
                                    time.sleep(0.02)

            try:
                import pyautogui
                pyautogui.scroll(int(signed_clicks) * 120)
                return True
            except Exception:
                pass

            sent = cls._send_wheel_win32(signed_clicks)
            if not sent and has_valid_rect:
                cls._send_vk_tap(VK_PRIOR if signed_clicks > 0 else VK_NEXT)
                return True
            return sent
        except Exception:
            return False
        finally:
            if moved_cursor:
                try:
                    user32.SetCursorPos(old_pt.x, old_pt.y)
                except Exception:
                    pass

    @classmethod
    def scroll_up(cls, clicks: int = 6, target_titles: Optional[List[str]] = None):
        """Scrolls up active window/page."""
        cls._scroll_vertical(abs(int(clicks or 6)), target_titles=target_titles)

    @classmethod
    def scroll_down(cls, clicks: int = 6, target_titles: Optional[List[str]] = None):
        """Scrolls down active window/page."""
        cls._scroll_vertical(-abs(int(clicks or 6)), target_titles=target_titles)

    @classmethod
    def _ensure_external_focus_for_nav(cls, target_titles: Optional[List[str]] = None) -> None:
        """If VoiceMate HUD has foreground focus and target_titles are available, focus target window first."""
        if not target_titles:
            return
        try:
            fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
            fg_title = cls._get_window_title(fg_hwnd).lower()
            if "voicemate" in fg_title or not fg_hwnd:
                cls.focus_window_by_title(target_titles)
        except Exception:
            pass

    @classmethod
    def page_up(cls, target_titles: Optional[List[str]] = None) -> bool:
        """Sends Page Up to active browser/explorer/document window."""
        cls._ensure_external_focus_for_nav(target_titles)
        cls._send_vk_tap(VK_PRIOR)
        return True

    @classmethod
    def page_down(cls, target_titles: Optional[List[str]] = None) -> bool:
        """Sends Page Down to active browser/explorer/document window."""
        cls._ensure_external_focus_for_nav(target_titles)
        cls._send_vk_tap(VK_NEXT)
        return True

    @classmethod
    def go_top(cls, target_titles: Optional[List[str]] = None) -> bool:
        """Jumps to the top of active webpage/document/folder (Ctrl+Home)."""
        cls._ensure_external_focus_for_nav(target_titles)
        cls.press_key_combination(VK_CONTROL, VK_HOME)
        return True

    @classmethod
    def go_bottom(cls, target_titles: Optional[List[str]] = None) -> bool:
        """Jumps to the bottom of active webpage/document/folder (Ctrl+End)."""
        cls._ensure_external_focus_for_nav(target_titles)
        cls.press_key_combination(VK_CONTROL, VK_END)
        return True

    @classmethod
    def list_open_windows(cls) -> List[tuple]:
        """Returns visible top-level windows as (hwnd, title) tuples."""
        results: List[tuple] = []
        try:
            user32 = ctypes.windll.user32
            enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            ignored_titles = {"program manager", "windows input experience", "default ime"}

            def _cb(hwnd, _lparam):
                if not user32.IsWindowVisible(hwnd):
                    return True
                title = cls._get_window_title(hwnd).strip()
                if title and title.lower() not in ignored_titles:
                    results.append((int(hwnd), title))
                return True

            user32.EnumWindows(enum_proc(_cb), 0)
        except Exception:
            pass
        return results

    @classmethod
    def focus_matching_window(cls, title_query: str) -> Optional[str]:
        """Brings the highest-scoring visible window matching title_query to the foreground."""
        q = (title_query or "").strip().lower()
        if not q:
            return None
        windows = cls.list_open_windows()
        if not windows:
            return None

        tokens = [t for t in q.split() if len(t) >= 2] or [q]
        best: Optional[tuple] = None
        best_score = 0.0
        for hwnd, title in windows:
            tl = title.lower()
            if "voicemate ai" in tl:
                continue
            score = 0.0
            if q == tl:
                score = 10.0
            elif q in tl:
                score = 5.0 + len(q) / max(len(tl), 1)
            else:
                hits = sum(1 for tok in tokens if tok in tl)
                if hits:
                    score = hits / len(tokens)
            if score > best_score:
                best_score = score
                best = (hwnd, title)

        if not best:
            return None

        target_hwnd, target_title = best
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            if user32.IsIconic(target_hwnd):
                user32.ShowWindow(target_hwnd, SW_RESTORE)
            fg_hwnd = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
            cur_tid = kernel32.GetCurrentThreadId()
            attached = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
            try:
                user32.BringWindowToTop(target_hwnd)
                ok = bool(user32.SetForegroundWindow(target_hwnd))
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
            time.sleep(0.08)
            return target_title if ok else None
        except Exception:
            return None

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

    _NAV_ACTIONS = {
        "scroll_up": ("scroll_up", "উপরে যাওয়া হচ্ছে"),
        "scroll_down": ("scroll_down", "নিচে যাওয়া হচ্ছে"),
        "page_up": ("page_up", "এক পেজ উপরে যাওয়া হচ্ছে"),
        "page_down": ("page_down", "এক পেজ নিচে যাওয়া হচ্ছে"),
        "go_top": ("go_top", "পেজের একদম শুরুতে যাওয়া হয়েছে"),
        "go_bottom": ("go_bottom", "পেজের একদম শেষে যাওয়া হয়েছে"),
    }

    @classmethod
    def execute_vertical_navigation(
        cls, scroll_cmd: str, target_titles: Optional[List[str]] = None
    ) -> Optional[str]:
        """Executes vertical navigation (scroll/page/top/bottom) and returns Bengali feedback."""
        spec = cls._NAV_ACTIONS.get(scroll_cmd)
        if not spec:
            return None
        method_name, reply = spec
        fn = getattr(cls, method_name)
        if target_titles is not None:
            fn(target_titles=target_titles)
        else:
            fn()
        return reply

    DEFAULT_BROWSER_TITLES = [
        "google chrome",
        "chrome",
        "microsoft edge",
        "edge",
        "mozilla firefox",
        "firefox",
        "brave",
        "opera",
    ]

    @classmethod
    def browser_page_action(
        cls,
        action: str,
        find_text: str = "",
        browser_titles: Optional[List[str]] = None,
        submit: bool = True,
    ) -> bool:
        """Executes universal browser, File Explorer, search-bar, tab, zoom, and find shortcuts."""
        titles = browser_titles or cls.DEFAULT_BROWSER_TITLES
        if not cls.focus_window_by_title(titles):
            return False
        vk_shift = 0x10
        vk_up = 0x26
        vk_oem_2 = 0xBF
        combos = {
            "back": (VK_MENU, VK_LEFT),
            "forward": (VK_MENU, VK_RIGHT),
            "refresh": (VK_CONTROL, ord("R")),
            "new_tab": (VK_CONTROL, ord("T")),
            "close_tab": (VK_CONTROL, VK_W),
            "next_tab": (VK_CONTROL, VK_TAB),
            "prev_tab": (VK_CONTROL, vk_shift, VK_TAB),
            "address_bar": (VK_CONTROL, VK_L),
            "zoom_in": (VK_CONTROL, VK_OEM_PLUS),
            "zoom_out": (VK_CONTROL, VK_OEM_MINUS),
            "zoom_reset": (VK_CONTROL, VK_0),
            "explorer_search": (VK_CONTROL, VK_E),
            "parent_folder": (VK_MENU, vk_up),
        }
        if action in {"navigate_url", "navigate_address"}:
            cls.press_key_combination(VK_CONTROL, VK_L)
            time.sleep(0.06)
            if find_text:
                cls.clear_all_text()
                cls.append_text(find_text)
                if submit:
                    time.sleep(0.04)
                    cls.click_send()
            return True
        if action in {"explorer_search_type", "type_search_bar", "search_bar", "clear_search_bar"}:
            if action == "explorer_search_type":
                cls.press_key_combination(VK_CONTROL, VK_E)
            else:
                # Focus in-page search box on major sites ('/') before editing
                cls._send_vk_tap(vk_oem_2)
            time.sleep(0.08)
            cls.clear_all_text()
            if action != "clear_search_bar" and find_text:
                cls.append_text(find_text)
                if submit:
                    time.sleep(0.05)
                    cls.click_send()
            return True
        if action == "find_in_page":
            cls.press_key_combination(VK_CONTROL, ord("F"))
            time.sleep(0.08)
            if find_text:
                cls.clear_all_text()
                cls.append_text(find_text)
                if submit:
                    time.sleep(0.05)
                    cls.click_send()
            return True
        combo = combos.get(action)
        if not combo:
            return False
        cls.press_key_combination(*combo)
        return True

    @classmethod
    def chrome_page_action(cls, action: str, find_text: str = "") -> bool:
        """Executes Chrome page/tab navigation and in-page find shortcuts."""
        return cls.browser_page_action(
            action=action,
            find_text=find_text,
            browser_titles=["google", "google chrome", "chrome"],
        )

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

    @classmethod
    def focus_gmail_window(cls) -> bool:
        """Focuses the active Gmail Compose / Chrome window."""
        return cls.focus_window_by_title(["- gmail", "compose", "gmail", "google chrome", "chrome"])

    @classmethod
    def send_gmail_compose(cls) -> bool:
        """Focuses Gmail Compose in Chrome and triggers Gmail's native Send shortcut (Ctrl+Enter)."""
        if not cls.focus_gmail_window():
            return False
        time.sleep(0.1)
        cls.press_key_combination(VK_CONTROL, VK_RETURN)
        return True
