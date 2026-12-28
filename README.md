# Roozerball

A fully-implemented Python engine (**v1.1.0**) with **8-bit pixel-art skaters & motorcycles** in the **Pygame-CE desktop & browser (`pygbag`) GUI**, **articulated 3D voxel skaters & motorcycles** in the **playable Godot 3D front-end**, **Graphical Season & Franchise Mode (`[L]`)**, **Online / LAN Two-Player Multiplayer (`--host` / `--join`)**, **procedural PCM audio** (2D & Godot 3D), and a **Tkinter fallback** for **Roozerball** — the over-the-top Australian full-contact roller-skating sport from J. P. Trostle's tabletop game (©2010). Teams of skaters, catchers, and motorcyclists battle on a circular inclined track to fire a steel ball through the opposing goal.

The **Godot 3D front-end** delivers an interactive 3D arena experience with batched `MultiMesh` track & crowd geometry, articulated 3D voxel figures & bikes, procedural 16-bit PCM stereo sound effects, 3D click-to-move/target controls, swoop/escalation tactical prompts, temperature-based glowing ball, stadium floodlights, multi-camera system (overhead / trackside / goal-cam), full uncut log export (`Ctrl+E`), and a full HUD overlay — driven by the Python engine over a persistent `--stdio` JSON-lines pipe. The **Unified Pygame-CE GUI** consolidates Low / Medium / High graphics presets, 8-bit character sprites (`[V]`), interactive Franchise Hub (`[L]`), human Dirty Play (`[X]`) & mid-match Bench Substitutions (`[B]`), Online/LAN 2-Player & Hot-Seat play, AI difficulty/profiles, Undo/Redo, JSON Save/Load, full uncut match-log export, and browser play via **`pygbag`** (with automatic GitHub Pages deployment).

---

## What is Roozerball?

Roozerball is played on a **circular, inclined track** divided into 12 pie-shaped sectors (A–L) with five concentric rings (Floor, Lower, Middle, Upper, and Cannon track). Two teams of 10 — five skaters, two catchers, and three motorcyclists — race counter-clockwise around the track. A steel ball is fired from a cannon at the start of each period; catchers field it, hand it to a skater, complete a lap to activate it, then attempt to score by shooting through the goal on the outer wall.

The rules reward speed, positioning, controlled aggression, and knowing when to let the motorcycle tow you to safety.

---

## Implementation Status

All rules from the official Roozerball rulebook are implemented. The full checklist is in [`roozerball-rules-to-implement.md`](roozerball-rules-to-implement.md).

| Section | Rules | Status |
|---|---|---|
| A — Core game structure & turn sequence | A1–A13, T1–T6 | ✅ Complete |
| B — Rules & penalties (referees, detection, enforcement) | B1–B16 | ✅ Complete |
| C — The track (rings, squares, slots, incline bonuses, ball movement) | C1–C20 | ✅ Complete |
| D — Figures (stats, actions, injuries, standing up, catchers) | D1–D31 | ✅ Complete |
| E — Motorcycles (movement, towing, crashes, cycle chart) | E1–E26 | ✅ Complete |
| F — Scoring, formations, obstacles, packs, hand-offs | F1–F33 | ✅ Complete |
| G — Combat (brawl, man-to-man, assault, swoop, all modifiers) | G1–G57 | ✅ Complete |
| H — Optional rules (endurance, time compression, season play, team gen) | H1–H14 | ✅ Complete |
| I — Quantum movement & miscellaneous reminders | I1–I4 | ✅ Complete |
| GUI — All 16 GUI features | GUI1–GUI16 | ✅ Complete |

---

## Requirements

- **Python 3.9+** (Python **3.11 or 3.12** recommended for `pygbag` browser builds)
- **`pygame-ce >= 2.5`** — for the unified 2D desktop GUI and procedural audio (`pip install -e ".[gui]"`)
- **`pygbag >= 0.9`** *(optional)* — to run or package the game in a web browser (`pip install -e ".[web]"`)
- **Tkinter** *(optional)* — included with most Python distributions; zero-dependency fallback GUI (`python -m roozerball --tk`)

---

## Installation

```bash
git clone https://github.com/RichardScottOZ/Roozerball.git
cd Roozerball

python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -e ".[gui]"          # Or ".[web]" to also include pygbag browser builds
```
*(Note: If switching an existing environment from classic `pygame` to `pygame-ce`, run `pip uninstall -y pygame` first so the shared `pygame` namespace stays clean.)*

### Tkinter on Linux (Tier 1 fallback only)

If you want to use the original Tkinter GUI and Tkinter is not bundled with your Python install:

```bash
# Debian / Ubuntu
sudo apt install python3-tk

# Fedora / RHEL
sudo dnf install python3-tkinter

# Arch Linux
sudo pacman -S tk
```

