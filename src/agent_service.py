"""
VoiceMate Laptop Agent - Agent Service Module.
Core background orchestrator managing continuous listening,
state machine, watchdog, and action execution.
"""
import os
import time
import re
import threading
import unicodedata
from typing import Optional, Callable
from src.command_processor import CommandProcessor
from src.helpers.tts_helper import TtsHelper
from src.helpers.voice_recognizer_helper import VoiceRecognizerHelper
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.battery_helper import BatteryHelper
from src.helpers.search_helper import SearchHelper
from src.helpers.media_controller import MediaController
from src.helpers.workflow_utils import (
    is_assistant_status_echo,
    is_search_prompt_cancellation,
    is_standalone_command_barge_in,
    normalize_digits_lower,
    parse_scroll_command,
)
from src.browser_agent.browser_task_runner import BrowserTaskRunner
from src.document_agent.document_task_runner import DocumentTaskRunner
from src.docling_agent.docling_task_runner import DoclingTaskRunner
try:
    from src.playwright_agent.playwright_task_runner import PlaywrightTaskRunner
except ImportError:
    PlaywrightTaskRunner = None
from src.assignment_agent.assignment_controller import AssignmentController

class AgentService:
    _instance: Optional['AgentService'] = None

    def __init__(self, on_state_change: Optional[Callable[[dict], None]] = None):
        AgentService._instance = self
        self.on_state_change = on_state_change
        self.on_audio_level: Optional[Callable[[dict], None]] = None

        self.is_running = False
        self.is_listening = False
        self.is_speaking = False
        self.is_typing_mode = False
        self._voice_muted = False
        self.is_waiting_for_search = False
        self.search_target = ""
        self._recent_spoken_phrases: list[tuple[float, str]] = []
        self._last_tts_end_time: float = 0.0

        # Intelligence & Decision Engine
        from src.intelligence.decision_engine import HybridDecisionEngine
        from src.helpers.interactive_workflows import FeatureWorkflowHub
        from src.helpers.youtube_workflow import YouTubeWorkflowManager
        self.decision_engine = HybridDecisionEngine()
        CommandProcessor._decision_engine = self.decision_engine
        ctx_yt_state = getattr(getattr(self.decision_engine, "context", None), "youtube_state", None)
        self.youtube_workflow = YouTubeWorkflowManager(state=ctx_yt_state)
        self.workflow_hub = FeatureWorkflowHub(youtube_workflow=self.youtube_workflow)

        # Helpers
        self.tts = TtsHelper(
            on_start=self._on_tts_start,
            on_done=self._on_tts_done
        )
        self.recognizer = VoiceRecognizerHelper(
            on_result=self.process_results,
            on_error=self._on_speech_error,
            on_ready=self._on_speech_ready,
            is_speaking_checker=self._check_is_speaking,
            on_audio_level=self._handle_audio_level,
            is_typing_checker=lambda: self.is_typing_mode,
        )

    def _handle_audio_level(self, level_info: dict):
        cb = getattr(self, "on_audio_level", None)
        if cb and self.is_listening and not self._check_is_speaking():
            try:
                cb(level_info)
            except Exception:
                pass

    def _check_is_speaking(self) -> bool:
        return self.is_speaking or (self.tts is not None and self.tts.is_speaking)

    def _register_spoken_phrase(self, text: str):
        if not text:
            return
        now = time.time()
        norm_phrase = normalize_digits_lower(text)
        self._recent_spoken_phrases.append((now, norm_phrase))
        self._recent_spoken_phrases = [(t, p) for t, p in self._recent_spoken_phrases if now - t < 20.0]

    def _is_echo_of_assistant(self, spoken_text: str) -> bool:
        """
        Detects if recognized microphone text is an acoustic reflection of what the assistant just spoke.
        Uses NFC normalization + status-phrase guard + an 8s post-TTS comparison window to absorb STT round-trip delay.
        """
        if not spoken_text:
            return False

        if is_assistant_status_echo(spoken_text):
            return True

        now = time.time()
        # Check within 8.0s after TTS finishes to absorb VAD trailing silence + cloud STT latency
        if not self._check_is_speaking() and (now - self._last_tts_end_time > 8.0):
            return False

        spoken_clean = normalize_digits_lower(spoken_text)
        spoken_words = set(re.findall(r'[\w\u0980-\u09FF]+', spoken_clean))

        for t, raw_phrase in self._recent_spoken_phrases:
            if now - t > 20.0:
                continue
            phrase = normalize_digits_lower(raw_phrase)
            if len(spoken_words) >= 2 and len(spoken_clean) >= 12 and (spoken_clean in phrase or phrase in spoken_clean):
                return True
            phrase_words = set(re.findall(r'[\w\u0980-\u09FF]+', phrase))
            if len(spoken_words) >= 2 and phrase_words:
                common = spoken_words & phrase_words
                if len(common) / len(spoken_words) >= 0.72:
                    return True
        return False

    @classmethod
    def get_instance(cls) -> Optional['AgentService']:
        return cls._instance

    def _notify_state(self, message: str = ""):
        if self.on_state_change:
            try:
                self.on_state_change({
                    "is_running": self.is_running,
                    "is_listening": self.is_listening,
                    "is_speaking": self.is_speaking,
                    "is_typing_mode": self.is_typing_mode,
                    "message": message
                })
            except Exception:
                pass

    def start(self):
        """Starts the voice agent background service."""
        if self.is_running:
            return
        self.is_running = True
        self._voice_muted = False
        self.is_listening = True
        if hasattr(self.tts, "prewarm_async"):
            self.tts.prewarm_async()
        # Start microphone speech recognizer immediately alongside greeting
        self.recognizer.start_listening()
        self.speak("ভয়েস মেট প্রস্তুত, বলুন।", start_listening_after=True)
        
        # Start battery monitoring
        BatteryHelper.start_monitoring(self.speak, interval_seconds=60)
        
        try:
            from src.helpers.app_helper import AppHelper
            AppHelper.warm_cache_async()
        except Exception:
            pass
        self._notify_state("অ্যাসিস্ট্যান্ট সক্রিয় করা হয়েছে")

    def stop(self):
        """Stops the voice agent service."""
        self._voice_muted = False
        self.is_running = False
        self.is_listening = False
        self.recognizer.stop_listening()
        BatteryHelper.stop_monitoring()
        self.tts.shutdown()
        self._notify_state("অ্যাসিস্ট্যান্ট বন্ধ করা হয়েছে")

    def toggle_voice(self) -> bool:
        """Toggles active microphone speech listening on or off (interrupting active TTS cleanly)."""
        if not self.is_running:
            self.start()
            return bool(self.is_running and not self._voice_muted and self.recognizer.is_listening)
        if not self._voice_muted and self._check_is_speaking():
            if self.tts:
                self.tts.stop_speaking()
            self.is_speaking = False
            self.recognizer.start_listening()
            self.is_listening = True
            self._notify_state("আমি শুনছি...")
            return True
        currently_active = (not self._voice_muted) and (
            self.is_listening or self.recognizer.is_listening
        )
        if currently_active:
            self._voice_muted = True
            self.recognizer.stop_listening()
            self.is_listening = False
            self._notify_state("মাইক্রোফোন মিউট করা হয়েছে (টাইপ করে কমান্ড দিন)")
            return False
        self._voice_muted = False
        self.recognizer.start_listening()
        self.is_listening = bool(self.recognizer.is_listening)
        self._notify_state("আমি শুনছি...")
        return self.is_listening

    def _on_tts_start(self):
        self.is_speaking = True
        self.is_listening = False
        self._notify_state("অ্যাসিস্ট্যান্ট কথা বলছে...")

    def _on_tts_done(self):
        self.is_speaking = False
        self._last_tts_end_time = time.time()
        if self.is_running and not self._voice_muted:
            self.is_listening = True
            self._notify_state("আমি শুনছি...")

    def _on_speech_ready(self):
        if self.is_running and not self.is_speaking and not self._voice_muted:
            self.is_listening = True
            status_text = "আমি লিখছি... বলুন" if self.is_typing_mode else "আমি শুনছি..."
            self._notify_state(status_text)

    def _on_speech_error(self, err_msg: str):
        self.is_listening = False
        self._notify_state(f"অ্যাসিস্ট্যান্ট প্রস্তুত (টাইপ করে কমান্ড দিন): {err_msg}")

    def speak(self, text: str, start_listening_after: bool = True):
        """Speaks out text using TTS."""
        self._register_spoken_phrase(text)
        self.tts.speak(text)

    def process_results(self, spoken_text: str):
        """Processes recognized speech or text inputs."""
        if not spoken_text:
            return

        # Anti-Echo check: discard assistant's own voice acoustic reflection
        if self._is_echo_of_assistant(spoken_text):
            print(f"[VoiceMate Anti-Echo]: Discarded self-echo: '{spoken_text}'", flush=True)
            return

        spoken_lower = spoken_text.lower().strip()
        self._notify_state(f"শোনা গেছে: {spoken_text}")

        # ১. টাইপিং মোড সক্রিয় থাকলে
        if self.is_typing_mode:
            # ১ক. সব লেখা মুছে ফেলা (Clear all)
            clear_all_kws = [
                "সব মুছো", "সব মুছে ফেলো", "সব ডিলিট", "সব কাটো", "ক্লিয়ার করো",
                "ক্লিয়ার করো", "clear all", "delete all"
            ]
            if any(kw in spoken_lower for kw in clear_all_kws):
                DesktopAutomationHelper.clear_all_text()
                self.speak("সব লেখা মুছে ফেলা হয়েছে।", start_listening_after=True)
                return

            # ১খ. শেষের বাক্য / লাইন / অংশ মুছে ফেলা (Undo last pasted sentence)
            undo_kws = [
                "বাক্য মুছো", "বাক্য কাটো", "সেন্টেন্স মুছো", "সেন্টেন্স ডিলিট", "লাইন মুছো",
                "আগেরটা মুছো", "শেষেরটা মুছো", "আনডু", "undo", "delete sentence",
                "delete line", "delete last sentence", "sentence delete"
            ]
            if any(kw in spoken_lower for kw in undo_kws):
                DesktopAutomationHelper.undo_last()
                self.speak("শেষের বাক্যটি মুছে ফেলা হয়েছে।", start_listening_after=True)
                return

            # ১গ. শেষের শব্দ মুছে ফেলা (Delete word)
            del_word_kws = [
                "শব্দ মুছো", "শব্দ কাটো", "শব্দ ডিলিট", "মুছে ফেলো", "মুছো",
                "ব্যাকস্পেস", "backspace", "delete word", "word delete", "delete that"
            ]
            if any(kw in spoken_lower for kw in del_word_kws) or spoken_lower in ["delete", "ডিলিট"]:
                count_match = re.search(r"\d+", CommandProcessor.convert_bengali_digits(spoken_lower))
                word_count = int(count_match.group()) if count_match else 1
                DesktopAutomationHelper.delete_last_word(min(word_count, 20))
                self.speak("মুছে ফেলা হয়েছে।", start_listening_after=True)
                return

            if any(w in spoken_lower for w in ["বন্ধ", "কাটো", "exit", "stop typing"]):
                self.is_typing_mode = False
                self.speak("টাইপিং মোড বন্ধ করা হয়েছে।", start_listening_after=True)
                return

            from src.intelligence.pragmatic_send_classifier import classify_send_utterance

            cls_res = classify_send_utterance(spoken_text, allow_bare_send_word=False)
            if cls_res.mode == "control_send":
                DesktopAutomationHelper.click_send()
                self.speak("মেসেজ পাঠানো হয়েছে", start_listening_after=True)
                return
            elif cls_res.mode == "dictate_and_send":
                if cls_res.content:
                    DesktopAutomationHelper.append_text(cls_res.content)
                    time.sleep(0.05)
                DesktopAutomationHelper.click_send()
                self.speak("মেসেজটি লিখে পাঠানো হয়েছে।", start_listening_after=True)
                return
            else:
                text_to_type = spoken_text.strip()
                if text_to_type:
                    DesktopAutomationHelper.append_text(f"{text_to_type} ")
                return

        # ২. সার্চ কুয়েরি উত্তরের অপেক্ষায় থাকলে
        if self.is_waiting_for_search:
            if is_search_prompt_cancellation(spoken_text):
                self.is_waiting_for_search = False
                self.search_target = ""
                msg = "ঠিক আছে, সার্চ বাতিল করা হয়েছে। বলুন এখন কী করতে পারি?"
                self._notify_state(msg)
                self.speak(msg, start_listening_after=True)
                return
            hub = self._get_workflow_hub()
            if hub.detect_stateless_workflow(spoken_text) is not None or is_standalone_command_barge_in(spoken_text):
                self.is_waiting_for_search = False
                self.search_target = ""
            else:
                self.handle_search_query(spoken_text)
                return

        # ২ক. মাইক্রোফোন নয়েজ ক্যালিব্রেশন কমান্ড
        recalib_kws = [
            "recalibrate mic", "calibrate mic", "noise calibration",
            "মাইক্রোফোন ক্যালিব্রেট", "নয়েজ ক্যালিব্রেট", "নয়েজ ক্যালিব্রেট",
        ]
        if any(kw in spoken_lower for kw in recalib_kws):
            rec = getattr(self, "recognizer", None)
            if rec and hasattr(rec, "recalibrate_noise"):
                rec.recalibrate_noise()
            msg = "মাইক্রোফোন নয়েজ ফ্লোর নতুন করে ক্যালিব্রেট করা হয়েছে।"
            self._notify_state(msg)
            self.speak(msg, start_listening_after=True)
            return

        # ২খ. সক্রিয় সিস্টেমেটিক ওয়ার্কফ্লো ও স্ক্রল নেভিগেশন
        workflow_hub = self._get_workflow_hub()
        scroll_cmd = parse_scroll_command(spoken_text)
        if scroll_cmd is not None:
            ctx = getattr(getattr(self, "decision_engine", None), "context", None)
            active_ch = workflow_hub.get_active_channel()
            active_app = (getattr(ctx, "active_app", None) or "").lower()
            if active_ch == "workspace":
                ws_state = workflow_hub.workspace.state
                if ws_state.mode == "explorer":
                    cur_name = os.path.basename(ws_state.current_dir.rstrip("\\/")) if ws_state.current_dir and ws_state.current_dir != "THIS_PC" else ""
                    target_titles = [t for t in (cur_name.lower(), "file explorer", "this pc", "explorer") if t]
                elif ws_state.active_browser == "edge":
                    target_titles = ["microsoft edge", "edge"]
                elif ws_state.active_browser == "firefox":
                    target_titles = ["mozilla firefox", "firefox"]
                elif ws_state.active_browser == "brave":
                    target_titles = ["brave"]
                else:
                    target_titles = ["google chrome", "chrome", "microsoft edge", "mozilla firefox", "brave"]
            elif active_ch in {"youtube", "google", "gmail"} or any(
                w in active_app for w in ("youtube", "google", "gmail", "chrome")
            ):
                target_titles = ["youtube", "gmail", "google chrome", "chrome"]
            elif active_ch in {"whatsapp", "telegram"}:
                target_titles = [active_ch, "google chrome", "chrome"]
            elif "explorer" in active_app:
                target_titles = ["file explorer", "this pc", "explorer"]
            elif "edge" in active_app:
                target_titles = ["microsoft edge", "edge"]
            elif "firefox" in active_app:
                target_titles = ["mozilla firefox", "firefox"]
            else:
                target_titles = ["google chrome", "chrome", "microsoft edge", "mozilla firefox", "brave", "file explorer"]

            msg = DesktopAutomationHelper.execute_vertical_navigation(scroll_cmd, target_titles=target_titles) or "উপরে যাওয়া হচ্ছে"
            self._notify_state(msg)
            self.speak(msg, start_listening_after=True)
            return

        if workflow_hub.get_active_channel() is not None:
            wf_followup = workflow_hub.execute_command(spoken_text, allow_stateless=False)
            if wf_followup and wf_followup.get("handled"):
                self._deliver_workflow_result(wf_followup)
                return

        # ৩. কমান্ড ও ন্যাচারাল ল্যাঙ্গুয়েজ প্রসেসিং (Autonomous Decision Pipeline)
        response = CommandProcessor.process_command(spoken_text)
        if not response:
            return

        if response.startswith(("ACTION_YOUTUBE_WORKFLOW|", "ACTION_WORKFLOW|")):
            self.is_waiting_for_search = False
            self.search_target = ""
            wf_cmd = response.split("|", 1)[1].strip() or spoken_text
            wf_result = workflow_hub.execute_command(wf_cmd, allow_stateless=True)
            if wf_result and wf_result.get("handled"):
                self._deliver_workflow_result(wf_result)
                return

        if response == "ACTION_START_TYPING":
            self.is_typing_mode = True
            DesktopAutomationHelper.focus_and_open_keyboard()
            self.speak("টাইপিং মোড চালু হয়েছে। কি লিখবো বলুন?", start_listening_after=True)
            return

        # অ্যাসাইনমেন্ট এজেন্ট টাস্ক (Assignment Solver)
        if response.startswith("ACTION_ASSIGNMENT_TASK|"):
            assignment_query = response.split("|", 1)[1].strip()
            self.speak("আমি অ্যাসাইনমেন্ট বিশ্লেষণ ও সমাধান শুরু করছি, অনুগ্রহ করে অপেক্ষা করুন...", start_listening_after=False)

            def on_assignment_finish(result_msg: str):
                self._notify_state(result_msg)
                first_line = result_msg.split("\n")[0]
                self.speak(first_line, start_listening_after=True)

            def _run_assignment():
                try:
                    result = AssignmentController.execute_assignment_workflow(assignment_query)
                    summary = result.get("voice_summary", "অ্যাসাইনমেন্ট সমাধান সম্পন্ন হয়েছে।")
                    on_assignment_finish(summary)
                except Exception as e:
                    on_assignment_finish(f"অ্যাসাইনমেন্ট সমাধানে সমস্যা হয়েছে: {str(e)}")

            threading.Thread(target=_run_assignment, daemon=True).start()
            return

        # ব্রাউজার এজেন্ট টাস্ক
        if response.startswith("ACTION_BROWSER_TASK|"):
            task = response.split("|", 1)[1]
            self.speak("আমি ব্রাউজারে কাজটি শুরু করছি। দয়া করে কিছুক্ষণ অপেক্ষা করুন...", start_listening_after=False)
            
            def on_browser_progress(msg: str):
                self._notify_state(msg)

            def on_browser_finish(result: str):
                self._notify_state(result)
                summary = result.split("\n")[0]
                self.speak(summary, start_listening_after=True)

            BrowserTaskRunner.run_in_background(
                task=task,
                on_progress=on_browser_progress,
                on_finish=on_browser_finish
            )
            return

        # ডকলিং মাল্টিমোডাল ডকুমেন্ট ইন্টেলিজেন্স ও RAG চাংকিং টাস্ক
        if response.startswith("ACTION_DOCLING_TASK|"):
            docling_query = response.split("|", 1)[1].strip()
            self.speak("আমি ডকলিং দিয়ে ডকুমেন্টটি প্রসেস করছি, অপেক্ষা করুন...", start_listening_after=False)

            def on_docling_progress(msg: str):
                self._notify_state(msg)

            def on_docling_finish(summary: str):
                self._notify_state(summary)
                first_line = summary.split("\n")[0]
                self.speak(first_line, start_listening_after=True)

            DoclingTaskRunner.run_task(
                task_query=docling_query,
                on_progress=on_docling_progress,
                on_finish=on_docling_finish
            )
            return

        # ডকুমেন্ট ইন্টেলিজেন্স (PyMuPDF) টাস্ক
        if response.startswith("ACTION_DOCUMENT_TASK|"):
            doc_query = response.split("|", 1)[1].strip()
            self.speak("আমি ডকুমেন্টটি পড়ছি, অনুগ্রহ করে অপেক্ষা করুন...", start_listening_after=False)

            def on_doc_progress(msg: str):
                self._notify_state(msg)

            def on_doc_finish(summary: str):
                self._notify_state(summary)
                self.speak(summary, start_listening_after=True)

            DocumentTaskRunner.run_document_task(
                document_query=doc_query,
                on_progress=on_doc_progress,
                on_finish=on_doc_finish
            )
            return

        # ডিটারমিনিস্টিক ওয়েব অটোমেশন (Playwright) টাস্ক
        if response.startswith("ACTION_PLAYWRIGHT_TASK|"):
            if PlaywrightTaskRunner is None:
                self.speak("দুঃখিত, ওয়েব অটোমেশন এজেন্ট বর্তমানে উপলব্ধ নেই।", start_listening_after=True)
                return
            pw_task = response.split("|", 1)[1].strip()
            self.speak("আমি ওয়েব অটোমেশনের কাজটি শুরু করছি, অপেক্ষা করুন...", start_listening_after=False)

            def on_pw_progress(msg: str):
                self._notify_state(msg)

            def on_pw_finish(result_msg: str):
                if "ক্রোমে ওপেন করা হয়েছে" in (result_msg or "") or "ইউটিউবে" in (result_msg or ""):
                    self._get_workflow_hub().activate_channel_context("youtube")
                self._notify_state(result_msg)
                summary = result_msg.split("\n")[0]
                self.speak(summary, start_listening_after=True)

            PlaywrightTaskRunner.run_task(
                task_query=pw_task,
                on_progress=on_pw_progress,
                on_finish=on_pw_finish
            )
            return

        if response.startswith("ACTION_DOCUMENT_QA|"):
            document_query = response.split("|", 1)[1].strip()
            self.speak("আমি ডকুমেন্ট থেকে প্রশ্নের উত্তর খুঁজছি...", start_listening_after=False)

            def on_document_progress(message: str):
                self._notify_state(message)

            def run_document_answer():
                try:
                    from src.document_intelligence.document_answer_service import DocumentAnswerService

                    result = DocumentAnswerService.answer(
                        document_query,
                        progress_cb=on_document_progress,
                    )
                except (ImportError, OSError, RuntimeError, ValueError) as exc:
                    result = f"ডকুমেন্টের উত্তর তৈরি করা যায়নি: {exc}"
                self._notify_state(result)
                summary = re.split(r"(?<=[.!?।])\s|\n", result, maxsplit=1)[0]
                self.speak(summary, start_listening_after=True)

            threading.Thread(target=run_document_answer, daemon=True).start()
            return

        if response.startswith("ACTION_PRODUCT_PRICE|"):
            product_query = response.split("|", 1)[1].strip()
            self.speak("একাধিক retailer-এর live listing পরীক্ষা করছি...", start_listening_after=False)

            def run_product_price_search():
                try:
                    from src.product_agent.product_price_search import ProductPriceSearch

                    result = ProductPriceSearch.search(product_query)
                    message = result.get("message", "পণ্যের দাম পাওয়া যায়নি।")
                except (OSError, RuntimeError, ValueError) as exc:
                    message = f"পণ্যের দাম খোঁজা যায়নি: {exc}"
                self._notify_state(message)
                self.speak(message.splitlines()[0], start_listening_after=True)

            threading.Thread(target=run_product_price_search, daemon=True).start()
            return

        if response.startswith("ACTION_FIND_FILE|"):
            find_query = response.split("|", 1)[1].strip()
            from src.intelligence.tool_registry import ToolRegistry
            tr = ToolRegistry()
            tool_res = tr.execute("SEARCH_LOCAL_FILE", query=find_query)
            reply_txt = tool_res.get("reply", "ফাইল অনুসন্ধান সম্পন্ন হয়েছে।")
            self._notify_state(reply_txt)
            self.speak(reply_txt, start_listening_after=True)
            return

        if response.startswith("PROMPT_SEARCH|"):
            parts = response.split("|")
            self.search_target = parts[1]
            self.is_waiting_for_search = True
            self.speak(parts[2], start_listening_after=True)
            return

        if response != "UNKNOWN_COMMAND":
            self.is_waiting_for_search = False
            self.search_target = ""
            ctx = getattr(getattr(self, "decision_engine", None), "context", None)
            if ctx is not None and hasattr(ctx, "clear_awaiting_slot"):
                ctx.clear_awaiting_slot()

            if response.startswith("ইউটিউবে ") and not response.startswith("ইউটিউব থেকে"):
                yt_match = re.match(r"^ইউটিউবে\s+(.+?)\s+সার্চ করা হচ্ছে$", response)
                yt_q = yt_match.group(1).strip() if yt_match else ""
                self._get_workflow_hub().activate_channel_context("youtube", query=yt_q)
            elif response.startswith("গুগলে ") and not response.startswith("গুগল থেকে"):
                gg_match = re.match(r"^গুগলে\s+(.+?)\s+সার্চ করা হচ্ছে$", response)
                gg_q = gg_match.group(1).strip() if gg_match else ""
                self._get_workflow_hub().activate_channel_context("google", query=gg_q)
            elif response.endswith("ওপেন করা হচ্ছে"):
                self._get_workflow_hub().reset()
                if ctx is not None and hasattr(ctx, "clear_stale_search_context"):
                    ctx.clear_stale_search_context()
                if ctx is not None and hasattr(ctx, "set_active_app") and (
                    "chrome" in response.lower() or "ক্রোম" in response.lower()
                ):
                    ctx.set_active_app("chrome")
            self._notify_state(response)
            self.speak(response, start_listening_after=True)
            return
        else:
            # Try HybridDecisionEngine (python_rules first, then Ollama, then Gemini),
            # skipping duplicate retry if CommandProcessor already queried the exact same engine
            try:
                already_failed = (
                    getattr(CommandProcessor, "_decision_engine", None) is self.decision_engine
                    and getattr(CommandProcessor, "_last_unhandled_query", None) == spoken_text.strip()
                )
                if already_failed:
                    CommandProcessor._last_unhandled_query = None
                    res_intent, res_reply = None, ""
                else:
                    res_intent, res_reply = self.decision_engine.process_query(spoken_text)
                if res_intent and getattr(res_intent, "source", "") == "python_rules":
                    # Execute the actual tool action from ToolRegistry result
                    action = getattr(res_intent, "action", "")
                    if action == "OPEN_APPLICATION":
                        from src.intelligence.tool_registry import ToolRegistry
                        tr = ToolRegistry()
                        tool_res = tr.execute("OPEN_APPLICATION", app_name=res_intent.parameters.get("app_name", ""))
                        reply = tool_res.get("reply", res_reply)
                    elif action == "SEARCH_LOCAL_FILE":
                        from src.document_intelligence.file_search import FileSearchEngine
                        eng = FileSearchEngine()
                        query = res_intent.parameters.get("query", spoken_text)
                        results = eng.search(query, search_content=False, max_results=3)
                        if results:
                            names = "، ".join([r.filename for r in results[:3]])
                            reply = f"আমি খুঁজে পেয়েছি: {names}"
                        else:
                            reply = "আপনার পিসিতে ফাইলটি খুঁজে পাওয়া যায়নি।"
                    else:
                        reply = res_reply
                    if reply:
                        self._notify_state(reply)
                        self.speak(reply, start_listening_after=True)
                        return
                if res_reply:
                    self._notify_state(res_reply)
                    self.speak(res_reply, start_listening_after=True)
                    return
            except Exception:
                pass
            fallback_msg = "দুঃখিত, আমি আপনার কথা বুঝতে পারিনি। অনুগ্রহ করে আবার বলুন।"
            self._notify_state(fallback_msg)
            self.speak(fallback_msg, start_listening_after=True)
            return

    def _get_youtube_workflow(self):
        """Lazily provides a YouTubeWorkflowManager even when __init__ is bypassed in tests."""
        wf = getattr(self, "youtube_workflow", None)
        if wf is None:
            from src.helpers.youtube_workflow import YouTubeWorkflowManager, YouTubeWorkflowState
            ctx_yt_state = getattr(getattr(getattr(self, "decision_engine", None), "context", None), "youtube_state", None)
            if not isinstance(ctx_yt_state, YouTubeWorkflowState):
                ctx_yt_state = None
            wf = YouTubeWorkflowManager(state=ctx_yt_state)
            self.youtube_workflow = wf
        return wf

    def _get_workflow_hub(self):
        """Lazily provides the unified FeatureWorkflowHub synchronized with youtube_workflow."""
        hub = getattr(self, "workflow_hub", None)
        if hub is None:
            from src.helpers.interactive_workflows import FeatureWorkflowHub
            hub = FeatureWorkflowHub(youtube_workflow=self._get_youtube_workflow())
            self.workflow_hub = hub
        return hub

    def _deliver_workflow_result(self, result: dict):
        """Updates UI state, syncs ContextManager, and speaks the workflow response."""
        self.is_waiting_for_search = False
        self.search_target = ""
        reply = result.get("reply", "ওয়ার্কফ্লো সম্পন্ন হয়েছে।")
        hub = self._get_workflow_hub()
        channel = result.get("channel") or hub.get_active_channel()
        action = result.get("action", "")
        ctx = getattr(getattr(self, "decision_engine", None), "context", None)
        if ctx is not None:
            if action in {
                "open_chrome_youtube", "open_google", "open_gmail", "open_channel",
                "open_this_pc", "open_drive", "open_special_folder", "open_browser", "open_platform",
                "exit_youtube", "exit_google", "exit_gmail", "exit_workspace",
            } and hasattr(ctx, "clear_stale_search_context"):
                ctx.clear_stale_search_context()
            if channel == "youtube" and hasattr(ctx, "set_youtube_results") and result.get("results"):
                ctx.set_youtube_results(result.get("query", ""), result["results"])
            elif channel == "workspace" and hasattr(ctx, "set_active_app"):
                ws_state = hub.workspace.state
                app_tag = "explorer" if ws_state.mode == "explorer" else (ws_state.active_browser or "chrome")
                ctx.set_active_app(app_tag)
            elif channel and hasattr(ctx, "set_active_app"):
                ctx.set_active_app(channel)
            elif not channel and hasattr(ctx, "active_app"):
                ctx.active_app = None
        self._notify_state(reply)
        spoken_summary = reply if result.get("awaiting_input") else re.split(r"(?<=[.!?।])\s|\n", reply, maxsplit=1)[0]
        self.speak(spoken_summary, start_listening_after=True)

    _deliver_youtube_workflow_result = _deliver_workflow_result

    def handle_search_query(self, query: str):
        """Handles follow-up search query."""
        self.is_waiting_for_search = False
        target = self.search_target
        self.search_target = ""

        q_lower = query.lower()
        is_play = any(w in q_lower for w in ["প্লে", "play", "চালাও", "বাজাও", "গান", "সং", "song", "ভিডিও"])

        if target == "youtube":
            hub = self._get_workflow_hub()
            yt_workflow = self._get_youtube_workflow()
            yt_direct = yt_workflow.execute_command(query, is_active=True)
            if yt_direct and yt_direct.get("handled") and yt_direct.get("action") in {
                "search_bar_type", "clear_search", "replace_search", "play_by_selection", "focus_search_bar"
            }:
                hub.activate_channel_context("youtube")
                self._deliver_workflow_result(yt_direct)
                return

            if is_play:
                clean_q = query
                for w in ["একটি গান প্লে করো", "গান প্লে করো", "প্লে করো", "চালাও", "বাজাও", "প্লে", "play"]:
                    clean_q = clean_q.replace(w, "").strip()
                if not clean_q:
                    clean_q = query
                success, title, msg, watch_url = MediaController.play_youtube(clean_q)
                hub.activate_channel_context("youtube", query=clean_q)
                self.speak(
                    msg if not success else f"ইউটিউবে '{title}' প্লে করা হচ্ছে।",
                    start_listening_after=True,
                )
            else:
                search_msg = SearchHelper.search_in_youtube(query)
                videos = SearchHelper.search_youtube_videos(query, limit=5)
                hub.activate_channel_context("youtube", query=query, results=videos)
                if videos:
                    reply = yt_workflow.format_results_summary(query, videos)
                    self._notify_state(reply)
                    self.speak(reply.splitlines()[0], start_listening_after=True)
                else:
                    self._notify_state(search_msg)
                    self.speak(f"আমি ইউটিউবে {query} সার্চ করছি।", start_listening_after=True)
        else:
            SearchHelper.search_in_google(query)
            self._get_workflow_hub().activate_channel_context("google", query=query)
            self.speak(f"আমি গুগলে {query} সার্চ করছি।", start_listening_after=True)
