"""Serialisation, save/load, undo/redo, structured events, and match analytics (v0.4+)."""
from __future__ import annotations

import datetime
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, TYPE_CHECKING

from roozerball.engine import rng
from roozerball.engine.constants import (
    BallState,
    BallTemp,
    FigureStatus,
    FigureType,
    Phase,
    Ring,
    TeamSide,
)
from roozerball.engine.controllers import AIController
from roozerball.engine.figures import Biker, Figure

if TYPE_CHECKING:
    from roozerball.engine.game import Game


SAVE_FORMAT_VERSION = "0.4.0"


@dataclass
class GameEvent:
    """Structured match event emitted alongside human-readable commentary."""

    type: str
    turn: int
    period: int
    phase: str
    message: str
    team: Optional[str] = None
    figure: Optional[str] = None
    sector: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def classify_message_event(
    message: str,
    turn: int,
    period: int,
    phase: Optional[Phase],
) -> Optional[GameEvent]:
    """Derive a structured :class:`GameEvent` from key engine commentary lines."""
    low = message.lower()
    phase_str = phase.value if phase is not None else "setup"
    ev_type: Optional[str] = None
    if "cannon fires!" in low:
        ev_type = "cannon_fire"
    elif ": caught!" in low:
        ev_type = "ball_fielded"
    elif "hands off to" in low or "last-second hand-off" in low:
        ev_type = "handoff"
    elif "ball activated for" in low:
        ev_type = "ball_activated"
    elif "ball stolen by" in low:
        ev_type = "ball_stolen"
    elif ">>> goal!" in low:
        ev_type = "goal"
    elif "--- scoring attempt:" in low:
        ev_type = "shot_attempt"
    elif "missed shot" in low:
        ev_type = "shot_miss"
    elif "swoops and falls" in low:
        ev_type = "swoop"
    elif low.startswith("assault:"):
        ev_type = "assault"
    elif low.startswith("man-to-man:"):
        ev_type = "man_to_man"
    elif low.startswith("brawl:"):
        ev_type = "brawl"
    elif "to penalty box" in low or "ejected" in low:
        ev_type = "penalty"
    elif "crashes! cycle chart" in low or "explodes on cannon track" in low:
        ev_type = "crash"
    elif "needs a rest;" in low or "returns from rest" in low or "comes on for" in low:
        ev_type = "substitution"
    elif "game over" in low:
        ev_type = "game_over"

    if ev_type is None:
        return None
    return GameEvent(
        type=ev_type,
        turn=turn,
        period=period,
        phase=phase_str,
        message=message,
    )


# ---------------------------------------------------------------------------
# RNG tuple <-> JSON list conversion
# ---------------------------------------------------------------------------

def _tuple_to_list(obj: Any) -> Any:
    if isinstance(obj, tuple):
        return [_tuple_to_list(x) for x in obj]
    if isinstance(obj, list):
        return [_tuple_to_list(x) for x in obj]
    return obj


def _rng_state_from_json(raw: Any) -> Any:
    # Python Mersenne Twister state: (version: int, internalstate: tuple[int,...], gauss_next: float|None)
    version, internal, gauss = raw
    return (int(version), tuple(int(x) for x in internal), gauss)


# ---------------------------------------------------------------------------
# Full Game <-> Dict serialisation
# ---------------------------------------------------------------------------

