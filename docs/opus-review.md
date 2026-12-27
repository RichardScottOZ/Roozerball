# Roozerball — Code Review & Improvement Roadmap (`opus/review`)

*Review date: 2026-12-26 · Baseline: `main` @ `8f8a41a`*

## How this review was done

- Read the engine, bridge, Godot scripts and the four Python GUIs.
- Ran the test suite: **283 tests pass in 0.14 s on Python 3.9.13**, even though the README says 3.11+.
- Ran a **200-match headless Monte Carlo simulation** (`Game().play_turn()` until `game_over`, seeded 0–199):

| Metric | Result |
|---|---|
| Crashes / exceptions | **0** — the engine is stable |
| Speed | ~400 ms per full 61-turn match |
| Results | Home 56 · Visitor 72 · Draw 72 |
| Goals per match | avg **1.4**, max 4, **33 of 200 matches 0-0** |
| Swoops | **0** in 200 matches |
| Successful catcher fields logged | ~0 (one sample game: 15 failed pick-ups, 29 figures "clipped by the ball") |
| Avg on-field figure speed, by quarter | **4.2 → 3.0 → 1.4 → 0.7** (the game grinds to a halt) |
| Ring usage | Nearly every move is `middle→middle`, so incline play (the heart of the game) is unused |

**Bottom line:** the engine is stable and well covered by unit tests, but a full match does not play like Roozerball yet. A few rule bugs compound each other: figures tire to a standstill, penalised players never return, swoops are impossible, and the AI never uses the banked track. The unit tests check pieces in isolation, so they missed all of this. The checklist marks 100 % done, but a number of "done" helpers are never called from the game loop.

---

## 1. Critical gameplay bugs (verified)