Then re-activate the venv and run normally.

---

## Running the Game

### Unified Desktop Launcher (Pygame-CE + Sound)

```bash
python -m roozerball                  # High quality preset (default)
python -m roozerball --quality medium # Medium / Low presets (or press Q in-game)
python -m roozerball --tk             # Force zero-dependency Tkinter fallback
```

### Browser / WebAssembly Build (`pygbag`) & GitHub Pages Auto-Deploy (v1.0)

Run Roozerball directly inside Chrome, Edge, or Firefox (or build a static bundle in `build/web/` for itch.io / GitHub Pages):

```bash
pip install -e ".[web]"
python -m pygbag .            # Starts local web server at http://localhost:8000 (use localhost, not 127.0.0.1)
python -m pygbag --build .    # Builds static web bundle in build/web/
```

Every push to `main` automatically runs tests, builds the WebAssembly bundle, and deploys to **GitHub Pages** via [`.github/workflows/deploy-web.yml`](.github/workflows/deploy-web.yml) (enable **Settings → Pages → Source: GitHub Actions** in your repository once to publish live).

### Online & LAN Two-Player Multiplayer (v1.1)

Play head-to-head across two computers (or two windows on the same machine) using the zero-dependency `asyncio` TCP + RFC 6455 WebSocket multiplayer server (`roozerball/net.py`):

```bash
# Option A: Host & play in one command (starts embedded server on port 8765 and joins as Home)
python -m roozerball --host 8765

# Opponent joins from another machine or second terminal (joins as Visitor)
python -m roozerball --join 192.168.1.50:8765

# Option B: Dedicated headless server (accepts both Desktop TCP JSON-lines and Browser WebSocket clients!)
python -m roozerball.net --bind 0.0.0.0 --port 8765 --home Wombats --visitor Dropbears
```

### Graphical Franchise Mode & 10-Team League / Playoff Season Mode (v0.7–v0.9)

- **In-Window Graphical Franchise Hub (`v0.9`)**: Click **Season** in the top bar (or press `L`) inside the Pygame/Web GUI to pick any of the 10 clubs, view live Standings / Leaders / Playoff brackets, click any Starter and Bench Sub on your 20-player roster to customize your starting lineup, click **Play My Match Live** (while AI fixtures sim in the background), spend earned **Rule H13 `+1` stat upgrades** (`+SKL`, `+COM`, `+TGH`) in the off-season, and advance into **Season 2+** (Rule H14).
- **CLI / Batch League Runner**:

```bash
python -m roozerball --season                        # Interactive CLI round-by-round season (press E anytime to export)
python -m roozerball.season_cli --sim-all --seed 42  # Simulate full 10-team season, playoffs & export team/player stats
```
Exports four files into `logs/`:
- `roozerball_league_s1_<timestamp>.txt` — Standings, team tactical/rotation summary, league leaders, and **team-by-team 20-player Starter vs. Sub minutes & H13 rating progression**
- `roozerball_league_s1_<timestamp>.json` — Full structured league, fixture, team, and player stats
- `roozerball_league_s1_<timestamp>_teams.csv` — Team-level standings & rotation metrics
- `roozerball_league_s1_<timestamp>_players.csv` — All 200 league players (role, ratings, minutes, sub-ins, rests, goals, shots, catches, swoops, PIM, H13 upgrades)

### Headless AI Match Simulator & Balance Harness (v0.3)

```bash
python -m roozerball.sim --matches 50 --home-ai hard:aggressive --visitor-ai normal:balanced --seed 42
```

### Godot 3D Front-End (Playable 3D Arena)

