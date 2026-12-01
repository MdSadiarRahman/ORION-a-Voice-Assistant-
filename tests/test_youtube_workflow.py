"""Unit tests for the interactive Chrome YouTube workflow."""

import json
import sys
import unittest
from unittest.mock import Mock, call, patch

from src.agent_service import AgentService
from src.command_processor import CommandProcessor
from src.helpers.desktop_automation_helper import DesktopAutomationHelper
from src.helpers.search_helper import SearchHelper
from src.helpers.youtube_workflow import YouTubeWorkflowManager
from src.intelligence.decision_engine import HybridDecisionEngine


SAMPLE_VIDEOS = [
    {
        "index": "1",
        "video_id": "vid11111111",
        "title": "Coke Studio Bangla | Murir Tin",
        "channel": "Coke Studio Bangla",
        "duration": "4:20",
        "url": "https://www.youtube.com/watch?v=vid11111111&autoplay=1",
    },
    {
        "index": "2",
        "video_id": "vid22222222",
        "title": "Coke Studio Bangla | Lilabali",
        "channel": "Coke Studio Bangla",
        "duration": "5:10",
        "url": "https://www.youtube.com/watch?v=vid22222222&autoplay=1",
    },
    {
        "index": "3",
        "video_id": "vid33333333",
        "title": "Python Full Course for Beginners in Bangla",
        "channel": "Learn With Sumon",
        "duration": "32:00",
        "url": "https://www.youtube.com/watch?v=vid33333333&autoplay=1",
    },
]


class TestYouTubeResultParsingAndSelection(unittest.TestCase):
    def test_extract_videos_from_yt_initial_data(self):
        payload = {
            "contents": {
                "twoColumnSearchResultsRenderer": {
                    "primaryContents": {
                        "sectionListRenderer": {
                            "contents": [
                                {
                                    "itemSectionRenderer": {
                                        "contents": [
                                            {
                                                "videoRenderer": {
                                                    "videoId": "abc12345678",
                                                    "title": {"runs": [{"text": "First Video Title"}]},
                                                    "longBylineText": {"runs": [{"text": "Channel One"}]},
                                                    "lengthText": {"simpleText": "3:45"},
                                                }
                                            },
                                            {
                                                "videoRenderer": {
                                                    "videoId": "xyz98765432",
                                                    "title": {"runs": [{"text": "Second Video Title"}]},
                                                    "longBylineText": {"runs": [{"text": "Channel Two"}]},
                                                    "lengthText": {"simpleText": "8:12"},
                                                }
                                            },
                                        ]
                                    }
                                }
                            ]
                        }
                    }
                }
            }
        }
        html = f"<script>var ytInitialData = {json.dumps(payload)};</script>"
        results = SearchHelper._extract_youtube_videos_from_html(html, limit=5)

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["title"], "First Video Title")
        self.assertEqual(results[0]["channel"], "Channel One")
        self.assertEqual(results[1]["video_id"], "xyz98765432")
        self.assertIn("watch?v=xyz98765432", results[1]["url"])

    def test_select_video_by_ordinal_and_title(self):
        picked_ord = SearchHelper.select_youtube_video(SAMPLE_VIDEOS, "২ নম্বর ভিডিওটা প্লে করো")
        self.assertIsNotNone(picked_ord)
        self.assertEqual(picked_ord["video_id"], "vid22222222")

        picked_title = SearchHelper.select_youtube_video(
            SAMPLE_VIDEOS, "টাইটেল অনুযায়ী Lilabali প্লে করো"
        )
        self.assertIsNotNone(picked_title)
        self.assertEqual(picked_title["video_id"], "vid22222222")

        picked_python = SearchHelper.select_youtube_video(
            SAMPLE_VIDEOS, "Python Beginners Bangla টাইটেলের ভিডিও প্লে করো"
        )
        self.assertIsNotNone(picked_python)
        self.assertEqual(picked_python["video_id"], "vid33333333")


