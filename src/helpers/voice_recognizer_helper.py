"""
VoiceMate Laptop Agent - Noise-Robust Voice Recognizer Helper Module.
Handles continuous speech recognition from the laptop microphone for Bengali (bn-BD) and English (en-US).
Uses sounddevice (or PyAudio fallback) with:
  - 30ms streaming Speech-Band Butterworth VAD + Spectral Flatness & adaptive noise floor
  - 450ms rolling pre-roll buffer (zero clipped leading syllables)
  - Smoothed STFT Wiener / spectral-gating denoising + AGC normalization before STT
  - Confidence-arbitrated bilingual Google Web Speech recognition (zero user API key required)
  - Optional offline faster-whisper / Vosk fallbacks and acoustic echo suppression
"""

from __future__ import annotations

from collections import deque
import importlib
import importlib.util
import json
import os
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from src.helpers.audio_noise_processor import (
    SpeechEnhancer,
    StreamingBandpassVAD,
    get_noise_profile,
    normalize_asr_transcript,
    resample_audio_int16,
)

_DOMAIN_COMMAND_HINTS = (
    "youtube", "google", "whatsapp", "telegram", "chrome", "edge", "firefox", "brave",
    "daraz", "facebook", "github", "wikipedia", "amazon", "linkedin", "chatgpt",
    "gmail", "email", "search bar", "address bar", "this pc", "my computer", "drive",
    "downloads", "desktop", "documents", "folder", "file", "page up", "page down",
    "go to top", "go to bottom", "scroll up", "scroll down", "new tab", "close tab",
    "next tab", "previous tab", "zoom in", "zoom out", "find in page", "parent folder",
    "play", "pause", "stop", "open", "close", "weather", "battery", "pdf", "docx",
    "khulo", "kholo", "dhuko", "lekho", "likho", "koro", "jao", "jau", "upore", "niche",
    "send", "sent", "title", "window", "tab", "recalibrate",
    "ইউটিউব", "গুগল", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপ", "টেলিগ্রাম", "ক্রোম", "জিমেইল",
    "দারাজ", "গিটহাব", "ফেসবুক", "উইকিপিডিয়া", "উইকিপিডিয়া", "দিস পিসি", "ড্রাইভ",
    "ডাউনলোড", "ডেক্সটপ", "ডেস্কটপ", "ফোল্ডার", "ফাইল", "পেজ আপ", "পেজ ডাউন",
    "স্ক্রল", "সার্চ", "প্লে", "চালাও", "খোলো", "খুলো", "ঢুকো", "লেখো", "লিখো",
    "বন্ধ", "আবহাওয়া", "আবহাওয়া", "ব্যাটারি", "সময়", "সময়", "তারিখ", "উপরে", "নিচে",
    "পাঠাও", "টাইটেল", "উইন্ডো", "ট্যাব", "জুম", "মুছে", "হ্যাঁ", "না",
)


