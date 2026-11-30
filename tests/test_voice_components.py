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


if __name__ == "__main__":
    unittest.main()
