import threading
import time
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import vision

t = threading.Thread(target=vision.main, daemon=True)
t.start()

print("Started vision.main in background thread. Monitoring states over 10 seconds...")
for i in range(10):
    time.sleep(1.0)
    st = vision.get_vision_state()
    try:
        with open("data/vision_state.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        print(f"[{i+1}s] Memory state: {st} | JSON state: {data.get('state')} | mic: {data.get('mic_state')}")
    except Exception as e:
        print(f"[{i+1}s] State read error: {e}")

print("Test complete.")
