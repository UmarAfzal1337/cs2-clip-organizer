# CS2 Clip Organizer

Automatically name and organize your **Counter-Strike 2** clips with **Map, Kill Count, Weapon, Date, and Clutch** — built for content creators recording with **NVIDIA Instant Replay** and **Medal TV**.

## Features

- **Live Auto-Renaming (CS2 Game State Integration)**
  - Runs locally alongside CS2 (100% Valve-supported & VAC-safe).
  - Maintains a 15-minute rolling timeline of your kills, headshots, active weapons, map, round, and 1vX clutch state.
  - Watches your clip folders and renames/copies newly saved clips automatically based on clip duration.
- **Batch Backlog Organizer (Existing Clips)**
  - **Gemini Vision AI (Primary)**: Extracts keyframes + zoomed top-right killfeed crops to identify Map, POV Kills (red-bordered killfeed), Primary Weapon, and 1vX Clutches on any resolution or 4:3 stretched aspect ratio.
  - **Offline OpenCV Fallback**: Works 100% offline with zero API key by detecting CS2's signature red-bordered local-player killfeed boxes and parsing original dates from NVIDIA/Medal filenames.
  - **Editable Dry-Run Preview**: Review or tweak any clip's Map, Kills, Weapon, Clutch, or Date before applying.
- **Per-Folder Safe Organization**
  - **NVIDIA Instant Replay**: Defaults to **Rename in place** (`2026-12-25_Mirage_4K_AK47_1v2Clutch.mp4`).
  - **Medal TV**: Defaults to **Safe Copy** into an organized output folder (optionally sorted into `Mirage/`, `Inferno/`, etc.) so Medal's internal library never breaks.
- **Full Undo History**: Every rename, copy, or move is logged with one-click Undo.

---

## Quick Start (Windows)

1. Install **Python 3.10+** from [python.org](https://www.python.org/downloads/) (check **"Add Python to PATH"**).
2. Double-click **`start.bat`**.
   - On first run, it creates a local `.venv`, installs dependencies, and opens the dashboard at `http://127.0.0.1:47200`.
3. Click **"Install CS2 GSI Config"** in the top-right corner of the dashboard (or run `python install_gsi_cfg.py`).
   - This installs `gamestate_integration_cliporganizer.cfg` into `...\Counter-Strike Global Offensive\game\csgo\cfg\`.
   - Restart CS2 once if it was already open.
4. Go to **Settings & Folders**:
   - Click **"Auto-Detect NVIDIA & Medal"** (or use the **"Browse…"** buttons) to set your **NVIDIA Instant Replay** and **Medal TV** folder paths.
   - *(Optional, recommended for backlog clips)* Paste your free/paid **Gemini API Key** from [Google AI Studio](https://aistudio.google.com/) and enter your **CS2 In-Game Name**.
   - Customize your filename template (default: `{date}_{map}_{kills}_{weapon}_{clutch}`).

### Optional: Build a Standalone Windows `.exe`
Run **`build_exe.bat`** to generate `dist\CS2ClipOrganizer.exe` using PyInstaller.

---

## Naming Examples

With the default template `{date}_{map}_{kills}_{weapon}_{clutch}`:
- `2026-12-25_Mirage_4K_AK47_1v2Clutch.mp4`
- `2026-12-25_Inferno_Ace_AWP.mp4`
- `2026-12-25_Dust2_3K_Deagle.mp4`

Empty fields (e.g. when a clip is not a clutch) are stripped cleanly without leaving double underscores.

> **Note on Live Clutch Detection in Valve Matchmaking/Premier:** Valve's live GSI restricts the `allplayers` list on official competitive servers (while exposing it fully in demos, GOTV, and custom/FACEIT-style spectator feeds). In live matches, the organizer still captures exact Map, Kills, Weapon, and bomb-objective clutch heuristics—and for backlog clips, Gemini Vision reads the top-center alive-player HUD directly for exact `1v1`–`1v5` clutch detection.
