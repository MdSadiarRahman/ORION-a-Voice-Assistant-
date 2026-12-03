"""
VoiceMate Laptop Agent - Text-to-Speech (TTS) Helper Module.
Provides high-fidelity, thread-safe speech output with support for authentic Bengali (via gTTS)
and native English (via pyttsx3 and Windows SAPI COM) with automatic fallback.
"""
import atexit
import base64
import concurrent.futures
import ctypes
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from typing import Callable, Optional, Tuple


_BENGALI_WORD_HINTS = {
    "ভয়েস": "Voice",
    "ভয়েস": "Voice",
    "মেট": "Mate",
    "সক্রিয়": "shokriyo",
    "সক্রিয়": "shokriyo",
    "শুনছি": "shunchhi",
    "আপনার": "apnar",
    "শতাংশ": "shotangsho",
    "হয়েছে": "hoyechhe",
    "হয়েছে": "hoyechhe",
    "খোলা": "khola",
    "হোয়াটসঅ্যাপ": "WhatsApp",
    "হোয়াটসঅ্যাপ": "WhatsApp",
    "ইউটিউব": "YouTube",
    "গুগল": "Google",
    "জিমেইল": "Gmail",
    "টেলিগ্রাম": "Telegram",
    "ক্রোম": "Chrome",
    "ব্রাউজার": "browser",
    "ল্যাপটপের": "laptop er",
    "ল্যাপটপ": "laptop",
    "ব্যাটারি": "battery",
    "চার্জ": "charge",
    "সার্চ": "search",
    "মেসেজ": "message",
    "অ্যাসিস্ট্যান্ট": "assistant",
    "টাইপিং": "typing",
    "মোড": "mode",
    "ডকুমেন্ট": "document",
    "ফাইল": "file",
    "পাসওয়ার্ড": "password",
    "কম্পিউটার": "computer",
}
_BENGALI_WORD_HINTS = {unicodedata.normalize("NFC", k): v for k, v in _BENGALI_WORD_HINTS.items()}

_BN_INDEP_VOWELS = {
    "অ": "o", "আ": "a", "ই": "i", "ঈ": "i", "উ": "u", "ঊ": "u",
    "ঋ": "ri", "এ": "e", "ঐ": "oi", "ও": "o", "ঔ": "ou",
}

_BN_MATRAS = {
    "া": "a", "ি": "i", "ী": "i", "ু": "u", "ূ": "u",
    "ৃ": "ri", "ে": "e", "ৈ": "oi", "ো": "o", "ৌ": "ou",
}

_BN_CONSONANTS = {
    "ক": "k", "খ": "kh", "গ": "g", "ঘ": "gh", "ঙ": "ng",
    "চ": "ch", "ছ": "chh", "জ": "j", "ঝ": "jh", "ঞ": "n",
    "ট": "t", "ঠ": "th", "ড": "d", "ঢ": "dh", "ণ": "n",
    "ত": "t", "থ": "th", "দ": "d", "ধ": "dh", "ন": "n",
    "প": "p", "ফ": "f", "ব": "b", "ভ": "bh", "ম": "m",
    "য": "j", "র": "r", "ল": "l", "শ": "sh", "ষ": "sh",
    "স": "s", "হ": "h", "\u09dc": "r", "\u09dd": "rh", "\u09df": "y", "ৎ": "t",
}

_BN_CONSONANTS = {unicodedata.normalize("NFC", k): v for k, v in _BN_CONSONANTS.items()}

_BN_MODIFIERS = {"ং": "ng", "ঃ": "h", "ঁ": ""}
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯।", "0123456789.")


def transliterate_bengali_for_tts(text: str) -> str:
    """
    Converts Bengali script into readable Romanized phonetic syllables so
    English OneCore/WinRT voices can speak intelligible fallback audio when
    no native Bengali voice or internet gTTS connection is available.
    """
    normalized = unicodedata.normalize("NFC", text or "").translate(_BN_DIGITS)
    tokens = normalized.split()
    out_tokens = []
    for tok in tokens:
        if tok in _BENGALI_WORD_HINTS:
            out_tokens.append(_BENGALI_WORD_HINTS[tok])
            continue
        chars = list(tok)
        buf = []
        i = 0
        n = len(chars)
        while i < n:
            ch = chars[i]
            if ch in _BN_INDEP_VOWELS:
                buf.append(_BN_INDEP_VOWELS[ch])
            elif ch in _BN_MATRAS:
                buf.append(_BN_MATRAS[ch])
            elif ch in _BN_MODIFIERS:
                buf.append(_BN_MODIFIERS[ch])
            elif ch == "্" or ch == "়":
                pass
            elif ch in _BN_CONSONANTS:
                buf.append(_BN_CONSONANTS[ch])
                nxt = chars[i + 1] if i + 1 < n else ""
                if nxt == "্":
                    i += 1
                elif nxt and nxt not in _BN_MATRAS and nxt not in _BN_MODIFIERS:
                    if nxt in _BN_CONSONANTS or nxt in _BN_INDEP_VOWELS:
                        buf.append("o")
            else:
                buf.append(ch)
            i += 1
        out_tokens.append("".join(buf))
    return " ".join(out_tokens)