def _figure_to_dict(fig: Figure) -> Dict[str, Any]:
    is_biker = isinstance(fig, Biker) or fig.figure_type == FigureType.BIKER
    data: Dict[str, Any] = {
        "name": fig.name,
        "figure_type": fig.figure_type.value,
        "team": fig.team.value,
        "is_biker_cls": isinstance(fig, Biker),
        "base_speed": fig.base_speed,
        "base_skill": fig.base_skill,
        "base_combat": fig.base_combat,
        "base_toughness": fig.base_toughness,
        "speed_mod": fig.speed_mod,
        "skill_mod": fig.skill_mod,
        "combat_mod": fig.combat_mod,
        "toughness_mod": fig.toughness_mod,
        "status": fig.status.value,
        "has_ball": fig.has_ball,
        "has_moved": fig.has_moved,
        "has_fought": fig.has_fought,
        "has_acted": fig.has_acted,
        "has_scored_attempt": fig.has_scored_attempt,
        "is_on_field": fig.is_on_field,
        "needs_stand_up": fig.needs_stand_up,
        "auto_stand_next_turn": fig.auto_stand_next_turn,
        "penalty_time": fig.penalty_time,
        "shaken_time": fig.shaken_time,
        "rest_time": fig.rest_time,
        "endurance_remaining": fig.endurance_remaining,
        "injuries": list(fig.injuries),
        "penalty_count": fig.penalty_count,
        "clockwise_offenses": fig.clockwise_offenses,
        "is_ejected": getattr(fig, "is_ejected", False),
        "man_to_man_partner": getattr(fig.man_to_man_partner, "name", None),
        "man_to_man_drift": fig.man_to_man_drift,
        "upper_hand": fig.upper_hand,
        "opted_out_of_combat": fig.opted_out_of_combat,
        "swooped_this_turn": fig.swooped_this_turn,
        "moved_from_ring": fig.moved_from_ring.name if fig.moved_from_ring is not None else None,
        "entered_field_this_turn": fig.entered_field_this_turn,
        "consecutive_turns_fixing": fig.consecutive_turns_fixing,
        "laps_completed": fig.laps_completed,
        "activation_sector": fig.activation_sector,
        "is_towed": fig.is_towed,
        "tow_bar_holder": fig.tow_bar_holder,
        "towed_by": getattr(fig.towed_by, "name", None),
        "towing": [t.name for t in getattr(fig, "towing", [])],
        "tow_distance_this_turn": fig.tow_distance_this_turn,
        "released_tow_bar_this_turn": fig.released_tow_bar_this_turn,
        "is_being_carried": fig.is_being_carried,
        "carried_by": getattr(fig.carried_by, "name", None),
        "is_carrying": getattr(fig.is_carrying, "name", None),
        "endurance_used": fig.endurance_used,
        "fatigue_penalty": fig.fatigue_penalty,
        "goal_screen_lap": fig.goal_screen_lap,
        "must_chase_lap": getattr(fig, "must_chase_lap", False),
        "assaulted_controlled_square_this_turn": getattr(fig, "assaulted_controlled_square_this_turn", False),
        "sector_index": fig.sector_index,
        "ring": fig.ring.name if fig.ring is not None else None,
        "square_position": fig.square_position,
        "slot_index": fig.slot_index,
    }
    if is_biker and isinstance(fig, Biker):
        data["biker"] = {
            "max_bike_speed": fig.max_bike_speed,
            "cycle_damaged": fig.cycle_damaged,
            "cycle_badly_damaged": fig.cycle_badly_damaged,
            "cycle_destroyed": fig.cycle_destroyed,
            "feet_down": fig.feet_down,
            "is_dismounted": fig.is_dismounted,
            "failed_stand_turns": fig.failed_stand_turns,
            "chosen_speed": fig.chosen_speed,
        }
    return data


def _dict_to_figure(data: Dict[str, Any]) -> Figure:
    ftype = FigureType(data["figure_type"])
    team = TeamSide(data["team"])
    if data.get("is_biker_cls") or ftype == FigureType.BIKER:
        fig: Figure = Biker(
            name=data["name"],
            figure_type=FigureType.BIKER,
            team=team,
            base_speed=data["base_speed"],
            base_skill=data["base_skill"],
            base_combat=data["base_combat"],
            base_toughness=data["base_toughness"],
        )
        bdata = data.get("biker", {})
        if isinstance(fig, Biker):
            fig.max_bike_speed = bdata.get("max_bike_speed", fig.max_bike_speed)
            fig.cycle_damaged = bdata.get("cycle_damaged", False)
            fig.cycle_badly_damaged = bdata.get("cycle_badly_damaged", False)
            fig.cycle_destroyed = bdata.get("cycle_destroyed", False)
            fig.feet_down = bdata.get("feet_down", False)
            fig.is_dismounted = bdata.get("is_dismounted", False)
            fig.failed_stand_turns = bdata.get("failed_stand_turns", 0)
            fig.chosen_speed = bdata.get("chosen_speed")
    else:
        fig = Figure(
            name=data["name"],
            figure_type=ftype,
            team=team,
            base_speed=data["base_speed"],
            base_skill=data["base_skill"],
            base_combat=data["base_combat"],
            base_toughness=data["base_toughness"],
        )

    for attr in (
        "speed_mod", "skill_mod", "combat_mod", "toughness_mod",
        "has_ball", "has_moved", "has_fought", "has_acted", "has_scored_attempt",
        "is_on_field", "needs_stand_up", "auto_stand_next_turn",
        "penalty_time", "shaken_time", "rest_time", "endurance_remaining",
        "penalty_count", "clockwise_offenses", "is_ejected",
        "man_to_man_drift", "upper_hand", "opted_out_of_combat",
        "swooped_this_turn", "entered_field_this_turn", "consecutive_turns_fixing",
        "laps_completed", "activation_sector",
        "is_towed", "tow_bar_holder", "tow_distance_this_turn", "released_tow_bar_this_turn",
        "is_being_carried", "endurance_used", "fatigue_penalty",
        "goal_screen_lap", "must_chase_lap", "assaulted_controlled_square_this_turn",
    ):
        if attr in data:
            setattr(fig, attr, data[attr])

    fig.status = FigureStatus(data["status"])
    fig.injuries = list(data.get("injuries", []))
    fig.moved_from_ring = Ring[data["moved_from_ring"]] if data.get("moved_from_ring") else None
    fig.sector_index = data.get("sector_index")
    fig.ring = Ring[data["ring"]] if data.get("ring") else None
    fig.square_position = data.get("square_position")
    fig.slot_index = data.get("slot_index")
    return fig


