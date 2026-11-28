"""Unit tests for systematic multi-turn workflows (Google Search, WhatsApp, Telegram, Hub)."""

from pathlib import Path
import re
import unittest
from unittest.mock import Mock, call, patch

from src.agent_service import AgentService
from src.command_processor import CommandProcessor
from src.helpers.contact_helper import ContactHelper
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.interactive_workflows import (
    FeatureWorkflowHub,
    GoogleSearchWorkflow,
    MessagingWorkflow,
)
from src.helpers.sms_helper import SmsHelper
from src.helpers.web_research_helper import WebResearchHelper
from src.intelligence.decision_engine import HybridDecisionEngine
from src.ui.web_window import VoiceMateBridge


SAMPLE_SNIPPETS = [
    {
        "title": "FastAPI Documentation",
        "snippet": "FastAPI is a modern, fast web framework for building APIs with Python.",
        "url": "https://fastapi.tiangolo.com/",
    },
    {
        "title": "Real Python FastAPI Tutorial",
        "snippet": "Step-by-step tutorial on building Python REST APIs with FastAPI.",
        "url": "https://realpython.com/fastapi-python-web-apis/",
    },
    {
        "title": "Python AsyncIO Official Guide",
        "snippet": "Concurrency and asynchronous I/O in Python 3.",
        "url": "https://docs.python.org/3/library/asyncio.html",
    },
]

SAMPLE_CONTACTS = [
    {"name": "রহিম অফিস", "phone": "01711111111", "relation": "colleague"},
    {"name": "রহিম বন্ধু", "phone": "01722222222", "relation": "friend"},
    {"name": "আব্বু", "phone": "01733333333", "relation": "father"},
]


def _make_test_service() -> AgentService:
    service = AgentService.__new__(AgentService)
    service.is_running = False
    service.is_listening = False
    service.is_speaking = False
    service.is_typing_mode = False
    service.is_waiting_for_search = False
    service.search_target = ""
    service._recent_spoken_phrases = []
    service._last_tts_end_time = 0.0
    service.on_state_change = None
    service.tts = None
    service.decision_engine = Mock()
    service.decision_engine.context = None
    service.workflow_hub = FeatureWorkflowHub()
    service.youtube_workflow = service.workflow_hub.youtube
    service._is_echo_of_assistant = lambda _text: False
    service._notify_state = Mock()
    service.speak = Mock()
    return service


class TestGoogleSearchSystematicWorkflow(unittest.TestCase):
    def test_google_chrome_multi_turn_search_clear_open_and_summarize(self):
        service = _make_test_service()

        with patch("webbrowser.open", return_value=True) as mock_web, \
             patch.object(DesktopAutomationHelper, "type_in_google_search_bar", return_value=True) as mock_type, \
             patch.object(DesktopAutomationHelper, "clear_google_search_bar", return_value=True) as mock_clear, \
             patch.object(DesktopAutomationHelper, "chrome_page_action", return_value=True) as mock_page, \
             patch.object(WebResearchHelper, "fetch_web_snippets", return_value=[dict(s) for s in SAMPLE_SNIPPETS]):

            # 1. Open Google in Chrome
            service.process_results("chrome এ google এ যাও")
            self.assertEqual(service.workflow_hub.get_active_channel(), "google")
            mock_web.assert_any_call("https://www.google.com")

            # 2. Type & search in Google search bar
            service.process_results("google এর search bar এ python fastapi লেখো")
            mock_type.assert_called_once_with("python fastapi", clear_first=True, submit=True)
            self.assertEqual(len(service.workflow_hub.google.state.last_results), 3)

            # 3. Clear search bar
            service.process_results("সার্চ বার মুছে ফেলো")
            mock_clear.assert_called_once()

            # 4. Replace search text
            mock_type.reset_mock()
            service.process_results("এটা মুছে asyncio python লেখো")
            mock_type.assert_called_once_with("asyncio python", clear_first=True, submit=True)

            # 5. Open specific result by ordinal & title
            service.process_results("২ নম্বর রেজাল্ট খোলো")
            mock_web.assert_any_call("https://realpython.com/fastapi-python-web-apis/")

            # 6. Summarize & in-page find + back navigation
            service.process_results("১ নম্বরটার সারাংশ বলো")
            self.assertIn("FastAPI Documentation", service._notify_state.call_args.args[0])

            service.process_results("পেজের ভেতরে asyncio খুঁজো")
            mock_page.assert_any_call("find_in_page", find_text="asyncio")

            service.process_results("আগের পেজে যাও")
            mock_page.assert_any_call("back")

            # 7. Exit workflow
            service.process_results("গুগল থেকে বের হও")
            self.assertIsNone(service.workflow_hub.get_active_channel())


