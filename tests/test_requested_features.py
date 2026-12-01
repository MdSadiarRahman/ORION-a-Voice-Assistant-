import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.document_intelligence.document_answer_service import DocumentAnswerService
from src.intelligence.requested_feature_router import RequestedFeatureRouter
from src.product_agent.product_price_search import ProductPriceSearch
from src.agent_service import AgentService
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.app_helper import AppHelper
from src.helpers.search_helper import SearchHelper
from src.ui.web_window import VoiceMateBridge


class TestRequestedFeatureRouter(unittest.TestCase):
    def test_routes_supported_product_price_request_with_clean_product_name(self):
        response = RequestedFeatureRouter.process("What is the price of HP laptop?")

        self.assertEqual(response, "ACTION_PRODUCT_PRICE|hp laptop")

    def test_normalizes_bengali_product_name_and_digits_for_retailer_search(self):
        response = RequestedFeatureRouter.process("আইফোন ১৬ এর দাম কত?")

        self.assertEqual(response, "ACTION_PRODUCT_PRICE|iphone 16")

    def test_opens_bengali_app_alias(self):
        with patch(
            "src.intelligence.requested_feature_router.AppHelper.open_app",
            return_value="জিমেইল ওপেন করা হচ্ছে",
        ) as open_app:
            response = RequestedFeatureRouter.process("জিমেইল খোলো")

        self.assertEqual(response, "জিমেইল ওপেন করা হচ্ছে")
        open_app.assert_called_once_with("জিমেইল")

    def test_gmail_web_fallback_opens_the_browser(self):
        with patch.object(AppHelper, "get_all_installed_apps", return_value=[]), \
             patch("src.helpers.app_helper.AppPreferenceHelper.is_app_allowed", return_value=True), \
             patch("webbrowser.open", return_value=True) as open_browser:
            response = AppHelper.open_app("Gmail")

        self.assertIn("ওপেন করা হচ্ছে", response)
        open_browser.assert_called_once_with("https://mail.google.com")

    def test_missing_vscode_command_is_not_reported_as_opened(self):
        with patch.object(AppHelper, "get_all_installed_apps", return_value=[]), \
             patch("src.helpers.app_helper.AppPreferenceHelper.is_app_allowed", return_value=True), \
             patch("src.helpers.app_helper.shutil.which", return_value=None):
            response = AppHelper.open_app("VS Code")

        self.assertIn("খুঁজে পাওয়া যায়নি", response)

    def test_gmail_open_failure_is_not_reported_as_success(self):
        with patch.object(AppHelper, "get_all_installed_apps", return_value=[]), \
             patch("src.helpers.app_helper.AppPreferenceHelper.is_app_allowed", return_value=True), \
             patch("webbrowser.open", return_value=False):
            response = AppHelper.open_app("Gmail")

        self.assertNotIn("ওপেন করা হচ্ছে", response)

    def test_rejects_features_outside_the_requested_scope(self):
        response = RequestedFeatureRouter.process("play music")

        self.assertEqual(response, RequestedFeatureRouter.OUT_OF_SCOPE_MESSAGE)

    def test_search_does_not_claim_success_when_browser_refuses_to_open(self):
        with patch("src.helpers.search_helper.webbrowser.open", return_value=False):
            google_result = SearchHelper.search_in_google("python")
            youtube_result = SearchHelper.search_in_youtube("python")

        self.assertIn("খুলতে পারেনি", google_result)
        self.assertIn("খুলতে পারেনি", youtube_result)


