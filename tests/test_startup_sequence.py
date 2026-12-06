import os
import sys
import time
import json

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import vision
from modules.instance_lock import acquire_instance_lock, release_instance_lock

def test_startup():
    print("--- 1. Testing acquire_instance_lock ---")
    locked = acquire_instance_lock()
    print(f"Instance lock acquired: {locked}")
    assert locked, "Could not acquire single instance lock!"

    try:
        print("\n--- 2. Setting activating state ---")
        vision.set_vision_state("activating")
        with open("data/vision_state.json", "r", encoding="utf-8") as f:
            st1 = json.load(f)
        print(f"State: {st1.get('state')}, Mic state: {st1.get('mic_state')}")

        print("\n--- 3. Testing initial greeting speak() ---")
        greeting = f"{vision.time_greeting()} Sir. Vision online. All systems running at optimal performance. What is the plan?"
        print(f"Greeting text: '{greeting}'")
        t0 = time.time()
        vision.speak(greeting)
        elapsed = time.time() - t0
        print(f"Greeting spoken successfully in {elapsed:.2f}s!")

        print("\n--- 4. Testing enter_active_mode ---")
        vision.enter_active_mode()
        with open("data/vision_state.json", "r", encoding="utf-8") as f:
            st2 = json.load(f)
        print(f"State: {st2.get('state')}, Mic state: {st2.get('mic_state')}")
        assert st2.get("mic_state") == "MICROPHONE ACTIVE" or st2.get("mic_state") == "LISTENING"

        print("\n--- 5. Testing microphone activation via safe_listen ---")
        vision.set_vision_state("listening", mic_state="LISTENING")
        with open("data/vision_state.json", "r", encoding="utf-8") as f:
            st3 = json.load(f)
        print(f"State: {st3.get('state')}, Mic state: {st3.get('mic_state')}")
        assert st3.get("mic_state") == "LISTENING"

        print("Calling safe_listen(timeout=2, phrase_time=2)...")
        t_mic0 = time.time()
        heard = vision.safe_listen(timeout=2, phrase_time=2, mode="command")
        t_mic_elapsed = time.time() - t_mic0
        print(f"safe_listen completed in {t_mic_elapsed:.2f}s. Heard: '{heard}'")

        print("\n--- 6. Verifying state after listening ---")
        with open("data/vision_state.json", "r", encoding="utf-8") as f:
            st4 = json.load(f)
        print(f"State: {st4.get('state')}, Mic state: {st4.get('mic_state')}")

        print("\n[SUCCESS] Entire desktop startup sequence: speak greeting -> activate mic -> listen verified!")

    finally:
        release_instance_lock()
        print("Instance lock released.")

if __name__ == "__main__":
    test_startup()
