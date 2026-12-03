"""
VoiceMate Audio DSP & Noise-Robust Speech Enhancement Module.

Provides API-key-free digital signal processing built on NumPy and SciPy to improve
microphone speech capture and intelligibility in noisy desktop environments:
  1. Real-time streaming Butterworth bandpass IIR filtering (SOS with stateful zi).
  2. Adaptive exponential noise-floor + Spectral Flatness (SFM) + core-band SNR VAD.
  3. Rolling pre-roll ring buffer so leading syllables are never clipped.
  4. 2-pass smoothed STFT Wiener / spectral-gating speech denoiser without musical noise.
  5. Soft-knee Automatic Gain Control (AGC) + clean lead/tail padding before STT.
  6. Context-safe command-domain ASR homophone normalizer for mixed Bangla/Banglish/English.
"""

from __future__ import annotations

import importlib
import importlib.util
import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np
from scipy import ndimage, signal

_HAS_NOISEREDUCE = importlib.util.find_spec("noisereduce") is not None


@dataclass(frozen=True)
class NoiseProfileConfig:
    name: str
    lowcut_hz: float
    highcut_hz: float
    trigger_mult: float
    keep_mult: float
    min_rms_floor: float
    sfm_max: float
    core_ratio_min: float
    silence_limit_sec: float
    prop_decrease: float
    oversubtraction: float
    spectral_floor: float


NOISE_PROFILES: Dict[str, NoiseProfileConfig] = {
    "quiet": NoiseProfileConfig(
        name="quiet",
        lowcut_hz=75.0,
        highcut_hz=7500.0,
        trigger_mult=1.45,
        keep_mult=1.15,
        min_rms_floor=52.0,
        sfm_max=0.70,
        core_ratio_min=0.22,
        silence_limit_sec=0.85,
        prop_decrease=0.45,
        oversubtraction=1.0,
        spectral_floor=0.25,
    ),
    "auto": NoiseProfileConfig(
        name="auto",
        lowcut_hz=90.0,
        highcut_hz=7200.0,
        trigger_mult=1.48,
        keep_mult=1.16,
        min_rms_floor=56.0,
        sfm_max=0.64,
        core_ratio_min=0.26,
        silence_limit_sec=0.95,
        prop_decrease=0.56,
        oversubtraction=1.12,
        spectral_floor=0.24,
    ),
    "noisy": NoiseProfileConfig(
        name="noisy",
        lowcut_hz=110.0,
        highcut_hz=6400.0,
        trigger_mult=1.80,
        keep_mult=1.30,
        min_rms_floor=125.0,
        sfm_max=0.55,
        core_ratio_min=0.34,
        silence_limit_sec=1.15,
        prop_decrease=0.83,
        oversubtraction=1.60,
        spectral_floor=0.15,
    ),
    "aggressive": NoiseProfileConfig(
        name="aggressive",
        lowcut_hz=135.0,
        highcut_hz=5000.0,
        trigger_mult=2.15,
        keep_mult=1.42,
        min_rms_floor=200.0,
        sfm_max=0.48,
        core_ratio_min=0.40,
        silence_limit_sec=1.20,
        prop_decrease=0.88,
        oversubtraction=1.85,
        spectral_floor=0.14,
    ),
}


def get_noise_profile(mode: Optional[str]) -> NoiseProfileConfig:
    key = (mode or "auto").strip().lower()
    aliases = {
        "balanced": "auto",
        "normal": "auto",
        "very_noisy": "aggressive",
        "crowd": "aggressive",
        "fan": "noisy",
        "high": "noisy",
    }
    key = aliases.get(key, key)
    return NOISE_PROFILES.get(key, NOISE_PROFILES["auto"])


def resample_audio_int16(samples: np.ndarray, orig_sr: int, target_sr: int = 16000) -> np.ndarray:
    """Resamples mono 1D int16/float audio to target_sr with polyphase anti-aliasing."""
    if len(samples) == 0 or orig_sr == target_sr or orig_sr <= 0:
        return np.asarray(samples, dtype=np.int16)
    g = int(np.gcd(int(orig_sr), int(target_sr)))
    up = int(target_sr) // g
    down = int(orig_sr) // g
    resampled = signal.resample_poly(samples.astype(np.float32), up, down)
    return np.clip(np.rint(resampled), -32768, 32767).astype(np.int16)