class TestWhatsAppAndTelegramSystematicWorkflows(unittest.TestCase):
    def test_whatsapp_disambiguation_slot_edit_and_confirmation_flow(self):
        service = _make_test_service()

        with patch.object(ContactHelper, "_load_contacts", return_value=list(SAMPLE_CONTACTS)), \
             patch("src.helpers.interactive_workflows.AppHelper.open_app", return_value="WhatsApp ওপেন করা হচ্ছে"), \
             patch.object(DesktopAutomationHelper, "search_in_messaging_app", return_value=True) as mock_search, \
             patch.object(DesktopAutomationHelper, "clear_messaging_search", return_value=True) as mock_clear_search, \
             patch.object(SmsHelper, "open_whatsapp_chat", return_value=(True, "whatsapp://send?phone=8801722222222")) as mock_wa_send:

            # 1. Open WhatsApp
            service.process_results("হোয়াটসঅ্যাপ খোলো")
            self.assertEqual(service.workflow_hub.get_active_channel(), "whatsapp")

            # 2. Search contact in WhatsApp search bar & clear
            service.process_results("whatsapp এর search bar এ রহিম লেখো")
            mock_search.assert_called_once_with("whatsapp", "রহিম", clear_first=True, open_chat=False)
            service.process_results("সার্চ বার মুছে ফেলো")
            mock_clear_search.assert_called_once_with("whatsapp")

            # 3. Compose message to ambiguous contact -> triggers disambiguation
            service.process_results("হোয়াটসঅ্যাপে রহিমকে মেসেজ পাঠাও")
            self.assertEqual(service.workflow_hub.whatsapp.state.awaiting_slot, "disambiguation")
            self.assertEqual(len(service.workflow_hub.whatsapp.state.disambiguation_candidates), 2)

            # 4. Select candidate #2 -> asks for message
            service.process_results("২ নম্বর")
            self.assertEqual(service.workflow_hub.whatsapp.state.recipient_name, "রহিম বন্ধু")
            self.assertEqual(service.workflow_hub.whatsapp.state.awaiting_slot, "message")

            # 5. Provide message -> enters confirmation gate
            service.process_results("আমি ৫ মিনিটে আসছি")
            self.assertEqual(service.workflow_hub.whatsapp.state.awaiting_slot, "confirm_send")
            self.assertEqual(service.workflow_hub.whatsapp.state.draft_message, "আমি ৫ মিনিটে আসছি")

            # 6. Edit & append draft before confirming
            service.process_results("এটা মুছে আমি ১০ মিনিটে আসবো লেখো")
            self.assertEqual(service.workflow_hub.whatsapp.state.draft_message, "আমি ১০ মিনিটে আসবো")
            service.process_results("সাথে ধন্যবাদ যোগ করো")
            self.assertEqual(service.workflow_hub.whatsapp.state.draft_message, "আমি ১০ মিনিটে আসবো ধন্যবাদ")

            # 7. Safety confirmation not sent yet -> confirm now!
            mock_wa_send.assert_not_called()
            service.process_results("পাঠাও")
            mock_wa_send.assert_called_once_with(
                phone_number="01722222222",
                message="আমি ১০ মিনিটে আসবো ধন্যবাদ",
                prefer_desktop=True,
            )
            self.assertEqual(service.workflow_hub.whatsapp.state.draft_message, "")

    def test_telegram_username_search_cancel_and_send_flow(self):
        service = _make_test_service()

        with patch.object(ContactHelper, "_load_contacts", return_value=list(SAMPLE_CONTACTS)), \
             patch("src.helpers.interactive_workflows.AppHelper.open_app", return_value="Telegram ওপেন করা হচ্ছে"), \
             patch.object(DesktopAutomationHelper, "search_in_messaging_app", return_value=True) as mock_tg_search, \
             patch.object(SmsHelper, "open_telegram_target", return_value=(True, "tg://resolve?domain=python_bd")) as mock_tg_open:

            # 1. Open Telegram
            service.process_results("টেলিগ্রাম খোলো")
            self.assertEqual(service.workflow_hub.get_active_channel(), "telegram")

            # 2. Direct @username open
            service.process_results("টেলিগ্রামে @python_bd খোলো")
            mock_tg_open.assert_called_with(username="python_bd")

            # 3. Search contact in Telegram search bar
            service.process_results("টেলিগ্রামের সার্চ বারে সুমন খুঁজো")
            mock_tg_search.assert_called_with("telegram", "সুমন", clear_first=True, open_chat=False)

            # 4. Compose & cancel safely mid-slot
            service.process_results("টেলিগ্রামে @sumon_dev কে মেসেজ পাঠাও")
            self.assertEqual(service.workflow_hub.telegram.state.awaiting_slot, "message")
            service.process_results("বাদ দাও")
            self.assertEqual(service.workflow_hub.telegram.state.awaiting_slot, "")
            self.assertEqual(service.workflow_hub.telegram.state.draft_message, "")

            # 5. Compose full message & confirm send
            service.process_results("টেলিগ্রামে @sumon_dev কে বলো মিটিং শুরু")
            self.assertEqual(service.workflow_hub.telegram.state.awaiting_slot, "confirm_send")
            service.process_results("হ্যাঁ")
            mock_tg_open.assert_called_with(
                username="sumon_dev",
                phone_number="",
                message="মিটিং শুরু",
                prefer_desktop=True,
            )

    def test_cross_channel_switching_barge_in_and_backward_compatibility(self):
        # Verify CommandProcessor preserves existing routes
        with patch("webbrowser.open", return_value=True):
            self.assertEqual(
                CommandProcessor.process_command("হোয়াটসঅ্যাপ ওয়েব ওপেন করো"),
                "ACTION_PLAYWRIGHT_TASK|হোয়াটসঅ্যাপ ওয়েব ওপেন করো",
            )
            self.assertIn(
                "উইন্ডো খোলা হয়েছে",
                CommandProcessor.process_command("মেসেজ পাঠাও ০১৭১১০০০০০১ কেমন আছেন"),
            )
            self.assertEqual(
                CommandProcessor.process_command("গুগলে পাইথন কি সার্চ করো"),
                "গুগলে পাইথন কি সার্চ করা হচ্ছে",
            )

        # Verify HybridDecisionEngine supports channel switching + time barge-in cleanly
        engine = HybridDecisionEngine()
        with patch("webbrowser.open", return_value=True), \
             patch.object(DesktopAutomationHelper, "type_in_google_search_bar", return_value=True), \
             patch.object(WebResearchHelper, "fetch_web_snippets", return_value=[dict(s) for s in SAMPLE_SNIPPETS]), \
             patch("src.helpers.interactive_workflows.AppHelper.open_app", return_value="Telegram ওপেন করা হচ্ছে"):

            res_g, _ = engine.process_query("chrome এ google এ যাও")
            self.assertEqual(engine.workflow_hub.get_active_channel(), "google")
            self.assertEqual(res_g.source, "google_workflow")

            # Barge-in to get time does not crash or get hijacked
            _, time_reply = engine.process_query("সময় কত")
            self.assertIn("এখন সময়", time_reply)

            # Explicit switch from Google -> Telegram
            res_t, _ = engine.process_query("টেলিগ্রাম খোলো")
            self.assertEqual(engine.workflow_hub.get_active_channel(), "telegram")
            self.assertEqual(res_t.source, "telegram_workflow")


