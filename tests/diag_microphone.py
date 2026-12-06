import math
import struct
import sys
import traceback
import json

print("=" * 60)
print("VISION STANDALONE MICROPHONE DIAGNOSTIC")
print("=" * 60)
print(f"Python Executable: {sys.executable}")
print(f"Python Version: {sys.version}")

# Read vision_config.json
try:
    with open("vision_config.json", "r", encoding="utf-8") as f:
        config = json.load(f)
    print("\nVISION Config Microphone Settings:")
    print(f"  microphone_device_index: {config.get('microphone_device_index')}")
    print(f"  energy_threshold: {config.get('energy_threshold')}")
    print(f"  pause_threshold: {config.get('pause_threshold')}")
    print(f"  phrase_threshold: {config.get('phrase_threshold')}")
    print(f"  non_speaking_duration: {config.get('non_speaking_duration')}")
except Exception as e:
    print(f"Failed to read vision_config.json: {e}")

# Check PyAudio
p = None
try:
    import pyaudio
    p = pyaudio.PyAudio()
    print("\nPyAudio successfully imported and initialized.")
except Exception as e:
    print(f"\n[ERROR] PyAudio import/init failed: {e}")
    traceback.print_exc()

# Check SpeechRecognition
sr = None
try:
    import speech_recognition as sr
    print("SpeechRecognition successfully imported.")
    print(f"SpeechRecognition version: {sr.__version__}")
except Exception as e:
    print(f"\n[ERROR] SpeechRecognition import failed: {e}")
    traceback.print_exc()

default_host_api = None
default_input_device_index = None

if p:
    try:
        count = p.get_device_count()
        print(f"\nTotal Audio Devices Detected: {count}")

        try:
            default_info = p.get_default_input_device_info()
            default_input_device_index = default_info.get("index")
            print(f"\n>>> Windows Default Input Device (Index {default_input_device_index}):")
            print(f"    Name: {default_info.get('name')}")
            print(f"    Channels: {default_info.get('maxInputChannels')}")
            print(f"    Default Sample Rate: {default_info.get('defaultSampleRate')} Hz")
            print(f"    Host API Index: {default_info.get('hostApi')}")
        except Exception as e:
            print(f"\n[WARNING] Could not get default input device: {e}")

        print("\nAll Available Input Devices:")
        print("-" * 75)
        print(f"{'Idx':<4} | {'Channels':<8} | {'Sample Rate':<12} | {'Device Name'}")
        print("-" * 75)
        
        input_devices = []
        for i in range(count):
            try:
                info = p.get_device_info_by_index(i)
                max_inputs = info.get("maxInputChannels", 0)
                if max_inputs > 0:
                    input_devices.append((i, info))
                    name = info.get("name", "Unknown")
                    rate = info.get("defaultSampleRate", 0)
                    is_def = " [DEFAULT]" if i == default_input_device_index else ""
                    print(f"{i:<4} | {max_inputs:<8} | {int(rate):<12} | {name}{is_def}")
            except Exception as e:
                print(f"Error querying device {i}: {e}")
        print("-" * 75)

    except Exception as e:
        print(f"Device enumeration error: {e}")
        traceback.print_exc()

# Compare with SpeechRecognition device list
if sr:
    try:
        sr_mics = sr.Microphone.list_microphone_names()
        print(f"\nSpeechRecognition.Microphone.list_microphone_names() ({len(sr_mics)} items):")
        for idx, name in enumerate(sr_mics):
            is_def = " [DEFAULT]" if idx == default_input_device_index else ""
            print(f"  [{idx}] {name}{is_def}")
    except Exception as e:
        print(f"SpeechRecognition list_microphone_names error: {e}")
        traceback.print_exc()

# Test opening selected microphone (configured or default)
target_idx = config.get("microphone_device_index")
if target_idx is None:
    target_idx = default_input_device_index

print(f"\nTesting Microphone Access on Target Index: {target_idx}")