class TestVoiceTypingScope(unittest.TestCase):
    def _service(self, typing_mode=True):
        service = AgentService.__new__(AgentService)
        service.is_typing_mode = typing_mode
        service.is_waiting_for_search = False
        service.search_target = ""
        service._is_echo_of_assistant = lambda text: False
        service._notify_state = lambda message="": None
        service.speak = Mock()
        return service

    def test_dictated_send_word_is_typed_without_sending(self):
        service = self._service()
        with patch.object(DesktopAutomationHelper, "append_text") as append_text:
            with patch.object(DesktopAutomationHelper, "click_send") as click_send:
                service.process_results("send")

        append_text.assert_called_once_with("send ")
        click_send.assert_not_called()

    def test_dictated_car_request_ending_with_pathao_is_typed_verbatim_without_sending(self):
        service = self._service()
        with patch.object(DesktopAutomationHelper, "append_text") as append_text, \
             patch.object(DesktopAutomationHelper, "click_send") as click_send:
            service.process_results("আমার জন্য একটা গাড়ি পাঠাও")
            service.process_results("আমাকে ৫০০ টাকা পাঠাও")
            service.process_results("send me a car")

        self.assertEqual(
            [c.args[0] for c in append_text.call_args_list],
            ["আমার জন্য একটা গাড়ি পাঠাও ", "আমাকে ৫০০ টাকা পাঠাও ", "send me a car "],
        )
        click_send.assert_not_called()

    def test_explicit_control_send_and_punctuated_trailer_dispatches_send(self):
        service = self._service()
        with patch.object(DesktopAutomationHelper, "append_text") as append_text, \
             patch.object(DesktopAutomationHelper, "click_send") as click_send:
            service.process_results("মেসেজ পাঠাও")
            self.assertEqual(click_send.call_count, 1)
            append_text.assert_not_called()

            service.process_results("আমি ৫ মিনিটে আসছি, মেসেজ পাঠাও")
            append_text.assert_called_once_with("আমি ৫ মিনিটে আসছি")
            self.assertEqual(click_send.call_count, 2)

    def test_stop_phrase_exits_typing_mode(self):
        service = self._service()
        service.process_results("টাইপিং বন্ধ")

        self.assertFalse(service.is_typing_mode)

    def test_document_action_runs_in_background_instead_of_speaking_marker(self):
        service = self._service(typing_mode=False)
        with patch(
            "src.agent_service.CommandProcessor.process_command",
            return_value="ACTION_DOCUMENT_QA|question from report.pdf",
        ), patch("src.agent_service.threading.Thread") as thread:
            service.process_results("answer from report.pdf")

        self.assertNotIn("ACTION_DOCUMENT_QA", service.speak.call_args.args[0])
        thread.return_value.start.assert_called_once()

    def test_unknown_command_uses_hybrid_decision_engine_gracefully(self):
        service = self._service(typing_mode=False)
        service.decision_engine = Mock()
        service.decision_engine.process_query.return_value = (None, "বাংলাদেশের রাজধানী ঢাকা।")
        with patch(
            "src.agent_service.CommandProcessor.process_command",
            return_value="UNKNOWN_COMMAND",
        ):
            service.process_results("বাংলাদেশের রাজধানী কী?")

        service.decision_engine.process_query.assert_called_once_with("বাংলাদেশের রাজধানী কী?")
        service.speak.assert_called_once_with("বাংলাদেশের রাজধানী ঢাকা।", start_listening_after=True)

    def test_command_response_is_visible_in_the_ui(self):
        service = self._service(typing_mode=False)
        service._notify_state = Mock()
        response = "গুগলে python সার্চ করা হচ্ছে"
        with patch("src.agent_service.CommandProcessor.process_command", return_value=response):
            service.process_results("search python")

        service._notify_state.assert_any_call(response)
        self.assertEqual(service._notify_state.call_count, 2)
        service.speak.assert_called_once_with(response, start_listening_after=True)


class TestVoiceMateBridgeScope(unittest.TestCase):
    def test_bridge_rejects_removed_toolkit_actions(self):
        bridge = VoiceMateBridge(agent=None)
        bridge.send_command = Mock(return_value={"status": "ok"})

        for removed in ("website_builder", "ai_coder", "developer_canvas", "n8n_workflow", "api_gateway", "langgraph_brain"):
            result = bridge.run_toolkit_action(removed, "test")
            self.assertEqual(result["status"], "error", f"Expected error for removed toolkit: {removed}")
        bridge.send_command.assert_not_called()

    def test_bridge_maps_allowed_price_and_document_actions(self):
        bridge = VoiceMateBridge(agent=None)
        bridge.send_command = Mock(return_value={"status": "ok"})

        result = bridge.run_toolkit_action("product_price", "HP laptop")
        self.assertEqual(result["status"], "ok")
        bridge.send_command.assert_called_with("price of HP laptop")

        result_qa = bridge.run_toolkit_action("document_qa", r"D:\notes.pdf কী লেখা আছে?")
        self.assertEqual(result_qa["status"], "ok")
        bridge.send_command.assert_called_with(r"D:\notes.pdf কী লেখা আছে?")

    def test_bridge_reports_command_processing_errors(self):
        agent = Mock()
        agent.process_results.side_effect = RuntimeError("test failure")
        bridge = VoiceMateBridge(agent=agent)
        with patch("src.ui.web_window.threading.Thread") as thread:
            result = bridge.send_command("open chrome")
            thread.call_args.kwargs["target"]()

        self.assertEqual(result, {"status": "ok"})
        agent._notify_state.assert_called_once_with("কমান্ড চালাতে সমস্যা হয়েছে: test failure")