class StreamingBandpassVAD:
    """
    Causal frame-by-frame Voice Activity Detector combining:
      - DC offset removal + 4th-order Butterworth speech-band SOS filter (persistent zi)
      - Asymmetric adaptive background noise floor estimation
      - Speech core sub-band ratio (300-3400 Hz vs full band) to reject fan/AC bass hum
      - Spectral Flatness Measure (SFM) to reject steady broadband static
      - Hysteresis threshold (higher onset threshold, gentler hold threshold)
    """

    def __init__(self, sample_rate: int = 16000, mode: str = "auto"):
        self.sample_rate = int(sample_rate)
        self.profile = get_noise_profile(mode)
        self._sos = self._design_bandpass(self.sample_rate, self.profile)
        self._zi = signal.sosfilt_zi(self._sos) * 0.0
        self.noise_floor_rms: float = 140.0
        self.noise_psd: Optional[np.ndarray] = None
        self._initialized_floor: bool = False
        self._settled_noise_frames: int = 0
        self._win_cache: Dict[int, np.ndarray] = {}
        self._core_mask_cache: Dict[int, np.ndarray] = {}

    @staticmethod
    def _design_bandpass(sr: int, profile: NoiseProfileConfig) -> np.ndarray:
        nyq = 0.5 * sr
        low = max(40.0, profile.lowcut_hz) / nyq
        high = min(profile.highcut_hz, nyq - 200.0) / nyq
        if high <= low + 0.05:
            high = min(0.92, low + 0.35)
        return signal.butter(4, [low, high], btype="bandpass", output="sos")

    def set_mode(self, mode: str) -> NoiseProfileConfig:
        self.profile = get_noise_profile(mode)
        self._sos = self._design_bandpass(self.sample_rate, self.profile)
        self._zi = signal.sosfilt_zi(self._sos) * 0.0
        return self.profile

    def reset_state(self, reset_floor: bool = False) -> None:
        self._zi = signal.sosfilt_zi(self._sos) * 0.0
        if reset_floor:
            self.noise_floor_rms = 140.0
            self.noise_psd = None
            self._initialized_floor = False
            self._settled_noise_frames = 0

    def calibrate_frame(self, chunk: np.ndarray) -> float:
        """Updates baseline ambient noise RMS & PSD from an assumed non-speech chunk."""
        filtered, rms, psd = self._filter_and_spectrum(chunk)
        _ = filtered
        max_calib = 420.0 if self.profile.name in ("noisy", "aggressive") else 240.0
        capped_rms = min(max(rms, 35.0), max_calib)
        if not self._initialized_floor:
            self.noise_floor_rms = capped_rms
            self.noise_psd = psd.copy()
            self._initialized_floor = True
        else:
            # Guard against speaker tails/speech during calibration inflating floor or PSD
            if rms > max_calib * 1.6 and self._settled_noise_frames >= 2:
                return self.noise_floor_rms
            alpha = 0.65 if capped_rms <= self.noise_floor_rms * 2.0 else 0.88
            self.noise_floor_rms = min(max_calib, max(35.0, alpha * self.noise_floor_rms + (1.0 - alpha) * capped_rms))
            if self.noise_psd is not None and len(self.noise_psd) == len(psd):
                self.noise_psd = alpha * self.noise_psd + (1.0 - alpha) * psd
        self._settled_noise_frames += 1
        return self.noise_floor_rms

    def _filter_and_spectrum(self, chunk: np.ndarray) -> Tuple[np.ndarray, float, np.ndarray]:
        x = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if len(x) == 0:
            return x, 0.0, np.ones(129, dtype=np.float32)
        x = x - float(np.mean(x))
        filtered, self._zi = signal.sosfilt(self._sos, x, zi=self._zi)
        rms = float(np.sqrt(np.mean(filtered * filtered) + 1e-8))

        n = len(filtered)
        win = self._win_cache.get(n)
        if win is None:
            win = np.hanning(n).astype(np.float32) if n > 4 else np.ones(n, dtype=np.float32)
            self._win_cache[n] = win
        n_fft = max(256, int(2 ** np.ceil(np.log2(max(n, 32)))))
        spec = np.fft.rfft(filtered * win, n=n_fft)
        psd = (np.abs(spec) ** 2).astype(np.float32)
        return filtered, rms, psd

    def evaluate_frame(self, chunk: np.ndarray, in_speech: bool = False) -> Tuple[bool, float, float, float, float]:
        """
        Evaluates one ~20-40ms frame.
        Returns: (is_speech, speech_band_rms, noise_floor_rms, snr_db, sfm)
        """
        filtered, rms, psd = self._filter_and_spectrum(chunk)
        n_fft = (len(psd) - 1) * 2
        core_mask = self._core_mask_cache.get(n_fft)
        if core_mask is None:
            freqs = np.fft.rfftfreq(n_fft, d=1.0 / self.sample_rate)
            # Sub-band mask: human voice formants and core intelligibility (300 - 3400 Hz)
            core_mask = (freqs >= 280.0) & (freqs <= 3600.0)
            self._core_mask_cache[n_fft] = core_mask
        total_energy = float(np.sum(psd) + 1e-9)
        core_energy = float(np.sum(psd[core_mask]) + 1e-9) if np.any(core_mask) else total_energy
        core_ratio = core_energy / total_energy

        # Spectral Flatness Measure (SFM) inside speech core
        core_psd = np.maximum(psd[core_mask], 1e-6) if np.any(core_mask) else np.maximum(psd, 1e-6)
        sfm = float(np.exp(np.mean(np.log(core_psd))) / (np.mean(core_psd) + 1e-9))

        if not self._initialized_floor:
            self.noise_floor_rms = min(max(rms, 40.0), max(self.profile.min_rms_floor * 2.0, 260.0))
            if rms <= max(self.profile.min_rms_floor * 3.0, 350.0):
                self.noise_psd = psd.copy()
                self._settled_noise_frames = 1
            self._initialized_floor = True

        # Measure foreground spectral innovation only once noise_psd has settled on >= 3 non-speech frames
        # so onset speech frames on uncalibrated VAD are never masked by their own spectrum
        if self._settled_noise_frames >= 3 and self.noise_psd is not None and len(self.noise_psd) == len(psd):
            excess_psd = np.maximum(psd - 1.35 * self.noise_psd, 0.0)
            noise_core_energy = float(np.sum(self.noise_psd[core_mask]) + 1e-9) if np.any(core_mask) else total_energy
            excess_core_energy = float(np.sum(excess_psd[core_mask])) if np.any(core_mask) else float(np.sum(excess_psd))
            excess_ratio = float(np.sqrt(max(excess_core_energy, 0.0) / max(noise_core_energy, 1e-9)))
        else:
            excess_ratio = 999.0

        prof = self.profile
        eff_floor = max(self.noise_floor_rms, prof.min_rms_floor / prof.trigger_mult)
        ratio = rms / max(eff_floor, 1.0)
        snr_db = float(20.0 * np.log10(max(ratio, 1e-3)))

        has_spectral_innovation = excess_ratio >= 0.32

        if in_speech:
            # Gentler keep-alive criteria to bridge short nasal/stop consonant gaps inside words
            is_speech = (
                rms > max(eff_floor * prof.keep_mult, prof.min_rms_floor * 0.72)
                and core_ratio >= prof.core_ratio_min * 0.72
                and (has_spectral_innovation or ratio >= prof.trigger_mult * 1.15)
            )
        else:
            # Strict onset gate: must beat ambient floor, show spectral excess above room PSD, and speech dominance
            is_strong_burst = (
                ratio >= (prof.trigger_mult * 1.45)
                and core_ratio >= prof.core_ratio_min * 0.85
                and has_spectral_innovation
            )
            is_tonal_speech = (
                ratio >= prof.trigger_mult
                and rms >= prof.min_rms_floor
                and sfm <= prof.sfm_max
                and core_ratio >= prof.core_ratio_min
                and has_spectral_innovation
            )
            is_speech = bool(is_strong_burst or is_tonal_speech)

        # Adaptive asymmetric noise floor tracking on non-speech frames
        if not is_speech:
            # Never let quiet harmonic speech (with real foreground innovation) creep the floor upward
            looks_tonal_voice = (
                sfm <= prof.sfm_max
                and core_ratio >= prof.core_ratio_min
                and ratio >= 1.25
                and has_spectral_innovation
            )
            if not looks_tonal_voice:
                # Fast adaptation downward when room quiets; cautious adaptation upward against gradual noise rise
                if rms < self.noise_floor_rms * 0.85:
                    alpha = 0.72
                elif rms < self.noise_floor_rms:
                    alpha = 0.84
                elif ratio < prof.trigger_mult * 1.15 or not has_spectral_innovation:
                    alpha = 0.90 if not has_spectral_innovation else 0.93
                else:
                    alpha = 0.985
                self.noise_floor_rms = max(35.0, alpha * self.noise_floor_rms + (1.0 - alpha) * rms)
                if self.noise_psd is not None and len(self.noise_psd) == len(psd):
                    psd_alpha = 0.90 if rms < self.noise_floor_rms * 1.5 else 0.96
                    self.noise_psd = psd_alpha * self.noise_psd + (1.0 - psd_alpha) * psd
                else:
                    self.noise_psd = psd.copy()
                self._settled_noise_frames += 1

        return is_speech, rms, self.noise_floor_rms, snr_db, sfm


