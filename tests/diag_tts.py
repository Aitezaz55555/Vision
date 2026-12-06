import asyncio
import os
import sys
import tempfile
import time
import traceback
import subprocess

# Ensure repo root is on sys.path
repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

print("=" * 60)
print("VISION STANDALONE TTS & PLAYBACK DIAGNOSTIC")
print("=" * 60)
print(f"Python Executable: {sys.executable}")
print(f"Python Version: {sys.version}")

test_sentence = "This is a diagnostic test of the Vision speech synthesis pipeline."

# ----------------------------------------------------
# A & B & C & D & E: Edge-TTS Connectivity & Synthesis
# ----------------------------------------------------
print("\n" + "-" * 50)
print("TEST A, B, C, D, E: Edge-TTS Connectivity & Synthesis")
print("-" * 50)

edge_output_path = os.path.join(tempfile.gettempdir(), "vision_test_edge.mp3")
if os.path.exists(edge_output_path):
    try:
        os.remove(edge_output_path)
    except Exception:
        pass

edge_success = False
try:
    import edge_tts
    print(f"[A] edge_tts module imported successfully. Version: {getattr(edge_tts, '__version__', 'unknown')}")
    
    voice = "en-US-ChristopherNeural"
    rate = "-12%"
    pitch = "-18Hz"
    volume = "+0%"
    print(f"[B] Attempting synthesis with voice='{voice}', rate='{rate}', pitch='{pitch}', volume='{volume}'...")
    
    t0 = time.time()
    async def run_edge():
        comm = edge_tts.Communicate(text=test_sentence, voice=voice, rate=rate, pitch=pitch, volume=volume)
        await comm.save(edge_output_path)

    asyncio.run(asyncio.wait_for(run_edge(), timeout=10.0))
    elapsed = time.time() - t0
    print(f"[B] Edge-TTS synthesis completed in {elapsed:.2f}s.")
    
    # C: File existence
    if os.path.exists(edge_output_path):
        size = os.path.getsize(edge_output_path)
        print(f"[C] Generated file exists: {edge_output_path}")
        print(f"[D] Generated file size: {size} bytes")
        
        # E: File format check
        with open(edge_output_path, "rb") as f:
            header = f.read(10)
        # Check for ID3 or MP3 sync word (0xFF 0xFB / 0xFA / etc.)
        is_id3 = header.startswith(b"ID3")
        is_mp3_sync = (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0)
        print(f"[E] File header bytes: {header.hex()}")
        if is_id3 or is_mp3_sync:
            print("[E] Format verified: Valid MP3 format (ID3 / MPEG Audio Sync)")
            edge_success = True
        else:
            print("[E] Format warning: Header does not match typical MP3 signature!")
    else:
        print(f"[C] [FAILED] Generated file does not exist: {edge_output_path}")

except Exception as e:
    print(f"[B] [FAILED] Edge-TTS error: {e}")
    traceback.print_exc()

# ----------------------------------------------------
# F: Offline Windows SAPI / OneCore Synthesis
# ----------------------------------------------------
print("\n" + "-" * 50)
print("TEST F: Offline Windows Speech Synthesis")
print("-" * 50)

sapi_output_path = os.path.join(tempfile.gettempdir(), "vision_test_sapi.wav")
if os.path.exists(sapi_output_path):
    try:
        os.remove(sapi_output_path)
    except Exception:
        pass

sapi_success = False
try:
    from modules.tts_stream import synthesize_offline_windows
    print("[F] Calling synthesize_offline_windows()...")
    t0 = time.time()
    ok = synthesize_offline_windows(test_sentence, sapi_output_path)
    elapsed = time.time() - t0
    print(f"[F] Result: {ok} in {elapsed:.2f}s")
    if os.path.exists(sapi_output_path):
        size = os.path.getsize(sapi_output_path)
        print(f"[F] SAPI output exists: {sapi_output_path}, Size: {size} bytes")
        with open(sapi_output_path, "rb") as f:
            header = f.read(12)
        if header.startswith(b"RIFF") and b"WAVE" in header:
            print("[F] Format verified: Valid RIFF/WAVE header")
            sapi_success = True
        else:
            print(f"[F] Header check: {header.hex()}")
    else:
        print("[F] [FAILED] SAPI output file not found.")
