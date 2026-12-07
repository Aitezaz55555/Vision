# VISION AI — User Guide

## 1. Starting & Stopping Vision
- **Desktop Shortcut:** Double-click **VISION AI** on your Desktop (`VISION AI.lnk`) for silent launch.
- **Terminal Launcher:** Run `run_vision.bat` (or `run_vision_portable.bat` on USB).
- **Background Standby Mode:** Run `.venv\Scripts\pythonw.exe vision.py --background` to keep Vision listening in standby without opening the full HUD until you double-clap or say `"Hey Vision"`.
- **Stopping Vision:** Press `Esc` or close the HUD window, say `"Stop Vision"` / `"Exit Vision"`, or run `stop_vision.bat`.

## 2. Enabling Automatic Windows Startup
- Run `manage_startup.bat` and choose **Enable Startup**, or say `"Enable startup"` to Vision.

## 3. Double-Clap & Voice Activation
- When in standby, **double-clap** or say **"Hey Vision"** (or **"Vision"**) to activate active listening.
- While Vision is speaking, say **"Stop"** (or click **STOP** on the HUD) for immediate barge-in interruption.
- Say **"Enroll my voice"** after speaking a normal sentence to personalize speaker recognition.

## 4. Using the Holographic Search / Chat Input
- Click anywhere inside the bottom input bar (or press `/`) to focus it.
- **Click** anywhere in your text to place the cursor; use **Left / Right / Home / End** to move, **Shift + Left / Right** to select, **Ctrl+A / Ctrl+C / Ctrl+X / Ctrl+V** for clipboard operations, **Shift+Enter** for a new line, and **Enter** (or **SEND**) to submit.

## 5. Key Voice & Text Commands
- **Memory & Chess:** `"Remember that I prefer ..."`, `"What do you remember?"`, `"Play chess"`, `"e4"`, `"g1 to f3"`, `"Whose turn is it?"`, `"Suggest a move"`, `"Resign chess"`.
- **Windows & Files:** `"Open Chrome"`, `"Switch to Notepad"`, `"Is Chrome running?"`, `"Open my Vision project in VS Code"`, `"Create a folder named StudyNotes"`, `"Set volume to 40"`, `"Take a screenshot"`, `"Minimize window"`.
- **Internet & YouTube:** `"Search for Python 3.13 features"`, `"Open Munnabhai Gaming on YouTube"`, `"Pause video"`.
- **Multi-Step Tasks:** `"Open Chrome, search for Python tutorials and open the best result"`, `"Cancel task"`, `"Pause task"`, `"Resume task"`.

## 6. Connecting Gmail & Outlook
- **Gmail:** Place your Google Cloud Desktop OAuth JSON at `data/oauth/gmail_credentials.json`, then say `"Connect Gmail"`.
- **Outlook:** Place `{"client_id": "<your-azure-app-id>"}` at `data/oauth/outlook_credentials.json`, then say `"Connect Outlook"`.
- **Usage:** `"How many unread emails do I have?"`, `"Check my emails"`, `"Draft an email to ... subject ... saying ..."`, `"Send an email to ..."` (always requires explicit `Yes` confirmation).