class TestChromeYouTubeDesktopShortcuts(unittest.TestCase):
    def test_search_bar_type_and_clear_sequence(self):
        with patch.object(DesktopAutomationHelper, "focus_window_by_title", return_value=True), \
             patch.object(DesktopAutomationHelper, "_send_vk_tap") as mock_tap, \
             patch.object(DesktopAutomationHelper, "clear_all_text", return_value=True) as mock_clear, \
             patch.object(DesktopAutomationHelper, "append_text", return_value=True) as mock_append, \
             patch.object(DesktopAutomationHelper, "click_send", return_value=True) as mock_enter:
            ok_type = DesktopAutomationHelper.type_in_youtube_search_bar(
                "bangla natok", clear_first=True, submit=True
            )
            self.assertTrue(ok_type)
            self.assertGreaterEqual(mock_tap.call_count, 2)
            mock_clear.assert_called_once()
            mock_append.assert_called_once_with("bangla natok")
            mock_enter.assert_called_once()

            mock_clear.reset_mock()
            ok_clear = DesktopAutomationHelper.clear_youtube_search_bar()
            self.assertTrue(ok_clear)
            mock_clear.assert_called_once()

    def test_youtube_player_shortcuts(self):
        with patch.object(DesktopAutomationHelper, "focus_window_by_title", return_value=True), \
             patch.object(DesktopAutomationHelper, "_send_vk_tap") as mock_tap:
            self.assertTrue(DesktopAutomationHelper.youtube_player_shortcut("fullscreen"))
            self.assertTrue(DesktopAutomationHelper.youtube_player_shortcut("seek_forward"))
            mock_tap.assert_has_calls([call(ord("F")), call(ord("L"))])