def _controller_spec(ctrl: Any) -> str:
    if isinstance(ctrl, AIController):
        return f"{ctrl.difficulty}:{ctrl.profile}"
    return "normal:balanced"


def game_to_dict(game: "Game", *, include_rng: bool = True) -> Dict[str, Any]:
    """Serialise *game* into a pure JSON-compatible dictionary."""
    board_flags = []
    board_placements = []
    for sector in game.board.sectors:
        for sq in sector.all_squares():
            if sq.is_on_fire or sq.has_obstacle:
                board_flags.append({
                    "sector": sq.sector_index,
                    "ring": sq.ring.name,
                    "position": sq.position,
                    "is_on_fire": sq.is_on_fire,
                    "has_obstacle": sq.has_obstacle,
                    "obstacle_type": sq.obstacle_type,
                })
            seen = set()
            for slot in sq.slots:
                if slot.figure is not None and id(slot.figure) not in seen:
                    seen.add(id(slot.figure))
                    board_placements.append({
                        "figure": slot.figure.name,
                        "sector": sq.sector_index,
                        "ring": sq.ring.name,
                        "position": sq.position,
                        "slot": slot.index,
                    })

    def _team_dict(team: Any) -> Dict[str, Any]:
        return {
            "name": team.name,
            "side": team.side.value,
            "score": team.score,
            "building_points": team.building_points,
            "roster": [_figure_to_dict(f) for f in team.roster],
            "active_names": [f.name for f in team.active_figures],
            "bench_names": [f.name for f in team.bench],
            "penalty_box_names": [f.name for f in team.penalty_box],
            "injured_out_names": [f.name for f in team.injured_out],
        }

    ball = game.ball
    payload: Dict[str, Any] = {
        "format_version": SAVE_FORMAT_VERSION,
        "seed": game.seed,
        "current_period": game.current_period,
        "time_remaining": game.time_remaining,
        "turn_number": game.turn_number,
        "current_phase": game.current_phase.value if game.current_phase else None,
        "phase_index": game.phase_index,
        "current_initiative_sector": game.current_initiative_sector,
        "game_over": game.game_over,
        "field_reset_pending": game.field_reset_pending,
        "minutes_per_turn": game.minutes_per_turn,
        "endurance_enabled": game.endurance_enabled,
        "auto_substitutions": game.auto_substitutions,
        "packs_enabled": game.packs_enabled,
        "stretcher_bearers_enabled": game.stretcher_bearers_enabled,
        "interactive_mode": getattr(game, "interactive_mode", False),
        "human_sides": [s.value for s in game.human_sides],
        "home_controller": _controller_spec(game.home_controller),
        "visitor_controller": _controller_spec(game.visitor_controller),
        "home_team": _team_dict(game.home_team),
        "visitor_team": _team_dict(game.visitor_team),
        "ball": {
            "state": ball.state.value,
            "temperature": ball.temperature.value,
            "speed": ball.speed,
            "sector_index": ball.sector_index,
            "ring": ball.ring.name,
            "position": ball.position,
            "carrier": getattr(ball.carrier, "name", None),
            "turns_since_fired": ball.turns_since_fired,
            "activation_team": ball.activation_team.value if ball.activation_team else None,
            "is_activated": ball.is_activated,
            "laps_since_activation": ball.laps_since_activation,
            "activation_sector": ball.activation_sector,
            "fielding_team": ball.fielding_team.value if ball.fielding_team else None,
            "carried_sector_progress": ball.carried_sector_progress,
            "stationary_goal_turns": ball.stationary_goal_turns,
            "is_dropped": ball.is_dropped,
        },
        "board_flags": board_flags,
        "board_placements": board_placements,
        "log": list(game.log),
        "events": [e.to_dict() for e in getattr(game, "events", [])],
        "stats_counters": dict(getattr(game, "_stats_counters", {})),
    }
    if include_rng:
        payload["rng_state"] = _tuple_to_list(rng.get_state())
    return payload


