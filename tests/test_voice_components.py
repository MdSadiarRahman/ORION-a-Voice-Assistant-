"""
VoiceMate Laptop Agent - Voice, DSP Noise Suppression & STT Unit Tests.
Verifies TTS, StreamingBandpassVAD, STFT SpeechEnhancer, pre-roll capture,
bilingual confidence arbitration, ASR normalization, and UI settings integration.
"""
import unittest
from unittest.mock import Mock

import numpy as np
import speech_recognition as sr

from src.helpers.audio_noise_processor import (
    SpeechEnhancer,
    StreamingBandpassVAD,
    get_noise_profile,
    normalize_asr_transcript,
    resample_audio_int16,
)
from src.helpers.tts_helper import TtsHelper
from src.helpers.voice_recognizer_helper import SoundDeviceMicrophone, VoiceRecognizerHelper
from src.ui.web_window import VoiceMateBridge


class TestVoiceComponents(unittest.TestCase):
    def test_tts_helper_init(self):
        tts = TtsHelper()
        self.assertIsNotNone(tts)
        self.assertFalse(tts.is_speaking)

    def test_tts_bengali_detection(self):
        tts = TtsHelper()
        self.assertTrue(tts._is_bengali("ভয়েস মেট প্রস্তুত"))
        self.assertFalse(tts._is_bengali("Hello world 123"))

    def test_voice_recognizer_init(self):
        errors = []
        results = []
        rec = VoiceRecognizerHelper(
            on_result=lambda r: results.append(r),
            on_error=lambda e: errors.append(e),
            language="bn-BD",
            noise_mode="noisy",
        )
        self.assertIsNotNone(rec)
        self.assertEqual(rec.language, "bn-BD")
        self.assertEqual(rec.noise_mode, "noisy")
        self.assertTrue(rec.bilingual_auto)
        self.assertFalse(rec.is_listening)

    def test_sounddevice_mic_init_and_mode_switch(self):
        sd_mic = SoundDeviceMicrophone(sample_rate=16000)
        self.assertIsNotNone(sd_mic)
        self.assertEqual(sd_mic.sample_rate, 16000)
        self.assertAlmostEqual(sd_mic.chunk_duration, 0.03)
        self.assertEqual(sd_mic.set_noise_mode("very_noisy"), "aggressive")
        self.assertEqual(get_noise_profile("balanced").name, "auto")

    def test_vad_rejects_low_frequency_fan_hum_and_detects_voice_band_speech(self):
        sr_hz = 16000
        frame_len = int(sr_hz * 0.03)  # 480 samples (30 ms)
        vad = StreamingBandpassVAD(sample_rate=sr_hz, mode="noisy")

        t = np.arange(frame_len, dtype=np.float32) / sr_hz
        # Strong 60 Hz fan rumble + DC offset (~3500 amplitude) -> must NOT trigger speech!
        fan_hum = (1800.0 + 3500.0 * np.sin(2.0 * np.pi * 60.0 * t)).astype(np.int16)
        for _ in range(15):
            vad.calibrate_frame(fan_hum)
        is_speech_fan, *_ = vad.evaluate_frame(fan_hum, in_speech=False)
        self.assertFalse(is_speech_fan)

        # Harmonic human voice fundamental + formants (220 Hz, 440 Hz, 1100 Hz) + same fan hum
        voice_plus_fan = (
            fan_hum.astype(np.float32)
            + 2600.0 * np.sin(2.0 * np.pi * 220.0 * t)
            + 1800.0 * np.sin(2.0 * np.pi * 440.0 * t)
            + 1200.0 * np.sin(2.0 * np.pi * 1100.0 * t)
        ).astype(np.int16)
        detected = False
        for _ in range(4):
            is_sp, *_ = vad.evaluate_frame(voice_plus_fan, in_speech=detected)
            detected = detected or is_sp
        self.assertTrue(detected)

    def test_speech_enhancer_attenuates_noise_and_normalizes_voice(self):
        sr_hz = 16000
        rng = np.random.default_rng(42)
        t_noise = np.arange(int(0.5 * sr_hz), dtype=np.float32) / sr_hz
        noise_ref = (1200.0 * np.sin(2 * np.pi * 65.0 * t_noise) + rng.normal(0, 600.0, len(t_noise))).astype(np.int16)

        # Construct noisy phrase: 0.4s noise + 0.8s voice harmonics + 0.3s noise
        t_full = np.arange(int(1.5 * sr_hz), dtype=np.float32) / sr_hz
        bg = 1200.0 * np.sin(2 * np.pi * 65.0 * t_full) + rng.normal(0, 600.0, len(t_full))
        voice = np.zeros_like(t_full)
        mask = (t_full >= 0.4) & (t_full <= 1.2)
        voice[mask] = (
            1800.0 * np.sin(2 * np.pi * 240.0 * t_full[mask])
            + 1200.0 * np.sin(2 * np.pi * 720.0 * t_full[mask])
        )
        raw_pcm = np.clip(bg + voice, -32767, 32767).astype(np.int16)

        enhancer = SpeechEnhancer(sample_rate=sr_hz, mode="noisy")
        cleaned_pcm, metrics = enhancer.enhance(raw_pcm, noise_ref_int16=noise_ref)
        self.assertGreater(len(cleaned_pcm), len(raw_pcm))
        self.assertGreater(metrics["snr_gain_db"], 3.0)
        self.assertGreater(metrics["output_rms"], 1500.0)

    def test_preroll_preserves_leading_audio_when_listening_phrase(self):
        mic = SoundDeviceMicrophone(sample_rate=16000, chunk_duration=0.03, noise_mode="auto")
        mic._needs_recalibration = False

        sr_hz = 16000
        n = mic.chunk_samples
        t = np.arange(n, dtype=np.float32) / sr_hz
        quiet_chunk = (30.0 * np.sin(2 * np.pi * 500.0 * t)).astype(np.int16)
        # First pre-roll marker chunk has distinct amplitude before speech threshold triggers
        preroll_marker = (140.0 * np.sin(2 * np.pi * 600.0 * t)).astype(np.int16)
        speech_chunk = (
            3500.0 * np.sin(2 * np.pi * 300.0 * t) + 2500.0 * np.sin(2 * np.pi * 900.0 * t)
        ).astype(np.int16)

        for _ in range(4):
            mic.audio_queue.put(quiet_chunk)
        mic.audio_queue.put(preroll_marker)
        for _ in range(6):
            mic.audio_queue.put(speech_chunk)
        for _ in range(10):
            mic.audio_queue.put(quiet_chunk)

        audio = mic.listen_phrase(stop_checker=lambda: False, silence_limit=0.2)
        self.assertIsNotNone(audio)
        self.assertIsNotNone(mic.last_raw_audio)
        # 5 pre-roll chunks (150ms) + 6 speech (180ms) + ~7 silence (210ms) + 240ms padding > 0.65s
        self.assertGreater(len(audio.get_raw_data()), int(sr_hz * 0.55 * 2))

    def test_resample_audio_downsamples_cleanly(self):
        t = np.arange(4410, dtype=np.float32) / 44100.0
        sig = (5000.0 * np.sin(2 * np.pi * 440.0 * t)).astype(np.int16)
        out = resample_audio_int16(sig, orig_sr=44100, target_sr=16000)
        self.assertEqual(len(out), 1600)
        self.assertEqual(out.dtype, np.int16)

    def test_bilingual_confidence_arbitration_and_raw_fallback(self):
        rec = VoiceRecognizerHelper(
            on_result=lambda _: None,
            on_error=lambda _: None,
            language="bn-BD",
            bilingual_auto=True,
        )
        dummy_audio = sr.AudioData(b"\x01\x00" * 1600, 16000, 2)
        raw_audio = sr.AudioData(b"\x02\x00" * 1600, 16000, 2)

        # Case 1: Primary bn-BD returns low-confidence noise while en-US matches high-confidence command
        mock_sr = Mock()
        mock_sr.recognize_google.side_effect = [
            {"alternative": [{"transcript": "ওপেন ইউতে", "confidence": 0.48}]},
            {"alternative": [{"transcript": "open youtube", "confidence": 0.93}]},
        ]
        res1 = rec._recognize_audio_smart(mock_sr, dummy_audio, raw_fallback=raw_audio)
        self.assertEqual(res1, "open youtube")

        # Case 2: Denoised audio fails with UnknownValueError, recovers on raw_fallback
        mock_sr2 = Mock()
        mock_sr2.recognize_google.side_effect = [
            sr.UnknownValueError(),
            sr.UnknownValueError(),
            {"alternative": [{"transcript": "youtube er search bar e coke studio lekho", "confidence": 0.89}]},
        ]
        res2 = rec._recognize_audio_smart(mock_sr2, dummy_audio, raw_fallback=raw_audio)
        self.assertEqual(res2, "youtube er search bar e coke studio lekho")

    def test_asr_homophone_normalizer_respects_typing_mode(self):
        self.assertEqual(
            normalize_asr_transcript("you tube er charge bar a song play koro", is_typing_mode=False),
            "youtube er search bar a song play koro",
        )
        self.assertEqual(
            normalize_asr_transcript("tell a gram এ @dev খোলো", is_typing_mode=False),
            "telegram এ @dev খোলো",
        )
        self.assertEqual(
            normalize_asr_transcript("you tube charge bar", is_typing_mode=True),
            "you tube charge bar",
        )

    def test_bridge_settings_includes_noise_mode_and_recalibrate(self):
        mock_agent = Mock()
        mock_agent.is_listening = True
        mock_agent.recognizer = VoiceRecognizerHelper(
            on_result=lambda _: None,
            on_error=lambda _: None,
            language="bn-BD",
            noise_mode="noisy",
            bilingual_auto=True,
        )
        mock_agent.recognizer._sd_mic = SoundDeviceMicrophone(sample_rate=16000, noise_mode="noisy")
        bridge = VoiceMateBridge(agent=mock_agent)
        cfg = bridge.get_settings()
        self.assertEqual(cfg["noise_mode"], "noisy")
        self.assertTrue(cfg["bilingual_auto"])
        recal = bridge.recalibrate_microphone()
        self.assertEqual(recal["status"], "ok")

    def test_whatsapp_echo_feedback_loop_and_sync_speaking_guard(self):
        import time as _time
        from unittest.mock import patch
        from src.agent_service import AgentService
        from src.helpers.app_helper import AppHelper
        from src.helpers.interactive_workflows import FeatureWorkflowHub

        tts = TtsHelper()
        # Synchronous is_speaking guard must engage immediately before worker finishes
        with patch.object(tts, "_speak_bengali_gtts", side_effect=lambda *_: (_time.sleep(0.08), True)[1]), \
             patch.object(tts, "_speak_sapi_com", return_value=True):
            tts.speak("হোয়াটসঅ্যাপ খোলা হয়েছে।")
            self.assertTrue(tts.is_speaking)
        _time.sleep(0.12)

        service = AgentService.__new__(AgentService)
        service.is_running = False
        service.is_listening = False
        service.is_speaking = False
        service.is_typing_mode = False
        service.is_waiting_for_search = False
        service.search_target = ""
        service._recent_spoken_phrases = []
        service._last_tts_end_time = _time.time() - 4.0  # simulate 4s VAD + Google STT round-trip delay
        service.on_state_change = None
        service.tts = None
        service.decision_engine = None
        service.workflow_hub = FeatureWorkflowHub()
        service.youtube_workflow = service.workflow_hub.youtube
        service._notify_state = Mock()
        service.speak = Mock(side_effect=lambda txt, start_listening_after=True: service._register_spoken_phrase(txt))

        with patch.object(AppHelper, "open_app", return_value="whatsapp ওপেন করা হচ্ছে") as mock_open:
            service.process_results("whatsapp open")
            self.assertEqual(mock_open.call_count, 1)
            self.assertEqual(service.speak.call_count, 1)

            # Acoustic feedback variants arriving 4s later (with Bengali NFD/NFC & Banglish STT drift)
            for echo_text in (
                "হোয়াটসঅ্যাপ খোলা হয়েছে।",
                "whatsapp চালু করা হচ্ছে",
                "whatsapp chalu kora hosse",
            ):
                service._last_tts_end_time = _time.time() - 4.0
                service.process_results(echo_text)

            # Must still be called only ONCE — never re-opening WhatsApp or repeating speech
            self.assertEqual(mock_open.call_count, 1)
            self.assertEqual(service.speak.call_count, 1)

        # Real imperative follow-up & single-word commands must NOT be discarded
        service._last_tts_end_time = _time.time() - 4.0
        self.assertFalse(service._is_echo_of_assistant("হোয়াটসঅ্যাপ খোলো"))
        self.assertFalse(service._is_echo_of_assistant("whatsapp"))

    def test_mic_unmutes_cleanly_when_tts_finished_before_listen_phrase(self):
        import threading as _threading
        import time as _time

        sd_mic = SoundDeviceMicrophone(sample_rate=16000, chunk_duration=0.03, noise_mode="auto")
        sd_mic._is_active = True
        sd_mic.is_muted = True  # simulates _listen_loop muting while TTS played
        sd_mic._needs_recalibration = False

        sr_hz = 16000
        frame_len = 480
        t = np.arange(frame_len, dtype=np.float32) / sr_hz
        speech_chunk = (np.sin(2.0 * np.pi * 450.0 * t) * 4500.0).astype(np.int16)
        quiet_chunk = np.zeros(frame_len, dtype=np.int16)

        # Feed speech right after cooldown finishes using callback while unmuted
        def _feeder():
            _time.sleep(0.62)
            for _ in range(18):
                sd_mic._audio_callback(speech_chunk.reshape(-1, 1), frame_len, None, None)
                _time.sleep(0.015)
            for _ in range(36):
                sd_mic._audio_callback(quiet_chunk.reshape(-1, 1), frame_len, None, None)
                _time.sleep(0.025)

        feeder = _threading.Thread(target=_feeder, daemon=True)
        feeder.start()
        captured = sd_mic.listen_phrase(
            stop_checker=lambda: False,
            is_speaking_checker=lambda: False,
            timeout=3.5,
            phrase_time_limit=4.0,
            silence_limit=0.5,
        )
        feeder.join(timeout=1.5)
        self.assertFalse(sd_mic.is_muted)
        self.assertIsNotNone(captured)

    def test_tts_winmm_open_failure_powershell_sta_and_winrt_fallback(self):
        import types
        from unittest.mock import patch
        from src.helpers.tts_helper import TtsHelper, transliterate_bengali_for_tts

        tts = TtsHelper()
        tts._engine = None

        # 1. winmm open returning error 277 must return False immediately without calling play
        calls = []
        fake_winmm = types.SimpleNamespace(
            mciSendStringW=lambda cmd, *args: (calls.append(cmd), 277 if cmd.startswith("open ") else 0)[1]
        )
        fake_ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(winmm=fake_winmm),
            create_unicode_buffer=lambda n: types.SimpleNamespace(value="stopped"),
        )
        with patch("src.helpers.tts_helper.sys.platform", "win32"), \
             patch("src.helpers.tts_helper.ctypes", fake_ctypes):
            self.assertFalse(tts._play_mp3_winmm("C:/tmp/fake.mp3"))
        self.assertGreaterEqual(len(calls), 1)
        self.assertFalse(any(c.startswith("play ") for c in calls))

        # 2. PowerShell MP3 player fallback must launch with -STA flag
        popen_cmds = []

        class _FakeProc:
            returncode = 0

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        def _fake_popen(cmd, **kwargs):
            popen_cmds.append(list(cmd))
            return _FakeProc()

        with patch("src.helpers.tts_helper.sys.platform", "win32"), \
             patch("src.helpers.tts_helper.subprocess.Popen", side_effect=_fake_popen):
            self.assertTrue(tts._play_mp3_powershell_sta("C:/tmp/fake.mp3"))
        self.assertEqual(len(popen_cmds), 1)
        self.assertIn("-STA", popen_cmds[0])

        # 3. Bengali transliteration + WinRT fallback invoked when gTTS, pyttsx3, and SAPI fail
        rom = transliterate_bengali_for_tts("ভয়েস মেট প্রস্তুত। চার্জ 70")
        self.assertIn("Voice Mate", rom)
        self.assertIn("70", rom)

        winrt_calls = []
        with patch.object(tts, "_speak_bengali_gtts", return_value=False), \
             patch.object(tts, "_speak_sapi_com", return_value=False), \
             patch.object(tts, "_speak_winrt_tts", side_effect=lambda txt: (winrt_calls.append(txt), True)[1]):
            tts.speak("ভয়েস মেট সক্রিয় আছে", sync=True)
        self.assertEqual(winrt_calls, ["ভয়েস মেট সক্রিয় আছে"])
        self.assertFalse(tts.is_speaking)

    def test_battery_monitoring_waits_initial_interval_before_announcing(self):
        import time as _time
        from unittest.mock import patch
        from src.helpers.battery_helper import BatteryHelper

        spoken = []
        BatteryHelper.stop_monitoring()
        BatteryHelper._last_announced_level = -1
        with patch.object(BatteryHelper, "get_battery_info", return_value={"percent": 70, "charging": False, "is_laptop": True}):
            BatteryHelper.start_monitoring(spoken.append, interval_seconds=5)
            _time.sleep(0.25)
            BatteryHelper.stop_monitoring()
        self.assertEqual(spoken, [])

    def test_vad_detects_soft_speech_without_floor_creep(self):
        sr_hz = 16000
        frame_len = int(sr_hz * 0.03)
        vad = StreamingBandpassVAD(sample_rate=sr_hz, mode="auto")
        rng = np.random.default_rng(7)
        t = np.arange(frame_len, dtype=np.float32) / sr_hz

        for _ in range(12):
            room = (30.0 * np.sin(2.0 * np.pi * 60.0 * t) + rng.normal(0, 20.0, frame_len)).astype(np.int16)
            vad.calibrate_frame(room)
        baseline_floor = vad.noise_floor_rms

        soft_voice = (
            90.0 * np.sin(2.0 * np.pi * 190.0 * t)
            + 70.0 * np.sin(2.0 * np.pi * 520.0 * t)
            + 50.0 * np.sin(2.0 * np.pi * 1250.0 * t)
        ).astype(np.int16)
        hits = 0
        for _ in range(10):
            sp, *_ = vad.evaluate_frame(soft_voice, in_speech=(hits > 0))
            if sp:
                hits += 1
        self.assertGreaterEqual(hits, 8)
        self.assertLess(vad.noise_floor_rms, baseline_floor * 1.5)

    def test_vad_rejects_steady_750hz_whine_and_calibrates_past_startup_zeros(self):
        sr_hz = 16000
        frame_len = int(sr_hz * 0.03)
        vad = StreamingBandpassVAD(sample_rate=sr_hz, mode="auto")
        t = np.arange(frame_len, dtype=np.float32) / sr_hz

        # Steady 750Hz laptop coil/fan buzz inside speech band (sfm ~0.02)
        steady_whine = (420.0 * np.sin(2.0 * np.pi * 750.0 * t)).astype(np.int16)
        for _ in range(10):
            vad.calibrate_frame(steady_whine)

        false_hits = sum(1 for _ in range(12) if vad.evaluate_frame(steady_whine, in_speech=False)[0])
        self.assertEqual(false_hits, 0)

        # Actual user voice harmonics layered over the 750Hz steady buzz must trigger speech
        voice_over_whine = (
            steady_whine.astype(np.float32)
            + 900.0 * np.sin(2.0 * np.pi * 240.0 * t)
            + 700.0 * np.sin(2.0 * np.pi * 1100.0 * t)
            + 500.0 * np.sin(2.0 * np.pi * 2200.0 * t)
        ).astype(np.int16)
        voice_hits = sum(1 for _ in range(6) if vad.evaluate_frame(voice_over_whine, in_speech=False)[0])
        self.assertGreaterEqual(voice_hits, 4)

        # Calibration ignores MME startup zero-frames when real room noise follows
        sd_mic = SoundDeviceMicrophone(sample_rate=sr_hz, chunk_duration=0.03, noise_mode="auto")
        zero_chunk = np.zeros(frame_len, dtype=np.int16)
        room_chunk = (320.0 * np.sin(2.0 * np.pi * 750.0 * t)).astype(np.int16)
        for _ in range(3):
            sd_mic.audio_queue.put(zero_chunk)
        for _ in range(10):
            sd_mic.audio_queue.put(room_chunk)
        floor = sd_mic.calibrate_ambient(duration=0.15)
        self.assertGreater(floor, 120.0)

    def test_light_fallback_differs_from_wiener_and_banglish_stt_arbitration(self):
        sr_hz = 16000
        rng = np.random.default_rng(9)
        t = np.arange(sr_hz, dtype=np.float32) / sr_hz
        noisy = np.clip(
            700.0 * np.sin(2.0 * np.pi * 350.0 * t) + rng.normal(0, 450.0, sr_hz),
            -32767,
            32767,
        ).astype(np.int16)

        enhancer = SpeechEnhancer(sample_rate=sr_hz, mode="auto")
        light_pcm, _ = enhancer.enhance(noisy, light_only=True)
        wiener_pcm, _ = enhancer.enhance(noisy, light_only=False)
        self.assertFalse(np.array_equal(light_pcm, wiener_pcm))

        # High-confidence non-command Bengali gibberish ("পেইস দাম", 0.84) still checks en-US and picks "page down"
        rec = VoiceRecognizerHelper(
            on_result=lambda _: None,
            on_error=lambda _: None,
            language="bn-BD",
            bilingual_auto=True,
        )
        dummy_audio = sr.AudioData(b"\x01\x00" * 1600, 16000, 2)
        raw_audio = sr.AudioData(b"\x02\x00" * 1600, 16000, 2)
        mock_sr = Mock()
        mock_sr.recognize_google.side_effect = [
            {"alternative": [{"transcript": "পেইস দাম", "confidence": 0.84}]},
            {"alternative": [{"transcript": "page down", "confidence": 0.90}]},
        ]
        self.assertEqual(rec._recognize_audio_smart(mock_sr, dummy_audio, raw_fallback=raw_audio), "page down")

        # Misrecognized weak primary recovers on light_only raw_fallback
        mock_sr_fb = Mock()
        mock_sr_fb.recognize_google.side_effect = [
            {"alternative": [{"transcript": "ফেল তাম", "confidence": 0.62}]},
            {"alternative": [{"transcript": "fell down", "confidence": 0.58}]},
            {"alternative": [{"transcript": "দরজ খোলো", "confidence": 0.88}]},
        ]
        self.assertEqual(
            rec._recognize_audio_smart(mock_sr_fb, dummy_audio, raw_fallback=raw_audio),
            "দারাজ খোলো",
        )

        # Expanded Banglish/Bengali ASR homophone normalization (preserving typing mode)
        self.assertEqual(normalize_asr_transcript("দিস পিছি ধুকো"), "দিস পিসি ঢুকো")
        self.assertEqual(normalize_asr_transcript("পেইজ ডাউন"), "পেজ ডাউন")
        self.assertEqual(normalize_asr_transcript("age open"), "edge open")
        self.assertEqual(normalize_asr_transcript("দরজ খোলো", is_typing_mode=True), "দরজ খোলো")

    def test_calibration_spike_cap_and_toggle_voice_interrupts_tts(self):
        from src.agent_service import AgentService

        sr_hz = 16000
        frame_len = int(sr_hz * 0.03)
        t = np.arange(frame_len, dtype=np.float32) / sr_hz
        vad = StreamingBandpassVAD(sample_rate=sr_hz, mode="auto")
        loud_spike = (1000.0 * np.sin(2.0 * np.pi * 500.0 * t)).astype(np.int16)
        for _ in range(8):
            vad.calibrate_frame(loud_spike)
        self.assertLessEqual(vad.noise_floor_rms, 240.0)

        normal_voice = (600.0 * np.sin(2.0 * np.pi * 240.0 * t) + 450.0 * np.sin(2.0 * np.pi * 950.0 * t)).astype(np.int16)
        self.assertTrue(vad.evaluate_frame(normal_voice, in_speech=False)[0])

        svc = AgentService.__new__(AgentService)
        svc.is_running = True
        svc.is_listening = False
        svc.is_speaking = True
        svc._voice_muted = False
        svc.on_state_change = None
        svc.tts = Mock()
        svc.tts.is_speaking = True
        svc.recognizer = Mock()
        svc.recognizer.is_listening = False
        svc._notify_state = Mock()

        res = svc.toggle_voice()
        self.assertTrue(res)
        svc.tts.stop_speaking.assert_called_once()
        svc.recognizer.start_listening.assert_called_once()
        self.assertFalse(svc._voice_muted)
        self.assertTrue(svc.is_listening)


if __name__ == "__main__":
    unittest.main()