# PyAudio direct capture test
if p and target_idx is not None:
    try:
        dev_info = p.get_device_info_by_index(target_idx)
        rate = int(dev_info.get("defaultSampleRate", 16000))
        # Ensure 16000 or 44100
        channels = 1
        print(f"\n[PyAudio Direct Test] Opening device {target_idx} at {rate}Hz, 1 channel, 16-bit PCM...")
        stream = p.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            input=True,
            input_device_index=target_idx,
            frames_per_buffer=1024
        )
        print("[PyAudio Direct Test] Stream opened successfully! Recording 2 seconds of audio...")
        
        frames = []
        for _ in range(int(rate / 1024 * 2)):
            data = stream.read(1024, exception_on_overflow=False)
            frames.append(data)
            
        stream.stop_stream()
        stream.close()
        print("[PyAudio Direct Test] Capture completed and stream closed cleanly.")

        # Compute RMS
        raw_bytes = b"".join(frames)
        shorts = struct.unpack(f"{len(raw_bytes)//2}h", raw_bytes)
        sum_sq = sum(s * s for s in shorts)
        rms = math.sqrt(sum_sq / max(1, len(shorts)))
        peak = max(abs(s) for s in shorts) if shorts else 0
        
        print(f"[PyAudio Direct Test] Captured {len(shorts)} samples (~2.0s).")
        print(f"[PyAudio Direct Test] RMS Level: {rms:.2f}")
        print(f"[PyAudio Direct Test] Peak Amplitude: {peak} (Max possible 32767)")
        if rms < 10.0:
            print("[PyAudio Direct Test] Audio Status: SILENCE / DEAD MIC (RMS < 10)")
        elif rms < 50.0:
            print("[PyAudio Direct Test] Audio Status: VERY QUIET / AMBIENT NOISE ONLY")
        else:
            print("[PyAudio Direct Test] Audio Status: ACTIVE AUDIO DETECTED (RMS >= 50)")

    except Exception as e:
        print(f"[PyAudio Direct Test] Failed with exception: {e}")
        traceback.print_exc()

# SpeechRecognition Microphone test
if sr:
    try:
        print(f"\n[SpeechRecognition Test] Testing sr.Microphone(device_index={target_idx})...")
        mic = sr.Microphone(device_index=target_idx)
        rec = sr.Recognizer()
        print("[SpeechRecognition Test] Opening microphone with context manager (1.5s ambient noise adjustment)...")
        with mic as source:
            print(f"  Source format: sample_rate={source.SAMPLE_RATE}, sample_width={source.SAMPLE_WIDTH}")
            rec.adjust_for_ambient_noise(source, duration=1.0)
            print(f"  Calibrated Energy Threshold: {rec.energy_threshold:.2f}")
            print("  Recording short audio chunk (timeout=3s, phrase_limit=2s)...")
            try:
                audio = rec.listen(source, timeout=3, phrase_time_limit=2)
                raw_audio_len = len(audio.get_raw_data())
                print(f"  SpeechRecognition captured audio: {raw_audio_len} raw bytes.")
                # Calculate RMS of audio
                raw_data = audio.get_raw_data()
                shorts = struct.unpack(f"{len(raw_data)//2}h", raw_data)
                sum_sq = sum(s * s for s in shorts)
                sr_rms = math.sqrt(sum_sq / max(1, len(shorts)))
                print(f"  SpeechRecognition Audio RMS: {sr_rms:.2f}")
            except sr.WaitTimeoutError:
                print("  [SpeechRecognition Test] No speech detected within 3 seconds (WaitTimeoutError - normal if silent).")
            except Exception as e:
                print(f"  [SpeechRecognition Test] listen error: {e}")
                traceback.print_exc()
        print("[SpeechRecognition Test] Microphone context manager closed successfully.")
    except Exception as e:
        print(f"[SpeechRecognition Test] Failed with exception: {e}")
        traceback.print_exc()

if p:
    p.terminate()

print("\n" + "=" * 60)
print("DIAGNOSTIC COMPLETE")
print("=" * 60)
