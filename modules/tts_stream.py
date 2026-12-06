"""
VISION AI - Streaming Text-to-Speech & Instant Barge-In Engine
Handles low-latency sentence-level speech synthesis, concurrent audio playback,
instant stop-speaking interruption (barge-in via voice keyword or keyboard key),
and visual state synchronization.
"""

import asyncio
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Optional, Callable, Generator, List, Tuple, Any

try:
    import pygame
    HAS_PYGAME = True
except Exception:
    HAS_PYGAME = False

try:
    import edge_tts
    HAS_EDGE = True
except Exception:
    HAS_EDGE = False

try:
    import speech_recognition as sr
    HAS_SR = True
except Exception:
    HAS_SR = False

from modules.sound import play_interrupt_cue


# Common abbreviations that should NOT trigger a sentence split
ABBREVIATIONS = {
    "mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "vs.",
    "e.g.", "i.e.", "etc.", "approx.", "dept.", "est.", "fig.",
    "inc.", "ltd.", "co.", "jan.", "feb.", "mar.", "apr.", "jun.",
    "jul.", "aug.", "sep.", "sept.", "oct.", "nov.", "dec."
}

# Barge-in keywords that immediately halt assistant speech
BARGE_IN_KEYWORDS = {
    "stop", "be quiet", "stop speaking", "stop talking", "cancel", "enough", "pause",
    "quiet", "shut up", "shutup", "that's enough", "thats enough",
    "stop it", "stop now", "listen", "continue", "ruk jao", "ruko",
    "chup", "chup raho", "chup ho jao", "bas karo", "bas",
    "halt", "silence", "shh", "shhh", "stopp", "top", "hold on", "wait", "exit", "quit"
}