def restore_game_from_dict(game: "Game", data: Dict[str, Any]) -> "Game":
    """Restore *game* in-place from a dictionary produced by :func:`game_to_dict`."""
    game.seed = data.get("seed")
    game.current_period = data["current_period"]
    game.time_remaining = data["time_remaining"]
    game.turn_number = data["turn_number"]
    game.current_phase = Phase(data["current_phase"]) if data.get("current_phase") else None
    game.phase_index = data["phase_index"]
    game.current_initiative_sector = data.get("current_initiative_sector")
    game.game_over = data["game_over"]
    game.field_reset_pending = data["field_reset_pending"]
    game.set_time_compression(data.get("minutes_per_turn", 1) == 2)
    game.endurance_enabled = data.get("endurance_enabled", True)
    game.auto_substitutions = data.get("auto_substitutions", True)
    game.packs_enabled = data.get("packs_enabled", False)
    game.stretcher_bearers_enabled = data.get("stretcher_bearers_enabled", False)
    game.interactive_mode = data.get("interactive_mode", False)
    game.human_sides = {TeamSide(v) for v in data.get("human_sides", ["home"])}
    game.home_controller = AIController.from_spec(data.get("home_controller", "normal:balanced"))
    game.visitor_controller = AIController.from_spec(data.get("visitor_controller", "normal:balanced"))
    game.pending_decision = None
    game._interactive_cursor = None

    fig_by_name: Dict[str, Figure] = {}
    raw_by_name: Dict[str, Dict[str, Any]] = {}

    for team_obj, key in ((game.home_team, "home_team"), (game.visitor_team, "visitor_team")):
        tdata = data[key]
        team_obj.name = tdata["name"]
        team_obj.score = tdata["score"]
        team_obj.building_points = tdata.get("building_points", 0)
        team_obj.roster = []
        for fdict in tdata["roster"]:
            fig = _dict_to_figure(fdict)
            team_obj.roster.append(fig)
            fig_by_name[fig.name] = fig
            raw_by_name[fig.name] = fdict
        team_obj.active_figures = [fig_by_name[n] for n in tdata["active_names"] if n in fig_by_name]
        team_obj.bench = [fig_by_name[n] for n in tdata["bench_names"] if n in fig_by_name]
        team_obj.penalty_box = [fig_by_name[n] for n in tdata["penalty_box_names"] if n in fig_by_name]
        team_obj.injured_out = [fig_by_name[n] for n in tdata["injured_out_names"] if n in fig_by_name]

    # Re-link cross-figure object references
    for name, fig in fig_by_name.items():
        fdict = raw_by_name[name]
        partner_name = fdict.get("man_to_man_partner")
        fig.man_to_man_partner = fig_by_name.get(partner_name) if partner_name else None
        towed_by_name = fdict.get("towed_by")
        fig.towed_by = fig_by_name.get(towed_by_name) if towed_by_name else None
        fig.towing = [fig_by_name[tn] for tn in fdict.get("towing", []) if tn in fig_by_name]
        carried_by_name = fdict.get("carried_by")
        fig.carried_by = fig_by_name.get(carried_by_name) if carried_by_name else None
        carrying_name = fdict.get("is_carrying")
        fig.is_carrying = fig_by_name.get(carrying_name) if carrying_name else None

    # Restore board squares & figure placements
    game.board.clear_all_figures()
    for sector in game.board.sectors:
        for sq in sector.all_squares():
            sq.is_on_fire = False
            sq.has_obstacle = False
            sq.obstacle_type = None
    for flag in data.get("board_flags", []):
        sq = game.board.get_square(flag["sector"], Ring[flag["ring"]], flag["position"])
        sq.is_on_fire = flag.get("is_on_fire", False)
        sq.has_obstacle = flag.get("has_obstacle", False)
        sq.obstacle_type = flag.get("obstacle_type")
    for pl in data.get("board_placements", []):
        fig = fig_by_name.get(pl["figure"])
        if fig is not None:
            game.board.place_figure(
                fig,
                pl["sector"],
                Ring[pl["ring"]],
                pl["position"],
                slot_index=pl.get("slot"),
            )

    # Restore ball
    bdata = data["ball"]
    ball = game.ball
    ball.state = BallState(bdata["state"])
    ball.temperature = BallTemp(bdata["temperature"])
    ball.speed = bdata["speed"]
    ball.sector_index = bdata["sector_index"]
    ball.ring = Ring[bdata["ring"]]
    ball.position = bdata["position"]
    carrier_name = bdata.get("carrier")
    ball.carrier = fig_by_name.get(carrier_name) if carrier_name else None
    ball.turns_since_fired = bdata["turns_since_fired"]
    ball.activation_team = TeamSide(bdata["activation_team"]) if bdata.get("activation_team") else None
    ball.is_activated = bdata["is_activated"]
    ball.laps_since_activation = bdata["laps_since_activation"]
    ball.activation_sector = bdata.get("activation_sector")
    ball.fielding_team = TeamSide(bdata["fielding_team"]) if bdata.get("fielding_team") else None
    ball.carried_sector_progress = bdata["carried_sector_progress"]
    ball.stationary_goal_turns = bdata["stationary_goal_turns"]
    ball.is_dropped = bdata.get("is_dropped", False)

    game.log = list(data.get("log", []))
    game.events = [GameEvent(**e) for e in data.get("events", [])]
    game._stats_counters = dict(data.get("stats_counters", {}))
    game.turn_penalties = []

    if "rng_state" in data and data["rng_state"] is not None:
        rng.set_state(_rng_state_from_json(data["rng_state"]))

    return game


