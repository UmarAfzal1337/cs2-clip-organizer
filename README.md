# CS2 Clip Organizer

Automatically name and organize your **Counter-Strike 2** clips with **Map, Kill Count, Weapon, Date, and Clutch** — built for content creators recording with **NVIDIA Instant Replay** and **Medal TV**.

## Features

- **Live Auto-Renaming (CS2 Game State Integration)**
  - Runs locally alongside CS2 (100% Valve-supported & VAC-safe).
  - Maintains a 15-minute rolling timeline of your kills, headshots, active weapons, map, round, and 1vX clutch state.
  - Watches your clip folders (plus any **Custom Live Destination Folder** or custom watch folder) and renames/moves newly saved clips automatically with subtle **Windows toast notifications**.
  - **Windows System Tray Mode:** Launch `start_tray.vbs` or `start_tray.bat` to run silently in your system tray (no black CMD window) with *Open Dashboard*, *Pause/Resume Watching*, and *Quit*.
- **Fast Batch Backlog Organizer (Existing Clips)**
  - **Gemini Vision AI (Primary, `gemini-helium` / `gemini-3.5-flash-lite`):** Parallel worker pool with stitched top-HUD contact sheets, `minimal`/`low` thinking levels, local analysis cache, live **Stop Analysis** button, and **Per-Clip Retry (Max Accuracy)**.
  - Extracts **Map, POV Kills, Weapon, 1vX Clutch, 1–10 Highlight Rating, Special Tags (`NoScope`, `Wallbang`, `Collateral`, `Flick`, etc.), and ready-to-post TikTok/Shorts Captions**.
  - **Offline OpenCV Fallback:** Works 100% offline with zero API key via CS2's red-bordered killfeed detection.
  - **Live Apply Transfer Completion Bar** + **Full Undo History**.
- **Visual Clip Gallery, Lossless Trimmer & Duplicate Detector**
  - Auto-generated cached thumbnails, instant filters (**Map, Min Kills, Weapon, Min Rating, Special Tag, Clutch Only, Search**), in-app video playback, **Reveal in Explorer**, and one-click **Copy Caption**.
  - **Instant Lossless Clip Trimmer** (`ffmpeg -c copy`, zero quality loss) built right into the player modal.
  - **Duplicate Clip Detector:** Spots exact byte duplicates and cross-recorder overlaps (NVIDIA + Medal saving the same round).
- **Smart Highlight Routing & One-Click Updates**
  - **0-Kill Quarantine:** Optionally routes 0-kill accidental clips into `_0K_Review/`.
  - **Best Highlights Folder:** Optionally routes clips rated `>= 8/10` into `Best_Highlights/`.
  - **Check / Apply Updates** button right in the dashboard.
- **4 Live-Switchable Gradient Themes:** *Tactical Gold*, *Fade / Doppler*, *CT vs T*, and *Printstream Pearl* with a CS2 operator watermark.

---

## Quick Start (Windows)

1. Install **Python 3.10+** from [python.org](https://www.python.org/downloads/) (check **"Add Python to PATH"**).
2. Double-click **`start.bat`** (or **`start_tray.vbs`** / **`start_tray.bat`** to run silently in your Windows System Tray).
   - On first run, it creates a local `.venv`, installs dependencies, and opens the dashboard at `http://127.0.0.1:47200`.
3. Click **"Install CS2 GSI Config"** in the top-right corner of the dashboard (or run `python install_gsi_cfg.py`).
   - This installs `gamestate_integration_cliporganizer.cfg` into `...\Counter-Strike Global Offensive\game\csgo\cfg\`.
   - Restart CS2 once if it was already open.
4. Go to **Settings & Folders**:
   - Click **"Auto-Detect NVIDIA & Medal"** (or use the **"Browse…"** buttons) to set your **NVIDIA Instant Replay** and **Medal TV** folder paths.
   - *(Optional, recommended for backlog clips)* Paste your free/paid **Gemini API Key** from [Google AI Studio](https://aistudio.google.com/) and enter your **CS2 In-Game Name**.
   - Customize your filename template (default: `{date}_{map}_{kills}_{weapon}_{clutch}`, plus optional `{hs}`, `{round}`, `{rating}`, `{tags}`).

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