class SoundDeviceMicrophone:
    """
    Continuous audio capture engine using sounddevice with DSP noise suppression.
    Acts as a drop-in alternative to PyAudio on Windows with Python 3.14+.
    Includes active mute, queue draining, adaptive bandpass VAD, pre-roll buffering,
    and STFT Wiener denoising before speech recognition.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        chunk_duration: float = 0.03,
        noise_mode: str = "auto",
        on_audio_level: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.sample_rate = int(sample_rate)
        self.capture_rate = int(sample_rate)
        self.chunk_duration = float(chunk_duration)
        self.chunk_samples = max(160, int(self.sample_rate * self.chunk_duration))
        self.audio_queue: queue.Queue = queue.Queue(maxsize=400)
        self.stream = None
        self._is_active = False
        self.is_muted = False

        self.noise_mode = get_noise_profile(noise_mode).name
        self.vad = StreamingBandpassVAD(sample_rate=self.sample_rate, mode=self.noise_mode)
        self.enhancer = SpeechEnhancer(sample_rate=self.sample_rate, mode=self.noise_mode)
        self.on_audio_level = on_audio_level

        self.last_raw_audio = None
        self.last_capture_metrics: Dict[str, Any] = {}
        self._needs_recalibration = True
        self._last_level_emit = 0.0

    def set_noise_mode(self, mode: str) -> str:
        prof = self.vad.set_mode(mode)
        self.enhancer.set_mode(prof.name)
        self.noise_mode = prof.name
        return self.noise_mode

    def request_recalibration(self) -> None:
        self.vad.reset_state(reset_floor=True)
        self._needs_recalibration = True

    def _audio_callback(self, indata, frames, time_info, status):
        if self._is_active and not self.is_muted:
            chunk = indata.copy().reshape(-1)
            if self.capture_rate != self.sample_rate:
                chunk = resample_audio_int16(chunk, self.capture_rate, self.sample_rate)
            try:
                self.audio_queue.put_nowait(chunk)
            except queue.Full:
                try:
                    self.audio_queue.get_nowait()
                    self.audio_queue.put_nowait(chunk)
                except queue.Empty:
                    pass

    def _select_capture_rate(self, sd_module) -> int:
        try:
            sd_module.check_input_settings(samplerate=self.sample_rate, channels=1, dtype="int16")
            return self.sample_rate
        except Exception:
            try:
                default_dev = sd_module.default.device
                in_idx = default_dev[0] if isinstance(default_dev, (list, tuple)) else default_dev
                dev = sd_module.query_devices(in_idx) if in_idx is not None and int(in_idx) >= 0 else sd_module.query_devices(kind="input")
                dev_sr = int(float(dev.get("default_samplerate") or 44100))
                sd_module.check_input_settings(samplerate=dev_sr, channels=1, dtype="int16")
                return dev_sr
            except Exception:
                return self.sample_rate

    def start(self):
        import sounddevice as sd

        self.capture_rate = self._select_capture_rate(sd)
        capture_block = max(160, int(self.capture_rate * self.chunk_duration))
        self._is_active = True
        self.is_muted = False
        self._needs_recalibration = True
        self.stream = sd.InputStream(
            samplerate=self.capture_rate,
            channels=1,
            dtype="int16",
            blocksize=capture_block,
            callback=self._audio_callback,
        )
        self.stream.start()

    def stop(self):
        self._is_active = False
        self.is_muted = True
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    def drain(self):
        """Discards all pending audio frames from the queue."""
        while not self.audio_queue.empty():
            try:
                self.audio_queue.get_nowait()
            except queue.Empty:
                break

    def _emit_level(self, rms: float, floor: float, snr_db: float, is_speech: bool) -> None:
        if not self.on_audio_level:
            return
        now = time.time()
        if now - self._last_level_emit < 0.09:
            return
        self._last_level_emit = now
        try:
            norm = min(1.0, max(0.0, (rms - floor * 0.6) / max(floor * 3.5, 900.0)))
            self.on_audio_level({
                "rms": round(rms, 1),
                "noise_floor": round(floor, 1),
                "snr_db": round(snr_db, 1),
                "level": round(norm, 3),
                "speech": bool(is_speech),
                "noise_mode": self.noise_mode,
            })
        except Exception:
            pass

    def calibrate_ambient(self, duration: float = 0.30, stop_checker: Optional[Callable[[], bool]] = None) -> float:
        """Measures steady room-noise baseline using quietest settled bandpass frames (skipping startup/speech spikes)."""
        calib_start = time.time()
        collected = []
        while time.time() - calib_start < duration:
            if stop_checker and stop_checker():
                break
            try:
                chunk = self.audio_queue.get(timeout=0.06)
                arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
                if len(arr) > 0:
                    _, frame_rms, _ = self.vad._filter_and_spectrum(arr)
                    # Ignore hardware startup zero-frames when settled frames arrive
                    if frame_rms >= 5.0 or len(collected) == 0:
                        collected.append((frame_rms, chunk))
            except queue.Empty:
                continue

        if collected:
            # Drop first 3 frames when stream just opened to avoid Windows MME wakeup transient
            settled = collected[3:] if len(collected) >= 9 else collected
            non_spike = [item for item in settled if item[0] <= 450.0]
            pool = non_spike if len(non_spike) >= 3 else settled
            pool.sort(key=lambda item: item[0])
            if len(pool) >= 5:
                # Use trimmed 15th-45th percentile so neither startup zeros nor stray speech/echo inflate floor
                lo = max(0, int(len(pool) * 0.15))
                hi = max(lo + 2, int(len(pool) * 0.45))
                selected = [c for _, c in pool[lo:hi]]
            else:
                selected = [c for _, c in pool]
            self.vad.reset_state(reset_floor=True)
            for chunk in selected:
                self.vad.calibrate_frame(chunk)

        self._needs_recalibration = False
        return self.vad.noise_floor_rms

    def listen_phrase(
        self,
        stop_checker: Callable[[], bool],
        is_speaking_checker: Optional[Callable[[], bool]] = None,
        timeout: float = 5.0,
        phrase_time_limit: float = 10.0,
        silence_limit: Optional[float] = None,
    ):
        import speech_recognition as sr

        # 1. If assistant is speaking OR mic was muted during TTS, wait/drain cooldown & ALWAYS unmute
        if self.is_muted or (is_speaking_checker and is_speaking_checker()):
            self.is_muted = True
            self.drain()
            while is_speaking_checker and is_speaking_checker() and not stop_checker():
                time.sleep(0.06)
            # Acoustic cooldown delay while draining loudspeaker reverberation tail
            cooldown_end = time.time() + 0.22
            while time.time() < cooldown_end and not stop_checker():
                if is_speaking_checker and is_speaking_checker():
                    cooldown_end = time.time() + 0.22
                self.drain()
                time.sleep(0.04)
            self.drain()
            self.is_muted = False
            self.vad.reset_state(reset_floor=False)

        self.is_muted = False

        # Quick baseline calibration only on startup or explicit user recalibration
        if self._needs_recalibration:
            self.drain()
            self.calibrate_ambient(duration=0.28, stop_checker=stop_checker)

        eff_silence = float(silence_limit if silence_limit is not None else self.vad.profile.silence_limit_sec)

        # 450ms rolling pre-roll protects first phonemes from getting clipped at trigger boundary
        pre_roll: deque[np.ndarray] = deque(maxlen=max(6, int(0.45 / max(self.chunk_duration, 0.01))))
        noise_ref_ring: deque[np.ndarray] = deque(maxlen=max(8, int(0.50 / max(self.chunk_duration, 0.01))))

        phrase_frames: List[np.ndarray] = []
        captured_noise_ref: Optional[np.ndarray] = None
        is_user_speaking = False
        active_speech_frames = 0
        trailing_silent_frames = 0
        min_speech_frames = 3  # ~90ms voice minimum guards against brief desk knocks/clicks
        silence_start: Optional[float] = None
        listen_start = time.time()
        speech_start: Optional[float] = None

        while not stop_checker():
            if is_speaking_checker and is_speaking_checker():
                self.is_muted = True
                self.drain()
                return None

            if not is_user_speaking and (time.time() - listen_start > timeout):
                return None

            try:
                chunk = self.audio_queue.get(timeout=0.12)
            except queue.Empty:
                if is_user_speaking:
                    now = time.time()
                    if (silence_start is not None and now - silence_start >= eff_silence) or (
                        speech_start is not None and now - speech_start > phrase_time_limit
                    ):
                        break
                continue

            chunk_arr = np.asarray(chunk, dtype=np.int16).reshape(-1)
            is_speech, band_rms, floor_rms, snr_db, _sfm = self.vad.evaluate_frame(
                chunk_arr, in_speech=is_user_speaking
            )
            self._emit_level(band_rms, floor_rms, snr_db, is_speech)

            if is_speech:
                active_speech_frames += 1
                trailing_silent_frames = 0
                if not is_user_speaking:
                    is_user_speaking = True
                    speech_start = time.time()
                    if noise_ref_ring:
                        captured_noise_ref = np.concatenate(list(noise_ref_ring))
                    if pre_roll:
                        phrase_frames.extend(pre_roll)
                silence_start = None
                phrase_frames.append(chunk_arr)
            elif is_user_speaking:
                phrase_frames.append(chunk_arr)
                trailing_silent_frames += 1
                if silence_start is None:
                    silence_start = time.time()
                silence_elapsed = max(
                    time.time() - silence_start,
                    trailing_silent_frames * max(self.chunk_duration, 0.01),
                )
                if silence_elapsed >= eff_silence:
                    # Reject spurious micro-clicks if total active voiced frames never reached ~90ms
                    if active_speech_frames < min_speech_frames:
                        phrase_frames.clear()
                        captured_noise_ref = None
                        is_user_speaking = False
                        active_speech_frames = 0
                        trailing_silent_frames = 0
                        silence_start = None
                        speech_start = None
                        pre_roll.append(chunk_arr)
                        noise_ref_ring.append(chunk_arr)
                        continue
                    break
            else:
                pre_roll.append(chunk_arr)
                noise_ref_ring.append(chunk_arr)

            if is_user_speaking and speech_start and (time.time() - speech_start > phrase_time_limit):
                break

        if not phrase_frames or active_speech_frames < min_speech_frames:
            return None

        raw_pcm = np.concatenate(phrase_frames)
        # Keep gentle raw-conditioned fallback in case multi-talker background trips aggressive STFT
        light_pcm, _ = self.enhancer.enhance(raw_pcm, captured_noise_ref, light_only=True)
        self.last_raw_audio = sr.AudioData(light_pcm.tobytes(), self.sample_rate, 2)

        cleaned_pcm, metrics = self.enhancer.enhance(raw_pcm, captured_noise_ref, light_only=False)
        metrics["noise_floor_rms"] = round(self.vad.noise_floor_rms, 1)
        metrics["noise_mode"] = self.noise_mode
        self.last_capture_metrics = metrics

        return sr.AudioData(cleaned_pcm.tobytes(), self.sample_rate, 2)


class VoiceRecognizerHelper:
    def __init__(
        self,
        on_result: Callable[[str], None],
        on_error: Callable[[str], None],
        on_ready: Optional[Callable[[], None]] = None,
        language: str = "bn-BD",
        is_speaking_checker: Optional[Callable[[], bool]] = None,
        noise_mode: Optional[str] = None,
        bilingual_auto: Optional[bool] = None,
        on_audio_level: Optional[Callable[[Dict[str, Any]], None]] = None,
        is_typing_checker: Optional[Callable[[], bool]] = None,
    ):
        self.on_result = on_result
        self.on_error = on_error
        self.on_ready = on_ready
        self.language = language or "bn-BD"
        self.is_speaking_checker = is_speaking_checker
        self.noise_mode = get_noise_profile(
            noise_mode if noise_mode is not None else os.getenv("VOICEMATE_NOISE_MODE", "auto")
        ).name
        if bilingual_auto is None:
            self.bilingual_auto = os.getenv("VOICEMATE_BILINGUAL_AUTO", "true").strip().lower() == "true"
        else:
            self.bilingual_auto = bool(bilingual_auto)
        self.on_audio_level = on_audio_level
        self.is_typing_checker = is_typing_checker

        self.is_listening = False
        self._stop_requested = False
        self._session_seq = 0
        self._listen_thread: Optional[threading.Thread] = None
        self._sd_mic: Optional[SoundDeviceMicrophone] = None
        self._whisper_model = None
        self._last_recognition_info: Dict[str, Any] = {}

    def set_noise_mode(self, mode: str) -> str:
        self.noise_mode = get_noise_profile(mode).name
        if self._sd_mic is not None:
            self._sd_mic.set_noise_mode(self.noise_mode)
        return self.noise_mode

    def recalibrate_noise(self) -> Optional[float]:
        if self._sd_mic is not None:
            self._sd_mic.request_recalibration()
            return round(float(self._sd_mic.vad.noise_floor_rms), 1)
        return None

    def get_noise_stats(self) -> Dict[str, Any]:
        stats = {
            "noise_mode": self.noise_mode,
            "bilingual_auto": self.bilingual_auto,
            "noise_floor_rms": round(float(self._sd_mic.vad.noise_floor_rms), 1) if self._sd_mic else None,
        }
        if self._sd_mic and self._sd_mic.last_capture_metrics:
            stats.update(self._sd_mic.last_capture_metrics)
        if self._last_recognition_info:
            stats["last_stt"] = dict(self._last_recognition_info)
        return stats

    def start_listening(self):
        """Starts listening continuously from the laptop's default microphone."""
        if self.is_listening and self._listen_thread and self._listen_thread.is_alive():
            return

        self._session_seq += 1
        seq = self._session_seq
        self._stop_requested = False
        self.is_listening = True
        self._listen_thread = threading.Thread(target=self._listen_loop, args=(seq,), daemon=True)
        self._listen_thread.start()

    @staticmethod
    def _has_command_signal(transcript: str) -> bool:
        """Returns True when normalized transcript looks like a recognizable VoiceMate command."""
        text_lower = (transcript or "").lower().strip()
        if not text_lower:
            return False
        if any(hint in text_lower for hint in _DOMAIN_COMMAND_HINTS):
            return True
        try:
            from src.helpers.workflow_utils import is_standalone_command_barge_in, parse_scroll_command
            if parse_scroll_command(text_lower) is not None or is_standalone_command_barge_in(text_lower):
                return True
        except Exception:
            pass
        return False

    @classmethod
    def _score_candidate(
        cls,
        transcript: str,
        confidence: Optional[float],
        is_primary: bool,
        is_typing: bool = False,
    ) -> float:
        norm_txt = normalize_asr_transcript(transcript or "", is_typing_mode=is_typing)
        text_lower = norm_txt.lower().strip()
        if not text_lower:
            return -1.0
        base = float(confidence) if confidence is not None else 0.72
        if is_primary:
            base += 0.02
        if not is_typing and cls._has_command_signal(text_lower):
            base += 0.12
        if len(text_lower) < 2:
            base -= 0.15
        return base

    def _google_query_best(
        self,
        recognizer,
        audio_data,
        lang: str,
        is_typing: bool = False,
    ) -> Tuple[Optional[str], Optional[float], bool]:
        """
        Queries free Google Web Speech (no user API key needed) with show_all=True.
        Ranks alternatives using normalized domain signals + acoustic confidence.
        Returns: (best_transcript, confidence, network_ok)
        """
        import speech_recognition as sr

        try:
            raw_res = recognizer.recognize_google(audio_data, language=lang, show_all=True)
        except sr.UnknownValueError:
            return None, None, True
        except Exception:
            return None, None, False

        if not raw_res:
            return None, None, True
        if isinstance(raw_res, str):
            txt = raw_res.strip()
            return (txt or None), None, True

        alts = raw_res.get("alternative") if isinstance(raw_res, dict) else None
        if not alts or not isinstance(alts, list):
            return None, None, True

        best_txt: Optional[str] = None
        best_conf: Optional[float] = None
        best_score = -1.0
        for item in alts[:6]:
            if not isinstance(item, dict):
                continue
            cand = (item.get("transcript") or "").strip()
            if not cand:
                continue
            conf_raw = item.get("confidence")
            conf = float(conf_raw) if isinstance(conf_raw, (int, float)) else None
            score = self._score_candidate(cand, conf, is_primary=True, is_typing=is_typing)
            if score > best_score:
                best_score = score
                best_txt = cand
                best_conf = conf

        return best_txt, best_conf, True

    def _try_offline_engines(self, recognizer, audio_data) -> Optional[str]:
        """Tries optional zero-network local STT engines (faster-whisper or Vosk) if installed."""
        if importlib.util.find_spec("faster_whisper") is not None:
            try:
                fw_mod = importlib.import_module("faster_whisper")
                whisper_model_cls = getattr(fw_mod, "WhisperModel")

                if self._whisper_model is None:
                    self._whisper_model = whisper_model_cls(
                        os.getenv("VOICEMATE_WHISPER_MODEL", "base"),
                        device="cpu",
                        compute_type="int8",
                    )
                pcm_bytes = audio_data.get_raw_data(convert_rate=16000, convert_width=2)
                audio_flt = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                lang_short = self.language.split("-", 1)[0].lower() if self.language else None
                segments, _ = self._whisper_model.transcribe(
                    audio_flt,
                    language=lang_short if lang_short in ("bn", "en") else None,
                    beam_size=3,
                    temperature=0.0,
                    vad_filter=False,
                )
                txt = " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "")).strip()
                if txt:
                    self._last_recognition_info = {"engine": "faster_whisper", "lang": lang_short}
                    return txt
            except Exception:
                pass

        try:
            raw_vosk = recognizer.recognize_vosk(audio_data)
            if raw_vosk:
                parsed = json.loads(raw_vosk)
                txt = (parsed.get("text") or "").strip()
                if txt:
                    self._last_recognition_info = {"engine": "vosk"}
                    return txt
        except Exception:
            pass
        return None

    def _recognize_audio_smart(self, recognizer, audio_data, raw_fallback=None) -> Optional[str]:
        """
        Multi-stage zero-API-key recognition pipeline:
          1. Primary language Google Web Speech with show_all=True normalized command scoring
          2. Smart bilingual English/Bengali arbitration whenever primary misses, lacks high confidence,
             or doesn't normalize into a recognizable command (catches Banglish misheard as Bengali)
          3. Un-gated bandpass fallback retry when spectral denoising suppressed weak consonants
          4. Optional offline faster-whisper / Vosk fallback when offline
        """
        primary_lang = self.language or "bn-BD"
        secondary_lang = "en-US" if primary_lang.lower().startswith("bn") else "bn-BD"
        is_typing = bool(self.is_typing_checker()) if self.is_typing_checker else False

        def _run_pass(aud, tag: str) -> Tuple[Optional[str], Optional[float], float, bool, bool]:
            p_txt, p_conf, p_net_ok = self._google_query_best(
                recognizer, aud, primary_lang, is_typing=is_typing
            )
            if not p_net_ok:
                return None, None, -1.0, False, False

            p_norm = normalize_asr_transcript(p_txt or "", is_typing_mode=is_typing)
            p_cmd = (not is_typing) and self._has_command_signal(p_norm)
            p_score = self._score_candidate(p_norm, p_conf, is_primary=True, is_typing=is_typing)

            need_secondary = self.bilingual_auto and (
                not p_txt
                or p_conf is None
                or p_conf < 0.88
                or (not is_typing and not p_cmd)
            )
            if not need_secondary or secondary_lang == primary_lang:
                if p_txt:
                    self._last_recognition_info = {
                        "engine": f"google:{tag}",
                        "lang": primary_lang,
                        "confidence": p_conf,
                    }
                return p_txt, p_conf, p_score, p_cmd, True

            s_txt, s_conf, s_net_ok = self._google_query_best(
                recognizer, aud, secondary_lang, is_typing=is_typing
            )
            if not s_net_ok and not p_txt:
                return None, None, -1.0, False, False

            s_norm = normalize_asr_transcript(s_txt or "", is_typing_mode=is_typing)
            s_cmd = (not is_typing) and self._has_command_signal(s_norm)
            s_score = self._score_candidate(s_norm, s_conf, is_primary=False, is_typing=is_typing)

            if s_txt and (not p_txt or s_score > p_score + 0.02):
                self._last_recognition_info = {
                    "engine": f"google:{tag}",
                    "lang": secondary_lang,
                    "confidence": s_conf,
                }
                return s_txt, s_conf, s_score, s_cmd, True

            if p_txt:
                self._last_recognition_info = {
                    "engine": f"google:{tag}",
                    "lang": primary_lang,
                    "confidence": p_conf,
                }
            return p_txt, p_conf, p_score, p_cmd, True

        text, conf, score, is_cmd, net_ok = _run_pass(audio_data, "denoised")
        should_try_raw = (
            net_ok
            and raw_fallback is not None
            and (
                not text
                or (not is_typing and not is_cmd and (conf is None or conf < 0.78))
            )
        )
        if should_try_raw:
            fb_text, fb_conf, fb_score, fb_cmd, fb_net_ok = _run_pass(raw_fallback, "raw_bandpass")
            net_ok = net_ok or fb_net_ok
            if fb_text and (not text or fb_score > score + 0.02 or (fb_cmd and not is_cmd)):
                text = fb_text

        if not text:
            text = self._try_offline_engines(recognizer, audio_data)

        if not text:
            return None

        return normalize_asr_transcript(text, is_typing_mode=is_typing)

    def _listen_loop(self, session_seq: Optional[int] = None):
        if session_seq is None:
            session_seq = self._session_seq
        try:
            import speech_recognition as sr
        except ImportError:
            self.is_listening = False
            self.on_error("মাইক্রোফোন লাইব্রেরি পাওয়া যায়নি। টেক্সট বক্সে টাইপ করে কমান্ড দিতে পারেন।")
            return

        def _should_stop() -> bool:
            return self._stop_requested or (session_seq != self._session_seq)

        recognizer = sr.Recognizer()
        recognizer.operation_timeout = 5.5
        recognizer.dynamic_energy_threshold = True
        recognizer.dynamic_energy_adjustment_damping = 0.15
        recognizer.dynamic_energy_adjustment_ratio = 1.6
        recognizer.pause_threshold = 1.05
        recognizer.non_speaking_duration = 0.45

        # Strategy 1: Try sounddevice DSP capture when available (preferred for Windows Python 3.14 & STFT denoising)
        use_sd = False
        sr_mic = None
        local_sd_mic: Optional[SoundDeviceMicrophone] = None
        if importlib.util.find_spec("sounddevice") is not None:
            try:
                local_sd_mic = SoundDeviceMicrophone(
                    noise_mode=self.noise_mode,
                    on_audio_level=self.on_audio_level,
                )
                local_sd_mic.start()
                self._sd_mic = local_sd_mic
                use_sd = True
            except Exception:
                local_sd_mic = None
                self._sd_mic = None
                use_sd = False

        # Strategy 2: Fall back to PyAudio sr.Microphone if sounddevice unavailable
        if not use_sd:
            try:
                sr_mic = sr.Microphone(sample_rate=16000)
                with sr_mic as source:
                    recognizer.adjust_for_ambient_noise(source, duration=0.8)
            except Exception as e:
                self.is_listening = False
                self.on_error(f"মাইক্রোফোন ডিভাইস পাওয়া যায়নি। টেক্সট বক্সে টাইপ করে কমান্ড দিতে পারেন। ({e})")
                return

        self.is_listening = True
        ready_announced = False

        while not _should_stop():
            if self.is_speaking_checker and self.is_speaking_checker():
                if local_sd_mic:
                    local_sd_mic.is_muted = True
                    local_sd_mic.drain()
                ready_announced = False
                time.sleep(0.06)
                continue

            if use_sd and local_sd_mic and local_sd_mic.is_muted:
                cooldown_end = time.time() + 0.22
                while time.time() < cooldown_end and not _should_stop():
                    if self.is_speaking_checker and self.is_speaking_checker():
                        break
                    local_sd_mic.drain()
                    time.sleep(0.04)
                if self.is_speaking_checker and self.is_speaking_checker():
                    continue
                local_sd_mic.drain()
                local_sd_mic.is_muted = False
                local_sd_mic.vad.reset_state(reset_floor=False)

            if use_sd and local_sd_mic and local_sd_mic._needs_recalibration and not _should_stop():
                local_sd_mic.drain()
                local_sd_mic.calibrate_ambient(duration=0.30, stop_checker=_should_stop)
                if _should_stop() or (self.is_speaking_checker and self.is_speaking_checker()):
                    continue

            if not ready_announced and self.on_ready:
                try:
                    self.on_ready()
                except Exception:
                    pass
                ready_announced = True

            audio = None
            raw_fallback = None
            try:
                if use_sd and local_sd_mic:
                    audio = local_sd_mic.listen_phrase(
                        stop_checker=_should_stop,
                        is_speaking_checker=self.is_speaking_checker,
                        timeout=5.0,
                        phrase_time_limit=10.0,
                    )
                    raw_fallback = local_sd_mic.last_raw_audio
                elif sr_mic:
                    if self.is_speaking_checker and self.is_speaking_checker():
                        time.sleep(0.15)
                        continue
                    with sr_mic as source:
                        raw_audio = recognizer.listen(source, timeout=5, phrase_time_limit=10)
                    raw_fallback = raw_audio
                    pcm = np.frombuffer(raw_audio.get_raw_data(convert_rate=16000, convert_width=2), dtype=np.int16)
                    enh = SpeechEnhancer(sample_rate=16000, mode=self.noise_mode)
                    cleaned_pcm, _ = enh.enhance(pcm)
                    audio = sr.AudioData(cleaned_pcm.tobytes(), 16000, 2)

                if self.is_speaking_checker and self.is_speaking_checker():
                    if local_sd_mic:
                        local_sd_mic.drain()
                    ready_announced = False
                    continue

                if audio is not None and not _should_stop():
                    stt_t0 = time.time()
                    text = self._recognize_audio_smart(recognizer, audio, raw_fallback=raw_fallback)
                    stt_elapsed = time.time() - stt_t0
                    if text:
                        ready_announced = False
                        cmd_t0 = time.time()
                        self.on_result(text)
                        if (
                            use_sd
                            and local_sd_mic
                            and (time.time() - cmd_t0 > 0.25)
                            and not (self.is_typing_checker and self.is_typing_checker())
                        ):
                            local_sd_mic.drain()
                    elif use_sd and local_sd_mic and stt_elapsed > 1.2:
                        local_sd_mic.drain()

            except sr.WaitTimeoutError:
                continue
            except Exception as e:
                ready_announced = False
                if not _should_stop():
                    self.on_error(str(e))
                time.sleep(0.3)

        if local_sd_mic:
            local_sd_mic.stop()
            if self._sd_mic is local_sd_mic:
                self._sd_mic = None

        if session_seq == self._session_seq:
            self.is_listening = False

    def stop_listening(self):
        self._stop_requested = True
        self._session_seq += 1
        if self._sd_mic:
            self._sd_mic.stop()
        self.is_listening = False

    def destroy(self):
        self.stop_listening()