def save_game_json(game: "Game", path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(game_to_dict(game), indent=2), encoding="utf-8")
    return target


def load_game_json(path: str | Path) -> "Game":
    from roozerball.engine.game import Game
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    game = Game(
        home_name=data["home_team"]["name"],
        visitor_name=data["visitor_team"]["name"],
    )
    return restore_game_from_dict(game, data)


# ---------------------------------------------------------------------------
# Post-match statistics summary
# ---------------------------------------------------------------------------

def compute_match_stats(game: "Game") -> Dict[str, Any]:
    """Build a structured match summary (possession, shots, combat, swoops, steals)."""
    counters = getattr(game, "_stats_counters", {})

    def _c(key: str) -> int:
        return int(counters.get(key, 0))

    h_shots, v_shots = _c("shots_home"), _c("shots_visitor")
    h_goals, v_goals = game.home_team.score, game.visitor_team.score
    h_poss, v_poss = _c("possession_home"), _c("possession_visitor")
    total_poss = max(1, h_poss + v_poss)

    return {
        "turn": game.turn_number,
        "period": game.current_period,
        "game_over": game.game_over,
        "winner": game.match_result() if game.game_over else None,
        "home": {
            "name": game.home_team.name,
            "score": h_goals,
            "shots": h_shots,
            "shot_accuracy_pct": round(100.0 * h_goals / h_shots, 1) if h_shots else 0.0,
            "possession_turns": h_poss,
            "possession_pct": round(100.0 * h_poss / total_poss, 1) if (h_poss + v_poss) else 0.0,
            "activations": _c("activations_home"),
            "swoops": _c("swoops_home"),
            "assaults": _c("assaults_home"),
            "brawls_won": _c("brawls_won_home"),
            "steals": _c("steals_home"),
            "penalties": sum(f.penalty_count for f in game.home_team.roster),
            "casualties": len(game.home_team.injured_out),
        },
        "visitor": {
            "name": game.visitor_team.name,
            "score": v_goals,
            "shots": v_shots,
            "shot_accuracy_pct": round(100.0 * v_goals / v_shots, 1) if v_shots else 0.0,
            "possession_turns": v_poss,
            "possession_pct": round(100.0 * v_poss / total_poss, 1) if (h_poss + v_poss) else 0.0,
            "activations": _c("activations_visitor"),
            "swoops": _c("swoops_visitor"),
            "assaults": _c("assaults_visitor"),
            "brawls_won": _c("brawls_won_visitor"),
            "steals": _c("steals_visitor"),
            "penalties": sum(f.penalty_count for f in game.visitor_team.roster),
            "casualties": len(game.visitor_team.injured_out),
        },
        "total_events": len(getattr(game, "events", [])),
    }


