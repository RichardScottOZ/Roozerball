#!/usr/bin/env python3
"""Godot ↔ Python engine bridge (v0.5+).

Supports two IPC transports:
1. ``--stdio`` (recommended, Godot 4.3+ ``OS.execute_with_pipe``):
   Reads newline-delimited JSON commands from ``stdin``, writes one JSON line
   per response to ``stdout``, and exits cleanly on ``stdin`` EOF (preventing
   orphaned Python processes and file-locking races).
2. ``--cmd-file`` / ``--state-file`` (fallback):
   Atomic temp-file polling with request-ID deduplication, Windows
   ``PermissionError`` retries, and optional ``--parent-pid`` watchdog.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure the repo root is on sys.path so ``roozerball.engine`` is importable.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from roozerball.engine.constants import Ring, TeamSide
from roozerball.engine.controllers import AIController
from roozerball.engine.game import Game


class GodotBridge:
    """Wraps a :class:`Game` and serialises its state & interactive decisions as JSON."""

    def __init__(
        self,
        home_name: str = "Wombats",
        visitor_name: str = "Dropbears",
        mode: str = "cvc",
        home_ai: str = "normal:balanced",
        visitor_ai: str = "normal:balanced",
        seed: Optional[int] = None,
    ) -> None:
        self._seq = 0
        self.mode = mode
        self.home_ai = home_ai
        self.visitor_ai = visitor_ai
        self.game = self._build_game(home_name, visitor_name, mode, home_ai, visitor_ai, seed)

    @staticmethod
    def _build_game(
        home_name: str,
        visitor_name: str,
        mode: str,
        home_ai: str,
        visitor_ai: str,
        seed: Optional[int],
    ) -> Game:
        mode = (mode or "cvc").lower()
        if mode == "hvc":
            interactive = True
            human_sides = {TeamSide.HOME}
        elif mode == "hvh":
            interactive = True
            human_sides = {TeamSide.HOME, TeamSide.VISITOR}
        else:
            interactive = False
            human_sides = set()
        return Game(
            home_name=home_name,
            visitor_name=visitor_name,
            seed=seed,
            home_controller=AIController.from_spec(home_ai),
            visitor_controller=AIController.from_spec(visitor_ai),
            human_sides=human_sides,
            interactive_mode=interactive,
            tactical_prompts=interactive,
        )

    # ── command dispatch ─────────────────────────────────────────────

    def handle_command(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        """Process one command dictionary and return the updated state."""
        req_id = cmd.get("_req_id")
        action = cmd.get("action", "")
        phase_result: Optional[Dict[str, Any]] = None
        extra: Dict[str, Any] = {}

        try:
            if action == "advance_phase":
                result = self.game.advance_phase()
                phase_result = self._serialise_phase_result(result)

            elif action == "play_turn":
                results = self.game.play_turn()
                phase_result = {
                    "phases": [self._serialise_phase_result(r) for r in results],
                }

            elif action == "submit_decision":
                choice = cmd.get("choice", {})
                result = self.game.submit_decision(choice)
                phase_result = self._serialise_phase_result(result)

            elif action == "get_moves":
                fig_name = cmd.get("figure", "")
                fig = next((f for f in self.game.all_figures() if f.name == fig_name), None)
                moves = []
                if fig is not None:
                    for idx, (sq, cost) in enumerate(self.game.movement_options_with_costs(fig)):
                        moves.append({
                            "index": idx,
                            "sector": sq.sector_index,
                            "ring": sq.ring.name.lower(),
                            "position": sq.position,
                            "cost": cost,
                            "is_goal": sq.is_goal,
                        })
                extra["moves"] = {"figure": fig_name, "options": moves}

            elif action == "undo":
                extra["undone"] = self.game.undo()

            elif action == "redo":
                extra["redone"] = self.game.redo()

            elif action == "save_game":
                default_save = Path.home() / ".roozerball" / "quicksave.json"
                path = Path(cmd.get("path") or default_save)
                saved = self.game.save_json(path)
                extra["saved_path"] = str(saved)

            elif action == "load_game":
                default_save = Path.home() / ".roozerball" / "quicksave.json"
                path = Path(cmd.get("path") or default_save)
                self.game = Game.load_json(path)
                extra["loaded_path"] = str(path)

            elif action == "match_stats":
                extra["match_stats"] = self.game.match_stats()

            elif action == "export_log":
                dir_arg = cmd.get("directory")
                out_path = self.game.export_match_log(directory=dir_arg if dir_arg else None)
                extra["exported_log_path"] = str(out_path)

            elif action == "toggle_dirty_play":
                extra["human_dirty_play"] = self.game.toggle_human_dirty_play()

            elif action == "manual_substitute":
                on_name = str(cmd.get("on_field", ""))
                sub_name = str(cmd.get("bench", ""))
                on_fig = next((f for f in self.game.all_figures() if f.name == on_name), None)
                if on_fig is None:
                    extra["sub_ok"] = False
                    extra["sub_message"] = f"Select an on-track figure first ({on_name!r} not found)."
                else:
                    cands = self.game.available_bench_subs_for(on_fig)
                    bench_fig = (
                        next((c for c in cands if c.name == sub_name), None)
                        if sub_name
                        else (cands[0] if cands else None)
                    )
                    if bench_fig is None:
                        extra["sub_ok"] = False
                        extra["sub_message"] = f"No rested matching bench substitute available for {on_fig.name}."
                    else:
                        ok, msg = self.game.manual_substitute(on_fig, bench_fig)
                        extra["sub_ok"] = ok
                        extra["sub_message"] = msg

            elif action == "new_game":
                home = cmd.get("home", "Wombats")
                visitor = cmd.get("visitor", "Dropbears")
                self.mode = cmd.get("mode", self.mode)
                self.home_ai = cmd.get("home_ai", self.home_ai)
                self.visitor_ai = cmd.get("visitor_ai", self.visitor_ai)
                seed = cmd.get("seed")
                self.game = self._build_game(
                    home, visitor, self.mode, self.home_ai, self.visitor_ai, seed
                )

            elif action in ("board_state", "ping"):
                pass

            else:
                self._seq += 1
                state = self._full_state(req_id=req_id)
                state["ok"] = False
                state["_error"] = f"Unknown bridge action: {action!r}"
                return state

        except Exception as exc:  # noqa: BLE001
            self._seq += 1
            state = self._full_state(req_id=req_id)
            state["ok"] = False
            state["_error"] = f"{type(exc).__name__}: {exc}"
            state["_traceback"] = traceback.format_exc()
            return state

        self._seq += 1
        state = self._full_state(req_id=req_id)
        state["ok"] = True
        if phase_result is not None:
            state["phase_result"] = phase_result
        state.update(extra)
        return state

    # ── serialisation ────────────────────────────────────────────────

    def _full_state(self, *, req_id: Any = None) -> Dict[str, Any]:
        """Return the complete game state as a JSON-friendly dict."""
        snap = self.game.snapshot()
        snap["_seq"] = self._seq
        if req_id is not None:
            snap["_req_id"] = req_id
        snap["mode"] = self.mode
        snap["visitor_ai"] = self.visitor_ai
        snap["game_over"] = self.game.game_over
        snap["winner"] = self.game.match_result() if self.game.game_over else None
        snap["can_undo"] = self.game.can_undo
        snap["can_redo"] = self.game.can_redo
        snap["human_dirty_play"] = getattr(self.game, "human_dirty_play", False)
        snap["pending_decision"] = self.game.pending_decision

        snap["scores"] = {
            self.game.home_team.name: self.game.home_team.score,
            self.game.visitor_team.name: self.game.visitor_team.score,
        }

        snap["board"] = self._serialise_board()
        snap["home_team"] = self._serialise_team(self.game.home_team)
        snap["visitor_team"] = self._serialise_team(self.game.visitor_team)
        snap["penalty_box"] = {
            "home": [self._serialise_figure(f) for f in self.game.home_team.penalty_box],
            "visitor": [self._serialise_figure(f) for f in self.game.visitor_team.penalty_box],
        }
        snap["log"] = list(self.game.log)
        snap["events"] = [e.to_dict() for e in self.game.events[-25:]]
        if self.game.game_over:
            snap["match_stats"] = self.game.match_stats()
        return snap

    def _serialise_board(self) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        board = self.game.board
        for sector in board.sectors:
            for ring in Ring:
                if ring == Ring.CANNON:
                    continue
                for sq in sector.rings.get(ring, []):
                    figs = sq.figures_in_square()
                    entries.append({
                        "sector": sector.index,
                        "sector_name": sector.name,
                        "ring": ring.name.lower(),
                        "ring_value": ring.value,
                        "position": sq.position,
                        "is_goal": sq.is_goal,
                        "goal_side": sq.goal_side.value if sq.goal_side else None,
                        "is_on_fire": sq.is_on_fire,
                        "has_obstacle": sq.is_obstacle_square(),
                        "controlling_team": sq.controlling_team().value if sq.controlling_team() else None,
                        "figures": [self._serialise_figure(f) for f in figs],
                    })
        return entries

    def _serialise_figure(self, fig: Any) -> Dict[str, Any]:
        return {
            "name": fig.name,
            "type": fig.figure_type.value,
            "team": fig.team.value if isinstance(fig.team, TeamSide) else str(fig.team),
            "status": fig.status.value,
            "speed": fig.speed,
            "skill": fig.skill,
            "combat": fig.combat,
            "toughness": fig.toughness,
            "has_ball": getattr(fig, "has_ball", False),
            "has_moved": getattr(fig, "has_moved", False),
            "is_fallen": getattr(fig, "is_fallen", False),
            "is_towed": getattr(fig, "is_towed", False),
            "towed_by": fig.towed_by.name if getattr(fig, "towed_by", None) is not None else None,
            "can_score": getattr(fig, "can_score", False),
            "sector_index": fig.sector_index,
            "ring": fig.ring.name.lower() if fig.ring is not None else None,
            "ring_value": fig.ring.value if fig.ring is not None else None,
            "square_position": fig.square_position,
            "slot_index": fig.slot_index,
            "laps_completed": getattr(fig, "laps_completed", 0),
            "injuries": list(getattr(fig, "injuries", [])),
            "penalty_count": getattr(fig, "penalty_count", 0),
            "penalty_time": getattr(fig, "penalty_time", 0),
            "rest_time": getattr(fig, "rest_time", 0),
            "endurance_used": getattr(fig, "endurance_used", 0),
            "max_endurance": getattr(fig, "max_endurance", 10),
            "is_towed": getattr(fig, "is_towed", False),
            "man_to_man_partner": getattr(
                getattr(fig, "man_to_man_partner", None), "name", None
            ),
        }

    def _serialise_team(self, team: Any) -> Dict[str, Any]:
        return {
            "name": team.name,
            "side": team.side.value,
            "score": team.score,
            "active": [self._serialise_figure(f) for f in team.active_figures],
            "bench": [self._serialise_figure(f) for f in team.bench],
            "injured_out": [self._serialise_figure(f) for f in team.injured_out],
        }

    @staticmethod
    def _serialise_phase_result(result: Any) -> Dict[str, Any]:
        return {
            "phase": result.phase.value,
            "messages": list(result.messages),
            "events": [e.to_dict() for e in getattr(result, "events", [])],
        }


# ── stdio JSON-lines event loop (v0.5 primary) ───────────────────────

def run_stdio_bridge() -> None:
    """Read newline-delimited JSON commands from stdin, write JSON lines to stdout."""
    bridge = GodotBridge()
    # Emit initial ready state immediately as the first JSON line.
    init_state = bridge._full_state()
    init_state["ok"] = True
    sys.stdout.write(json.dumps(init_state) + "\n")
    sys.stdout.flush()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        if line == "__quit__":
            break
        try:
            cmd = json.loads(line)
        except json.JSONDecodeError as exc:
            bridge._seq += 1
            err = bridge._full_state()
            err["ok"] = False
            err["_error"] = f"Invalid JSON command: {exc}"
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        if cmd.get("action") == "quit":
            break
        response = bridge.handle_command(cmd)
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


# ── file-based fallback event loop ───────────────────────────────────

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _write_json(path: str, data: Dict[str, Any]) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    # Retry os.replace briefly on Windows in case Godot has state.json open for reading.
    for attempt in range(8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.01 * (attempt + 1))


def run_file_bridge(
    cmd_path: str,
    state_path: str,
    *,
    error_path: str = "",
    parent_pid: int = 0,
) -> None:
    """Poll *cmd_path* for commands, write responses to *state_path*."""
    try:
        _write_json(state_path, {"_bridge_starting": True})
    except Exception:
        pass

    try:
        bridge = GodotBridge()
        _write_json(state_path, bridge._full_state())
    except Exception as exc:
        tb_text = traceback.format_exc()
        _write_json(state_path, {"_startup_error": str(exc), "_startup_traceback": tb_text})
        if error_path:
            _write_error_log(error_path, tb_text)
        raise

    last_raw = ""
    ticks = 0
    while True:
        try:
            ticks += 1
            if parent_pid > 0 and ticks % 50 == 0 and not _pid_alive(parent_pid):
                break
            if os.path.exists(cmd_path):
                with open(cmd_path, "r", encoding="utf-8") as fh:
                    raw = fh.read().strip()
                if raw and raw != last_raw:
                    cmd = json.loads(raw)
                    last_raw = raw
                    if cmd.get("action") == "quit":
                        break
                    result = bridge.handle_command(cmd)
                    _write_json(state_path, result)
            time.sleep(0.02)
        except KeyboardInterrupt:
            break
        except (json.JSONDecodeError, PermissionError):
            time.sleep(0.01)
            continue
        except Exception as exc:
            bridge._seq += 1
            err_state = bridge._full_state()
            err_state["ok"] = False
            err_state["_error"] = str(exc)
            try:
                _write_json(state_path, err_state)
            except Exception:
                pass


def _write_error_log(error_path: str, text: str) -> None:
    try:
        parent = os.path.dirname(error_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(error_path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except Exception:
        pass


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Roozerball Godot ↔ Python bridge")
    parser.add_argument("--stdio", action="store_true", help="Use stdin/stdout JSON-lines IPC")
    parser.add_argument("--cmd-file", default="", help="Path Godot writes commands to (fallback)")
    parser.add_argument("--state-file", default="", help="Path bridge writes state to (fallback)")
    parser.add_argument("--error-file", default="", help="Path for crash/error details")
    parser.add_argument("--parent-pid", type=int, default=0, help="Exit if parent PID terminates")
    args = parser.parse_args(argv)

    if args.stdio:
        run_stdio_bridge()
        return
    if not args.cmd_file or not args.state_file:
        parser.error("Either --stdio or both --cmd-file and --state-file are required.")
    run_file_bridge(
        args.cmd_file,
        args.state_file,
        error_path=args.error_file,
        parent_pid=args.parent_pid,
    )


if __name__ == "__main__":
    _state_path: Optional[str] = None
    _error_path: Optional[str] = None
    for _i, _arg in enumerate(sys.argv):
        if _arg == "--state-file" and _i + 1 < len(sys.argv):
            _state_path = sys.argv[_i + 1]
        elif _arg == "--error-file" and _i + 1 < len(sys.argv):
            _error_path = sys.argv[_i + 1]

    if not _error_path and _state_path:
        _error_path = _state_path + ".error"

    if _error_path and "--stdio" not in sys.argv:
        try:
            _err_dir = os.path.dirname(_error_path)
            if _err_dir:
                os.makedirs(_err_dir, exist_ok=True)
            sys.stderr = open(_error_path, "w", encoding="utf-8")  # noqa: SIM115
        except Exception:
            pass

    try:
        main()
    except SystemExit:
        raise
    except Exception:
        _full_tb = traceback.format_exc()
        if _error_path:
            _write_error_log(_error_path, _full_tb)
        if _state_path:
            try:
                _lines = _full_tb.splitlines() if _full_tb else []
                _write_json(_state_path, {
                    "_startup_error": _lines[-1] if _lines else "unknown",
                    "_startup_traceback": _full_tb,
                })
            except Exception:
                pass
        raise