except Exception as e:
    print(f"[F] [FAILED] synthesize_offline_windows exception: {e}")
    traceback.print_exc()

# ----------------------------------------------------
# G: Pygame Mixer Initialisation
# ----------------------------------------------------
print("\n" + "-" * 50)
print("TEST G: Pygame Mixer Initialization")
print("-" * 50)

pygame_success = False
try:
    import pygame
    print(f"[G] pygame imported successfully. Version: {pygame.version.ver}")
    print(f"[G] Current mixer init state before call: {pygame.mixer.get_init()}")
    
    # Try initializing mixer as done in StreamingTTSManager
    pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=2048)
    init_state = pygame.mixer.get_init()
    print(f"[G] pygame.mixer.init() called. Resulting state: {init_state}")
    if init_state:
        pygame_success = True
        print(f"[G] Mixer successfully initialized with: freq={init_state[0]}, size={init_state[1]}, channels={init_state[2]}")
    else:
        print("[G] [FAILED] pygame.mixer.get_init() returned None/False!")
except Exception as e:
    print(f"[G] [FAILED] Pygame mixer init error: {e}")
    traceback.print_exc()

# ----------------------------------------------------
# H: Actual Speaker Playback (Testing MP3 and WAV)
# ----------------------------------------------------
print("\n" + "-" * 50)
print("TEST H: Actual Speaker Playback")
print("-" * 50)

# Test 1: Playback via Pygame with MP3 (Edge-TTS)
if pygame_success and edge_success:
    print("\n[H.1] Testing Pygame playback with Edge-TTS MP3...")
    try:
        pygame.mixer.music.load(edge_output_path)
        pygame.mixer.music.play()
        print("  Playback started. Monitoring get_busy()...")
        t_start = time.time()
        while pygame.mixer.music.get_busy() and time.time() - t_start < 10.0:
            time.sleep(0.1)
        print(f"  Pygame MP3 playback completed in {time.time() - t_start:.2f}s.")
    except Exception as e:
        print(f"  [H.1] [FAILED] Pygame MP3 playback failed: {e}")
        traceback.print_exc()

# Test 2: Playback via Pygame with WAV (SAPI)
if pygame_success and sapi_success:
    print("\n[H.2] Testing Pygame playback with SAPI WAV...")
    try:
        pygame.mixer.music.load(sapi_output_path)
        pygame.mixer.music.play()
        print("  Playback started. Monitoring get_busy()...")
        t_start = time.time()
        while pygame.mixer.music.get_busy() and time.time() - t_start < 10.0:
            time.sleep(0.1)
        print(f"  Pygame WAV playback completed in {time.time() - t_start:.2f}s.")
    except Exception as e:
        print(f"  [H.2] [FAILED] Pygame WAV playback failed: {e}")
        traceback.print_exc()

# Test 3: Test StreamingTTSManager._play_single_file directly
print("\n[H.3] Testing StreamingTTSManager._play_single_file() directly...")
try:
    from modules.tts_stream import StreamingTTSManager
    manager = StreamingTTSManager()
    if edge_success:
        print(f"  Calling manager._play_single_file('{edge_output_path}')...")
        res = manager._play_single_file(edge_output_path)
        print(f"  manager._play_single_file returned: {res}")
    else:
        print("  Skipping manager test (no edge file).")
except Exception as e:
    print(f"  [H.3] [FAILED] manager._play_single_file failed: {e}")
    traceback.print_exc()

print("\n" + "=" * 60)
print("TTS DIAGNOSTIC COMPLETE")
print("=" * 60)