class TestUIAndBridgeParity(unittest.TestCase):
    def test_bridge_supports_interactive_workflow_quick_actions_and_toolkit(self):
        bridge = VoiceMateBridge(agent=None)
        bridge.send_command = Mock(return_value={"status": "ok"})

        bridge.trigger_quick_action("YouTube Workflow")
        bridge.send_command.assert_called_with("chrome এ youtube এ নিয়ে যাও")

        bridge.trigger_quick_action("Google Search")
        bridge.send_command.assert_called_with("chrome এ google এ যাও")

        bridge.run_toolkit_action("whatsapp_workflow", "রহিমকে মেসেজ পাঠাও")
        bridge.send_command.assert_called_with("হোয়াটসঅ্যাপে রহিমকে মেসেজ পাঠাও")

        bridge.run_toolkit_action("telegram_workflow", "@python_bd খোলো")
        bridge.send_command.assert_called_with("টেলিগ্রামে @python_bd খোলো")

    def test_frontend_ids_keyframes_and_responsive_popover_rules(self):
        web_dir = Path(__file__).resolve().parent.parent / "src" / "ui" / "web"
        html = (web_dir / "index.html").read_text(encoding="utf-8")
        css = (web_dir / "styles.css").read_text(encoding="utf-8")
        js = (web_dir / "app.js").read_text(encoding="utf-8")

        html_ids = set(re.findall(r'id="([^"]+)"', html))
        used_js_ids = set(re.findall(r"getElementById\(['\"]([^'\"]+)['\"]\)", js))
        self.assertEqual(used_js_ids - html_ids, set(), f"Missing IDs in index.html: {used_js_ids - html_ids}")

        defined_kf = set(re.findall(r"@keyframes\s+([A-Za-z0-9_-]+)", css))
        used_kf = set(re.findall(r"animation:\s*([A-Za-z0-9_-]+)\s+[0-9.]+m?s", css))
        self.assertEqual(used_kf - defined_kf, set(), f"Undefined CSS animations: {used_kf - defined_kf}")

        self.assertIn("id=\"vmPopover\"", html)
        self.assertIn("id=\"taskModal\"", html)
        self.assertIn("@media (max-width: 1024px)", css)
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("initInteractiveHoverSystem", js)


if __name__ == "__main__":
    unittest.main()