def clean_text_for_speech(text: str) -> str:
    """
    Cleans raw LLM markdown output into natural, readable prose for text-to-speech.
    Removes asterisks, backticks, bullet characters, headers, and noisy formatting.
    """
    if not text:
        return ""
    t = str(text)
    # Remove code blocks entirely
    t = re.sub(r"```[\s\S]*?```", " ", t)
    # Remove inline code formatting backticks
    t = re.sub(r"`([^`]+)`", r"\1", t)
    # Remove bold / italic markdown markers (***text***, **text**, *text*, ___text___, __text__)
    t = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", t)
    t = re.sub(r"_{1,3}([^_]+)_{1,3}", r"\1", t)
    # Remove markdown header hashes (# Header -> Header)
    t = re.sub(r"^\s*#{1,6}\s*", "", t, flags=re.MULTILINE)
    # Remove bullet markers (- item, * item, + item)
    t = re.sub(r"^\s*[-*+]\s+", "", t, flags=re.MULTILINE)
    # Remove numbered list prefixes (1. item -> item)
    t = re.sub(r"^\s*\d+\.\s+", "", t, flags=re.MULTILINE)
    # Convert web links to simple spoken form
    t = re.sub(r"https?://\S+", "link", t)
    # Normalize excessive dashes, underscores, and spacing
    t = re.sub(r"[-_=]{3,}", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def split_stream_into_sentences(token_generator: Generator[str, None, None],
                                cancel_event: threading.Event) -> Generator[str, None, None]:
    """
    Consumes tokens from an LLM stream and yields complete, natural sentences as soon as they form.
    Avoids splitting on common abbreviations and decimals.
    """
    buffer = ""
    search_pos = 0

    for token in token_generator:
        if cancel_event.is_set():
            break
        buffer += token

        # Process complete sentences in buffer
        while True:
            # Look for sentence delimiters: . ! ? followed by space, newline, or end
            match = re.search(r"([.!?])(?:\s+|\n+|$)", buffer[search_pos:])
            if not match:
                break

            punct_idx = search_pos + match.start(1)
            end_pos = search_pos + match.end()
            candidate = buffer[:punct_idx + 1].strip()

            # Check if this ending punctuation is part of an abbreviation (e.g., "Dr.")
            words = candidate.split()
            last_word = words[-1].lower() if words else ""
            if last_word in ABBREVIATIONS:
                # Part of abbreviation; skip past this punctuation and continue searching
                search_pos = end_pos
                continue

            # Check for decimals (e.g. 3.14)
            if match.group(1) == "." and punct_idx > 0 and punct_idx < len(buffer) - 1:
                if buffer[punct_idx - 1].isdigit() and buffer[punct_idx + 1].isdigit():
                    search_pos = end_pos
                    continue

            cleaned = clean_text_for_speech(candidate)
            if cleaned and len(cleaned) > 2:
                yield cleaned

            # Advance buffer past the matched sentence and reset search_pos
            buffer = buffer[end_pos:]
            search_pos = 0

    # Yield remaining text in buffer after stream ends
    remaining = clean_text_for_speech(buffer)
    if remaining and not cancel_event.is_set():
        yield remaining


def synthesize_sapi_direct(text: str, output_path: str) -> bool:
    """
    Synthesizes speech directly in-process via Windows SAPI.SpVoice into a WAV file.
    Initializes COM on worker threads safely via pythoncom.CoInitialize().
    """
    if not sys.platform.startswith("win"):
        return False
    com_inited = False
    stream = None
    try:
        try:
            import pythoncom
            pythoncom.CoInitialize()
            com_inited = True
        except Exception:
            pass
        import win32com.client
        abs_path = os.path.abspath(output_path)
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Open(abs_path, 3)  # 3 = SSFMCreateForWrite
        speaker.AudioOutputStream = stream
        speaker.Speak(text)
        stream.Close()
        stream = None
        return os.path.exists(abs_path) and os.path.getsize(abs_path) > 1000
    except Exception as e:
        print(f"[OfflineTTS SAPI] Error: {e}")
        return False
    finally:
        if stream is not None:
            try:
                stream.Close()
            except Exception:
                pass
        if com_inited:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass


def synthesize_offline_windows(text: str, output_path: str) -> bool:
    """
    Synthesizes speech using native Windows 10/11 OneCore natural speech synthesis into a WAV file.
    Guaranteed to work 100% offline on any Windows 10 or Windows 11 system with zero internet connection.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        abs_path = os.path.abspath(output_path).replace("'", "''")
        escaped_text = text.replace("'", "''").replace('"', '`"').replace("\n", " ").strip()
        ps_code = f"""
$stream = $null
try {{
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = [System.WindowsRuntimeSystemExtensions].GetMethods() | ? {{ $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }}[0]
    function Await($WinRtTask, $ResultType) {{
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        $netTask.Result
    }}

    [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media, ContentType = WindowsRuntime] | Out-Null
    $synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
    $op = $synth.SynthesizeTextToStreamAsync('{escaped_text}')
    $stream = Await $op ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])

    $outPath = [System.IO.Path]::GetFullPath('{abs_path}')
    $netStream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
    $fileStream = [System.IO.File]::Create($outPath)
    $netStream.CopyTo($fileStream)
    $fileStream.Close()
    $netStream.Close()
    exit 0
}} catch {{
    # Fallback to SAPI5 System.Speech if WinRT is unavailable
    try {{
        Add-Type -AssemblyName System.Speech
        $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
        $s.SetOutputToWaveFile('{abs_path}')
        $s.Speak('{escaped_text}')
        $s.Dispose()
        exit 0
    }} catch {{
        exit 1
    }}
}}
"""
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_code]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=12, creationflags=flags)
        if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            return True
        else:
            if res.stderr:
                print(f"[OfflineTTS] PowerShell stderr: {res.stderr.strip()[:160]}")
    except Exception as e:
        print("[OfflineTTS] Error:", e)
    return False


class StreamingTTSManager:
    """
    Manages low-latency sentence-level speech synthesis, asynchronous playback,
    and instantaneous stop-speaking interruption (barge-in).
    """

    def __init__(self,
                 voice: str = "en-US-ChristopherNeural",
                 rate: str = "-12%",
                 pitch: str = "-18Hz",
                 volume: str = "+35%",
                 edge_timeout: float = 8.0,
                 state_callback: Optional[Callable[..., None]] = None,
                 microphone_factory: Optional[Callable[[], Any]] = None,
                 recognizer_factory: Optional[Callable[[], Any]] = None,
                 audio_lock: Optional[threading.Lock] = None):
        self.voice = voice
        self.rate = rate
        self.pitch = pitch
        self.volume = volume
        self.edge_timeout = float(edge_timeout)
        self.state_callback = state_callback
        self.microphone_factory = microphone_factory
        self.recognizer_factory = recognizer_factory

        # Threading state & coordination events
        self.cancel_event = threading.Event()
        self.is_playing = threading.Event()
        self.audio_lock = audio_lock or threading.RLock()
        self._speech_lock = threading.Lock()
        self.temp_files_lock = threading.Lock()
        self.active_temp_files: List[str] = []
        self.last_error: str = ""
        self._shutdown_requested = False

        self._ensure_pygame_initialized()

    def _ensure_pygame_initialized(self) -> bool:
        """Initializes pygame audio mixer if available."""
        if HAS_PYGAME:
            try:
                if not pygame.mixer.get_init():
                    self._set_state("tts_initializing", tts_state="TTS INITIALIZING")
                    pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=2048)
                return bool(pygame.mixer.get_init())
            except Exception as e:
                self.last_error = f"Pygame mixer init failed: {e}"
                print(f"[StreamingTTS] {self.last_error}")
        return False

    def update_config(self, voice: Optional[str] = None, rate: Optional[str] = None,
                      pitch: Optional[str] = None, volume: Optional[str] = None):
        """Update voice configuration parameters dynamically."""
        if voice: self.voice = voice
        if rate: self.rate = rate
        if pitch: self.pitch = pitch
        if volume: self.volume = volume

    def _set_state(self, state: str, text: str = "", result: str = "", tts_state: str = "", error: str = ""):
        """Invokes external visual state callback if registered."""
        if self.state_callback:
            try:
                self.state_callback(state, text=text, result=result, tts_state=tts_state, error=error)
            except TypeError:
                try:
                    self.state_callback(state, text, result)
                except Exception:
                    pass
            except Exception:
                pass

    def _create_temp_audio_file(self, suffix: str = ".mp3") -> str:
        """Creates and tracks a unique temporary audio file for synthesis."""
        fname = f"vision_tts_{os.getpid()}_{uuid.uuid4().hex[:10]}{suffix}"
        path = os.path.join(tempfile.gettempdir(), fname)
        with open(path, "wb") as f:
            pass
        with self.temp_files_lock:
            self.active_temp_files.append(path)
        return path

    def _cleanup_temp_file(self, path: Optional[str]) -> bool:
        """Safely removes an audio temporary file with retry and error reporting."""
        if not path:
            return True
        last_err = None
        removed = not os.path.exists(path)
        if not removed:
            for _ in range(4):
                try:
                    os.remove(path)
                    removed = True
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    time.sleep(0.04)
        with self.temp_files_lock:
            if removed and path in self.active_temp_files:
                self.active_temp_files.remove(path)
        if not removed and last_err is not None:
            print(f"[StreamingTTS] Temp cleanup error ({os.path.basename(path)}): {last_err}")
        return removed

    def _cleanup_all_temp_files(self):
        """Removes all tracked temporary audio files."""
        with self.temp_files_lock:
            paths = list(self.active_temp_files)
        for p in paths:
            self._cleanup_temp_file(p)

    async def _synthesize_edge_async(self, text: str, output_path: str):
        """Generates neural speech audio using Microsoft Edge-TTS."""
        comm = edge_tts.Communicate(
            text=text,
            voice=self.voice,
            rate=self.rate,
            pitch=self.pitch,
            volume=self.volume
        )
        await comm.save(output_path)

    def _synthesize_sentence(self, text: str) -> Optional[str]:
        """
        Synthesizes a sentence into a temporary audio file.
        Uses Edge-TTS primary (configurable timeout) with offline Windows SAPI & OneCore fallbacks.
        """
        if self.cancel_event.is_set() or self._shutdown_requested:
            return None
        cleaned = (text or "").strip()
        if not cleaned:
            return None

        out_path = self._create_temp_audio_file(".mp3")
        success = False
        edge_err = ""

        if HAS_EDGE:
            try:
                asyncio.run(asyncio.wait_for(self._synthesize_edge_async(cleaned, out_path), timeout=self.edge_timeout))
                if os.path.exists(out_path) and os.path.getsize(out_path) > 500:
                    success = True
            except asyncio.TimeoutError:
                edge_err = f"Edge-TTS timed out after {self.edge_timeout:.1f}s"
            except Exception as e:
                edge_err = f"Edge-TTS error: {e}"
        else:
            edge_err = "edge-tts package unavailable"

        if not success:
            self._cleanup_temp_file(out_path)
            wav_path = self._create_temp_audio_file(".wav")
            if synthesize_sapi_direct(cleaned, wav_path):
                return wav_path
            if synthesize_offline_windows(cleaned, wav_path):
                return wav_path
            self._cleanup_temp_file(wav_path)
            self.last_error = f"All TTS engines failed ({edge_err}; offline SAPI/OneCore failed)"
            return None

        return out_path

    def interrupt(self, reason: str = "user"):
        """
        Instantly halts speech playback, clears pending queues, signals generator cancellation,
        and triggers sci-fi interrupt sound.
        """
        if self.cancel_event.is_set():
            return

        print(f"\n[Barge-In] Speech playback interrupted immediately ({reason})!")
        self.cancel_event.set()
        self.is_playing.clear()

        # Immediately halt & unload Pygame audio playback
        if HAS_PYGAME:
            try:
                if pygame.mixer.get_init():
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
            except Exception:
                pass

        # Play short audio feedback cue
        play_interrupt_cue()

        # Update visual HUD state to interrupted
        self._set_state("interrupted", tts_state="SPEECH INTERRUPTED")

    def shutdown(self):
        """Stops any active playback, releases mixer, and cleans up all temporary files."""
        self._shutdown_requested = True
        self.interrupt(reason="shutdown")
        if HAS_PYGAME:
            try:
                if pygame.mixer.get_init():
                    pygame.mixer.quit()
            except Exception:
                pass
        self._cleanup_all_temp_files()

    def _keyboard_monitor(self):
        """Global non-blocking keyboard & UI stop trigger listener thread."""
        interrupt_file = os.path.join(tempfile.gettempdir(), "vision_interrupt.flag")
        try:
            import msvcrt
            import ctypes
            user32 = ctypes.windll.user32 if sys.platform.startswith("win") else None
            # Strict global stop key: VK_ESCAPE (0x1B). NEVER Space (0x20) or S (0x53) to prevent false interrupts!
            VK_STOP_KEYS = (0x1B,)

            while self.is_playing.is_set() and not self.cancel_event.is_set():
                # Check for UI trigger file (written when user clicks [■ STOP] button in HUD)
                if os.path.exists(interrupt_file):
                    try:
                        os.remove(interrupt_file)
                    except Exception:
                        pass
                    self.interrupt(reason="UI stop button")
                    return

                # Global Windows keyboard state (works across all windows/apps)
                if user32:
                    for vk in VK_STOP_KEYS:
                        if user32.GetAsyncKeyState(vk) & 0x8000:
                            self.interrupt(reason=f"global key press (0x{vk:02X})")
                            return

                if msvcrt and msvcrt.kbhit():
                    ch = msvcrt.getch()
                    if ch == b'\x1b':
                        self.interrupt(reason="console escape key")
                        return

                time.sleep(0.02)
        except Exception:
            pass

    def _voice_monitor(self):
        """Background listener thread monitoring for spoken barge-in keywords during speech."""
        if not HAS_SR or not self.microphone_factory or not self.recognizer_factory:
            return
        try:
            recognizer = self.recognizer_factory()
            recognizer.pause_threshold = 0.25
            recognizer.phrase_threshold = 0.15
            recognizer.non_speaking_duration = 0.15
            recognizer.dynamic_energy_threshold = False

            try:
                mic_src = self.microphone_factory()
            except Exception:
                return

            # Non-blocking audio lock: never contend with safe_listen or hang the mic
            if not self.audio_lock.acquire(blocking=False):
                return
            try:
                with mic_src as source:
                    try:
                        recognizer.energy_threshold = 160
                    except Exception:
                        pass

                    while self.is_playing.is_set() and not self.cancel_event.is_set():
                        try:
                            audio = recognizer.listen(source, timeout=0.35, phrase_time_limit=1.0)
                            if not self.is_playing.is_set() or self.cancel_event.is_set():
                                return

                            heard = ""
                            try:
                                heard = recognizer.recognize_google(audio, language="en-IN").strip().lower()
                            except Exception:
                                heard = ""

                            if not self.is_playing.is_set():
                                return

                            if heard:
                                # Strict barge-in words to prevent laptop speaker false triggers
                                STRICT_STOP = {"stop", "cancel", "shut up", "be quiet", "enough", "ruk jao", "chup", "halt"}
                                if any(k in heard for k in STRICT_STOP):
                                    print(f"\n[Barge-In Monitor] Stop keyword heard: '{heard}'")
                                    self.interrupt(reason=f"voice keyword '{heard}'")
                                    return
                        except sr.WaitTimeoutError:
                            continue
                        except Exception:
                            pass
            finally:
                try:
                    self.audio_lock.release()
                except Exception:
                    pass
        except Exception as e:
            print(f"[StreamingTTS] Voice monitor note: {e}")

    def _play_single_file(self, filepath: str, sentence: str = "") -> bool:
        """
        Plays one audio file via pygame mixer with millisecond-level interrupt checking.
        Emits SPEAKING state only after playback actually begins.
        """
        if self.cancel_event.is_set() or self._shutdown_requested:
            return False

        if HAS_PYGAME:
            try:
                if not self._ensure_pygame_initialized():
                    raise RuntimeError(self.last_error or "Pygame mixer not initialized")
                pygame.mixer.music.load(filepath)
                try:
                    pygame.mixer.music.play()
                    self._set_state("speaking", result=sentence, tts_state="SPEAKING")

                    t_timeout = time.time() + 60.0
                    while pygame.mixer.music.get_busy() and time.time() < t_timeout:
                        if self.cancel_event.is_set() or self._shutdown_requested:
                            pygame.mixer.music.stop()
                            return False
                        time.sleep(0.015)

                    return not self.cancel_event.is_set()
                finally:
                    try:
                        pygame.mixer.music.stop()
                    except Exception:
                        pass
                    try:
                        pygame.mixer.music.unload()
                    except Exception:
                        pass
            except Exception as e:
                self.last_error = f"Pygame playback error: {e}"
                print(f"[StreamingTTS] Pygame playback warning: {e}")

        # Windows PowerShell playback fallback if Pygame fails
        if sys.platform.startswith("win"):
            proc = None
            try:
                abs_path = os.path.abspath(filepath).replace("'", "''")
                cmd = [
                    "powershell", "-NoProfile", "-NonInteractive", "-Command",
                    f"Add-Type -AssemblyName presentationCore; "
                    f"$m = New-Object System.Windows.Media.MediaPlayer; "
                    f"try {{ "
                    f"  $m.Open([System.Uri]'{abs_path}'); "
                    f"  $m.Play(); "
                    f"  Start-Sleep -Milliseconds 200; "
                    f"  while ($m.NaturalDuration.HasTimeSpan -eq $false -or $m.Position -lt $m.NaturalDuration.TimeSpan) {{ "
                    f"    Start-Sleep -Milliseconds 40 "
                    f"  }} "
                    f"}} finally {{ $m.Stop(); $m.Close() }}"
                ]
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
                self._set_state("speaking", result=sentence, tts_state="SPEAKING")
                while proc.poll() is None:
                    if self.cancel_event.is_set() or self._shutdown_requested:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.5)
                        except Exception:
                            proc.kill()
                        return False
                    time.sleep(0.02)
                if proc.returncode != 0:
                    stderr_txt = (proc.stderr.read() or b"").decode("utf-8", errors="ignore").strip()
                    self.last_error = f"Fallback MediaPlayer failed (rc={proc.returncode}): {stderr_txt[:120]}"
                    return False
                self.last_error = ""
                return not self.cancel_event.is_set()
            except Exception as e:
                self.last_error = f"Fallback playback error: {e}"
                print(f"[StreamingTTS] Fallback playback warning: {e}")

        return False

    def speak_stream(self, sentence_generator: Generator[str, None, None]) -> Tuple[bool, str]:
        """
        Synthesizes and plays a stream of sentences concurrently.
        Serializes speech via _speech_lock so overlapping responses never interleave;
        cancels any prior active utterance if superseded.
        Returns: (was_interrupted: bool, full_spoken_text: str)
        """
        if self._shutdown_requested:
            return False, ""

        if self.is_playing.is_set():
            self.interrupt(reason="superseded by newer response")

        with self._speech_lock:
            self.cancel_event.clear()
            self.is_playing.set()
            self.last_error = ""
            self._set_state("generating_speech", tts_state="GENERATING SPEECH")

            audio_queue: queue.Queue = queue.Queue(maxsize=4)
            synthesis_done = threading.Event()
            accumulated_sentences: List[str] = []

            # Start barge-in listeners
            kb_thread = threading.Thread(target=self._keyboard_monitor, daemon=True)
            kb_thread.start()
            voice_thread = threading.Thread(target=self._voice_monitor, daemon=True)
            voice_thread.start()

            def _synthesizer_worker():
                try:
                    for sentence in sentence_generator:
                        if self.cancel_event.is_set() or self._shutdown_requested:
                            break
                        accumulated_sentences.append(sentence)
                        try:
                            audio_path = self._synthesize_sentence(sentence)
                        except Exception as synth_err:
                            self.last_error = f"TTS synthesis error: {synth_err}"
                            audio_path = None
                        if audio_path and not self.cancel_event.is_set():
                            audio_queue.put((audio_path, sentence))
                        else:
                            if not self.cancel_event.is_set() and not audio_path and not self.last_error:
                                self.last_error = "TTS synthesis returned no audio."
                            if audio_path:
                                self._cleanup_temp_file(audio_path)
                except Exception as gen_err:
                    self.last_error = f"TTS stream error: {gen_err}"
                finally:
                    synthesis_done.set()

            synth_thread = threading.Thread(target=_synthesizer_worker, daemon=True)
            synth_thread.start()

            was_interrupted = False

            try:
                while not self.cancel_event.is_set() and not self._shutdown_requested:
                    try:
                        audio_path, sentence = audio_queue.get(timeout=0.08)
                    except queue.Empty:
                        if synthesis_done.is_set():
                            break
                        continue

                    if self.cancel_event.is_set() or self._shutdown_requested:
                        self._cleanup_temp_file(audio_path)
                        was_interrupted = True
                        break

                    print(f"vision: {sentence}")
                    ok = self._play_single_file(audio_path, sentence=sentence)
                    self._cleanup_temp_file(audio_path)

                    if self.cancel_event.is_set() or self._shutdown_requested:
                        was_interrupted = True
                        break
                    if not ok:
                        if not self.last_error:
                            self.last_error = "TTS audio playback failed."
                        break

            finally:
                self.is_playing.clear()
                if self.cancel_event.is_set():
                    was_interrupted = True

                if voice_thread.is_alive():
                    voice_thread.join(timeout=0.45)
                if kb_thread.is_alive():
                    kb_thread.join(timeout=0.2)
                if synth_thread.is_alive():
                    synth_thread.join(timeout=2.5)

                while not audio_queue.empty():
                    try:
                        p, _ = audio_queue.get_nowait()
                        self._cleanup_temp_file(p)
                    except Exception:
                        pass
                self._cleanup_all_temp_files()

                if was_interrupted:
                    self._set_state("interrupted", tts_state="SPEECH INTERRUPTED")
                elif self.last_error:
                    self._set_state("tts_error", tts_state="TTS ERROR", error=self.last_error)
                else:
                    self._set_state("playback_complete", tts_state="PLAYBACK COMPLETE")

            full_text = " ".join(accumulated_sentences).strip()
            return was_interrupted, full_text

    def speak_text(self, text: str) -> Tuple[bool, str]:
        """
        Speaks a single text utterance with the exact same interruptible barge-in engine.
        Splits into sentence chunks so the first sentence synthesizes and plays immediately.
        """
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return False, ""

        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', cleaned) if s.strip()]
        if not sentences:
            sentences = [cleaned]

        def sentence_gen():
            for s in sentences:
                yield s

        return self.speak_stream(sentence_gen())