class TtsHelper:
    _speak_lock = threading.Lock()

    def __init__(self, on_start: Optional[Callable] = None, on_done: Optional[Callable] = None):
        self.on_start = on_start
        self.on_done = on_done
        self.is_speaking = False
        self._engine = None
        self._engine_initialized: bool = False
        self._has_bengali_voice: bool = False
        self._active_proc: Optional[subprocess.Popen] = None
        self._mci_alias: Optional[str] = None
        self._mci_stop_requested: bool = False
        self._sapi_has_voices: bool = True
        self._speech_seq = 0
        self._winrt_proc: Optional[subprocess.Popen] = None
        self._winrt_out_q: Optional[queue.Queue] = None
        self._winrt_lock = threading.Lock()
        self._atexit_registered: bool = False
        self._gtts_backoff_until: float = 0.0
        self._winmm_mp3_failed: bool = False

    def _init_engine(self):
        if self._engine_initialized:
            return
        self._engine_initialized = True
        try:
            import pyttsx3
            eng = pyttsx3.init()
            eng.setProperty('rate', 160)
            eng.setProperty('volume', 1.0)
            voices = eng.getProperty('voices')
            for voice in voices:
                if 'bengali' in voice.name.lower() or 'bangla' in voice.name.lower():
                    eng.setProperty('voice', voice.id)
                    self._has_bengali_voice = True
                    break
            self._engine = eng
        except Exception:
            self._engine = None

    def prewarm_async(self) -> None:
        """Pre-warms offline/WinRT speech synthesizer in background so first reply has minimal latency."""
        def _warm():
            if sys.platform == "win32":
                with self._winrt_lock:
                    self._ensure_winrt_worker()
            self._init_engine()
        threading.Thread(target=_warm, name="tts-prewarm", daemon=True).start()

    @staticmethod
    def _is_bengali(text: str) -> bool:
        return any('\u0980' <= c <= '\u09FF' for c in text)

    def _play_mci_audio(
        self,
        audio_path: str,
        mci_types: Tuple[Optional[str], ...] = (None,),
        max_wait_s: float = 45.0,
    ) -> bool:
        """
        Low-latency Windows MCI playback via winmm.dll with explicit open-code checks
        and instant interruption via stop_speaking().
        """
        if sys.platform != "win32":
            return False
        try:
            winmm = ctypes.windll.winmm
            alias = f"vm_tts_{self._speech_seq}"
            opened = False
            for mci_type in mci_types:
                if self._mci_stop_requested:
                    return False
                open_cmd = (
                    f'open "{audio_path}" type {mci_type} alias {alias}'
                    if mci_type
                    else f'open "{audio_path}" alias {alias}'
                )
                if winmm.mciSendStringW(open_cmd, None, 0, 0) == 0:
                    opened = True
                    break
            if not opened:
                self._mci_alias = None
                return False

            self._mci_alias = alias
            play_err = winmm.mciSendStringW(f"play {alias}", None, 0, 0)
            if play_err != 0:
                winmm.mciSendStringW(f"close {alias}", None, 0, 0)
                self._mci_alias = None
                return False

            buf = ctypes.create_unicode_buffer(64)
            start_t = time.time()
            while time.time() - start_t < max_wait_s:
                if self._mci_stop_requested:
                    break
                winmm.mciSendStringW(f"status {alias} mode", buf, 64, 0)
                if buf.value.lower() not in ("playing", "seeking"):
                    break
                time.sleep(0.06)

            winmm.mciSendStringW(f"stop {alias}", None, 0, 0)
            winmm.mciSendStringW(f"close {alias}", None, 0, 0)
            self._mci_alias = None
            return not self._mci_stop_requested
        except Exception:
            self._mci_alias = None
            return False

    def _play_mp3_winmm(self, mp3_path: str) -> bool:
        """Attempts zero-subprocess MP3 playback via Windows MCI (winmm.dll)."""
        return self._play_mci_audio(mp3_path, mci_types=(None, "mpegvideo"))

    def _play_wav_winmm(self, wav_path: str) -> bool:
        """Plays WAV audio via Windows MCI with winsound fallback if needed."""
        if self._play_mci_audio(wav_path, mci_types=(None,)):
            return True
        if self._mci_stop_requested or sys.platform != "win32":
            return False
        try:
            import winsound
            winsound.PlaySound(wav_path, winsound.SND_FILENAME)
            return not self._mci_stop_requested
        except Exception:
            return False

    def _play_mp3_powershell_sta(self, mp3_path: str) -> bool:
        """
        Plays an MP3 via PowerShell WPF MediaPlayer in Single-Threaded Apartment (-STA)
        with explicit load/failure events and a hard wall-clock deadline so it never hangs.
        """
        if sys.platform != "win32":
            return False
        safe_path = os.path.abspath(mp3_path).replace("'", "''")
        ps_script = f"""
Add-Type -AssemblyName presentationCore
$path = '{safe_path}'
$player = New-Object System.Windows.Media.MediaPlayer
$player.Volume = 1.0
$script:failed = $false
$script:ended = $false
$player.add_MediaFailed({{ $script:failed = $true }})
$player.add_MediaEnded({{ $script:ended = $true }})
$player.Open([System.Uri]::new($path))
$waitCount = 0
while (-not $player.NaturalDuration.HasTimeSpan -and -not $script:failed -and $waitCount -lt 35) {{
    Start-Sleep -Milliseconds 100
    $waitCount++
}}
if ($script:failed -or -not $player.NaturalDuration.HasTimeSpan -or -not $player.HasAudio) {{
    try {{ $player.Close() }} catch {{}}
    exit 1
}}
$durMs = [int]$player.NaturalDuration.TimeSpan.TotalMilliseconds
$maxWaitMs = [Math]::Min(42000, [Math]::Max(800, $durMs + 2500))
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$player.Play()
while (-not $script:ended -and -not $script:failed -and $player.Position -lt $player.NaturalDuration.TimeSpan -and $sw.ElapsedMilliseconds -lt $maxWaitMs) {{
    Start-Sleep -Milliseconds 120
}}
Start-Sleep -Milliseconds 250
try {{ $player.Stop() }} catch {{}}
try {{ $player.Close() }} catch {{}}
if ($script:failed) {{ exit 1 }}
exit 0
"""
        enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", enc],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._active_proc = proc
        try:
            proc.wait(timeout=45)
        except subprocess.TimeoutExpired:
            proc.kill()
            return False
        finally:
            if self._active_proc is proc:
                self._active_proc = None
        return proc.returncode == 0 and not self._mci_stop_requested

    def _speak_bengali_gtts(self, text: str) -> bool:
        """
        Synthesizes authentic Bengali speech using Google TTS and plays it via
        Windows MCI (winmm.dll), falling back fast when offline or playback codec fails.
        """
        if time.time() < self._gtts_backoff_until or self._winmm_mp3_failed:
            return False
        tmp_path: Optional[str] = None
        ex: Optional[concurrent.futures.ThreadPoolExecutor] = None
        try:
            from gtts import gTTS

            tts = gTTS(text=text, lang='bn', slow=False, timeout=2.2)
            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".mp3")
            os.close(tmp_fd)
            ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            fut = ex.submit(tts.save, tmp_path)
            fut.result(timeout=2.6)
            if self._mci_stop_requested or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) <= 128:
                return False

            if self._play_mp3_winmm(tmp_path):
                return True
            if self._mci_stop_requested:
                return False
            self._winmm_mp3_failed = True
            return False
        except Exception:
            self._gtts_backoff_until = time.time() + 45.0
            return False
        finally:
            if ex is not None:
                try:
                    ex.shutdown(wait=False, cancel_futures=True)
                except Exception:
                    pass
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    def _speak_sapi_com(self, text: str) -> bool:
        """
        Native Windows SAPI COM speech synthesizer fallback.
        Remembers when zero legacy SAPI5 voices exist to avoid repeated cold-start delays.
        """
        if sys.platform != "win32" or not self._sapi_has_voices:
            return False
        try:
            b64_text = base64.b64encode(text.encode("utf-8")).decode("ascii")
            ps_script = f"""
try {{
    $txt = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{b64_text}'))
    $voice = New-Object -ComObject SAPI.SpVoice
    if ($voice.GetVoices().Count -eq 0) {{
        exit 2
    }}
    $null = $voice.Speak($txt)
}} catch {{
    exit 1
}}
"""
            enc = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
            proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._active_proc = proc
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                return False
            finally:
                if self._active_proc is proc:
                    self._active_proc = None
            if proc.returncode == 2:
                self._sapi_has_voices = False
                return False
            return proc.returncode == 0 and not self._mci_stop_requested
        except Exception:
            return False

    def _reset_winrt_worker(self) -> None:
        proc = self._winrt_proc
        self._winrt_proc = None
        self._winrt_out_q = None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write(b"EXIT\n")
                    proc.stdin.flush()
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _ensure_winrt_worker(self) -> bool:
        if self._winrt_proc is not None and self._winrt_proc.poll() is None and self._winrt_out_q is not None:
            return True

        self._reset_winrt_worker()
        ps_worker = r"""
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($op, $resultType) {
    $t = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($op))
    $t.Wait()
    return $t.Result
}
$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
$defaultVoice = $synth.Voice
$bnVoice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object { $_.Language -like 'bn*' } | Select-Object -First 1
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line -or $line -eq "EXIT") { break }
    if ([string]::IsNullOrWhiteSpace($line)) { continue }
    try {
        $parts = $line.Split('|', 4)
        $rawTxt = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($parts[0]))
        $phonTxt = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($parts[1]))
        $isBn = ($parts[2] -eq "1")
        $wavPath = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($parts[3]))
        $useTxt = $rawTxt
        if ($isBn -and $bnVoice) {
            $synth.Voice = $bnVoice
        } else {
            $synth.Voice = $defaultVoice
            if ($isBn) { $useTxt = $phonTxt }
        }
        if ([string]::IsNullOrWhiteSpace($useTxt)) {
            [Console]::Out.WriteLine("ERR|empty")
            [Console]::Out.Flush()
            continue
        }
        $stream = Await ($synth.SynthesizeTextToStreamAsync($useTxt)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
        $size = [uint32]$stream.Size
        if ($size -lt 256) {
            [Console]::Out.WriteLine("ERR|small")
            [Console]::Out.Flush()
            continue
        }
        $reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
        $null = Await ($reader.LoadAsync($size)) ([uint32])
        $bytes = New-Object byte[] $size
        $reader.ReadBytes($bytes)
        [System.IO.File]::WriteAllBytes($wavPath, $bytes)
        [Console]::Out.WriteLine("OK|$size")
        [Console]::Out.Flush()
    } catch {
        [Console]::Out.WriteLine("ERR|synth")
        [Console]::Out.Flush()
    }
}
"""
        enc = base64.b64encode(ps_worker.encode("utf-16le")).decode("ascii")
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        out_q: queue.Queue = queue.Queue()

        def _reader():
            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    out_q.put(raw_line.decode("ascii", errors="ignore").strip())
            except Exception:
                pass
            finally:
                out_q.put("EOF")

        threading.Thread(target=_reader, name="winrt-tts-reader", daemon=True).start()
        self._winrt_proc = proc
        self._winrt_out_q = out_q
        if not self._atexit_registered:
            atexit.register(self._reset_winrt_worker)
            self._atexit_registered = True

        try:
            ready = out_q.get(timeout=10.0)
            if ready != "READY":
                self._reset_winrt_worker()
                return False
            return True
        except Exception:
            self._reset_winrt_worker()
            return False

    def _synthesize_winrt_wav(self, raw_b64: str, phon_b64: str, is_bn: bool, wav_path: str) -> bool:
        wav_b64 = base64.b64encode(wav_path.encode("utf-8")).decode("ascii")
        payload = f"{raw_b64}|{phon_b64}|{1 if is_bn else 0}|{wav_b64}\n".encode("ascii")
        with self._winrt_lock:
            if not self._ensure_winrt_worker():
                return False
            assert self._winrt_proc is not None and self._winrt_out_q is not None
            while not self._winrt_out_q.empty():
                try:
                    self._winrt_out_q.get_nowait()
                except queue.Empty:
                    break
            try:
                assert self._winrt_proc.stdin is not None
                self._winrt_proc.stdin.write(payload)
                self._winrt_proc.stdin.flush()
                resp = self._winrt_out_q.get(timeout=12.0)
            except Exception:
                self._reset_winrt_worker()
                return False
            if not resp.startswith("OK|"):
                if resp == "EOF":
                    self._reset_winrt_worker()
                return False
            return True

    def _speak_winrt_tts(self, text: str) -> bool:
        """
        Windows OneCore / WinRT SpeechSynthesizer fallback -> WAV playback via winmm.
        Reuses a warm persistent PowerShell WinRT worker after the first utterance to
        avoid repeated cold-start CPU spikes on Windows 10/11 laptops.
        """
        if sys.platform != "win32" or not text or self._mci_stop_requested:
            return False
        tmp_wav: Optional[str] = None
        try:
            is_bn = self._is_bengali(text)
            phonetic_text = transliterate_bengali_for_tts(text) if is_bn else text
            raw_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            phon_b64 = base64.b64encode(phonetic_text.encode("utf-8")).decode("ascii")

            fd, tmp_wav = tempfile.mkstemp(suffix=".wav")
            os.close(fd)

            if (
                not self._synthesize_winrt_wav(raw_b64, phon_b64, is_bn, tmp_wav)
                or self._mci_stop_requested
                or not os.path.exists(tmp_wav)
                or os.path.getsize(tmp_wav) <= 256
            ):
                return False
            return self._play_wav_winmm(tmp_wav)
        except Exception:
            return False
        finally:
            if tmp_wav and os.path.exists(tmp_wav):
                try:
                    os.remove(tmp_wav)
                except Exception:
                    pass

    def stop_speaking(self):
        """Interrupts any currently playing TTS subprocess or MCI playback."""
        self._mci_stop_requested = True
        alias = self._mci_alias
        if alias:
            try:
                ctypes.windll.winmm.mciSendStringW(f"stop {alias}", None, 0, 0)
                ctypes.windll.winmm.mciSendStringW(f"close {alias}", None, 0, 0)
            except Exception:
                pass
            self._mci_alias = None
        proc = self._active_proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            self._active_proc = None

    def speak(self, text: str, sync: bool = False):
        """
        Speaks the given text using the best available TTS backend.
        Thread-safe and non-blocking by default. Interrupts stale speech when a new utterance arrives.
        """
        if not text:
            return

        self._speech_seq += 1
        my_seq = self._speech_seq
        self.stop_speaking()
        # Synchronously mark speaking before worker acquisition so mic capture pauses immediately
        self.is_speaking = True

        def _worker():
            with self._speak_lock:
                if my_seq != self._speech_seq:
                    return
                self._mci_stop_requested = False
                self.is_speaking = True
                if self.on_start:
                    try:
                        self.on_start()
                    except Exception:
                        pass

                print(f"[VoiceMate Voice]: {text}", flush=True)
                try:
                    spoken = False
                    is_bn = self._is_bengali(text)

                    # 1. Authentic Bengali TTS via gTTS when Bengali characters are present
                    if is_bn:
                        spoken = self._speak_bengali_gtts(text)

                    # 2. Windows OneCore / WinRT SpeechSynthesizer via warm persistent worker + winmm WAV
                    if not spoken and not self._mci_stop_requested and sys.platform == "win32":
                        spoken = self._speak_winrt_tts(text)

                    # 3. Native pyttsx3 engine for offline English (or Bengali if native voice installed)
                    if not spoken and not self._mci_stop_requested:
                        self._init_engine()
                        if self._engine and (not is_bn or self._has_bengali_voice):
                            try:
                                self._engine.say(text)
                                self._engine.runAndWait()
                                spoken = True
                            except Exception:
                                pass

                    # 4. Windows SAPI COM fallback
                    if not spoken and not self._mci_stop_requested:
                        spoken = self._speak_sapi_com(text)
                finally:
                    if my_seq == self._speech_seq:
                        self.is_speaking = False
                        if self.on_done:
                            try:
                                self.on_done()
                            except Exception:
                                pass

        if sync:
            _worker()
        else:
            try:
                t = threading.Thread(target=_worker, daemon=True)
                t.start()
            except Exception:
                if my_seq == self._speech_seq:
                    self.is_speaking = False
                    if self.on_done:
                        try:
                            self.on_done()
                        except Exception:
                            pass

    def shutdown(self):
        self.stop_speaking()
        self.is_speaking = False
        self._reset_winrt_worker()
        if self._engine:
            try:
                self._engine.stop()
            except Exception:
                pass


# Alias for backward-compatible naming across modules
TTSHelper = TtsHelper
