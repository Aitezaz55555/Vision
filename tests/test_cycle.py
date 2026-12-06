import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import time
import vision

print("=== STEP 1: SPEAK ===")
vision.speak("Testing step one.")

print("\n=== STEP 2: SAFE LISTEN ===")
text = vision.safe_listen(timeout=2, phrase_time=2)
print(f"safe_listen returned: '{text}'")

print("\n=== STEP 3: SPEAK AGAIN ===")
vision.speak("Testing step three.")

print("\n=== STEP 4: SAFE LISTEN AGAIN ===")
text = vision.safe_listen(timeout=2, phrase_time=2)
print(f"safe_listen returned: '{text}'")

print("\n=== TEST COMPLETED ===")