class TestProductPriceSearch(unittest.TestCase):
    def test_compares_only_matching_live_listing_prices(self):
        pages = {
            "Star Tech": """
              <div class="p-item">
                <a class="p-item-name" href="/hp-15s">HP 15s Laptop 8GB</a>
                <div class="p-item-price"><span class="price-new">55,000৳</span>
                  <span class="price-old">60,000৳</span></div>
              </div>
              <div class="p-item">
                <a class="p-item-name" href="/hp-case">HP laptop case</a>
                <div class="p-item-price"><span class="price-new">1,500৳</span></div>
              </div>
              <div class="p-item">
                <a class="p-item-name" href="/connector">UGREEN DC Connector for HP Laptop</a>
                <div class="p-item-price"><span class="price-new">400৳</span></div>
              </div>
            """,
            "UCC": """
              <div class="product-thumb">
                <a href="/hp-15s-laptop"><span class="product-name">HP 15s Laptop 8GB</span></a>
                <span class="price-normal">৳58,000.00</span>
              </div>
            """,
            "Global Brand": "<html><body>No matching products</body></html>",
        }

        def fake_fetcher(retailer, url):
            if retailer.name not in pages:
                raise urllib.error.URLError("test source unavailable")
            return pages[retailer.name]

        result = ProductPriceSearch.search("HP laptop", fetcher=fake_fetcher)

        self.assertTrue(result["success"])
        self.assertEqual(len(result["prices"]), 2)
        self.assertEqual(result["prices"][0].price_bdt, 55000)
        self.assertIn("2টি retailer source", result["message"])
        self.assertIn("যাচাইয়ের সময়", result["message"])
        self.assertEqual(result["prices"][0].retailer, "Star Tech")
        self.assertEqual(result["sources_without_matches"], ["Global Brand"])
        self.assertEqual(len(result["source_errors"]), 1)