| # | Bug | Evidence | Effect |
|---|---|---|---|
| 1 | **Endurance penalty compounds without limit** | [game.py `_advance_endurance`](../roozerball/engine/game.py#L1338-L1365): `speed_mod` drops by the growing block count on *every* move and never resets | Avg speed falls from 4.2 to 0.7 over a match. The 3rd period is almost static |
| 2 | **Penalised / shaken figures never return** | [game.py:757](../roozerball/engine/game.py#L757) skips figures with `is_out_of_play`, and [figures.py:166](../roozerball/engine/figures.py#L166) makes that True whenever `not is_on_field` | Teams only ever shrink. `team.penalty_box` is never emptied. Ejection (H2) only logs a message |
| 3 | **Swoops can never happen** | Combat looks for targets in the *same square*, while `validate_swoop` needs `ring == target.ring + 1` | 0 swoops in 200 matches (G37–G43 are dead code) |
| 4 | **Scoring ignores ball activation (F1)** | Neither `execute_scoring_phase` nor [scoring.py](../roozerball/engine/scoring.py) checks `ball.is_activated`. `test_successful_goal_still_resets_the_field` locks this in | Goals can be scored with an unactivated ball |
| 5 | **Home team is always the attacker** | [game.py:493](../roozerball/engine/game.py#L493) `resolve_brawl(home_figures, visitor_figures)` | Attacker-only modifiers (moving vs standing, above, behind) always favour Home |
| 6 | **Missed shot: bounce ignored, shooter keeps ball** | Only `dead_ball` is handled. `has_scored_attempt` is never set | Shooter can retry every turn |
| 7 | **Ball stuck on a penalised carrier / teleports to sector A** | `_enforce_penalty` removes the carrier without dropping the ball. `_drop_ball_from_carrier` uses `sector_index or 0` after `_remove_from_board` | "Ball controlled by X" forever, or the ball jumps to A |
| 8 | **Goal-tending check clears `has_moved` after movement** | `_check_goal_tending` | Defenders drop out of combat via the I1 filter and can't be touched |
| 9 | **Ball moves 1 *sector* per speed point, not 1 square** | `ball.move_ball` | A 15–30 speed ball laps the track 1–2.5× per turn. It never reaches the floor before the 7-turn death (C14) |
| 10 | **Bikers always run at 12** and so can never change ring (>6 bans turning) | `Biker.speed` ignores `base_speed`. There is no speed choice | Tow play is limited to one ring |
| 11 | **Season: broken-arm suspension grows forever** | `season.between_games` adds 5 games on every call while the injury persists | — |

### Rules marked ✅ that are not wired into the game loop

These helpers exist but `game.py` never calls them:

- `resolve_man_to_man`
- `resolve_assault`. Controlled squares are simply impassable, so F20/G27 are effectively missing
- `_detect_packs` / `_move_pack` (F16–18)
- `Ball.steal` (A12)
- `_carry_figure` (F26)
- `_check_cannon_track_ball_hit` (F28–33)
- `_push_damaged_bike` (E21)
- `check_stopped_figures` (B5) and `check_field_composition` (B11)
- `effective_penalty_minutes` / `minutes_per_turn` (H4). The clock always ticks 1 min, so README's "2 minutes / 30 turns" is wrong: it is 60 turns
- `calculate_incline_bonus`. Movement uses a flat cost of 1 or 2, so the C10/C11 downhill bonus never applies

Two more never fire: brawl results G16–G20 (switch squares / push) are never applied, and the `human_escalate_callback` / `human_pack_callback` hooks are never called.

> **Recommendation:** change the checklist status to ✅ / 🟡 partial / ❌ so the README is accurate.

---

## 2. Front-end & bridge issues (verified samples)

**Godot bridge (temp-file IPC)**
- Commands aren't serialised. Auto-play (0.6 s) plus a key press can overwrite `cmd.json` before Python reads it.
- The command write isn't atomic ([game_bridge.gd:425](../godot/scripts/game_bridge.gd#L425)). Python marks the mtime as handled even when the read was partial, so the command is lost and Godot shows a 10 s timeout.
- On Windows, `os.replace` on `state.json` can raise while Godot has the file open. A second failure kills the bridge.
- Errors keep the same `_seq`, so Godot never sees `_error` and just times out.
- **The Python process is orphaned** when Godot is stopped from the editor. It has no parent-alive check.
- Python discovery tries bare `python3`/`python` before `VIRTUAL_ENV`, and never checks the repo's own `.venv`.

**Godot scene**
- **Spectator only.** There are no colliders or picking, and no menu (new match, speed, pause).
- Figures and the ball are drawn *inside* the banked surface. Anchors use the ring's inner-edge height, about 1.25 units too low on the upper ring. Ring heights don't join up, and the goal crossbar points radially.
- Follow cameras aim at the *previous* target (they read positions before the lerp).
- About 580 separate MeshInstances (200 crowd boxes, each with its own mesh and material). These should be MultiMesh plus merged ArrayMeshes.
- The HUD is laid out in absolute 1920×1080 pixels. The penalty panel overlaps its title, and log text isn't BBCode-escaped.

**Python GUIs**
- The three pygame tiers are about 90 % copy-paste in `app.py` and roughly 50–65 % overall (~7.5 k lines). Bugs are copied too:
  - Right-drag pan never works: a second, unreachable `MOUSEMOTION` branch ([tier4 app.py:135 vs 152](../roozerball/gui_tier4/app.py#L135-L156)).
  - The mouse wheel zooms twice per notch: both buttons 4/5 and `MOUSEWHEEL` are handled.
  - `movement_options_with_costs()` is recomputed every frame at 60 FPS.
- Tier 4 bloom allocates full-screen Surfaces every frame. Heat distortion only shifts right. Shake decay ignores `dt`.

**Packaging / docs**
- `pyproject.toml` says `>=3.8`, the README says 3.11+, and the Godot docs say 3.9+.
- No dependencies or extras (pygame), no console scripts, no CI, no linter or type checker.
- [using-godot.md](using-godot.md) has drifted from the code: line numbers, key table, panel positions.

---

## 3. Suggested release roadmap

Each version is a shippable increment. Version numbers continue from `pyproject.toml` (`0.1.0`).

### v0.2 — "It actually plays like Roozerball" (engine correctness)
1. Fix bugs #1–#11 above. Each fix gets a regression test.
2. **Deterministic RNG.** Add `Game(seed=…)` holding one `random.Random` that is passed to dice, ball and team. This enables reproducible bugs, replays and AI tuning.
3. **Headless match simulator plus invariant tests**, e.g. `tests/test_simulation.py`. Run N seeded matches and assert:
   - ≤ 10 figures per team
   - the ball carrier is on the board
   - no NaN or negative stats
   - avg speed in period 3 ≥ 70 % of period 1
   - swoops, steals and assaults each happen at least once in 50 matches

   This one test would have caught every bug in section 1.
4. Wire the incline bonus into movement and move the ball in squares, not sectors.
5. Wire in man-to-man, assault, packs and steal, or honestly mark them 🟡 in the checklist.
6. Fix the README and checklist (60 turns, Python version, partial statuses).

### v0.3 — "Smarter opponents" (AI & balance)
1. Pull AI out of `game.py` into a `Controller` interface: `AIController`, `HumanController`, `RemoteController`. This replaces the 6 ad-hoc callbacks and the hard-coded `TeamSide.HOME`.
2. AI that uses the banked track:
   - drop rings for the downhill bonus
   - set up swoops
   - pick biker speeds and tow lanes
   - screen the goal
   - choose targets by expected value rather than max combat
3. Difficulty levels (Easy / Normal / Hard) and personalities (Aggressive / Defensive / Balanced).
4. **Balance harness.** `python -m roozerball.sim --matches 1000 --ai hard,easy` prints win rate, goals per match, injuries and penalties per match. Use it to tune toward about 3–6 goals per match, versus 1.4 today.

### v0.4 — "Save, replay, share" (state & events)
1. `Game.to_dict()` / `from_dict()` using figure IDs instead of object references, plus RNG state. Use it for save/load, undo and a single state schema shared by every front-end.
2. A **structured event stream** (`{"type":"brawl","attackers":[…],"result":"breakaway"}`) next to the text log. GUIs animate from events instead of parsing log text, and replays become just seed + decisions.
3. A post-match stats screen: possession, combat win %, shot accuracy, per-figure lines.
4. Replace blocking callbacks with a **pending-decision state machine** (`game.pending_decision` → `game.submit(decision)`). This is required for v0.5 and v0.6.

### v0.5 — "Play it in 3D" (Godot interactive)
1. **Replace temp-file IPC with stdio JSON-lines** via `OS.execute_with_pipe()`, which Godot 4.3 already supports. This brings request IDs, one request in flight at a time, `{"ok":false,"error":…}` replies, and Python exiting on stdin EOF (no more orphans or file races).
2. Python discovery order: `--python=`, then repo `.venv`, `VIRTUAL_ENV`, `CONDA_PREFIX`, `py`, `python`. Launch the resolved `sys.executable` and cache it.
3. Picking: analytic ray → cone → polar → (sector, ring, pos), or Area3D per square. Add selection rings, move-option overlays with costs, and click-to-target combat.
4. Control-based menus (new match, team picker, speed slider, pause) with an anchored, resolution-independent HUD.
5. Visual fixes: incline-correct anchors, continuous ring heights, crossbar, camera lag. Performance: MultiMesh crowd and merged track/wall meshes.
6. Upgrade to **Godot 4.5**: typed dictionaries (4.4), AccessKit screen-reader support for the HUD (4.5).

### v0.6 — "Play it anywhere" (web & consolidation)
1. **Consolidate the pygame GUIs** into one app built from Tier 4, with quality presets (Low = Tier 2 look, Medium = Tier 3, High = Tier 4). Delete `gui_pygame` and `gui_tier3`. Keep Tkinter only as a no-dependency fallback, or retire it.
2. Switch to **pygame-ce**, an actively maintained drop-in replacement. Use its `gaussian_blur`/`box_blur` for bloom and cache Surfaces.
3. **Browser build via pygbag.** The engine is pure Python, so this is the cheapest web route once the v0.4 decision state machine removes the nested modal loops.
4. Hot-seat two-player mode, which falls out of the `Controller` interface.

### v0.7+ — "League night"
- Season mode UI (standings, playoff bracket, stat leaders) on top of the existing `season.py`.
- Sound: cannon, crashes, whistle, crowd swell on goals.
- Network play: a WebSocket server wrapping the pending-decision engine. The same server can drive a Godot web export.
- Broadcast camera director, ragdoll knockdowns, night/rain matches.

---

## 4. Tooling & tech upgrades

| Area | Now | Suggest |
|---|---|---|
| Python | `>=3.8` declared, 3.9 works, README says 3.11 | Target **3.11+** (3.9 is EOL), declare it once, use `match` and modern typing |
| Packaging | no deps, no scripts | `[project.optional-dependencies] gui = ["pygame-ce>=2.5"]`; scripts `roozerball`, `roozerball-bridge`, `roozerball-sim` |
| Env | manual venv | **uv** (`uv sync`, `uv run`) with a lockfile |
| Lint / types | none | **ruff** (lint + format) and **mypy**/pyright on `engine/`. Replace `getattr(f,'is_biker',False)` duck typing with real types |
| Tests | unittest, 283 unit tests | Add pytest (runs existing tests unchanged), `hypothesis` for property tests, the seeded simulation suite, and coverage |
| CI | none | GitHub Actions: ruff, mypy, tests on 3.11–3.13, plus a Godot headless import check |
| Godot | 4.3 | **4.5** |
| Pygame | pygame | **pygame-ce** |
| Web | — | pygbag (pygame) or Godot web export with a hosted engine |

---

## 5. Roadmap execution status on `opus/review`

1. ✅ `v0.2.0` — Complete rules & engine correctness (seeded RNG, simulation invariants, fatigue/subs/return-to-play, square ball physics, F1 activation & bounces, cross-ring swoops, C10/C11 incline Dijkstra, man-to-man drift & combat, assaults on controlled squares, Breakaway shunts, combat ball retention/steals, packs, biker speed choice & damaged bike removal, cannon-track wrecks, carrying/stretcher bearers, B5/B11/H2 penalties, cumulative shaken+injured, H4 2-minute turns).
2. ✅ `v0.3.0` — Modular `Controller` / `AIController` (`easy`/`normal`/`hard` × `balanced`/`aggressive`/`defensive`), `roozerball.sim` headless balance CLI (`Hard` beats `Easy` 19–1–0 in a 20-match seeded series), and O(1) figure-to-square lookup.
3. ✅ `v0.4.0` — Deterministic JSON save/load (`to_dict`/`from_dict`, `save_json`/`load_json`), undo/redo stack, structured `GameEvent` stream, `match_stats()`, and non-blocking `pending_decision` / `submit_decision` state machine.
4. ✅ `v0.5.0` — Godot↔Python stdio JSON-lines bridge (`--stdio` via `OS.execute_with_pipe()`, `.venv`-first discovery, request IDs, automatic EOF exit), batched MultiMesh 3D arena (~580 draw calls → 4), continuous banked surface heights, tangential goal crossbars, analytic 3D ray picking, and anchored interactive HUD (`CvC` / `HvC` / `Hot-Seat`).
5. ✅ `v0.6.0` — Consolidated Pygame GUI with `Low`/`Medium`/`High` quality presets, fixed pan & single-step mousewheel zoom, cached movement options, 2-Player Hot-Seat, Save/Load/Undo hotkeys, `pygbag` WebAssembly `mainloop_async()` (`main.py`), `pyproject.toml` extras/scripts, and GitHub Actions CI.
6. ✅ `v0.7.0` — 10-team League & Playoff Season Mode (`roozerball.league` & `roozerball.season_cli` / `py -m roozerball --season` using the 10 Aussie teams from `docs/league_teams.md`), zero-asset 16-bit PCM procedural sound effects (`roozerball.audio`), and updated Godot/review documentation.

---

## 6. Progress log

### PR 1–2: seeded dice, simulation tests, fatigue and return-to-play

**What changed**

- **Seeded dice.** New [rng.py](../roozerball/engine/rng.py) holds one shared engine `random.Random`.
  - `dice`, `ball`, `team` and `game` use it.
  - `Game(seed=…)` replays a match exactly, rosters included.
  - GUI particle effects no longer disturb the dice sequence.
- **Fatigue (H3).**
  - New `Figure.fatigue_penalty` field, recomputed from `endurance_used`: −1 once past the limit, −1 more per extra Toughness+3 block. It no longer compounds into `speed_mod` and friends.
  - Bikers are exempt, as the rules say.
- **Rest and substitutions (H3/D11/D14).** Each clock phase:
  - On-track figures at their endurance limit, or shaken/injured, swap with a ready same-type bench figure. Tired figures rest 3–6 minutes, and benched figures recover when their timers run out.
  - Unconscious/dead figures move to `injured_out` and a substitute comes on.
  - Penalised figures are still never replaced (B16).
- **Return to play (B16/D13).**
  - Penalty-box and repaired-bike figures now return when their time is served. They are taken out of `team.penalty_box` and placed at their team's track access.
- **Ball and links on removal.**
  - A penalised or knocked-out carrier drops the ball *before* leaving the board.
  - Removal also breaks tow-bar and man-to-man links.
- **Bikers counted twice.** `Square.figures_in_square()` listed each biker twice (once per slot), so bikers joined brawls twice. It now lists distinct figures. Square control still counts slots, so a bike counts for the half-square it covers.
- **New [test_simulation.py](../tests/test_simulation.py)** (15 tests):
  - full seeded matches with invariants checked every turn
  - determinism
  - speed in the last quarter ≥ 80 % of the first
  - fatigue, rotation, return-to-play and replacement unit tests
  - an `expectedFailure` test that tracks the swoop bug

**Measured effect (60 seeded matches)**

| Metric | Before | After |
|---|---|---|
| Avg skater speed, quarters 1→4 | 4.2 → 3.0 → 1.4 → 0.7 | **5.3 → 5.3 → 5.3 → 5.4** |
| Fewest figures on the field during a match (avg) | as low as 16 | **20** |
| Rest substitutions per match | 0 | ~21 |

> [!WARNING]
> **Goals per match fell from 1.4 to ~0.1.** An A/B test with fatigue switched off entirely gives the same ~0.1. The old scoring rate was a side effect of exhausted figures crawling into the goal sector late in the match. The real bottleneck is that the ball almost never reaches a skater: about 2 fields, 1.4 hand-offs and 0 activations per match, because the ball moves a whole *sector* per speed point (bug #9). That is the next fix to make, together with the F1 activation check (bug #4).

### PR 3–4: square-level ball movement, F1 activation & missed-shot bounces, cross-ring swoops, incline movement, and star/sub rotation

**What changed**

- **Square-by-square ball physics (C13–C18, A6, D26–D31).**
  - [ball.py](../roozerball/engine/ball.py) now moves **one square per speed point** around the active ring (`SQUARES_PER_RING`) instead of jumping an entire sector per point, and slips down half a square (one ring every even turn) *before* moving.
  - Dropped balls (`is_dropped=True`, C18) roll downhill through the lower rings to the gutter in the same turn instead of decelerating to 0 in place.
  - Fresh unfielded cannon balls can only be fielded by upright catchers with an action (or temporary skater-catchers at −3 when all 4 catchers are out, D30); regular skaters dodge instead of bare-handing unfielded cannonballs.
  - Uncontested hand-offs (D28, no standing opponent in the square and upright carrier) succeed automatically without a spurious drop roll; teammate skaters arriving in base-to-base contact with a moved/fallen catcher also trigger hand-offs (F11/F13).
- **Scoring activation, red-line distance, bounces & steals (F1–F9, A12).**
  - `execute_scoring_phase` and [scoring.py](../roozerball/engine/scoring.py) now require the ball to be **activated** for the shooter's team (F1) and limit each skater to one shot per turn (D20).
  - Legal shots can be taken from red-line squares in Middle (`distance=1`, −1) and Lower (`distance=2`, −2) as well as Upper (`distance=0`), counting blocking defenders along the line (F3/F7).
  - Missed shots that don't go dead bounce left or right of the red line (`Ring.UPPER` pos 2 or 1), dropping off the shooter so nearby figures with an action can fight for the rebound (F8–F9); opposing recoveries trigger `Ball.steal` (A12).
- **Brawl attacker order & cross-ring swoops (G12, G37–G43) + C10/C11 incline movement.**
  - [board.py](../roozerball/engine/board.py) `squares_in_range` now uses Dijkstra search with C10 consecutive downhill bonuses (`+1, +2, +2`, matching rulebook Example X4) and C11 consecutive uphill costs (`+1, +2, +2`, Example X5), plus exact ≥1/3 arc-overlap `are_in_base_to_base_contact` (F10).
  - Brawl attacker side in [game.py](../roozerball/engine/game.py) is chosen by movement/slot initiative order within the square instead of hardcoding Home as attacker (G12).
  - Swoops now search one ring *below* the swooper in base-to-base contact (G39–G40), and [combat.py](../roozerball/engine/combat.py) `resolve_swoop` checks toughness (−1) on the swooper when the swooper loses (G43).
- **Rating-aware starters, star return from rest, and optional toggles (H3, D14).**
  - [team.py](../roozerball/engine/team.py) `select_starting_lineup` picks the highest-rated 5 skaters (including top Speeders!), 2 catchers, and 3 bikers by `overall_rating`, leaving lower-rated players as bench subs.
  - When a rested star on the bench is ready (`overall_rating` higher than an on-track non-busy sub), the AI rotates the star **back on**.
  - Added `Game(..., endurance_enabled=True, auto_substitutions=True)` toggles so games can also be played with manual/disabled auto-subs where tired players stay out and visibly slow down.

**Measured effect (50 seeded matches with `auto_subs=True`, 20 with `auto_subs=False`)**

| Metric | After PR 1–2 | After PR 3–4 (`auto_subs=True`) | After PR 3–4 (`auto_subs=False`) |
|---|---|---|---|
| Catcher fields / match | 2.0 | **5.50** | **6.00** |
| Hand-offs / match | 1.4 | **4.98** | **5.15** |
| Ball activations / match | 0.00 | **2.94** | **4.60** |
| Scoring attempts / match | 0.83 | **2.44** | **3.70** |
| Goals / match (all F1-activated) | 0.10 | **1.42** (Home 0.60, Vis 0.82) | **1.80** (Home 0.85, Vis 0.95) |
| 0–0 matches | 92 % (55/60) | **18 % (9/50)** | **10 % (2/20)** |
| Missed-shot bounces / match | 0.00 | **0.36** (steals: 0.14) | **0.85** (steals: 0.40) |
| Cross-ring swoops / match | 0.00 | **14.32** | **24.05** |
| Avg skater speed Q1 → Q4 | 5.3 → 5.4 | **5.72 → 5.63 → 5.61 → 5.61** | **4.72 → 3.47 → 2.29 → 1.36** |
| Star returns from rest / match | 0 | **21.74** | 0 (manual/off) |
