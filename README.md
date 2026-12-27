<p align="left">
  <img src="assets/icon.png" alt="Pixel Zombie Arena Macro icon" width="56" align="left" style="margin-right: 14px;" />
</p>

# Pixel Zombie Arena Macro
**by [roihan123](https://github.com/roihan123)**

<br clear="left"/>

[![Total Downloads](https://img.shields.io/github/downloads/roihan123/pixel-zombie-arena-macro/total?style=flat-square&color=29c74c&label=downloads)](https://github.com/roihan123/pixel-zombie-arena-macro/releases)
[![Latest Release](https://img.shields.io/github/v/release/roihan123/pixel-zombie-arena-macro?style=flat-square&color=c8282a)](https://github.com/roihan123/pixel-zombie-arena-macro/releases/latest)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-262c3b?style=flat-square)

Automatic AFK farming macro for **Pixel Zombie Arena** on Roblox ([play game](https://www.roblox.com/games/133429828096108/Pixel-Zombie-Arena)) — **Windows 10/11 PC only**.

> **Safe & Screen-Only:** This macro only looks at your screen and sends normal mouse clicks and keyboard presses. It **never** injects into Roblox, never reads game memory, and never asks for your Roblox account. Every line of Python code is public right here in this repo.

<p align="center">
  <img src="docs/preview.png" alt="Pixel Zombie Arena Macro UI" width="420" />
</p>

---

## Quick Start (No Coding Needed)

1. Download **`PixelZombieArenaMacro.exe`** from the [**Latest Release**](https://github.com/roihan123/pixel-zombie-arena-macro/releases/latest).
2. Put it inside its **own folder** (for example `Desktop\PZA Macro`) and double-click to open it. *(Settings save to `config.json` in the same folder.)*
3. Make sure **Auto Fire** is turned **ON** inside Pixel Zombie Arena.
4. Click **Launch** to open the game automatically — or open Roblox yourself, click inside the Roblox window, and press **`F8`** to start!

> **Windows SmartScreen warning?** Because this is a free, unsigned community `.exe`, Windows may show *"Windows protected your PC"*. Click **More info → Run anyway**, or run directly from the Python source files below.

---

## Hotkeys

| Key | Action |
| :---: | :--- |
| **`F8`** | Start / Pause macro *(works while Roblox is focused)* |
| **`F9`** | Emergency Stop |
| **`Ctrl + 1 / 2 / 3`** | Switch between **Run**, **Keys**, and **Window** tabs |

---

## What It Does Automatically

- **Dismisses startup popups:** Closes `Day X Is Open!`, claims `Daily Rewards`, and closes `Quests` / `Events` popups.
- **Joins matches for you:** Clicks **Play → SURVIVE**, selects **Hard** or **Normal**, enables **Wait for a full squad**, and waits for matchmaking.
- **Plays the match AFK:**
  - Clicks **Skip** next to the wave bar until it turns yellow.
  - Enters nearby bunkers automatically when green **`[F] Enter Bunker`** appears *(and never clicks red `[F] Exit Bunker`)*.
  - Presses your chosen action keys on timers (`V` weapons, `C` HP +20, `Q` Bunker, `E` Turret, `R` Drone, `T` Ultimate), with an optional match-start delay for `Q/E/R` so `V` upgrades weapons first.
  - Sends a slow anti-AFK heartbeat while dead/spectating so Roblox doesn't kick you.
- **Starts the next run:** Clicks **Give up** on Last Stand *(color-checked so it never clicks green Revive)*, clicks **Lobby** on Results *(never Play Again)*, and repeats.
- **Lighter AFK mode:** Works automatically on fullscreen, maximized, or compact 16:9 windows (`1066x600`, `960x540`, `1280x720`) with an optional **15 / 20 / 30 / 60 FPS cap** that backs up and restores your original FPS when you close the app.
- **Auto-rejoin:** Relaunches the game automatically if Roblox crashes or closes.

---

## Troubleshooting / FAQ

- **Macro says "Paused (click Roblox window to focus)" / isn't clicking:**  
  Click inside the Roblox window so it is the active window. Keep **Roblox focus only** checked so macro keys aren't typed into Discord or your browser.
- **My PC crashed or I force-closed the macro, and Roblox is stuck at 20 FPS (or settings won't save):**  
  Re-open the macro, go to the **Window** tab, and click **Restore FPS**.
- **My character stands still and doesn't shoot:**  
  Turn **Auto Fire ON** inside Pixel Zombie Arena — the macro stays still so in-game Auto Fire handles aiming and shooting.
- **Does this work on Mac, iOS, or Android?**  
  No, Windows 10/11 PC only. Works with stock Roblox, Fishstrap, and Bloxstrap.

---

<details>
<summary><b>Technical Details & Run From Source (for Developers)</b></summary>

### How It Works Under the Hood
- **No manual calibration:** Locates the Roblox client viewport via Win32 APIs and runs multi-scale OpenCV template matching with HSV color verification.
- **DirectInput scan codes:** Uses hardware scan codes via `SendInput` (no administrator privileges required).
- **Safe FPS cap:** Updates Roblox `GlobalBasicSettings_13.xml` plus Fishstrap/Bloxstrap `ClientAppSettings.json` with automatic backup (`fps_backup.json`) and restore on exit.

### Run From Source (Windows 10/11, Python 3.10+)

```bash
git clone https://github.com/roihan123/pixel-zombie-arena-macro.git
cd pixel-zombie-arena-macro
pip install -r requirements.txt
python app.py
```

Or double-click `run_macro.bat`.

### Build Standalone `.exe`

```bash
pip install pyinstaller
python -m PyInstaller --clean --noconfirm PixelZombieArenaMacro.spec
```

### Run Offline Tests

```bash
python test_offline.py
```

</details>

---

## License

Made by **[roihan123](https://github.com/roihan123)** — star the repo if it helped your grind!  
Free to use, edit, and fork for personal use — **no selling or commercial use** (see [`LICENSE`](LICENSE)).
