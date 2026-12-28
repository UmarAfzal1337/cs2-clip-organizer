# CS2 Clips Organizer 1.1

Automatically name, organize, browse, and trim your **Counter-Strike 2** clips with **Map, Kill Count, Weapon, Date, Clutch, 1–10 Highlight Rating, Special Tags, and TikTok/Shorts Captions** — built for content creators recording with **NVIDIA Instant Replay**, **Medal TV**, or any custom clips folder.

> **100% VAC-Safe & Local:** Live tracking uses Valve's official **Counter-Strike 2 Game State Integration (GSI)**. It does not hook into CS2 memory or modify game files. All settings, cache, thumbnails, and undo history stay locally on your PC.

---

## Before You Install (Prerequisites)

Make sure you have the following before installing:

1. **Windows 10 or Windows 11** *(also works on Linux/macOS from terminal)*.
2. **Python 3.10 or newer** — Download from [python.org/downloads](https://www.python.org/downloads/).
   - **IMPORTANT:** During the Python installer, **check the box that says `"Add python.exe to PATH"`** at the bottom of the first screen before clicking **Install Now**.
3. **Microsoft Edge or Google Chrome** *(already installed on Windows 10/11)* — Used to open the app in a clean standalone desktop window without browser tabs or an address bar.
4. *(Optional — Recommended for existing backlog clips)* **A free Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey):
   - Needed only if you want AI to inspect **already-recorded** `.mp4` clips for Map, Kill Count, Weapon, Clutch, Rating, Special Tags (`NoScope`, `Wallbang`, `Collateral`, `Flick`), and TikTok/Shorts captions.
   - Without a key, **Live CS2 GSI** still works 100% automatically, and backlog analysis falls back to **100% offline OpenCV** killfeed counting + filename dates.
5. **Disk space & permissions:** ~350 MB for the local Python environment (`.venv`, OpenCV, bundled FFmpeg for lossless trimming). No admin rights required.

---

## Step-by-Step Installation & Setup

### Step 1: Download the App
Choose either option:
- **Option A — Git:**
  ```bash
  git clone https://github.com/UmarAfzal1337/cs2-clip-organizer.git
  ```
- **Option B — ZIP Download:**
  1. Click the green **`<> Code`** button on GitHub → **Download ZIP**.
  2. Extract the ZIP to a permanent folder (e.g., `C:\Tools\cs2-clip-organizer` — avoid leaving it in `Downloads` or `Temp`).
  3. Future updates work directly inside the app via **Check Updates → Update Now** without ever re-downloading the ZIP.

---

### Step 2: First-Time Launch (Automatic Dependency Setup)
1. Open the extracted `cs2-clip-organizer` folder and **double-click `start.bat`**.
2. On the **very first run**, a setup window will automatically:
   - Create a local `.venv` folder inside the project.
   - Install all required packages (`FastAPI`, `OpenCV`, `watchdog`, `google-genai`, `imageio-ffmpeg`, `pystray`, `Pillow`).
   - Close the setup window automatically and open **CS2 Clips Organizer 1.1** as a standalone desktop window + a **CS2 icon in your Windows System Tray**.
3. **Create a Desktop Shortcut (Zero CMD Window):**
   - Inside the app, go to **Settings & Folders** → click **"Create Desktop Shortcut (No CMD)"**.
   - From now on, just double-click **CS2 Clips Organizer 1.1** on your Desktop (or **`CS2 Clips Organizer 1.1.vbs`** in the app folder) to open it with zero black CMD window!
   - When you close the app window, it stays running quietly in your **Windows System Tray** so live CS2 auto-renaming keeps working while you game. Right-click the tray icon to **Open**, **Pause/Resume Watching**, or **Quit**.

---