class TestInteractiveYouTubeWorkflowRouting(unittest.TestCase):
    def _make_agent_service(self) -> AgentService:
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
        service.youtube_workflow = YouTubeWorkflowManager()
        service._is_echo_of_assistant = lambda _text: False
        service._notify_state = Mock()
        service.speak = Mock()
        return service

    def test_command_processor_preserves_existing_routes(self):
        with patch("webbrowser.open", return_value=True):
            self.assertEqual(CommandProcessor.process_command("টাইপ করা শুরু করো"), "ACTION_START_TYPING")
            self.assertTrue(
                CommandProcessor.process_command("ব্রাউজারে গিয়ে ঢাকা বিশ্ববিদ্যালয়ের ওয়েবসাইট দেখো").startswith(
                    "ACTION_BROWSER_TASK|"
                )
            )
            self.assertTrue(
                CommandProcessor.process_command("ইউটিউবে রবীন্দ্রসংগীত প্লে করো").startswith(
                    "ACTION_PLAYWRIGHT_TASK|"
                )
            )
            self.assertEqual(
                CommandProcessor.process_command("ইউটিউবে গান সার্চ করো"),
                "ইউটিউবে গান সার্চ করা হচ্ছে",
            )
            self.assertEqual(
                CommandProcessor.process_command("ইউটিউব"),
                "PROMPT_SEARCH|youtube|ইউটিউবে কি দেখতে চান?",
            )

    def test_command_processor_routes_chrome_youtube_workflow_cleanly(self):
        for cmd in (
            "chrome এ youtube এ নিয়ে যাও",
            "ক্রোমে ইউটিউব খোলো",
            "youtube এর search bar এ bangla natok লেখো",
            "ইউটিউবের সার্চ বার মুছে ফেলো",
            "টাইটেল অনুযায়ী Lilabali প্লে করো",
        ):
            res = CommandProcessor.process_command(cmd)
            self.assertTrue(res.startswith("ACTION_YOUTUBE_WORKFLOW|"), f"Unexpected route for {cmd}: {res}")

    def test_end_to_end_multi_turn_chrome_youtube_workflow(self):
        service = self._make_agent_service()

        with patch("webbrowser.open", return_value=True) as mock_web, \
             patch.object(DesktopAutomationHelper, "type_in_youtube_search_bar", return_value=True) as mock_type, \
             patch.object(DesktopAutomationHelper, "clear_youtube_search_bar", return_value=True) as mock_clear, \
             patch.object(DesktopAutomationHelper, "youtube_player_shortcut", return_value=True) as mock_shortcut, \
             patch.object(SearchHelper, "search_youtube_videos", return_value=list(SAMPLE_VIDEOS)):

            # 1. Enter Chrome YouTube
            service.process_results("chrome এ youtube এ নিয়ে যাও")
            self.assertTrue(service.youtube_workflow.is_active)
            mock_web.assert_any_call("https://www.youtube.com")

            # 2. Type & search in YouTube search bar
            service.process_results("youtube এর search bar এ coke studio লেখো")
            mock_type.assert_called_once_with("coke studio", clear_first=True, submit=True)
            self.assertEqual(service.youtube_workflow.state.last_query, "coke studio")
            self.assertEqual(len(service.youtube_workflow.state.last_results), 3)

            # 3. Clear search bar without typing mode
            service.process_results("সার্চ বার মুছে ফেলো")
            mock_clear.assert_called_once()
            self.assertEqual(service.youtube_workflow.state.last_search_bar_text, "")

            # 4. Replace search text and search again
            mock_type.reset_mock()
            service.process_results("এটা মুছে python tutorial লেখো")
            mock_type.assert_called_once_with("python tutorial", clear_first=True, submit=True)

            # 5. Play video matching requested title
            service.process_results("টাইটেল অনুযায়ী Lilabali প্লে করো")
            self.assertEqual(
                service.youtube_workflow.state.current_video["video_id"],
                "vid22222222",
            )
            mock_web.assert_any_call("https://www.youtube.com/watch?v=vid22222222&autoplay=1")

            # 6. Play video by Bengali ordinal number
            service.process_results("৩ নম্বর ভিডিওটা প্লে করো")
            self.assertEqual(
                service.youtube_workflow.state.current_video["video_id"],
                "vid33333333",
            )
            mock_web.assert_any_call("https://www.youtube.com/watch?v=vid33333333&autoplay=1")

            # 7. Player shortcuts while active
            service.process_results("ফুলস্ক্রিন করো")
            service.process_results("১০ সেকেন্ড আগে যাও")
            mock_shortcut.assert_has_calls([call("fullscreen"), call("seek_forward")])

            # 8. Unrelated non-YouTube command must NOT be hijacked
            service.process_results("সময় কত")
            self.assertIn("এখন সময় হলো", service._notify_state.call_args.args[0])

            # 9. Exit workflow
            service.process_results("ইউটিউব থেকে বের হও")
            self.assertFalse(service.youtube_workflow.is_active)

    def test_hybrid_decision_engine_supports_youtube_search_bar_workflow(self):
        engine = HybridDecisionEngine()
        with patch.object(SearchHelper, "open_website", return_value="ওপেন করা হয়েছে"), \
             patch("webbrowser.open", return_value=True), \
             patch.object(DesktopAutomationHelper, "type_in_youtube_search_bar", return_value=True), \
             patch.object(DesktopAutomationHelper, "clear_youtube_search_bar", return_value=True), \
             patch.object(SearchHelper, "search_youtube_videos", return_value=list(SAMPLE_VIDEOS)):

            res1, _ = engine.process_query("Open YouTube")
            self.assertEqual(engine.context.active_app, "youtube")
            self.assertEqual(res1.action, "open_app")

            res2, reply2 = engine.process_query("youtube এর search bar এ coke studio লেখো")
            self.assertEqual(res2.action, "youtube_search_bar_type")
            self.assertIn("Lilabali", reply2)

            res3, _ = engine.process_query("মুছে ফেলো")
            self.assertEqual(res3.action, "youtube_clear_search")

            res4, reply4 = engine.process_query("২ নম্বর ভিডিওটা প্লে করো")
            self.assertEqual(res4.action, "youtube_play_by_selection")
            self.assertIn("Lilabali", reply4)

    def test_chrome_daraz_search_then_youtube_khulo_asks_and_searches_cleanly(self):
        service = self._make_agent_service()

        with patch("webbrowser.open", return_value=True) as mock_web, \
             patch.object(SearchHelper, "search_in_google", wraps=SearchHelper.search_in_google) as mock_gg, \
             patch.object(SearchHelper, "search_in_youtube", wraps=SearchHelper.search_in_youtube) as mock_yt, \
             patch.object(SearchHelper, "search_youtube_videos", return_value=list(SAMPLE_VIDEOS)), \
             patch("src.helpers.app_helper.AppHelper.open_app", return_value="notepad ওপেন করা হচ্ছে"):

            # 1. Chrome Daraz search first
            service.process_results("chrome daraz search koro")
            mock_gg.assert_called_once_with("daraz")
            self.assertEqual(service.workflow_hub.get_active_channel(), "google")

            # 2. Switch to YouTube with Banglish "youtube khulo" -> must NOT search "daraz" or "khulo"
            mock_yt.reset_mock()
            service.process_results("youtube khulo")
            mock_yt.assert_not_called()
            mock_web.assert_any_call("https://www.youtube.com")
            self.assertEqual(service.workflow_hub.get_active_channel(), "youtube")
            self.assertFalse(service.workflow_hub.google.is_active)
            self.assertTrue(service.youtube_workflow.state.awaiting_query)
            spoken_prompt = service.speak.call_args.args[0]
            self.assertIn("কী সার্চ করতে চান", spoken_prompt)

            # 3. User answers plainly what to search -> searches ONLY new query in YouTube & clears prompt wait
            service.process_results("coke studio bangla")
            mock_yt.assert_called_once_with("coke studio bangla")
            self.assertEqual(service.youtube_workflow.state.last_query, "coke studio bangla")
            self.assertFalse(service.youtube_workflow.state.awaiting_query)

            # 4. Subsequent command runs independently without being stuck on YouTube
            service.process_results("নোটপ্যাড ওপেন করো")
            self.assertIn("notepad", service.speak.call_args.args[0].lower())
            self.assertIsNone(service.workflow_hub.get_active_channel())

    def test_youtube_open_variants_cancel_and_waiting_search_escape(self):
        service = self._make_agent_service()

        with patch("webbrowser.open", return_value=True), \
             patch.object(SearchHelper, "search_in_google") as mock_gg, \
             patch.object(SearchHelper, "search_in_youtube") as mock_yt, \
             patch.object(SearchHelper, "search_youtube_videos", return_value=list(SAMPLE_VIDEOS)):

            # Prompt waiting on Google -> "youtub khulo" escapes old search wait cleanly
            service.process_results("গুগল")
            self.assertTrue(service.is_waiting_for_search)
            service.process_results("youtub khulo")
            self.assertFalse(service.is_waiting_for_search)
            mock_gg.assert_not_called()
            mock_yt.assert_not_called()
            self.assertTrue(service.youtube_workflow.state.awaiting_query)

            # Cancelling awaiting prompt clears waiting flag cleanly
            service.process_results("থাক লাগবে না")
            self.assertFalse(service.youtube_workflow.state.awaiting_query)

            # "youtube open" -> barge-in with time query escapes without searching "সময় কত" on YouTube
            service.process_results("youtube open")
            self.assertTrue(service.youtube_workflow.state.awaiting_query)
            service.process_results("সময় কত")
            mock_yt.assert_not_called()
            self.assertFalse(service.youtube_workflow.state.awaiting_query)
            self.assertIn("এখন সময় হলো", service.speak.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
