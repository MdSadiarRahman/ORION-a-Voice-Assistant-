import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.agent_service import AgentService
from src.command_processor import CommandProcessor
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.dynamic_workspace_workflow import (
    DynamicNavigationHelper,
    DynamicWorkspaceWorkflow,
)
from src.helpers.interactive_workflows import FeatureWorkflowHub
from src.helpers.workflow_utils import (
    is_standalone_command_barge_in,
    parse_scroll_command,
)
from src.intelligence.context_manager import ContextManager
from src.intelligence.decision_engine import HybridDecisionEngine
from src.intelligence.intent_router import IntentRouter
from src.intelligence.tool_registry import ToolRegistry


def _make_agent_service() -> AgentService:
    svc = AgentService.__new__(AgentService)
    svc.is_running = False
    svc.is_listening = False
    svc.is_speaking = False
    svc.is_typing_mode = False
    svc.is_waiting_for_search = False
    svc.search_target = ""
    svc._recent_spoken_phrases = []
    svc._last_tts_end_time = 0.0
    svc.on_state_change = None
    svc.tts = None
    svc.decision_engine = None
    svc.youtube_workflow = None
    svc.workflow_hub = None
    svc._notify_state = Mock()
    svc.speak = Mock()
    return svc


class TestDynamicWorkspaceAndNavigation(unittest.TestCase):
    """End-to-end tests for dynamic PC/Explorer, cross-browser, multi-platform, title, and page navigation."""

    def test_page_up_down_top_bottom_parsing_and_execution(self):
        cases = {
            "page down": "page_down",
            "পেজ ডাউন": "page_down",
            "pgdn": "page_down",
            "এক পেজ নিচে যাও": "page_down",
            "page up": "page_up",
            "পেজ আপ": "page_up",
            "pgup": "page_up",
            "এক পেজ উপরে যাও": "page_up",
            "go to top": "go_top",
            "একদম উপরে যাও": "go_top",
            "পেজের শুরুতে যাও": "go_top",
            "go to bottom": "go_bottom",
            "একদম নিচে যাও": "go_bottom",
            "পেজের শেষে যাও": "go_bottom",
        }
        for phrase, expected in cases.items():
            self.assertEqual(parse_scroll_command(phrase), expected, msg=phrase)

        # Collisions remain None
        self.assertIsNone(parse_scroll_command("উপরে ফোল্ডারে যাও"))
        self.assertIsNone(parse_scroll_command("৫০০০০ টাকার নিচে ফোন"))
        self.assertIsNone(parse_scroll_command("what's up"))

        with patch.object(DesktopAutomationHelper, "page_down") as mock_pd, \
             patch.object(DesktopAutomationHelper, "page_up") as mock_pu, \
             patch.object(DesktopAutomationHelper, "go_top") as mock_top, \
             patch.object(DesktopAutomationHelper, "go_bottom") as mock_bot:
            self.assertEqual(CommandProcessor.process_command("page down"), "এক পেজ নিচে যাওয়া হচ্ছে")
            mock_pd.assert_called_once()
            self.assertEqual(CommandProcessor.process_command("পেজ আপ"), "এক পেজ উপরে যাওয়া হচ্ছে")
            mock_pu.assert_called_once()
            self.assertEqual(CommandProcessor.process_command("go to top"), "পেজের একদম শুরুতে যাওয়া হয়েছে")
            mock_top.assert_called_once()
            self.assertEqual(CommandProcessor.process_command("একদম নিচে যাও"), "পেজের একদম শেষে যাওয়া হয়েছে")
            mock_bot.assert_called_once()

        svc = _make_agent_service()
        hub = svc._get_workflow_hub()
        hub.workspace.state.active = True
        hub.workspace.state.mode = "explorer"
        hub.workspace.state.current_dir = r"D:\Projects"
        with patch.object(DesktopAutomationHelper, "page_down") as mock_pd:
            svc.process_results("page down")
            mock_pd.assert_called_once()
            targets = mock_pd.call_args.kwargs.get("target_titles", [])
            self.assertIn("projects", targets)
            self.assertIn("file explorer", targets)

    def test_local_pc_drive_special_folder_and_explorer_hierarchy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            proj = root / "AI_Projects"
            sub = proj / "Models"
            sub.mkdir(parents=True)
            note = proj / "study_notes.pdf"
            note.write_text("dummy", encoding="utf-8")

            wf = DynamicWorkspaceWorkflow()

            # 1. This PC
            fake_drives = [{"index": "1", "title": "C: ড্রাইভ (C:\\)", "path": "C:\\", "is_dir": True, "type": "ড্রাইভ"}]
            with patch.object(DynamicNavigationHelper, "open_this_pc", return_value=(True, fake_drives)) as mock_pc:
                res = wf.execute_command("this pc dhuko", is_active=False)
                self.assertTrue(res and res["handled"] and res["success"])
                self.assertEqual(res["action"], "open_this_pc")
                self.assertEqual(wf.state.mode, "explorer")
                self.assertEqual(wf.state.current_dir, "THIS_PC")
                mock_pc.assert_called_once()

            # 2. Special folder ("downloads e dhuko")
            with patch.object(DynamicNavigationHelper, "resolve_special_folder", return_value=root), \
                 patch.object(DynamicNavigationHelper, "open_path_in_explorer", return_value=True) as mock_exp:
                res = wf.execute_command("downloads e dhuko", is_active=True)
                self.assertTrue(res["handled"] and res["success"])
                self.assertEqual(res["action"], "open_special_folder")
                self.assertEqual(wf.state.current_dir, str(root))
                mock_exp.assert_called_with(root)

            # 3. Enter child folder by name
            with patch.object(DynamicNavigationHelper, "open_path_in_explorer", return_value=True) as mock_exp:
                res = wf.execute_command("AI_Projects folder e dhuko", is_active=True)
                self.assertTrue(res["handled"] and res["success"])
                self.assertEqual(res["action"], "open_local_entry")
                self.assertEqual(wf.state.current_dir, str(proj))
                self.assertEqual(len(wf.state.last_items), 2)  # Models (dir) + study_notes.pdf (file)

            # 4. List files & ordinal open ("প্রথমটা খোলো" -> Models dir since dirs sort first)
            res_list = wf.execute_command("কি কি ফাইল আছে", is_active=True)
            self.assertEqual(res_list["action"], "list_dir")
            self.assertIn("Models", res_list["reply"])

            with patch.object(DynamicNavigationHelper, "open_path_in_explorer", return_value=True):
                res_ord = wf.execute_command("প্রথমটা খোলো", is_active=True)
                self.assertEqual(res_ord["action"], "open_ordinal_item")
                self.assertEqual(wf.state.current_dir, str(sub))

            # 5. Parent folder ("parent folder") returns to proj
            with patch.object(DynamicNavigationHelper, "open_path_in_explorer", return_value=True):
                res_up = wf.execute_command("parent folder", is_active=True)
                self.assertEqual(res_up["action"], "explorer_parent")
                self.assertEqual(wf.state.current_dir, str(proj))

            # 6. Open file by name inside active folder
            with patch.object(DynamicNavigationHelper, "open_path_in_explorer", return_value=True) as mock_open:
                res_file = wf.execute_command("study_notes.pdf file khulo", is_active=True)
                self.assertTrue(res_file["handled"] and res_file["success"])
                mock_open.assert_called_with(note)

    def test_drive_command_vs_explicit_document_qa_path(self):
        wf = DynamicWorkspaceWorkflow()
        with patch.object(Path, "exists", return_value=True), \
             patch.object(DynamicNavigationHelper, "list_directory_items", return_value=[]), \
             patch.object(DynamicNavigationHelper, "open_path_in_explorer", return_value=True) as mock_exp:
            res = wf.execute_command("d drive e dhuko", is_active=False)
            self.assertTrue(res["handled"] and res["success"])
            self.assertEqual(res["action"], "open_drive")
            mock_exp.assert_called_once()

        # Deep explicit path for Document QA must NOT be hijacked as open_drive
        qa_cmd = r"D:\folder\notes.pdf থেকে প্রশ্ন উত্তর দাও"
        self.assertIsNone(DynamicWorkspaceWorkflow.parse_command(qa_cmd, is_active=False))
        cp_res = CommandProcessor.process_command(qa_cmd)
        self.assertTrue(cp_res.startswith("ACTION_DOCUMENT_QA|"))

    def test_cross_platform_multi_browser_and_stateful_followup(self):
        hub = FeatureWorkflowHub()

        # 1. "daraz khulo" -> asks query -> follow-up searches Daraz
        with patch.object(DynamicNavigationHelper, "open_url_in_browser", return_value=True) as mock_open:
            r1 = hub.execute_command("daraz khulo", allow_stateless=True)
            self.assertTrue(r1["handled"] and r1["awaiting_input"])
            self.assertEqual(r1["channel"], "workspace")
            self.assertEqual(hub.get_active_channel(), "workspace")
            mock_open.assert_called_with("https://www.daraz.com.bd", browser="chrome")

            r2 = hub.execute_command("wireless mouse", allow_stateless=False)
            self.assertTrue(r2["handled"])
            self.assertIn("daraz.com.bd/catalog/?q=wireless+mouse", mock_open.call_args[0][0])

        # 2. Direct platform searches
        with patch.object(DynamicNavigationHelper, "open_url_in_browser", return_value=True) as mock_open:
            r_gh = hub.execute_command("github e voicemate search koro", allow_stateless=True)
            self.assertEqual(r_gh["action"], "platform_search")
            self.assertIn("github.com/search?q=voicemate", mock_open.call_args[0][0])

            r_wiki = hub.execute_command("wikipedia te dhaka search koro", allow_stateless=True)
            self.assertEqual(r_wiki["action"], "platform_search")
            self.assertIn("wikipedia.org/wiki/Special:Search?search=dhaka", mock_open.call_args[0][0])

        # 3. Non-Chrome browsers (Edge / Firefox)
        with patch.object(DynamicNavigationHelper, "open_url_in_browser", return_value=True) as mock_open:
            r_edge = hub.execute_command("edge khulo", allow_stateless=True)
            self.assertTrue(r_edge["handled"])
            self.assertEqual(hub.workspace.state.active_browser, "edge")
            mock_open.assert_called_with("https://www.google.com", browser="edge")

            r_q = hub.execute_command("python tutorial", allow_stateless=False)
            self.assertTrue(r_q["handled"])
            self.assertIn("google.com/search?q=python+tutorial", mock_open.call_args[0][0])
            self.assertEqual(mock_open.call_args.kwargs.get("browser"), "edge")

            r_ff = hub.execute_command("firefox e deep learning search koro", allow_stateless=True)
            self.assertEqual(r_ff["action"], "browser_web_search")
            self.assertEqual(mock_open.call_args.kwargs.get("browser"), "firefox")

    def test_universal_search_bar_address_bar_tabs_zoom_and_find(self):
        hub = FeatureWorkflowHub()
        with patch.object(DesktopAutomationHelper, "browser_page_action", return_value=True) as mock_bpa:
            r_sb = hub.execute_command("search bar e mechanical keyboard lekho", allow_stateless=True)
            self.assertEqual(r_sb["action"], "universal_search_bar")
            mock_bpa.assert_called_with(
                "type_search_bar",
                find_text="mechanical keyboard",
                browser_titles=["google chrome", "chrome"],
                submit=True,
            )

            hub.execute_command("search bar muche felo", allow_stateless=True)
            mock_bpa.assert_called_with("clear_search_bar", browser_titles=["google chrome", "chrome"])

            hub.execute_command("address bar e github.com lekho", allow_stateless=True)
            mock_bpa.assert_called_with(
                "navigate_url",
                find_text="github.com",
                browser_titles=["google chrome", "chrome"],
                submit=True,
            )

            for cmd, ctrl in (
                ("new tab", "new_tab"),
                ("close tab", "close_tab"),
                ("next tab", "next_tab"),
                ("previous tab", "prev_tab"),
                ("zoom in", "zoom_in"),
                ("zoom out", "zoom_out"),
                ("zoom reset", "zoom_reset"),
            ):
                r_ctrl = hub.execute_command(cmd, allow_stateless=True)
                self.assertEqual(r_ctrl["action"], "browser_control")
                mock_bpa.assert_called_with(ctrl, browser_titles=["google chrome", "chrome"])

            r_find = hub.execute_command("find in page pricing", allow_stateless=True)
            self.assertEqual(r_find["action"], "find_in_page")
            mock_bpa.assert_called_with(
                "find_in_page",
                find_text="pricing",
                browser_titles=["google chrome", "chrome"],
                submit=True,
            )

    def test_title_based_window_switching_and_channel_coexistence(self):
        hub = FeatureWorkflowHub()

        # 1. List open windows
        with patch.object(
            DesktopAutomationHelper,
            "list_open_windows",
            return_value=[(1, "Visual Studio Code"), (2, "Google Chrome - GitHub")],
        ):
            r_list = hub.execute_command("kon kon window khola ache", allow_stateless=True)
            self.assertEqual(r_list["action"], "list_windows")
            self.assertIn("Visual Studio Code", r_list["reply"])

        # 2. Title-based window activation & "youtube tab e jao" must not trigger open_chrome_youtube
        with patch.object(DesktopAutomationHelper, "focus_matching_window", return_value="Visual Studio Code") as mock_focus:
            r_title = hub.execute_command("title onujai vscode open koro", allow_stateless=True)
            self.assertEqual(r_title["action"], "open_by_title")
            self.assertTrue(r_title["success"])
            mock_focus.assert_called_once()

        with patch.object(DesktopAutomationHelper, "focus_matching_window", return_value="YouTube - Google Chrome") as mock_focus:
            r_tab = hub.execute_command("youtube tab e jao", allow_stateless=True)
            self.assertEqual(r_tab["channel"], "workspace")
            self.assertEqual(r_tab["action"], "switch_window")
            mock_focus.assert_called_with("youtube")

        # 3. Preserve Chrome Daraz Google Search compatibility!
        self.assertIsNone(DynamicWorkspaceWorkflow.parse_command("chrome daraz search koro", is_active=False))
        with patch("src.helpers.search_helper.SearchHelper.search_in_google", return_value="ok") as mock_gg:
            cp_out = CommandProcessor.process_command("chrome daraz search koro")
            mock_gg.assert_called_once_with("daraz")
            self.assertIn("daraz", cp_out)

        # 4. Preserve active YouTube "টাইটেল অনুযায়ী প্লে"
        hub.activate_channel_context(
            "youtube",
            query="python",
            results=[{"index": "1", "title": "Python Full Course", "url": "https://www.youtube.com/watch?v=abc"}],
        )
        with patch("src.helpers.search_helper.SearchHelper.open_youtube_in_chrome", return_value=True):
            yt_res = hub.execute_command("টাইটেল অনুযায়ী Python Full Course প্লে করো", allow_stateless=False)
            self.assertEqual(yt_res["channel"], "youtube")
            self.assertEqual(yt_res["action"], "play_by_selection")

        # 5. While Google is active, "daraz e headphones search koro" switches cleanly to workspace
        hub.activate_channel_context("google", query="news")
        with patch.object(DynamicNavigationHelper, "open_url_in_browser", return_value=True):
            sw_res = hub.execute_command("daraz e headphones search koro", allow_stateless=False)
            self.assertEqual(sw_res["channel"], "workspace")
            self.assertEqual(sw_res["action"], "platform_search")

    def test_barge_in_command_detection_and_decision_engine_integration(self):
        for cmd in ("this pc dhuko", "d drive e dhuko", "downloads folder e dhuko", "daraz khulo", "edge open koro", "page down"):
            self.assertTrue(is_standalone_command_barge_in(cmd), msg=cmd)
            self.assertTrue(CommandProcessor.is_a_command(cmd), msg=cmd)

        # AgentService integration: "this pc dhuko" -> "page down"
        svc = _make_agent_service()
        with patch.object(DynamicNavigationHelper, "open_this_pc", return_value=(True, [])), \
             patch.object(DesktopAutomationHelper, "page_down") as mock_pd:
            svc.process_results("this pc dhuko")
            self.assertEqual(svc._get_workflow_hub().get_active_channel(), "workspace")
            svc.process_results("page down")
            mock_pd.assert_called_once()

        # HybridDecisionEngine Step 0b & Step 10 navigation
        engine = HybridDecisionEngine.__new__(HybridDecisionEngine)
        engine.context = ContextManager()
        engine.intent_router = IntentRouter()
        engine.tool_registry = ToolRegistry()
        engine.workflow_hub = FeatureWorkflowHub()
        engine.youtube_workflow = engine.workflow_hub.youtube
        engine.gemini = Mock()
        engine.ollama = Mock()

        with patch.object(DynamicNavigationHelper, "open_url_in_browser", return_value=True):
            ir, reply = engine.process_query("edge e github search koro")
            self.assertEqual(engine.workflow_hub.get_active_channel(), "workspace")
            self.assertEqual(engine.context.active_app, "edge")
            self.assertEqual(reply, "Microsoft Edge-এ 'github' সার্চ করা হচ্ছে।")

        with patch.object(DesktopAutomationHelper, "page_up") as mock_pu:
            _, nav_reply = engine.process_query("page up")
            self.assertEqual(nav_reply, "এক পেজ উপরে যাওয়া হচ্ছে")
            mock_pu.assert_called_once()


if __name__ == "__main__":
    unittest.main()