# ---------------------------------------------------------------------------
# Full Uncut Match Log Formatting & Export (Desktop + Browser/pygbag)
# ---------------------------------------------------------------------------

def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_")
    return slug or "team"


def format_match_log(game: "Game") -> str:
    """Format the complete, uncut match summary and play-by-play commentary."""
    stats = compute_match_stats(game)
    h, v = stats["home"], stats["visitor"]
    status = (
        f"FINAL — Winner: {stats['winner']}"
        if stats["game_over"]
        else f"IN PROGRESS — Period {stats['period']}, Turn {stats['turn']}, {game.time_remaining}:00"
    )
    lines: List[str] = [
        "=" * 76,
        f"ROOZERBALL MATCH LOG: {h['name']} {h['score']} - {v['score']} {v['name']}",
        f"Status : {status}",
        "=" * 76,
        "",
        "TEAM STATISTICS",
        "-" * 76,
        f"  {h['name']:<22} | Goals: {h['score']:<2} | Shots: {h['shots']:<2} ({h['shot_accuracy_pct']}%) | "
        f"Poss: {h['possession_pct']}% | Swoops: {h['swoops']} | Assaults: {h['assaults']} | Steals: {h['steals']}",
        f"  {v['name']:<22} | Goals: {v['score']:<2} | Shots: {v['shots']:<2} ({v['shot_accuracy_pct']}%) | "
        f"Poss: {v['possession_pct']}% | Swoops: {v['swoops']} | Assaults: {v['assaults']} | Steals: {v['steals']}",
        "",
        f"FULL PLAY-BY-PLAY LOG ({len(game.log)} entries)",
        "-" * 76,
    ]
    lines.extend(game.log)
    lines.append("")
    return "\n".join(lines)


def _trigger_browser_download(file_path: Path, download_name: str) -> bool:
    """Trigger a standard browser file download when running inside pygbag / Emscripten."""
    if sys.platform != "emscripten":
        return False
    try:
        import platform as _plat  # type: ignore[import-not-found]
        win = getattr(_plat, "window", None)
        doc = getattr(_plat, "document", None)
        if win is None or doc is None:
            return False
        blob_url = win.blob(str(file_path))
        anchor = doc.createElement("a")
        anchor.href = blob_url
        anchor.download = download_name
        doc.body.appendChild(anchor)
        anchor.click()
        doc.body.removeChild(anchor)
        return True
    except Exception:
        return False


def export_match_log(
    game: "Game",
    directory: Optional[str | Path] = None,
) -> Path:
    """Write the complete match log (.txt + .json) to disk, and trigger download on web."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    h_slug = _safe_slug(game.home_team.name)
    v_slug = _safe_slug(game.visitor_team.name)
    stem = f"roozerball_{stamp}_{h_slug}_vs_{v_slug}"

    if directory is not None:
        out_dir = Path(directory)
    elif sys.platform == "emscripten":
        out_dir = Path("/tmp/roozerball_logs")
    else:
        out_dir = Path("logs")

    out_dir.mkdir(parents=True, exist_ok=True)
    txt_path = out_dir / f"{stem}.txt"
    json_path = out_dir / f"{stem}.json"

    txt_path.write_text(format_match_log(game), encoding="utf-8")
    payload = {
        "match_stats": compute_match_stats(game),
        "state": game_to_dict(game, include_rng=False),
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    _trigger_browser_download(txt_path, txt_path.name)
    return txt_path