class TestLocalDocumentAnswers(unittest.TestCase):
    @staticmethod
    def _write_docx(path: Path):
        document_xml = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
            <w:p><w:r><w:t>Photosynthesis is the process plants use to turn light into stored chemical energy.</w:t></w:r></w:p>
          </w:body>
        </w:document>"""
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", document_xml)

    def test_answers_from_local_docx_and_cites_the_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_docx(root / "science.docx")
            with patch("src.document_intelligence.document_answer_service.OllamaClient") as ollama:
                ollama.return_value.is_available.return_value = True
                ollama.return_value.answer_from_context.return_value = (
                    "Plants use light to store energy as chemical energy."
                )
                result = DocumentAnswerService.answer(
                    "answer from document: what is photosynthesis?",
                    roots=[root],
                )

        self.assertIn("Plants use light", result)
        self.assertIn("science.docx", result)

    def test_reports_local_evidence_when_models_are_unavailable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_docx(root / "science.docx")
            with patch("src.document_intelligence.document_answer_service.OllamaClient") as ollama, \
                 patch("src.document_intelligence.document_answer_service.GeminiClient") as gemini:
                ollama.return_value.is_available.return_value = False
                gemini.return_value.is_available.return_value = False
                result = DocumentAnswerService.answer(
                    "answer from document: what is photosynthesis?",
                    roots=[root],
                )

        self.assertIn("AI model দিয়ে উত্তর তৈরি করা যায়নি", result)
        self.assertIn("stored chemical energy", result)
        self.assertIn("science.docx", result)

    def test_direct_windows_file_path_routing_and_resolution(self):
        from src.command_processor import CommandProcessor
        from src.document_agent.document_task_runner import DocumentTaskRunner

        with tempfile.TemporaryDirectory() as temp_dir:
            doc_path = Path(temp_dir) / "My Lecture 01.docx"
            self._write_docx(doc_path)

            # 1. Bare path typed into chat -> Document Reader
            res_bare = CommandProcessor.process_command(str(doc_path))
            self.assertEqual(res_bare, f"ACTION_DOCUMENT_TASK|{doc_path}")
            self.assertEqual(DocumentTaskRunner.resolve_document_path(str(doc_path)), doc_path)

            # 2. Path + Question -> Document Q&A with extracted path & answer
            qa_cmd = f'"{doc_path}" থেকে what is photosynthesis উত্তর দাও'
            res_qa = CommandProcessor.process_command(qa_cmd)
            self.assertTrue(res_qa.startswith("ACTION_DOCUMENT_QA|"))
            with patch("src.document_intelligence.document_answer_service.OllamaClient") as ollama, \
                 patch("src.document_intelligence.document_answer_service.GeminiClient") as gemini:
                ollama.return_value.is_available.return_value = False
                gemini.return_value.is_available.return_value = False
                ans = DocumentAnswerService.answer(qa_cmd)
            self.assertIn("stored chemical energy", ans)
            self.assertIn("My Lecture 01.docx", ans)

            # 3. Nonexistent explicit drive path fails honestly instead of returning wrong DOCS_DIR file
            missing_path = str(Path(temp_dir) / "does_not_exist_12345.pdf")
            self.assertIsNone(DocumentTaskRunner.resolve_document_path(missing_path))


class TestChromeAndScrollFixes(unittest.TestCase):
    def test_chrome_open_selects_google_chrome_over_chrome_remote_desktop(self):
        from src.helpers.app_helper import AppHelper, AppInfo

        fake_apps = [
            AppInfo("Chrome", "chrome"),
            AppInfo("Chrome Remote Desktop", r"shell:AppsFolder\Chrome._crx_cmkncekebbplodngbpllndjkfo"),
            AppInfo("Google Chrome", r"shell:AppsFolder\Chrome"),
        ]
        launched = []

        def _fake_launch(cmd):
            launched.append(cmd)
            if cmd == "chrome":
                return False
            return True

        with patch.object(AppHelper, "get_all_installed_apps", return_value=fake_apps), \
             patch("src.helpers.app_helper.AppPreferenceHelper.is_app_allowed", return_value=True), \
             patch.object(AppHelper, "_launch_target", side_effect=_fake_launch):
            reply = AppHelper.open_app("chrome")

        self.assertEqual(reply, "Google Chrome ওপেন করা হচ্ছে")
        self.assertEqual(launched, [r"shell:AppsFolder\Chrome"])

        # Explicit Remote Desktop request still opens Chrome Remote Desktop
        launched.clear()
        with patch.object(AppHelper, "get_all_installed_apps", return_value=fake_apps), \
             patch("src.helpers.app_helper.AppPreferenceHelper.is_app_allowed", return_value=True), \
             patch.object(AppHelper, "_launch_target", side_effect=_fake_launch):
            reply_remote = AppHelper.open_app("chrome remote desktop")

        self.assertEqual(reply_remote, "chrome remote desktop ওপেন করা হচ্ছে")
        self.assertEqual(launched, [r"shell:AppsFolder\Chrome._crx_cmkncekebbplodngbpllndjkfo"])

    def test_scroll_parsing_routing_and_agent_execution(self):
        from src.agent_service import AgentService
        from src.command_processor import CommandProcessor
        from src.helpers.workflow_utils import parse_scroll_command
        from src.intelligence.fast_router import FastCommandRouter

        for phrase in ("scroll up", "schrool up", "upore jau", "aktu upore jau", "উপরে যাও", "একটু উপরে উঠো"):
            self.assertEqual(parse_scroll_command(phrase), "scroll_up", msg=phrase)
            fast_res = FastCommandRouter.match(phrase)
            self.assertIsNotNone(fast_res, msg=phrase)
            self.assertEqual(fast_res.action, "scroll_up")

        for phrase in ("scroll down", "scrol down", "niche jau", "aktu niche jau", "নিচে যাও", "একটু নিচে নামো"):
            self.assertEqual(parse_scroll_command(phrase), "scroll_down", msg=phrase)
            fast_res = FastCommandRouter.match(phrase)
            self.assertIsNotNone(fast_res, msg=phrase)
            self.assertEqual(fast_res.action, "scroll_down")

        # Must NOT misclassify price ranges or English phrasal verbs as scroll
        for non_scroll in ("what's up", "set up python", "write down notes", "৫০,০০০ টাকার নিচে ল্যাপটপ"):
            self.assertIsNone(parse_scroll_command(non_scroll), msg=non_scroll)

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
        service.decision_engine = None
        service.youtube_workflow = None
        service.workflow_hub = None
        service._notify_state = Mock()
        service.speak = Mock()
        service._get_workflow_hub().activate_channel_context("youtube", query="natok")

        with patch.object(DesktopAutomationHelper, "scroll_down") as mock_dn, \
             patch.object(DesktopAutomationHelper, "scroll_up") as mock_up:
            service.process_results("niche jau")
            mock_dn.assert_called_once()
            self.assertIn("youtube", mock_dn.call_args.kwargs.get("target_titles", []))
            self.assertEqual(service._get_workflow_hub().get_active_channel(), "youtube")

            service.process_results("aktu upore jau")
            mock_up.assert_called_once()
            self.assertEqual(CommandProcessor.process_command("niche jau"), "নিচে যাওয়া হচ্ছে")

    def test_win32_scroll_repositions_cursor_to_foreground_content_and_restores(self):
        import ctypes
        import ctypes.wintypes as wintypes

        set_pos_calls = []

        class _FakeUser32:
            def GetForegroundWindow(self):
                return 1001

            def GetWindowTextLengthW(self, hwnd):
                return len("Google Chrome")

            def GetWindowTextW(self, hwnd, buf, n):
                buf.value = "Google Chrome"

            def GetWindowRect(self, hwnd, rect_ptr):
                r = ctypes.cast(rect_ptr, ctypes.POINTER(wintypes.RECT)).contents
                r.left, r.top, r.right, r.bottom = 100, 100, 1100, 900
                return 1

            def GetCursorPos(self, pt_ptr):
                p = ctypes.cast(pt_ptr, ctypes.POINTER(wintypes.POINT)).contents
                p.x, p.y = 300, 130  # Resting on top tab bar (< top + 110)
                return 1

            def WindowFromPoint(self, pt):
                return 2002

            def GetAncestor(self, hwnd, flag):
                return 1001

            def SetCursorPos(self, x, y):
                set_pos_calls.append((x, y))
                return 1

            def SendInput(self, count, inputs, cb_size):
                return 1

        fake_user32 = _FakeUser32()
        with patch("src.helpers.desktop_automation_helper.ctypes.windll", create=True) as mock_windll:
            mock_windll.user32 = fake_user32
            ok = DesktopAutomationHelper._scroll_vertical(-4)

        self.assertTrue(ok)
        self.assertEqual(set_pos_calls, [(600, 500), (300, 130)])


class TestOptimizationAndFallbacks(unittest.TestCase):
    def test_playwright_missing_youtube_opens_chrome_without_failure_prefix(self):
        from src.intelligence.decision_engine import HybridDecisionEngine
        from src.playwright_agent.playwright_controller import PlaywrightController
        from src.playwright_agent.playwright_task_runner import PlaywrightTaskRunner

        with patch("src.playwright_agent.playwright_controller.importlib.util.find_spec", return_value=None), \
             patch("src.helpers.search_helper.SearchHelper.play_youtube_song", return_value=(
                 False,
                 "Kamariya",
                 "ভিডিওর পেজ খোলা হয়েছে, কিন্তু browser-only mode-এ playback যাচাই করা যায়নি।",
                 "https://www.youtube.com/watch?v=abcdefghijk",
             )):
            finished = []
            th = PlaywrightTaskRunner.run_task("Play Kamariya song", on_finish=finished.append)
            th.join(timeout=2)
            self.assertEqual(finished, ["ইউটিউবে 'Kamariya' ক্রোমে ওপেন করা হয়েছে।"])

            engine = HybridDecisionEngine()
            _, reply = engine.process_query("Play Kamariya song")
            self.assertEqual(reply, "ইউটিউবে 'Kamariya' ওপেন করা হয়েছে।")
            self.assertFalse(engine.context.is_media_playing)
            self.assertEqual(engine.context.active_app, "youtube")

    def test_gemini_network_backoff_and_app_cache_ttl(self):
        import urllib.error
        from src.helpers.app_helper import AppHelper
        from src.intelligence.gemini_client import GeminiClient

        self.assertGreaterEqual(AppHelper._CACHE_TTL, 1800.0)

        client = GeminiClient(api_key="dummy-test-key")
        GeminiClient._net_backoff_until = 0.0
        with patch.object(client, "_call_rest", side_effect=urllib.error.URLError("offline")) as mock_rest:
            self.assertIsNone(client.generate_text("hello"))
            self.assertEqual(mock_rest.call_count, 1)
            # Subsequent call during backoff skips network immediately without hanging
            self.assertIsNone(client.generate_text("hello again"))
            self.assertEqual(mock_rest.call_count, 1)
        GeminiClient._net_backoff_until = 0.0

    def test_lazy_intelligence_init_avoids_circular_import(self):
        import subprocess
        import sys
        res = subprocess.run(
            [sys.executable, "-c", "from src.helpers.interactive_workflows import FeatureWorkflowHub; assert FeatureWorkflowHub"],
            capture_output=True, text=True, timeout=15
        )
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
