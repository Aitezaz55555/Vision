# VISION AI — USER GUIDE

## 1. How to Launch VISION
- **Standard Console Launch (Recommended):** Double-click `run_vision.bat` in the `Vision` folder. It activates `.venv`, checks local Ollama, and launches `vision.py` and `interface.py`.
- **Silent Windowless Launch:** Double-click `run_vision_silent.vbs` (or `VISION AI.lnk` in the `Vision` folder).
- **Portable USB Launch:** Double-click `run_vision_portable.bat` when running from an external drive.
- **Auto-Start with Windows:** Run `manage_startup.bat` to check status, enable, or disable silent Windows startup.

## 2. How to Activate Voice Mode
- **Wake Phrase:** While in standby (`CLAP DETECTION ACTIVE`), say **"Hey Vision"** (or **"Vision"**).
- **Double-Clap:** Clap twice crisply (~0.12s to 0.85s apart).
- **Keyboard:** Press **Enter** or **Space** in the console window (when launched via `run_vision.bat`).
- **HUD Button:** Click **[TALK]** on the holographic input bar.

## 3. How to Use Typed Input
- Click the holographic input bar at the bottom of the HUD window, type your message or question, and press **Enter** (or click **[SEND]**).
- Use **Shift+Enter** for multi-line input, **[CLR]** to clear, and **[STOP]** (or **Esc**) to interrupt speech immediately.

## 4. How to Use Hand Tracking & Gestures
- Ensure your webcam is connected (top-left `HAND OPTICS` PIP shows the mirrored feed; press **`C`** to toggle PIP visibility, **`F`** for fullscreen).
- **Move Hand:** Pans/tilts the hologram smoothly; moving closer/farther subtly zooms.
- **Open Palm:** Triggers a particle burst.
- **Closed Fist:** Damps hologram rotation (`FIST_LOCK`).
- **Index Point:** Displays the holographic pointer reticle at your fingertip.
- **Pinch (Thumb + Index):** Triggers a cyan ripple (`PINCH_SELECT`).
- **Two Fingers / Swipe Left or Right:** Pulses or spins the hologram.

## 5. How to Use Web Search
- Ask or type a search query such as:
  - *"Search for the latest Python release notes"*
  - *"Look up MediaPipe HandLandmarker documentation"*
- Follow-up with *"Explain the second result"* or *"Open the official documentation"*.
- Results and `Sources:` are wrapped and displayed in the HUD chat overlay.

## 6. How Persistent Memory Works
- **Save:** *"Remember that my preferred programming language is Python."*
- **Recall:** *"What is my preferred programming language?"*
- **Update / Correct:** *"Change my preferred programming language to Java."*
- **Forget:** *"Forget my programming language preference."*
- **Clear All:** *"Clear all memories"* (requires explicit `"yes"` confirmation).
- Memories are stored locally in `data\vision_memory.db` and persist across restarts.

## 7. How to Shut Down VISION
- Say **"Exit Vision"** / **"Shutdown Vision"**, press **Ctrl+C** in the `run_vision.bat` console, close the HUD window, or run **`stop_vision.bat`** to cleanly stop all VISION-owned processes.

## 8. Troubleshooting
- **Run System Diagnostics:** `.venv\Scripts\python.exe -m modules.diagnostics --hardware`
- **Check Logs:** Inspect `data\logs\vision.log`.
- **Ollama Not Responding:** Ensure Ollama is running (`ollama serve`) and `llama3.2:1b` is installed (`ollama pull llama3.2:1b`).
- **Microphone Not Detecting / Too Sensitive:** Check Windows default recording device and `min_energy_threshold` / `microphone_device_index` in `vision_config.json`.
- **Webcam Not Showing:** Ensure no other app is locking the camera and `hand_tracking_enabled` is `true` in `vision_config.json`.