class SpeechEnhancer:
    """
    Enhances captured phrase audio before sending to SpeechRecognition / offline ASR:
      1. High-pass filtering (< 85 Hz) to strip fan/AC bass and DC drift.
      2. Smoothed STFT Wiener / Spectral Gating denoising using both explicit noise
         lead-in AND quietest phrase frames (works on stationary + variable noise).
      3. Optional `noisereduce` integration when installed alongside fallback path.
      4. Active-speech RMS AGC normalization + tanh soft-knee peak protection.
    """

    def __init__(self, sample_rate: int = 16000, mode: str = "auto"):
        self.sample_rate = int(sample_rate)
        self.profile = get_noise_profile(mode)

    def set_mode(self, mode: str) -> None:
        self.profile = get_noise_profile(mode)

    def _band_condition(self, audio_float: np.ndarray, highcut_hz: Optional[float] = None) -> np.ndarray:
        nyq = 0.5 * self.sample_rate
        low = max(45.0, self.profile.lowcut_hz) / nyq
        high_hz = highcut_hz if highcut_hz is not None else min(self.profile.highcut_hz, nyq - 150.0)
        high = min(high_hz, nyq - 150.0) / nyq
        sos = signal.butter(4, [low, high], btype="bandpass", output="sos")
        return signal.sosfilt(sos, audio_float).astype(np.float32)

    def _wiener_spectral_denoise(
        self,
        speech: np.ndarray,
        noise_ref: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """
        Frequency-time smoothed Wiener / MMSE-inspired spectral gating filter.
        Avoids harsh musical noise by smoothing the 2D gain mask and enforcing a natural floor.
        """
        if len(speech) < 256:
            return speech.astype(np.float32)
        nperseg = min(512, len(speech))
        noverlap = int(nperseg * 0.75)

        _, _, zxx = signal.stft(speech, fs=self.sample_rate, window="hann", nperseg=nperseg, noverlap=noverlap)
        power_y = np.abs(zxx) ** 2

        # Compute baseline noise PSD per frequency bin
        frame_energies = np.mean(power_y, axis=0)
        n_frames = len(frame_energies)
        k_quiet = max(2, int(np.ceil(0.22 * n_frames)))
        quiet_idx = np.argsort(frame_energies)[:k_quiet]
        quiet_psd = np.median(power_y[:, quiet_idx], axis=1, keepdims=True)

        if noise_ref is not None and len(noise_ref) >= nperseg:
            _, _, z_noise = signal.stft(
                noise_ref, fs=self.sample_rate, window="hann", nperseg=nperseg, noverlap=noverlap
            )
            ref_psd = np.median(np.abs(z_noise) ** 2, axis=1, keepdims=True)
            # Blend quiet-frame estimate with measured ambient noise profile cleanly
            noise_psd = 0.55 * ref_psd + 0.45 * quiet_psd
        else:
            noise_psd = quiet_psd

        # Classical Wiener gain with controlled oversubtraction and natural floor
        oversub = self.profile.oversubtraction
        prop = self.profile.prop_decrease
        g_min = self.profile.spectral_floor

        raw_ratio = (oversub * noise_psd) / (power_y + 1e-10)
        wiener_gain = np.maximum(0.0, 1.0 - prop * raw_ratio)
        # Smooth across adjacent frequency bins and time frames (3x3) to prevent musical chirps
        smooth_gain = ndimage.uniform_filter(wiener_gain, size=(3, 3), mode="nearest")
        final_gain = np.clip(smooth_gain, g_min, 1.0)

        z_clean = zxx * final_gain
        _, reconstructed = signal.istft(
            z_clean, fs=self.sample_rate, window="hann", nperseg=nperseg, noverlap=noverlap
        )
        return reconstructed[: len(speech)].astype(np.float32)

    @staticmethod
    def normalize_agc(audio_float: np.ndarray, target_rms: float = 0.125, max_gain: float = 9.0) -> np.ndarray:
        """
        Normalizes active speech RMS (ignoring silent gaps) and applies tanh soft-knee limiting.
        """
        if len(audio_float) == 0:
            return audio_float
        abs_x = np.abs(audio_float)
        # Focus RMS normalization on the louder active speech frames (top 35% magnitude)
        thresh = np.percentile(abs_x, 65)
        active = audio_float[abs_x >= max(thresh, 1e-5)]
        cur_rms = float(np.sqrt(np.mean(active * active) + 1e-9)) if len(active) > 0 else float(
            np.sqrt(np.mean(audio_float * audio_float) + 1e-9)
        )
        if cur_rms < 1e-5:
            return audio_float
        gain = min(max_gain, max(0.35, target_rms / cur_rms))
        boosted = audio_float * gain
        # Soft-knee tanh limiting prevents harsh digital clipping on plosives
        peak = float(np.max(np.abs(boosted)))
        if peak > 0.85:
            boosted = 0.90 * np.tanh(boosted / 0.90)
        return boosted.astype(np.float32)

    def enhance(
        self,
        raw_int16: np.ndarray,
        noise_ref_int16: Optional[np.ndarray] = None,
        light_only: bool = False,
    ) -> Tuple[np.ndarray, Dict[str, float]]:
        """
        Produces denoised int16 PCM ready for STT, plus quality metrics dict:
        {"input_rms", "output_rms", "estimated_snr_gain_db"}.
        """
        x = np.asarray(raw_int16, dtype=np.float32).reshape(-1)
        if len(x) == 0:
            return np.zeros(0, dtype=np.int16), {"input_rms": 0.0, "output_rms": 0.0, "snr_gain_db": 0.0}

        x = (x - float(np.mean(x))) / 32768.0
        in_rms = float(np.sqrt(np.mean(x * x) + 1e-9))

        filtered = self._band_condition(x)

        noise_ref_flt: Optional[np.ndarray] = None
        if noise_ref_int16 is not None and len(noise_ref_int16) >= 256:
            nr_raw = (np.asarray(noise_ref_int16, dtype=np.float32).reshape(-1) - float(np.mean(noise_ref_int16))) / 32768.0
            noise_ref_flt = self._band_condition(nr_raw)

        if light_only or self.profile.name == "quiet" or self.profile.prop_decrease <= 0.5:
            cleaned = filtered
        elif _HAS_NOISEREDUCE and len(filtered) >= 1024:
            try:
                nr = importlib.import_module("noisereduce")

                cleaned = nr.reduce_noise(
                    y=filtered,
                    sr=self.sample_rate,
                    y_noise=noise_ref_flt if (noise_ref_flt is not None and len(noise_ref_flt) >= 512) else None,
                    prop_decrease=self.profile.prop_decrease,
                    stationary=(noise_ref_flt is not None),
                ).astype(np.float32)
            except Exception:
                cleaned = self._wiener_spectral_denoise(filtered, noise_ref_flt)
        else:
            cleaned = self._wiener_spectral_denoise(filtered, noise_ref_flt)

        # Compute rough noise floor attenuation before AGC scaling for telemetry
        pre_agc_noise = float(np.percentile(np.abs(cleaned), 20) + 1e-9)
        orig_band_noise = float(np.percentile(np.abs(filtered), 20) + 1e-9)
        snr_gain_db = float(20.0 * np.log10(max(orig_band_noise / pre_agc_noise, 1.0)))

        normalized = self.normalize_agc(cleaned)

        # Pad subtle 120ms gentle ambient fade on head & tail for STT phoneme clarity
        pad = np.zeros(int(0.12 * self.sample_rate), dtype=np.float32)
        padded = np.concatenate([pad, normalized, pad])
        out_int16 = np.clip(np.rint(padded * 32767.0), -32768, 32767).astype(np.int16)
        out_rms = float(np.sqrt(np.mean(normalized * normalized) + 1e-9))

        return out_int16, {
            "input_rms": round(in_rms * 32768.0, 2),
            "output_rms": round(out_rms * 32768.0, 2),
            "snr_gain_db": round(snr_gain_db, 2),
        }


# Context-safe ASR homophone / noisy mishearing repair table
_ASR_PHRASE_FIXES = (
    # "search bar" frequently misheard as "charge bar", "church bar", "such bar", "ছার্চ বার", "সার্চ ভার"
    (re.compile(r"\b(?:charge|church|such|shirt|sarch)\s+bar\b", re.IGNORECASE), "search bar"),
    (re.compile(r"(?:ছার্চ\s*বার|চার্জ\s*বার|সার্চ\s*ভার|চার্চ\s*বার|সার্স\s*বার|সার্চবার)"), "সার্চ বার"),
    (re.compile(r"(?:অ্যাড্রেসবার|এড্রেস\s*বার|আড্রেস\s*বার)"), "অ্যাড্রেস বার"),
    # "youtube" misheard as "you tube" / "u tube" / "ইউ টুব" / "ইয়ুটিউব"
    (re.compile(r"\b(?:you\s+tube|u\s+tube)\b", re.IGNORECASE), "youtube"),
    (re.compile(r"(?:ইউ\s+টিউব|ইউ\s+টুব|ইয়ুটিউব|ইয়ুটিউব|ইউটিউভ)"), "ইউটিউব"),
    # "telegram" misheard as "tell a gram" / "daily gram" / "টেলি গ্রাম"
    (re.compile(r"\b(?:tell\s+a\s+gram|daily\s+gram|tele\s+gram)\b", re.IGNORECASE), "telegram"),
    (re.compile(r"টেলি\s+গ্রাম"), "টেলিগ্রাম"),
    # "whatsapp" misheard as "what's up" / "whats app" when command verbs are present
    (re.compile(r"\b(?:whats\s+app)\b", re.IGNORECASE), "whatsapp"),
    (
        re.compile(r"\bwhat(?:'s|s)?\s+up\b(?=.{0,35}\b(?:open|search|message|send|chat|khul|kholo|likh|pathao)\b)", re.IGNORECASE),
        "whatsapp",
    ),
    (
        re.compile(r"\bwhat(?:'s|s)?\s+up\b(?=.{0,35}(?:খোলো|মেসেজ|সার্চ|লিখ|পাঠাও|কল))", re.IGNORECASE),
        "whatsapp",
    ),
    (re.compile(r"(?:হোয়াটস\s+অ্যাপ|হোয়াটস\s+অ্যাপ|ওয়াসআপ|হোয়াটসাপ|হোয়াটসাপ|হোয়াটসঅ্যাপ)"), "হোয়াটসঅ্যাপ"),
    # "chrome" / "google" / "gmail" domain phrasing fixes
    (
        re.compile(r"\b(?:go\s+girl|goo\s+gol)\b(?=.{0,35}(?:search|open|chrome|খোলো|সার্চ|যাও))", re.IGNORECASE),
        "google",
    ),
    (re.compile(r"(?:গুগল\s+ক্রম|\bgoogle\s+chrome\b)", re.IGNORECASE), "google chrome"),
    (re.compile(r"(?:ক্রোম|ক্রম)(?=.{0,25}(?:খোলো|খুলো|ওপেন|সার্চ|যাও|এ))"), "ক্রোম"),
    (re.compile(r"(?:জি\s+মেইল|জিমেল|গিমেল)"), "জিমেইল"),
    (re.compile(r"\bvoice\s+mate\b", re.IGNORECASE), "voicemate"),
    # Multi-browser & multi-platform repairs ("edge", "firefox", "daraz", "github", "facebook", "wikipedia")
    (re.compile(r"(?:দরজ|দরাজ|ডারাজ|দা\s+রাজ)(?=.{0,25}(?:খোলো|খুলো|ওপেন|সার্চ|এ|তে|যান|যাও))"), "দারাজ"),
    (re.compile(r"\b(?:daraaz|daraj|the\s+raj)\b(?=.{0,25}\b(?:open|search|khulo|kholo|e|in)\b)", re.IGNORECASE), "daraz"),
    (re.compile(r"\bfire\s+fox\b", re.IGNORECASE), "firefox"),
    (re.compile(r"(?:ফায়ার\s+ফক্স|ফায়ার\s+ফক্স)"), "ফায়ারফক্স"),
    (re.compile(r"(?:এইজ|এডস|অ্যাজ|এইচ)(?=\s*(?:খোলো|খুলো|ওপেন|এ|তে))"), "এজ"),
    (re.compile(r"\b(?:age|h)\b(?=\s+(?:open|browser|khulo|kholo)\b)", re.IGNORECASE), "edge"),
    (re.compile(r"\bgit\s+hub\b", re.IGNORECASE), "github"),
    (re.compile(r"(?:গিট\s+হাব|গিথাব|গিট\s+হাফ)"), "গিটহাব"),
    (re.compile(r"\bface\s+book\b", re.IGNORECASE), "facebook"),
    (re.compile(r"(?:ফেস\s+বুক|পেইসবুক|ফেসবুক)"), "ফেসবুক"),
    (re.compile(r"\bwiki\s+pedia\b", re.IGNORECASE), "wikipedia"),
    (re.compile(r"(?:উইকি\s+পিডিয়া|উইকি\s+পিডিয়া)"), "উইকিপিডিয়া"),
    # Local PC / Explorer / Drive / Page Navigation fixes
    (re.compile(r"\b(?:this\s+piece|dis\s+pc|thispc)\b", re.IGNORECASE), "this pc"),
    (re.compile(r"(?:দিস\s+পিছি|থিস\s+পিসি|ডিস\s+পিসি|দিস\s+পি\s+সি)"), "দিস পিসি"),
    (re.compile(r"(?:ফল্ডার|পোল্ডার|হোল্ডার)(?=\s*(?:এ|তে|ঢুকো|খোলো|খুলো|ওপেন))"), "ফোল্ডার"),
    (re.compile(r"(?:ধুকো|দুকো|টুকো|থুকো)(?=$|\s)"), "ঢুকো"),
    (re.compile(r"(?:ড্রাইব|ড্রাইভের)(?=\s*(?:এ|তে|ঢুকো|খোলো|খুলো|ওপেন|$))"), "ড্রাইভ"),
    (re.compile(r"\b([a-h])-drive\b", re.IGNORECASE), r"\1 drive"),
    (re.compile(r"(?:পেইস\s*ডাউন|পেশ\s*ডাউন|পেইজ\s*ডাউন|পেজ\s*দাম)"), "পেজ ডাউন"),
    (re.compile(r"(?:পেইস\s*আপ|পেইজ\s*আপ)"), "পেজ আপ"),
    (re.compile(r"\bpage\s+town\b", re.IGNORECASE), "page down"),
    (re.compile(r"(?:স্ক্রোল|ইস্ক্রল)\s*(আপ|ডাউন)"), r"স্ক্রল \1"),
    (re.compile(r"(?:টাইটেল\s+অনুজায়ী|তাইটেল\s+অনুযায়ী|টাইটেল\s+অনুজায়ি)"), "টাইটেল অনুযায়ী"),
)


def normalize_asr_transcript(text: str, is_typing_mode: bool = False) -> str:
    """
    Repairs high-frequency noisy ASR mishearings on Bengali/Banglish/English commands.
    Leaves free dictation unmodified when is_typing_mode is True.
    """
    cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()
    if not cleaned or is_typing_mode:
        return cleaned
    for pattern, repl in _ASR_PHRASE_FIXES:
        cleaned = pattern.sub(repl, cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()