### Step 3: Connect Counter-Strike 2 (For Live Auto-Renaming)
1. Click **"Install CS2 GSI Config"** in the top-right corner of the app.
   - It automatically scans your Steam libraries (including secondary drives like `D:\` / `E:\`) and writes `gamestate_integration_cliporganizer.cfg` into:
     `...\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg\`
   - *(If your CS2 install isn't auto-detected, click **Download .cfg File** in Settings and drop it into that `cfg` folder manually.)*
2. **Restart CS2 once** if the game was already open so it loads the new GSI config.
3. **Verify it works:** Click **"Simulate 4K Clutch"** in the topbar to preview live tracking immediately, or launch a CS2 match — the header pill will turn green (`CS2 Live • Mirage`).

---

### Step 4: Configure Your Clip Folders (NVIDIA Instant Replay & Medal TV)
1. Go to **Settings & Folders** → click **"Auto-Detect NVIDIA & Medal"** (or use the **"Browse…"** buttons to pick folders in Windows Explorer).
2. Choose how each folder organizes clips:
   - **Cut / Move to output folder (No Duplicates):** Moves clips cleanly into your organized folder without doubling disk space *(default for organized folders)*.
   - **Rename in place:** Renames clips right inside your recorder folder *(great for NVIDIA Instant Replay)*.
   - **Copy to output folder (Keep Original):** Keeps original files untouched *(choose this for Medal TV if you still want to browse raw clips inside Medal's own desktop app)*.
3. *(Optional)* On the **Live GSI Monitor** tab, you can also set a **Custom Destination Folder for Live Clips** or click **`+ Add Custom Folder`** to watch any additional folder (e.g., OBS Replay Buffer).
4. *(Optional)* In **Settings & Folders**, enable:
   - **0-Kill Quarantine:** Automatically routes accidental 0-kill replay presses into `_0K_Review/`.
   - **Best Highlights Folder:** Automatically routes clips rated `>= 8/10` into `Best_Highlights/`.
   - **Desktop Toast Notifications:** Subtle Windows notification whenever a live clip is auto-organized.
5. Click **Save All Settings**.

---

### Step 5: *(Optional)* Add a Gemini API Key for Existing Backlog Clips
1. Go to [Google AI Studio](https://aistudio.google.com/apikey) and create a free API key.
2. In **Settings & Folders**:
   - Paste the key into **Gemini API Key** *(stored only on your PC in `%USERPROFILE%\.cs2_clip_organizer\config.json`)*.
   - Pick a model:
     - **`gemini-helium`** *(Default — fast, smart, available on Free & Paid tiers)*
     - **`gemini-3.5-flash-lite`** *(Fastest & lowest cost — great for 100+ clip backlogs, Free & Paid tiers)*
   - Enter **Your In-Game CS2 Name** so Gemini double-checks your kills alongside CS2's red killfeed border.
   - Click **Save All Settings**.

---

## Daily Workflow Guide

- **While Playing CS2 (Hands-Free):**
  - Launch from your Desktop shortcut (runs silently in your system tray).
  - Hit your NVIDIA Instant Replay or Medal hotkey after a highlight — the app matches the clip's duration against your live CS2 GSI kill timeline, renames/moves it (e.g., `2026-12-27_Mirage_4K_AK47_1v2Clutch.mp4`), and pops a subtle Windows notification.
- **Organizing an Old Backlog (`Batch Backlog Organizer` tab):**
  1. Pick a preset or **Browse…** to your unorganized clips folder and click **1. Scan Folder** *(automatically skips already-organized clips)*.
  2. Pick **Speed Mode** (`Fast — HUD Sheet` recommended) and **Parallel Workers** (`4` recommended), then click **2. Analyze Clips**.
  3. Need to pause early? Click **Stop Analysis** — every clip already analyzed stays in the preview table.
  4. Review/edit any clip, click **▶** to preview or trim, or click **Retry** on a single clip to re-run it at **Max Accuracy (14 frames)**.
  5. Click **3. Apply Selected** and watch the live transfer completion bar.
- **Browsing, Trimming & Deduplicating (`Clip Gallery` tab):**
  - Filter your organized library by **Map, Min Kills, Weapon, Min Rating, Special Tag, or Clutch Only**.
  - Click **Play & Trim** to watch inside the app, trim dead air losslessly in ~1 second (FFmpeg `-c copy`), copy a ready-to-post **TikTok / YouTube Shorts caption**, or click **Reveal** to open Windows Explorer directly to the clip for Premiere / CapCut / DaVinci.
  - Click **Find Duplicates** to spot exact duplicate files or NVIDIA + Medal overlaps from the same round and reclaim disk space.
- **Undo Anything (`History & Undo` tab):**
  - Every live rename, move, or copy is logged with one-click **Undo**.
- **Updating the App (Direct GitHub Verification — No ZIP Re-Download):**
  - Click **Check Updates** in the topbar (or Settings). The app checks your local files directly against the GitHub repository directory using Git file hashes and tells you whether you are up to date or which files changed.
  - If an update is available, an **Update Now** button appears right in the topbar (and Settings). Clicking it updates **only the changed/new files** in-place (or runs `git pull --ff-only` on Git clones) and automatically installs new Python dependencies if `requirements.txt` changed — your `.venv` and saved settings stay untouched.
  - *Note for private repos:* Git clones use your existing Git login automatically; ZIP installs on a **private** repo need a read-only GitHub token pasted once in **Settings & Folders → GitHub Token** (if the repo is public, zero token is needed).
- **4 Gradient Themes:**
  - Switch anytime from the topbar between **Gold**, **Fade**, **CT/T**, and **Pearl**.

---

## Filename Template Reference

Default template: `{date}_{map}_{kills}_{weapon}_{clutch}`

Supported tokens:
`{date}` `{map}` `{kills}` `{weapon}` `{clutch}` `{hs}` `{round}` `{rating}` `{tags}`

Examples:
- `2026-12-27_Mirage_4K_AK47_1v2Clutch.mp4`
- `2026-12-27_Inferno_Ace_AWP.mp4`
- `2026-12-27_Dust2_3K_Deagle_9of10_NoScope.mp4`

Empty tokens (like `{clutch}` on non-clutch clips) are stripped cleanly with no double underscores.

---

## Optional: Build a Standalone Windowless `.exe`
Double-click **`build_exe.bat`** to generate a single-file, zero-CMD **`dist\CS2ClipsOrganizer1.1.exe`** with the custom CS2 icon via PyInstaller.

---

## Troubleshooting

- **`Python is not installed or not on PATH`:** Re-run the Python 3.10+ installer, choose **Modify / Repair**, and make sure **"Add python.exe to PATH"** is checked.
- **CS2 GSI stays on "Waiting for CS2 GSI":** Confirm `gamestate_integration_cliporganizer.cfg` exists in `Counter-Strike Global Offensive\game\csgo\cfg\` and restart CS2. Note that CS2 sends GSI updates once you enter a match/warmup (not while sitting on the main menu).
- **Live Clutch Detection note:** On official Valve Matchmaking/Premier servers, Valve's live GSI restricts the `allplayers` list (while exposing it in demos/GOTV/custom servers). Live mode still captures exact Map, Kills, Weapon, and bomb-objective clutch heuristics; for backlog clips, Gemini Vision reads the top-center alive-player HUD directly for exact `1v1`–`1v5` detection.
- **Where are my settings, cache, and logs stored?**
  - Config & history: `%USERPROFILE%\.cs2_clip_organizer\config.json` & `history.json`
  - Windowless app log (if troubleshooting): `%USERPROFILE%\.cs2_clip_organizer\app.log`