**Prerequisites:** [Godot Engine 4.3+](https://godotengine.org/download/) and Python 3.9+.

**Option A — From the Godot editor:**

1. Open the Godot project manager → **Import** → select `godot/project.godot`
2. Click **Run** (F5) — the editor launches the 3D scene and automatically starts the Python `--stdio` bridge.

**Option B — From the command line:**

```bash
cd godot
godot --path . res://scenes/main.tscn
```

The Python bridge (`roozerball/godot_bridge.py --stdio`) communicates over a persistent JSON-lines stdin/stdout pipe and exits cleanly on EOF when Godot closes.

**Godot 3D controls:**
| Key / Input | Action |
|---|---|
| Left-click | Select figure / click highlighted 3D movement destination |
| `Space` / `T` / `A` | Next Phase / Play Full Turn / Toggle Auto-Play |
| `X` | Toggle **Human Dirty Play** (opportunistic cheap-shots, biker hits & ball-weapon) |
| `B` | Substitute selected on-track figure with best rested bench player |
| `M` | Mute / Unmute procedural 16-bit PCM stadium sound effects |
| `Ctrl+E` | Export full uncut Match Log + 20-player Starter/Sub Box Score (`logs/`) |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo phase or player decision |
| `Ctrl+S` / `Ctrl+O` | Quick-Save / Quick-Load JSON match state |
| `1`–`5` | Overhead / Broadcast / Trackside / Follow / Goal-cam cameras |

**3D features:**
- Procedurally-generated circular banked track (12 sectors × 4 rings)
- 3D figure meshes: capsules for skaters/catchers, boxes for bikers
- Temperature-based glowing steel ball with dynamic light
- Four stadium floodlights with real-time shadows
- Spectator stands with 200 crowd silhouettes
- Sector labels (A–L) as 3D billboards on the outer wall
- Atmospheric dust particle system
- Goal posts with emissive team-coloured glow zones
- Central cannon turret
- Full HUD: scoreboard, phase indicator, scrolling game log, penalty box display
- Goal-scored screen flash effect

### Tier 4 — Realistic Graphics (Pygame)

```bash
python -m roozerball.gui_tier4
```

The Pygame window opens at 1500 × 900 px with all Tier 3 features plus procedural track textures, stadium environment with crowd silhouettes and floodlights, post-processing (bloom, vignette, heat distortion), screen shake on impacts, motion blur afterimages, metallic ball with specular highlights and trail, atmospheric dust motes, and glass-morphism UI.

**Pygame-CE Keyboard shortcuts:**
| Key | Action |
|---|---|
| `N` / `P` | Next Phase / Play Turn |
| `L` | Open / Close **Graphical Season & Franchise Hub** (10-team league, 20-player lineup swapper, H13 upgrades) |
| `B` | **Mid-Match Bench Substitution** for the currently selected on-track figure |
| `X` | Toggle **Human Dirty Play** (opportunistic fouls + Referee detection risk) |
| `G` | Cycle Game Mode (Computer vs Computer / Human vs Computer / 2P Hot-Seat) |
| `D` | Cycle AI Difficulty (`Easy` / `Normal` / `Hard`) |
| `V` | Toggle **8-Bit Pixel Characters & Bikes** vs **Classic Board Tokens** |
| `Q` | Cycle Graphics Quality (`Low` / `Medium` / `High`) |
| `M` | Mute / Unmute procedural audio |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo phase or player move |
| `Ctrl+S` / `Ctrl+O` | Quick-Save / Quick-Load JSON match state |
| `Ctrl+E` | Export full uncut Match Log + 20-player Starter/Sub Box Score (`.txt`, `.json`, `_players.csv` in `logs/`, or browser download) |
| `Ctrl+Shift+E` | Export standalone Match Stats (`.json` + `_players.csv`, downloads CSV in browser) |
| `F` / `R` / `I` | Follow ball carrier / Reset camera / Toggle isometric perspective |
| `Esc` | Cancel current interaction / hold position |
| Mouse wheel | Zoom in / out (or scroll Replay Log when cursor is over right panel) |
| Middle / Right-click drag | Pan the board |

### Tier 3 — Enhanced Pygame

```bash
python -m roozerball.gui_tier3
```

The Pygame window opens at 1500 × 900 px with all Tier 2 features plus scene-graph rendering, radial incline gradients, ball heat shimmer, speed lines, goal-flash overlays, advanced trail particles, and themed rounded UI.

**Pygame-CE Keyboard shortcuts:**
| Key | Action |
|---|---|
| `N` / `P` | Next Phase / Play Turn |
| `L` | Open / Close **Graphical Season & Franchise Hub** (10-team league, 20-player lineup swapper, H13 upgrades) |
| `B` | **Mid-Match Bench Substitution** for the currently selected on-track figure |
| `X` | Toggle **Human Dirty Play** (opportunistic fouls + Referee detection risk) |
| `G` | Cycle Game Mode (Computer vs Computer / Human vs Computer / 2P Hot-Seat) |
| `D` | Cycle AI Difficulty (`Easy` / `Normal` / `Hard`) |
| `V` | Toggle **8-Bit Pixel Characters & Bikes** vs **Classic Board Tokens** |
| `Q` | Cycle Graphics Quality (`Low` / `Medium` / `High`) |
| `M` | Mute / Unmute procedural audio |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo phase or player move |
| `Ctrl+S` / `Ctrl+O` | Quick-Save / Quick-Load JSON match state |
| `Ctrl+E` | Export full uncut Match Log + 20-player Starter/Sub Box Score (`.txt`, `.json`, `_players.csv` in `logs/`, or browser download) |
| `Ctrl+Shift+E` | Export standalone Match Stats (`.json` + `_players.csv`, downloads CSV in browser) |
| `F` / `R` / `I` | Follow ball carrier / Reset camera / Toggle isometric perspective |
| `Esc` | Cancel current interaction / hold position |
| Mouse wheel | Zoom in / out (or scroll Replay Log when cursor is over right panel) |
| Middle / Right-click drag | Pan the board |

### Tier 2 — Pygame (fallback)

```bash
python -m roozerball.gui_pygame
```

The Pygame window opens at 1500 × 900 px with hardware-accelerated rendering, animated sprites, camera controls, incline lighting, and particle effects.

**Keyboard shortcuts:**
| Key | Action |
|---|---|
| `N` | Next Phase |
| `P` | Play Turn |
| `F` | Follow ball carrier (camera) |
| `R` | Reset camera |
| `Esc` | Cancel current interaction / skip movement |
| Mouse wheel | Zoom in / out |
| Right-click drag | Pan the board |

### Tier 1 — Tkinter (fallback)

```bash
python -m roozerball.gui
```

The window opens at 1500 × 900 px showing the circular board on the left and all game-state panels on the right.

---

## GUI Tour

### Top control bar

| Button | Action |
|---|---|
| **New Match** | Opens the match setup dialog (choose mode, team names, optional custom roster generation) |
| **Next Phase** | Advances one phase of the current turn (Clock → Ball → Initiative → Movement → Combat → Scoring) |
| **Play Turn** | Runs all six phases of one complete game turn in one click |
| **Gen Teams** | Opens the team generation dialog for the home team mid-match |

The label to the right of the buttons shows the current game mode (**Computer vs Computer** or **Human vs Computer**).

### Board canvas

The main canvas shows the full 12-sector × 5-ring circular track:

- **Sectors A–L** are labelled around the outer edge.
- **Goal squares** are highlighted green (home) and red (visitor).
- **Figures** appear as filled circles — blue for home, red for visitor — with a type letter in the centre:
  - `B` — Bruiser skater
  - `S` — Speeder skater
  - `C` — Catcher
  - `K` — Biker (motorcyclist)
- An **orange dot** inside a figure circle means that figure currently carries the ball.
- **Yellow dot** on a figure = moved this turn (cone marker, Rule I4).
- **Orange ring** = figure needs to stand up.
- **Purple box** = figure in man-to-man combat.
- **Green line** = figure holding a tow bar.
- **Red "E!"** = figure approaching endurance limit.
- **⚠ marker** on a square = obstacle present.
- **🔥 marker** = square is on fire (explosion aftermath).
- The **currently active sector** (initiative sector) is outlined in blue.
- Clicking a figure **selects** it and shows its stats in the right panel; **dashed cyan circles** appear on all legal movement destinations for that figure, with movement costs labelled below each option.
- Clicking empty canvas deselects.

### Right-side panels

| Panel | Contents |
|---|---|
| **Scoreboard** | Period number, time remaining, current turn, scores for both teams |
| **Phase** | Current phase name within the turn |
| **Initiative** | Which sector currently has initiative |
| **Ball** | Ball state (In Cannon / On Track / Fielded / Dead / Not in Play), temperature, and speed |
| **Selected Figure** | Name, type, all four stats (SPD / SKL / COM / TGH) with current modifiers, status, sector/ring/position, tow info, and endurance remaining |
| **Penalty / Recovery Box** | All figures currently serving penalties or recovering, with countdown timers |
| **Combat Resolution** | Summary of the last combat (type, totals, difference, and result) |
| **Dice Rolls** | Rolling log of every dice roll made during the match; **Roll 2d6** button for manual rolls |
| **Replay Log** | Full turn-by-turn event commentary — scroll up to review past turns |

---

## New Match Setup

Click **New Match** to open the setup dialog:

1. **Game Mode** — choose **Computer vs Computer** (watch both teams play themselves) or **Human vs Computer** (interactive move choices for the human side).
2. **Team Names** — enter names for the home and visitor teams.
3. **Generate home / visitor team** — tick either checkbox to open the Team Generation dialog before the match starts (see below).
4. Click **Start Match**.

---

## Team Generation

Click **Gen Teams** or tick a team checkbox in the New Match dialog to open the Team Generation screen.

The full roster of 20 figures is auto-generated according to Rules H6–H9:

- **10 skaters** — 6 Bruisers (SPD 5, higher Combat/Toughness) and 4 Speeders (SPD 7)
- **6 bikers** — SPD 2–12 (variable), lower combat
- **4 catchers** — SPD 6

Stats are rolled with **6 team-building points** (Rule H8): rolling a 6 costs 1 point to keep; otherwise a 6 is reduced to 4. Stat maximums are Skill 11, Combat 10, Toughness 11.

Click **Roll Team** to re-roll the roster. The preview pane shows every figure's stats before you commit. Click **Accept** to use that roster.

---

## Turn Phases in Detail

Each game turn has six phases, visible in the **Phase** display:

| Phase | What happens |
|---|---|
| **Clock** | Advances game time by 2 minutes (compressed mode). Penalty, shaken, and rest timers tick down. Figures at 0:00 become eligible to return. |
| **Ball** | If no ball is in play, the cannon fires. If the ball is on the track unfielded, it moves clockwise at its current speed, decelerates by 2, and slips down half a ring. Figures in its path make skill rolls to dodge. After 7 turns the ball dies regardless. |
| **Initiative** | A d12 roll selects the starting sector for this turn. |
| **Movement** | All 12 sectors are processed in initiative order. Figures in each sector move: inside ring to outside, left to right within each ring. Moved figures receive a cone marker. Bikers must lead with one straight square, can turn 90° at speed ≤ 6. Towed skaters move with the bike. The ball carrier must enter a new sector each turn (exception: up to 2 turns stationary in the goal sector for a scoring attempt). |
| **Combat** | Sectors rotate again from the initiative sector. Each figure may fight once. Brawl, man-to-man, assault, and swoop combat are resolved using the Combat Table. Cones are removed after each figure has fought. |
| **Scoring** | Any ball carrier in a goal-touching square with an activated ball may attempt a skill-roll-based shot. A goal increments the score and resets the field. A miss rolls the Missed Shot die (50% dead ball, 25% left, 25% right bounce). |

Click **Next Phase** to step through these one at a time; click **Play Turn** to run all six automatically.

---

## Playing a Match — Step-by-Step

1. Launch the GUI: `python -m roozerball.gui`
2. Click **New Match**, choose a mode and names, click **Start Match**.
3. Click **Play Turn** to run full turns automatically. Watch the **Replay Log** and **Scoreboard** for what's happening.
4. When you want to slow down and inspect a specific step, use **Next Phase** instead.
5. Click any figure on the board to see its full stats and legal move destinations.
6. Repeat until the three 20-minute periods are complete (30 turns in compressed / 2-minute-turn mode).

### Things to watch

- Which sector rolled initiative — it ripples through movement and combat order all turn.
- When the catcher fields the ball (or fumbles it).
- Whether the ball carrier completes a lap back to the fielding sector to activate the ball.
- The three-lap clock — after 3 laps without a scoring attempt, the ball dies.
- Brawl results: Indecisive → man-to-man; Breakaway → winners advance a square; Crush → decisive shunt.
- Penalty box: who got spotted, and for how long.
- Goal-sector combat — all three referees watch this sector closely.

---

## Quick "Wombats vs Dropbears" Smoke Test

For a classic backyard-broadcast feel:

1. Click **New Match**, set Home = `Wombats`, Visitor = `Dropbears`, mode = Computer vs Computer.
2. Click **Play Turn** three or four times to let the cannon fire and teams settle.
3. Switch to **Next Phase** once a catcher has the ball to watch activation lap-by-lap.
4. Click the ball carrier to see their move options highlighted.
5. Watch for: first brawl, first knockdown, first penalty, first goal attempt.

---

## Running the Tests

```bash
python -m unittest discover -s tests -q
```

The test suite covers all engine modules, full-match simulations, AI controllers, persistence, audio, league seasons, and the Godot `--stdio` bridge (**330 tests across 16 files**):

| Test file | Module tested |
|---|---|
| `test_game.py` | Full game phases, rules wiring, incline, man-to-man, assaults, penalties |
| `test_simulation.py` | Seeded determinism, full-match regression invariants, fatigue & subs |
| `test_controllers.py` | Modular AI difficulties (`Easy`/`Normal`/`Hard`), tactical profiles & `sim` |
| `test_persistence.py` | JSON save/load, undo/redo, structured `GameEvent`s, uncut match-log export |
| `test_godot_bridge.py` | Persistent `--stdio` JSON-lines bridge subprocess roundtrips & EOF exit |
| `test_v07_league_and_audio.py` | 10-team League/Playoffs/progression & 16-bit PCM procedural sound |
| `test_constants.py` | Lookup table helpers |
| `test_board.py` | Board, sectors, squares, O(1) figure lookup, incline bonuses |
| `test_figures.py` | Figure stats, cumulative injury modifiers, non-compounding fatigue |
| `test_dice.py` | Seeded dice functions, injury pairs, cycle chart |
| `test_ball.py` | Square-level ball physics, cannon, F1 activation, missed-shot bounces |
| `test_combat.py` | Brawl, man-to-man, assault, cross-ring swoops, modifiers |
| `test_scoring.py` | Scoring modifiers, attempt, penalty negation |
| `test_penalties.py` | Referee detection, enforcement, composition |
| `test_team.py` | Roster generation, star-vs-sub lineup & rest rotation |
| `test_season.py` | Season records, playoffs, between-game repairs, stat progression |

---

## Project Layout

```
Roozerball/
├── roozerball/
│   ├── engine/
│   │   ├── constants.py     # Enums, game constants, lookup tables
│   │   ├── board.py         # Track, sectors, squares, slots, incline movement
│   │   ├── figures.py       # Figure and Biker data classes, stat properties
│   │   ├── dice.py          # All dice roll functions and result types
│   │   ├── ball.py          # Ball state machine (cannon → track → fielded → dead)
│   │   ├── combat.py        # Brawl, man-to-man, assault, swoop resolution
│   │   ├── scoring.py       # Scoring attempt and modifier calculation
│   │   ├── penalties.py     # Referee system, penalty detection and enforcement
│   │   ├── team.py          # Team roster, lineup selection, substitution
│   │   ├── season.py        # Season structure, stat progression, aging
│   │   └── game.py          # Master game loop — all six turn phases
│   ├── gui/                 # Tier 1 — Tkinter GUI (fallback)
│   │   ├── app.py           # Tkinter application (board canvas, panels, dialogs)
│   │   └── __main__.py      # Entry point: python -m roozerball.gui
│   ├── gui_pygame/          # Tier 2 — Pygame GUI
│   │   ├── app.py           # Main game loop, event dispatch, callbacks
│   │   ├── renderer.py      # Board, sprites, camera, particles, lighting
│   │   ├── ui.py            # Side panels, dialog overlays, buttons
│   │   ├── constants.py     # Pygame-specific colours, layout, animation params
│   │   └── __main__.py      # Entry point: python -m roozerball.gui_pygame
│   ├── gui_tier3/           # Tier 3 — Enhanced Pygame with scene-graph
│   │   ├── app.py           # Scene-graph application, callbacks, dialogs
│   │   ├── renderer.py      # Scene-graph renderer with effects
│   │   ├── ui.py            # Themed panels and dialogs
│   │   ├── constants.py     # Tier 3 colours, gradients, animation params
│   │   ├── scene.py         # Scene-graph node system, transforms, animation
│   │   ├── particles.py     # Trail particles, exhaust, confetti
│   │   └── __main__.py      # Entry point: python -m roozerball.gui_tier3
│   └── gui_tier4/           # Tier 4 — Realistic Graphics (Pygame)
│       ├── app.py           # Main game loop with post-processing and screen shake
│       ├── renderer.py      # Realistic board renderer with stadium environment
│       ├── ui.py            # Glass-morphism panels and dialogs
│       ├── constants.py     # Tier 4 colours, effects, stadium parameters
│       ├── effects.py       # Post-processing pipeline (bloom, vignette, shake)
│       ├── textures.py      # Procedural track textures and crowd generation
│       ├── particles.py     # Enhanced particles with ambient atmosphere
│       ├── scene.py         # Scene graph (shared with Tier 3)
│       └── __main__.py      # Entry point: python -m roozerball.gui_tier4
├── godot/                   # Godot 3D front-end (recommended)
│   ├── project.godot        # Godot 4.3 project configuration
│   ├── scenes/
│   │   └── main.tscn        # Main scene (entry point)
│   └── scripts/
│       ├── game_bridge.gd   # Autoload: Python↔Godot JSON communication
│       ├── game_controller.gd # Scene root: wires arena + figures + HUD
│       ├── arena_builder.gd # Procedural 3D circular banked track
│       ├── figure_manager.gd # 3D figure creation, positioning, animation
│       ├── ball_visual.gd   # Temperature-based glowing ball with light
│       ├── camera_rig.gd    # Overhead / trackside / goal-cam system
│       ├── hud.gd           # 2D overlay: scoreboard, log, penalties
│       └── stadium_atmosphere.gd # Crowd stands, labels, dust particles
├── tests/                   # 283-test regression suite
├── docs/
│   └── Roozerball-rules.pdf # Source rules reference (©2010 J. P. Trostle)
└── roozerball-rules-to-implement.md  # Full implementation checklist
```

---

## Key Rules Quick Reference

| Rule | Summary |
|---|---|
| A2 | 10 per team: 5 skaters, 2 catchers, 3 bikers |
| A3 | Movement is **counter-clockwise only** |
| A8 | Ball carrier must complete a full lap back to the fielding sector to **activate** the ball |
| A9 | Offence has **3 laps** after activation to score or the ball dies |
| B2 | Ball carrier must enter a new sector each turn (max 2 turns in goal sector) |
| B4 | Moving clockwise = penalty (3 min first offence, 1 period second) |
| B8 | Bikers cannot enter goal squares, handle the ball, or score |
| C10–C11 | Moving **downhill** (toward floor) grants +1 to +5 speed bonus; **uphill** costs extra |
| D3 | **Skill check**: roll 2d6 ≤ skill (± modifiers) |
| D4 | **Combat check**: sum each side's combat + modifiers + 2d6; higher total wins |
| E9 | Bike can **tow up to 3 skaters**; each skater reduces max bike speed by 1 |
| G37 | **The Swoop**: attacker moves down at least 1 ring and tackles from above; swooper always falls |
| H3 | **Endurance**: max playing time = Toughness + 3 minutes before mandatory rest |

For the complete rules, see `docs/Roozerball-rules.pdf`.

---

## What's Included in v0.2 – v0.7 & Future Ideas

Implemented across **v0.2 – v0.7**:
- **Full tabletop rule fidelity (v0.2)**: Seeded RNG (`roozerball.engine.rng`), non-compounding fatigue & star/sub rest rotation, square-level ball physics, F1 activation & missed-shot bounces, cross-ring swoops, assaults, man-to-man drift, cannon-track movement, and cumulative shaken/injury modifiers.
- **Modular AI & Simulator (v0.3)**: `Easy` / `Normal` / `Hard` AI controllers with `aggressive` / `balanced` / `defensive` profiles (`roozerball.engine.controllers`) and `roozerball.sim` CLI harness.
- **Persistence & Analytics (v0.4)**: JSON save/load, phase-level undo/redo, structured `GameEvent` stream, post-match box-score stats, non-blocking `pending_decision` state machine, and full uncut match-log export (`logs/` on desktop or browser download on web).
- **Playable Godot 3D (v0.5)**: Persistent `--stdio` JSON-lines bridge, batched `MultiMeshInstance3D` track & crowd rendering, and 3D raycast click-to-play.
- **Unified Pygame-CE & WebAssembly (v0.6)**: Low/Medium/High quality presets, 2-player Hot-Seat, `pygbag` browser build (`main.py` + `pygbag.ini`), and GitHub Actions CI.
- **Season Mode & Procedural Audio (v0.7)**: 10-team Aussie League & Playoff manager (`roozerball.league`, `roozerball.season_cli`) with full team/player CSV/JSON/TXT analytics exports and zero-asset 16-bit PCM stereo sound synthesiser (`roozerball.audio`).
- **8-Bit & 3D Voxel Character Graphics (v0.8)**: Procedural 8-bit pixel-art men, women & motorcycles (`roozerball.gui_tier4.sprites`, `[V]` toggle) with circular-arc skating in Pygame/Web, plus articulated 3D voxel men, women & motorcycles with spinning wheels, tow cables, and banked circular-arc skating in Godot 3D (`godot/scripts/figure_manager.gd`).

Future ideas for **v0.8+**:
- **Online multiplayer** — WebSocket / LAN lobby wrapping the JSON decision protocol
- **Graphical Season Mode screens** — interactive in-canvas standings table, bracket view, and roster editor
- **Skeletal 3D animations & shaders** — animated skater/motorcycle rigs and weather effects in Godot

---

## Future Graphics Options

Tiers 1–4 are all implemented. Below is the status and remaining upgrade paths:

### Tier 1 — Stay in Python, enhance Tkinter ✅ Complete

Available via `python -m roozerball.gui`. Procedural sprites, smooth animation, particles, track texture, zoom & pan.

### Tier 2 — Python 2D game framework (Pygame) ✅ Complete

Available via `python -m roozerball.gui_pygame`. All Tier 2 enhancements implemented:

| Enhancement | Status |
|---|---|
| **Pygame migration** | ✅ Hardware-accelerated rendering with 60 FPS game loop |
| **Animated sprites** | ✅ Frame-by-frame animation for idle, movement, and combat states with wobble/pulse effects |
| **Camera system** | ✅ Follow ball carrier (`F`), lock sector, smooth scroll, zoom (`mouse wheel`), pan (`right-click drag`), reset (`R`) |
| **Lighting / shadows** | ✅ Ring-brightness incline lighting, figure shadows proportional to ring height, additive spotlight on ball carrier |
| **Particle system** | ✅ Pygame-native particles for cannon fire, crashes/knockdowns, and goal celebrations |

### Tier 3 — Enhanced Pygame with scene-graph architecture ✅ Complete

Available via `python -m roozerball.gui_tier3`. All Tier 3 enhancements implemented:

| Enhancement | Status |
|---|---|
| **Scene-graph node system** | ✅ Figures, ball, markers, and UI as individual `SceneNode` objects with transforms and z-ordering |
| **Radial incline gradients** | ✅ Per-ring gradient overlays simulating banked track incline lighting |
| **Enhanced animations** | ✅ Smooth interpolation with 6-frame movement, 4-frame combat, stand-up, and fall sequences |
| **Ball heat glow & shimmer** | ✅ Animated pulsing shimmer overlay keyed to ball temperature (very hot → cool) |
| **Speed lines** | ✅ Directional speed trails on figures with SPD ≥ 5 during movement |
| **Goal-flash celebration** | ✅ Full-board golden flash overlay fading over 1.5 seconds on every goal scored |
| **Advanced particle system** | ✅ Trail-enabled particles for cannon sparks, motorcycle exhaust, dust clouds on falls, and confetti on goals |
| **Themed UI** | ✅ Rounded-corner panels and dialogs with shadow effects, hover/pressed button states |
| **Isometric toggle** | ✅ Press `I` to toggle isometric perspective (pseudo-3D banked track view) |

### Tier 4 — Realistic Graphics (Pygame) ✅ Complete

Available via `python -m roozerball.gui_tier4`. All Tier 4 enhancements implemented:

| Enhancement | Status |
|---|---|
| **Procedural track textures** | ✅ Noise-based surface grain, dashed lane markings, scuff/wear marks, sector tick marks |
| **Stadium environment** | ✅ Outer wall with highlight, railing, floodlight rigs with subtle flicker |
| **Crowd silhouettes** | ✅ Animated spectator outlines in the stands with staggered bobbing |
| **Multi-source floodlight lighting** | ✅ Four stadium floodlights with soft penumbra, per-square brightness boost |
| **Post-processing: bloom** | ✅ Software bloom pass extracting bright pixels, blur, and additive composite |
| **Post-processing: vignette** | ✅ Darkened edges for cinematic framing |
| **Post-processing: heat distortion** | ✅ Localised shimmer near the ball keyed to temperature |
| **Screen shake** | ✅ Camera trauma system for cannon fire, crashes, and goals with decay |
| **Motion blur afterimages** | ✅ Fading ghost trail on fast-moving figures (SPD ≥ 5) |
| **Enhanced figure rendering** | ✅ Multi-layer sprites with specular highlight spots, floodlight brightness boost |
| **Metallic ball** | ✅ Inner gradient, dual specular highlights, afterimage trail, enhanced shimmer |
| **Team-tinted speed lines** | ✅ Speed trails tinted to team colour (blue for home, red for visitor) |
| **Atmospheric particles** | ✅ Persistent ambient dust motes floating in the arena atmosphere |
| **Enhanced particle effects** | ✅ Impact sparks, floating embers, rotated confetti, golden confetti burst on goals |
| **Goal glow pulsing** | ✅ Goal squares pulse with team-coloured glow |
| **Tow bar energy effect** | ✅ Animated brightness pulse on tow bar connection lines |
| **Glass-morphism UI** | ✅ Frosted-glass panels with translucent backgrounds, gradient buttons, top-glow borders |

### Godot 3D Front-End ✅ Complete

Available via Godot Engine 4.3+ (open `godot/project.godot`). The Python engine runs as a bridge process:

| Feature | Status |
|---|---|
| **3D banked track** | ✅ Procedural 12-sector × 4-ring circular arena with height offsets |
| **3D figure meshes** | ✅ Capsules (skaters/catchers), boxes (bikers) with team colours and type labels |
| **Temperature ball** | ✅ Metallic sphere with temperature-based colour, emission glow, and dynamic OmniLight |
| **Stadium floodlights** | ✅ Four SpotLight3D rigs with shadows, moonlight fill |
| **Spectator stands** | ✅ Tiered seating geometry with 200 crowd silhouettes |
| **Goal posts** | ✅ Team-coloured frame with emissive glow zone |
| **Cannon turret** | ✅ Central pedestal with angled barrel |
| **Camera system** | ✅ Overhead (1), trackside auto-orbit (2), goal-cam (3) with smooth lerp |
| **HUD overlay** | ✅ Scoreboard, phase indicator, scrolling game log, penalty box, controls help |
| **Auto-play** | ✅ Press A to toggle continuous auto-advance |
| **Atmospheric particles** | ✅ GPU dust motes floating in the arena |
| **Goal flash effect** | ✅ Screen-wide gold flash on goal scored |
| **Python↔Godot bridge** | ✅ JSON file IPC — no network sockets required |

### Future — Full 3D Enhancements

For a premium visual experience in future iterations:

- **Skeletal animation** — 2D/3D skeleton rigs for skater run cycles, combat swings, falls
- **GLSL shaders** — GPU shaders for advanced glow, speed distortion, and atmospheric effects
- **Ragdoll physics** — figures tumble realistically on knockdowns, swoops, and motorcycle crashes
- **Broadcast camera** — TV-style camera angles with smooth cinematic transitions
- **Weather / atmosphere** — night matches with rain on the track surface, pyrotechnics for goals
- **Web export** — one-click HTML5 build for browser play with no install required
- **VR spectator mode** — watch the match from a virtual seat in the arena
