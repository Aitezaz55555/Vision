import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import time
import vision

print("Calling vision.speak()...")
t0 = time.time()
vision.speak("Hello Sir. I am testing the speech pipeline.")
print(f"vision.speak() completed in {time.time() - t0:.2f}s")
