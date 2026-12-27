# Pixel Zombie Arena Macro

![Total Downloads](https://img.shields.io/github/downloads/roihan123/pixel-zombie-arena-macro/total?style=flat-square&color=29c74c&label=downloads)
![Latest Release](https://img.shields.io/github/v/release/roihan123/pixel-zombie-arena-macro?style=flat-square&color=c8282a)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-262c3b?style=flat-square)

Vision-based AFK farming macro for **Pixel Zombie Arena** on Roblox ([play game](https://www.roblox.com/games/133429828096108/Pixel-Zombie-Arena)).

<p align="center">
  <img src="docs/preview.png" alt="Pixel Zombie Arena Macro UI" width="440" />
</p>

## Download

1. Grab `PixelZombieArenaMacro.exe` from the [Latest Release](https://github.com/roihan123/pixel-zombie-arena-macro/releases/latest).
2. Double-click `PixelZombieArenaMacro.exe` (no Python installation needed; settings save to `config.json` beside the `.exe`).
3. Click **Launch** to open Pixel Zombie Arena with your chosen window size and FPS cap, or focus an already-open Roblox window and press **`F8`**.

> Windows SmartScreen may warn on unsigned community `.exe` files: click **More info** then **Run anyway**, or run directly from the Python source files below.

## Automated Loop

1. **Launch popups**: automatically dismisses `Day X Is Open!` (`Let's go!`), claims `Daily Rewards`, and closes `Quests` / `Events` popups (`[X]`).
2. **Lobby**: clicks the green **Play** button.
3. **Choose a Mode**: clicks **SURVIVE** (ignores Raid).
4. **Squad Setup**: selects **Hard** (red) or **Normal** (yellow) based on your Difficulty toggle, enables **Wait for a full squad** until green, and waits for matchmaking.
5. **Loading / Teleporting**: waits passively.
6. **In Game**: stays still while in-game Auto Fire shoots zombies, clicks **Skip** beside the wave bar until yellow, automatically enters nearby bunkers when the green **`[F] Enter Bunker`** prompt appears (and stops once it turns red **`[F] Exit Bunker`**), and taps your enabled action keys (`V` weapons, `C` HP +20, `Q` Bunker, `E` Turret, `R` Drone, `T` Ultimate). While dead/spectating, stops skill taps and sends a slow anti-AFK heartbeat so Roblox does not idle-kick you.
7. **Last Stand**: clicks **Give up** (color-checked so it never clicks green **Revive**). Re-arms automatically if a teammate revives the squad.
8. **Results**: clicks **Lobby** (never **Play Again**), returns to camp, and repeats.

## Features

- **No manual calibration**: locates the Roblox client area automatically and scales templates to match fullscreen, maximized, or compact 16:9 windows.
- **Auto-launch & auto-rejoin**: opens Pixel Zombie Arena via `roblox://placeId=133429828096108` and relaunches automatically if Roblox crashes or disconnects.
- **Lighter AFK mode (Window + FPS cap)**: resizes Roblox to `1066x600`, `960x540`, or `1280x720` (16:9) and optionally limits FPS (`15`, `20`, `30`, or `60`) via Roblox `GlobalBasicSettings_13.xml` plus Fishstrap/Bloxstrap `ClientAppSettings.json` with automatic backup and restore on exit. No memory injection or DLL hooks.
- **Action key scheduler**: independent toggles and intervals for `V`, `C`, `Q`, `E`, `R`, and `T`, with a configurable start-of-match delay for `Q`/`E`/`R` so `V` upgrades weapons first.

## Hotkeys

| Key | Action |
|---|---|
| `F8` | Start / Pause macro (works while Roblox is focused) |
| `F9` | Emergency stop |
| `Ctrl+1 / 2 / 3` | Switch between Run, Keys, and Window tabs |

## Run From Source

Requires Python 3.10+ on Windows 10/11:

```bash
pip install -r requirements.txt
python app.py
```

Or build your own standalone `.exe`:

```bash
pip install pyinstaller
python -m PyInstaller --clean --noconfirm PixelZombieArenaMacro.spec
```

## License

Free to use, edit, and fork for personal use — **no selling or commercial use** (see [`LICENSE`](LICENSE)).
