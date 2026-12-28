"""Game orchestration for Roozerball.

Coordinates the existing engine modules into a playable turn loop with
phase-by-phase progression and simple built-in computer control.

Human-interactive callbacks
---------------------------
The following optional callbacks allow a GUI or other front-end to
intercept decisions that the built-in AI would otherwise make
automatically.  When a callback is ``None`` (the default), the engine
falls back to its existing heuristic.

* ``human_movement_callback`` — called with ``(figure, current_square,
  options)`` where *options* is ``List[tuple[Square, int]]``
  (destination, cost).  Must return the chosen ``Square`` or ``None``
  to skip.
* ``human_combat_target_callback`` — called with ``(attacker, opponents)``
  where *opponents* is ``List[Figure]``.  Must return the chosen
  ``Figure`` or ``None`` for AI default.
* ``human_escalate_callback`` — called after an INDECISIVE brawl with
  ``(figure, opponent)``; return ``True`` to escalate to man-to-man.
* ``human_tow_bar_callback`` — called with ``(biker, candidates)``
  where *candidates* is ``List[Figure]``; return a list of skaters to
  attach (max 3 total) or ``None`` for AI default.
* ``human_scoring_callback`` — called with ``(shooter, modifiers)``
  where *modifiers* is ``List[tuple[str, int]]``; return ``True`` to
  attempt the shot, ``False`` to continue circling.
* ``human_pack_callback`` — called with ``(packs)`` where *packs* is
  ``List[List[Figure]]``; return the chosen pack indices to form or
  ``None`` for AI default.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional

from roozerball.engine import dice, rng
from roozerball.engine.ball import Ball
from roozerball.engine.board import Board, Square
from roozerball.engine.combat import (
    resolve_assault,
    resolve_brawl,
    resolve_man_to_man,
    resolve_swoop,
    validate_swoop,
)
from roozerball.engine.constants import (
    AssaultResult,
    BallState,
    BallTemp,
    CombatResult,
    FigureStatus,
    FigureType,
    Phase,
    PERIOD_LENGTH,
    NUM_PERIODS,
    Ring,
    TeamSide,
    BIKE_MIN_SPEED,
    BIKE_MAX_TURN_SPEED,
    SLOTS_FLOOR,
    COMPRESSED_PENALTY_MINUTES,
    MAX_FIGURES_PER_TEAM,
    MAX_SKATERS,
    MAX_CATCHERS,
    MAX_BIKERS,
)
from pathlib import Path
from roozerball.engine.controllers import AIController, Controller
from roozerball.engine.penalties import PenaltyEvent, PenaltySystem
from roozerball.engine.persistence import (
    GameEvent,
    classify_message_event,
    compute_match_stats,
    export_match_log,
    export_match_stats,
    format_match_log,
    game_to_dict,
    load_game_json,
    restore_game_from_dict,
    save_game_json,
)
from roozerball.engine.scoring import attempt_score, check_scoring_penalties
from roozerball.engine.team import StretcherBearer, Team


PHASE_ORDER = [
    Phase.CLOCK,
    Phase.BALL,
    Phase.INITIATIVE,
    Phase.MOVEMENT,
    Phase.COMBAT,
    Phase.SCORING,
]

# Statuses that keep a figure out for the rest of the match (D7/D8).
_PERMANENTLY_OUT = (FigureStatus.UNCONSCIOUS, FigureStatus.DEAD)
# Statuses a figure recovers from by sitting out its timer (D11-D13).
_RECOVERABLE = (
    FigureStatus.SHAKEN,
    FigureStatus.BADLY_SHAKEN,
    FigureStatus.INJURED,
    FigureStatus.OUT_OF_CONTENTION,
)
BIKER_SCORING_INTERFERENCE_BASE_PENALTY = 3
BIKER_SCORING_INTERFERENCE_PER_OPPONENT = 3
# H3: endurance — max play time = toughness + 3; rest 3-6 min
ENDURANCE_REST_MIN = 3
ENDURANCE_REST_MAX = 6
# H5: real-time limit for full match
REAL_TIME_LIMIT_HOURS = 3


@dataclass
class PhaseResult:
    """Summary of one executed phase."""

    phase: Phase
    messages: List[str] = field(default_factory=list)
    events: List[GameEvent] = field(default_factory=list)


class Game:
    """Minimal playable Roozerball match controller."""

    def __init__(
        self,
        home_name: str = "Home",
        visitor_name: str = "Visitor",
        seed: Optional[int] = None,
        endurance_enabled: bool = True,
        auto_substitutions: bool = True,
        packs_enabled: bool = False,
        stretcher_bearers_enabled: bool = False,
        home_controller: Optional[Controller] = None,
        visitor_controller: Optional[Controller] = None,
        human_sides: Optional[set[TeamSide]] = None,
        interactive_mode: bool = False,
        tactical_prompts: bool = False,
        human_dirty_play: bool = False,
        undo_enabled: bool = True,
    ) -> None:
        # Deterministic replays: seeding happens before teams are generated
        # so the same seed reproduces rosters *and* every dice roll.
        self.seed = seed
        if seed is not None:
            rng.seed(seed)
        self.endurance_enabled = endurance_enabled
        self.auto_substitutions = auto_substitutions
        self.packs_enabled = packs_enabled
        self.stretcher_bearers_enabled = stretcher_bearers_enabled
        self.home_controller: Controller = home_controller or AIController()
        self.visitor_controller: Controller = visitor_controller or AIController()
        self.human_sides: set[TeamSide] = set(human_sides) if human_sides is not None else {TeamSide.HOME}
        self.interactive_mode = interactive_mode
        self.tactical_prompts = tactical_prompts
        self.human_dirty_play = human_dirty_play
        self.undo_enabled = undo_enabled
        self.pending_decision: Optional[Dict[str, Any]] = None
        self._interactive_cursor: Optional[Dict[str, Any]] = None
        self._interactive_shot_choice: Optional[bool] = None
        self._combat_resume_state: Optional[Dict[str, Any]] = None
        self._decision_seq: int = 0
        self._undo_stack: List[Dict[str, Any]] = []
        self._redo_stack: List[Dict[str, Any]] = []
        self.events: List[GameEvent] = []
        self._stats_counters: Dict[str, int] = {}
        self._figure_stats: Dict[str, Dict[str, Any]] = {}
        self.board = Board()
        self.ball = Ball()
        self.penalties = PenaltySystem()
        self.home_team = Team(TeamSide.HOME, home_name)
        self.visitor_team = Team(TeamSide.VISITOR, visitor_name)

        self.current_period = 1
        self.time_remaining = PERIOD_LENGTH
        self.turn_number = 0
        self.current_phase: Optional[Phase] = None
        self.phase_index = -1
        self.current_initiative_sector: Optional[int] = None
        self.game_over = False
        self.field_reset_pending = False
        self.log: List[str] = []
        self.turn_penalties: List[PenaltyEvent] = []
        self.last_phase_result: Optional[PhaseResult] = None

        # Human-interactive callbacks (None → AI default)
        self.human_movement_callback: Optional[
            Callable[[Any, "Square", List[tuple["Square", int]]], Optional["Square"]]
        ] = None
        self.human_combat_target_callback: Optional[
            Callable[[Any, List[Any]], Optional[Any]]
        ] = None
        self.human_escalate_callback: Optional[
            Callable[[Any, Any], bool]
        ] = None
        self.human_tow_bar_callback: Optional[
            Callable[[Any, List[Any]], Optional[List[Any]]]
        ] = None
        self.human_scoring_callback: Optional[
            Callable[[Any, List[tuple[str, int]]], bool]
        ] = None
        self.human_pack_callback: Optional[
            Callable[[List[List[Any]]], Optional[List[int]]]
        ] = None

        self.setup_match()

    @property
    def teams(self) -> List[Team]:
        return [self.home_team, self.visitor_team]

    def controller_for(self, side: TeamSide) -> Controller:
        return self.home_controller if side == TeamSide.HOME else self.visitor_controller

    def is_human_side(self, side: Optional[TeamSide]) -> bool:
        return side is not None and side in self.human_sides

    def _is_actively_human_combat(self, side: Optional[TeamSide]) -> bool:
        return bool(
            (self.interactive_mode or self.human_combat_target_callback is not None)
            and self.is_human_side(side)
        )

    def setup_match(self) -> None:
        """Generate teams and place the starting lineups."""
        for team in self.teams:
            if not team.roster:
                team.generate_roster()
            team.select_starting_lineup()
        self._reset_field("Kickoff setup")
        self.log.clear()
        self.events.clear()
        self._stats_counters.clear()
        self.init_figure_stats()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.pending_decision = None
        self._interactive_cursor = None
        self._combat_resume_state = None
        self._log("Match ready.")

    def toggle_human_dirty_play(self) -> bool:
        """Toggle tactical foul/dirty-play aggression for human-controlled teams (v0.95+)."""
        self.human_dirty_play = not self.human_dirty_play
        return self.human_dirty_play

    @staticmethod
    def _role_group_for_sub(fig: Any) -> str:
        if getattr(fig, "is_skater", False):
            return "skater"
        if getattr(fig, "is_catcher", False):
            return "catcher"
        return "biker"

    def available_bench_subs_for(self, on_field_figure: Any) -> List[Any]:
        """Return ready bench substitutes matching *on_field_figure*'s role group (Rule D14/B11)."""
        if not getattr(on_field_figure, "is_on_field", False) or self._is_figure_busy(on_field_figure):
            return []
        team = self.team_for_side(on_field_figure.team)
        role_grp = self._role_group_for_sub(on_field_figure)
        ready = [
            f for f in team.bench
            if self._role_group_for_sub(f) == role_grp
            and f.is_ready_to_return()
            and f.status not in _PERMANENTLY_OUT
            and not getattr(f, "is_ejected", False)
        ]
        ready.sort(key=lambda f: f.overall_rating, reverse=True)
        return ready

    def manual_substitute(self, on_field_figure: Any, bench_figure: Any) -> tuple[bool, str]:
        """Swap an on-track figure with a chosen ready bench player mid-match (v0.95+)."""
        if not getattr(on_field_figure, "is_on_field", False):
            return False, f"{on_field_figure.name} is not currently on the track."
        if self._is_figure_busy(on_field_figure):
            return False, f"{on_field_figure.name} cannot sub off right now (carrying ball / towed / grappling / fallen)."
        if on_field_figure.team != bench_figure.team:
            return False, "Both figures must belong to the same team."
        candidates = self.available_bench_subs_for(on_field_figure)
        if bench_figure not in candidates:
            return False, f"{bench_figure.name} is not an available matching bench substitute."
        sq = self.board.find_square_of_figure(on_field_figure)
        if sq is None:
            return False, "Could not locate figure square on track."

        self._push_undo_snapshot()
        team = self.team_for_side(on_field_figure.team)
        self._remove_from_board(on_field_figure)
        team.substitute(on_field_figure, bench_figure)
        if on_field_figure.endurance_used > 0:
            on_field_figure.rest()
        self._bump_fig_stat(on_field_figure, "rests")
        self._bump_fig_stat(bench_figure, "sub_ins")
        if not self.board.place_figure(bench_figure, sq.sector_index, sq.ring, sq.position) and not self._place_at_entry(bench_figure):
            bench_figure.is_on_field = False
        msg = f"Tactical sub: {bench_figure.name} comes on for {on_field_figure.name}."
        self._log(msg)
        return True, msg

    @staticmethod
    def _fig_stat_key(figure: Any) -> str:
        side = figure.team.value if getattr(figure, "team", None) is not None else "unknown"
        return f"{side}:{figure.name}"

    def init_figure_stats(self) -> None:
        """Initialise per-player starter/sub & box-score tracking for current rosters."""
        self._figure_stats = {}
        for team in self.teams:
            starters = {id(f) for f in team.active_figures}
            for fig in team.roster:
                self._figure_stats[self._fig_stat_key(fig)] = {
                    "started": id(fig) in starters,
                    "minutes": 0,
                    "sub_ins": 0,
                    "rests": 0,
                    "goals": 0,
                    "shots": 0,
                    "catches": 0,
                    "handoffs": 0,
                    "swoops": 0,
                    "penalties": 0,
                    "pim": 0,
                }

    def _bump_fig_stat(self, figure: Any, key: str, delta: int = 1) -> None:
        fk = self._fig_stat_key(figure)
        entry = self._figure_stats.get(fk)
        if entry is None:
            team = self.team_for_side(figure.team) if getattr(figure, "team", None) is not None else None
            entry = {
                "started": bool(team and figure in team.active_figures),
                "minutes": 0,
                "sub_ins": 0,
                "rests": 0,
                "goals": 0,
                "shots": 0,
                "catches": 0,
                "handoffs": 0,
                "swoops": 0,
                "penalties": 0,
                "pim": 0,
            }
            self._figure_stats[fk] = entry
        entry[key] = int(entry.get(key, 0)) + delta

    def _push_undo_snapshot(self) -> None:
        if not self.undo_enabled:
            return
        self._undo_stack.append(game_to_dict(self, include_rng=True))
        if len(self._undo_stack) > 40:
            self._undo_stack = self._undo_stack[-40:]
        self._redo_stack.clear()

    @property
    def can_undo(self) -> bool:
        return len(self._undo_stack) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo_stack) > 0

    def undo(self) -> bool:
        """Step backward one phase or player decision."""
        if not self._undo_stack:
            return False
        self._redo_stack.append(game_to_dict(self, include_rng=True))
        snap = self._undo_stack.pop()
        restore_game_from_dict(self, snap)
        return True

    def redo(self) -> bool:
        """Re-apply a previously undone phase or decision."""
        if not self._redo_stack:
            return False
        self._undo_stack.append(game_to_dict(self, include_rng=True))
        snap = self._redo_stack.pop()
        restore_game_from_dict(self, snap)
        return True

    def to_dict(self, *, include_rng: bool = True) -> Dict[str, Any]:
        return game_to_dict(self, include_rng=include_rng)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Game":
        game = cls(
            home_name=data["home_team"]["name"],
            visitor_name=data["visitor_team"]["name"],
        )
        return restore_game_from_dict(game, data)

    def save_json(self, path: str | Path) -> Path:
        return save_game_json(self, path)

    @classmethod
    def load_json(cls, path: str | Path) -> "Game":
        return load_game_json(path)

    def match_stats(self) -> Dict[str, Any]:
        return compute_match_stats(self)

    def format_match_log(self) -> str:
        """Return the complete uncut match report and play-by-play log."""
        return format_match_log(self)

    def export_match_log(self, directory: Optional[str | Path] = None) -> Path:
        """Export full match log (.txt + .json + .csv on desktop, or browser download on web)."""
        return export_match_log(self, directory=directory)

    def export_match_stats(self, directory: Optional[str | Path] = None) -> Dict[str, Path]:
        """Export standalone per-team and per-player match stats (.json + .csv)."""
        return export_match_stats(self, directory=directory)

    def _bump_stat(self, key: str, delta: int = 1) -> None:
        self._stats_counters[key] = self._stats_counters.get(key, 0) + delta

    def advance_phase(self) -> PhaseResult:
        """Advance to and execute the next phase (pauses when pending_decision is active)."""
        if self.pending_decision is not None:
            result = PhaseResult(
                self.current_phase or Phase.MOVEMENT,
                ["Awaiting player decision."],
            )
            self.last_phase_result = result
            return result

        if self.game_over:
            result = PhaseResult(Phase.SCORING, ["Game over"])
            self.last_phase_result = result
            return result

        self._push_undo_snapshot()
        ev_start = len(self.events)

        self.phase_index = (self.phase_index + 1) % len(PHASE_ORDER)
        phase = PHASE_ORDER[self.phase_index]
        self.current_phase = phase

        if phase == Phase.CLOCK:
            result = self.execute_clock_phase()
        elif phase == Phase.BALL:
            result = self.execute_ball_phase()
        elif phase == Phase.INITIATIVE:
            result = self.execute_initiative_phase()
        elif phase == Phase.MOVEMENT:
            result = self.execute_movement_phase()
        elif phase == Phase.COMBAT:
            result = self.execute_combat_phase()
        else:
            result = self.execute_scoring_phase()

        result.events = list(self.events[ev_start:])
        self.last_phase_result = result
        return result

    def play_turn(self) -> List[PhaseResult]:
        """Execute phases until the current turn reaches scoring (or pauses on a pending decision)."""
        results: List[PhaseResult] = []
        starting_turn = self.turn_number
        while not self.game_over:
            result = self.advance_phase()
            results.append(result)
            if self.pending_decision is not None:
                break
            if result.phase == Phase.SCORING and self.turn_number > starting_turn:
                break
        return results

    def execute_clock_phase(self) -> PhaseResult:
        self.turn_number += 1
        messages = [f"Turn {self.turn_number} begins."]
        tick = self.minutes_per_turn

        if self.turn_number > 1:
            self.time_remaining = max(0, self.time_remaining - tick)
            messages.append(f"Clock advances to {self.time_remaining}:00 in period {self.current_period}.")
        else:
            messages.append(f"Period {self.current_period} starts at {self.time_remaining}:00.")
        self.turn_penalties = []

        for figure in self.all_figures(include_benched=True):
            if figure.is_on_field:
                self._bump_fig_stat(figure, "minutes", tick)
            figure.reset_turn()
            for _ in range(tick):
                figure.advance_timers()

        messages.extend(self._return_ready_figures())
        messages.extend(self._manage_substitutions())

        if self.time_remaining <= 0:
            if self.current_period >= NUM_PERIODS:
                self.game_over = True
                result = self.match_result()
                if result == "Draw":
                    messages.append("Game over. Match ended in a draw.")
                else:
                    messages.append(f"Game over. Winner: {result}.")
            else:
                self.current_period += 1
                self.time_remaining = PERIOD_LENGTH
                self.field_reset_pending = True
                messages.append(f"Start of period {self.current_period}. Field reset queued.")

        self._record_messages(messages)
        return PhaseResult(Phase.CLOCK, messages)

    def execute_ball_phase(self) -> PhaseResult:
        messages: List[str] = []
        messages.extend(self._enforce_biker_ball_handling())

        if self.field_reset_pending:
            messages.append(self._reset_field("Scoring/dead-ball reset"))
            self.field_reset_pending = False
            messages.append(self.ball.fire_cannon())
            self.penalties.update_referee_positions(self.ball.sector_index)
        elif self.ball.state in (BallState.NOT_IN_PLAY, BallState.DEAD):
            self.ball.reset()
            messages.append(self.ball.fire_cannon())
            self.penalties.update_referee_positions(self.ball.sector_index)
        elif self.ball.carrier is not None:
            messages.append(f"Ball controlled by {self.ball.carrier.name}.")
        else:
            was_dropped = self.ball.is_dropped
            visited = self.ball.move_ball()
            if visited:
                messages.append(
                    f"Ball rolls through {len(visited)} squares at speed {self.ball.speed} on {self.ball.ring.name.lower()}."
                )
            messages.extend(self._resolve_ball_path(visited, is_loose_dropped=was_dropped))
            # F14: loose ball pickup — only for dropped/previously-fielded loose balls (Rule A6, C19)
            if (
                self.ball.state == BallState.ON_TRACK
                and self.ball.carrier is None
                and (was_dropped or self.ball.is_dropped or self.ball.fielding_team is not None)
            ):
                ball_sq = self.board.get_square(
                    self.ball.sector_index, self.ball.ring, self.ball.position
                )
                for fig in ball_sq.figures_in_square():
                    if self.ball.carrier is not None:
                        break
                    messages.extend(self._try_loose_ball_pickup(fig, ball_sq))
            # C18/A10: a dropped ball that reached the gutter without being picked up dies
            if (
                self.ball.carrier is None
                and self.ball.state == BallState.ON_TRACK
                and (was_dropped or self.ball.ring == Ring.FLOOR or self.ball.speed <= 0)
            ):
                self.ball.declare_dead()
            self.penalties.update_referee_positions(self.ball.sector_index)
            if self.ball.state == BallState.DEAD:
                messages.append("Ball is dead; teams hold their places for the next cannon blast.")

        self._record_messages(messages)
        return PhaseResult(Phase.BALL, messages)

    def execute_initiative_phase(self) -> PhaseResult:
        sector = dice.roll_d12() - 1
        self.current_initiative_sector = sector
        messages = [f"Initiative starts in sector {self.board.get_sector(sector).name}."]
        self._record_messages(messages)
        return PhaseResult(Phase.INITIATIVE, messages)

    def execute_movement_phase(self) -> PhaseResult:
        messages: List[str] = self._enforce_biker_ball_handling()
        if self.current_initiative_sector is None:
            messages.append("No initiative sector available.")
            self._record_messages(messages)
            return PhaseResult(Phase.MOVEMENT, messages)

        initial_carrier = self.ball.carrier
        initial_sector = initial_carrier.sector_index if initial_carrier is not None else None

        # E18/E21: biker restart or damaged bike push-off at start of movement phase
        for figure in self.board.figures_in_initiative_order(self.current_initiative_sector):
            if not getattr(figure, 'is_biker', False):
                continue
            if not figure.is_on_field or figure.is_out_of_play:
                continue
            if getattr(figure, 'cycle_damaged', False) or getattr(figure, 'cycle_badly_damaged', False) or getattr(figure, 'cycle_destroyed', False):
                push_speed = self._push_damaged_bike(figure)
                figure.is_on_field = False
                figure.rest_time = max(1, dice.roll_shaken_duration())
                figure.cycle_damaged = False
                figure.cycle_badly_damaged = False
                figure.feet_down = False
                self._remove_from_board(figure)
                messages.append(
                    f"{figure.name} wheels damaged bike off track ({push_speed} sq/turn; {figure.rest_time} min repair)."
                )
                continue
            if getattr(figure, 'feet_down', False):
                result = dice.skill_check(getattr(figure, 'skill', 7))
                if result.success:
                    figure.feet_down = False
                    figure.consecutive_turns_fixing = 0
                    messages.append(f"{figure.name} restarts bike ({result.roll} vs {result.target}).")
                else:
                    figure.consecutive_turns_fixing = getattr(figure, 'consecutive_turns_fixing', 0) + 1
                    messages.append(f"{figure.name} fails to restart bike (attempt {figure.consecutive_turns_fixing}).")
                    if figure.consecutive_turns_fixing >= 2:
                        messages.append(f"{figure.name} must go off-track for repair.")
                        figure.is_on_field = False
                        figure.rest_time = 3
                        self._remove_from_board(figure)

        # G22: Man-to-man pairs drift forward together before individual movement
        messages.extend(self._process_man_to_man_drift())

        # F16-F18: Optional pack formation (human callback or packs_enabled)
        if self.packs_enabled or self.human_pack_callback is not None:
            candidate_packs = self._detect_packs(self.current_initiative_sector)
            if candidate_packs:
                chosen_indices: Optional[List[int]] = None
                if self.human_pack_callback is not None:
                    home_packs = [p for p in candidate_packs if p[0].team == TeamSide.HOME]
                    if home_packs:
                        chosen_indices = self.human_pack_callback(home_packs)
                        if chosen_indices is not None:
                            for idx in chosen_indices:
                                if 0 <= idx < len(home_packs):
                                    messages.extend(self._move_pack(home_packs[idx]))
                elif self.packs_enabled:
                    for pack in candidate_packs:
                        if not any(f.has_ball or f.is_biker for f in pack):
                            messages.extend(self._move_pack(pack))

        if self.ball.carrier is not None:
            self._bump_stat(f"possession_{self.ball.carrier.team.value}")

        self._interactive_cursor = {
            "initial_carrier": initial_carrier,
            "initial_sector": initial_sector,
        }
        return self._continue_movement_phase(messages)

    def _continue_movement_phase(self, messages: List[str]) -> PhaseResult:
        assert self.current_initiative_sector is not None
        for figure in self.board.figures_in_initiative_order(self.current_initiative_sector):
            if not figure.is_on_field or figure.is_out_of_play or figure.has_moved:
                continue

            # E9: skip towed figures (they move with their bike)
            if getattr(figure, 'is_towed', False):
                continue

            current_square = self.board.find_square_of_figure(figure)
            if current_square is None:
                continue

            if figure.status == FigureStatus.FALLEN and not getattr(figure, "needs_stand_up", False):
                figure.needs_stand_up = True
            if getattr(figure, "needs_stand_up", False):
                if figure.has_ball:
                    handoff_msgs = self._check_handoff_opportunity(figure)
                    if handoff_msgs:
                        messages.extend(handoff_msgs)
                        figure.has_moved = True
                        continue
                messages.extend(self._attempt_stand(figure))
                continue

            is_biker = getattr(figure, 'is_biker', False)
            if is_biker and not getattr(figure, 'towing', []):
                self._select_biker_speed(figure, current_square)

            if is_biker:
                messages.extend(self._process_tow_bar_grabs_before_move(figure, current_square))

            if is_biker:
                options = self._movement_options_with_costs(figure, current_square)
                if not options:
                    bypass = dice.skill_check(getattr(figure, 'skill', 7))
                    if bypass.success:
                        messages.append(f"{figure.name} navigates around blockage ({bypass.roll} vs {bypass.target}).")
                    else:
                        messages.append(f"{figure.name} blocked and stays put ({bypass.roll} vs {bypass.target}).")
                        figure.has_moved = True
                        if getattr(figure, 'feet_down', False):
                            figure.feet_down = True
                        continue

            # Non-blocking interactive pause for human-controlled figures (v0.4+)
            if self.interactive_mode and self.is_human_side(figure.team):
                options = self._movement_options_with_costs(figure, current_square)
                if options:
                    self._decision_seq += 1
                    self.pending_decision = {
                        "id": self._decision_seq,
                        "type": "movement",
                        "team": figure.team.value,
                        "figure": figure.name,
                        "figure_type": figure.figure_type.value,
                        "has_ball": figure.has_ball,
                        "origin": {
                            "sector": current_square.sector_index,
                            "ring": current_square.ring.name.lower(),
                            "position": current_square.position,
                        },
                        "options": [
                            {
                                "index": idx,
                                "sector": sq.sector_index,
                                "ring": sq.ring.name.lower(),
                                "position": sq.position,
                                "cost": cost,
                                "is_goal": sq.is_goal,
                            }
                            for idx, (sq, cost) in enumerate(options)
                        ],
                    }
                    self._record_messages(messages)
                    return PhaseResult(Phase.MOVEMENT, messages)

            destination = self.choose_movement_destination(figure, current_square)
            if destination is None:
                figure.has_moved = True  # figure chose to hold position this turn
                if is_biker and getattr(figure, 'feet_down', False):
                    figure.feet_down = True
                continue
            messages.extend(self._apply_figure_move(figure, current_square, destination))

        cursor = self._interactive_cursor or {}
        self._interactive_cursor = None
        messages.extend(
            self._enforce_ball_carrier_movement(
                cursor.get("initial_carrier"),
                cursor.get("initial_sector"),
            )
        )
        messages.extend(self._check_goal_tending())
        messages.extend(self._enforce_stopped_figures_limit())
        if self.stretcher_bearers_enabled:
            messages.extend(self._run_stretcher_bearers())
        messages.extend(self._maybe_add_random_obstacle())
        self._record_messages(messages)
        return PhaseResult(Phase.MOVEMENT, messages)

    def _apply_figure_move(
        self,
        figure: Any,
        current_square: Square,
        destination: Square,
    ) -> List[str]:
        messages: List[str] = []
        is_biker = getattr(figure, 'is_biker', False)
        if not self._is_legal_movement_destination(figure, current_square, destination):
            messages.extend(self._handle_illegal_movement(figure, current_square, destination))
            return messages
        if self._is_biker_goal_restricted_square(figure, destination):
            event = self.penalties.check_infraction(
                figure,
                "biker_near_goal",
                ball_sector=self.ball.sector_index,
            )
            if event.detected:
                messages.append(self._enforce_penalty(event))
            else:
                messages.append(event.message)
            return messages

        origin = current_square
        if origin.ring is not None:
            figure.moved_from_ring = origin.ring

        if self.board.move_figure(figure, destination):
            figure.has_moved = True
            if getattr(figure, 'must_chase_lap', False) and destination.sector_index != origin.sector_index:
                figure.must_chase_lap = False
            carried = getattr(figure, 'is_carrying', None)
            if carried is not None:
                if self.board.move_figure(carried, destination):
                    messages.append(f"{figure.name} carries {carried.name} to {destination}.")
                access_sector = 0 if figure.team == TeamSide.HOME else 6
                if destination.sector_index == access_sector and destination.ring in (Ring.FLOOR, Ring.LOWER):
                    carried.is_on_field = False
                    carried.is_being_carried = False
                    carried.carried_by = None
                    figure.is_carrying = None
                    self._remove_from_board(carried)
                    messages.append(f"{carried.name} handed off to infield medics.")
            messages.append(
                f"{figure.name} moves {self.board.get_sector(origin.sector_index).name}"
                f"→{self.board.get_sector(destination.sector_index).name}"
                f" ({origin.ring.name.lower()}→{destination.ring.name.lower()})."
            )
            if figure.has_ball:
                messages.extend(self._update_ball_carrier_progress(figure, origin, destination))

            if is_biker and destination.is_obstacle_square():
                messages.extend(self._check_biker_obstacle_entry(figure, destination))
            else:
                messages.extend(self._check_obstacle_entry(figure, destination))

            if figure.has_ball:
                messages.extend(self._check_handoff_opportunity(figure))
            elif (
                getattr(figure, 'is_skater', False)
                and self.ball.carrier is not None
                and getattr(self.ball.carrier, 'team', None) == getattr(figure, 'team', None)
                and (getattr(self.ball.carrier, 'has_moved', False) or getattr(self.ball.carrier, 'is_fallen', False))
            ):
                messages.extend(self._check_handoff_opportunity(self.ball.carrier))
            self._advance_endurance(figure)

            if is_biker:
                messages.extend(self._move_towed_skaters(figure, destination))
                messages.extend(self._process_post_move_tow_grabs(figure, destination))
        return messages

    def submit_decision(self, choice: Dict[str, Any]) -> PhaseResult:
        """Submit a non-blocking player decision for ``self.pending_decision`` (v0.4+)."""
        pending = self.pending_decision
        if pending is None:
            return PhaseResult(self.current_phase or Phase.MOVEMENT, ["No pending decision."])

        self._push_undo_snapshot()
        ev_start = len(self.events)
        dtype = pending["type"]

        if dtype == "movement":
            fig_name = pending["figure"]
            figure = next((f for f in self.all_figures() if f.name == fig_name), None)
            self.pending_decision = None
            step_msgs: List[str] = []
            if figure is not None:
                cur_sq = self.board.find_square_of_figure(figure)
                if choice.get("skip") or cur_sq is None:
                    figure.has_moved = True
                    step_msgs.append(f"{figure.name} holds position.")
                else:
                    options = self._movement_options_with_costs(figure, cur_sq)
                    dest: Optional[Square] = None
                    if "option_index" in choice:
                        idx = int(choice["option_index"])
                        if 0 <= idx < len(options):
                            dest = options[idx][0]
                    elif all(k in choice for k in ("sector", "ring", "position")):
                        ring_val = choice["ring"]
                        ring_enum = Ring[ring_val.upper()] if isinstance(ring_val, str) else Ring(int(ring_val))
                        for opt_sq, _ in options:
                            if (
                                opt_sq.sector_index == int(choice["sector"])
                                and opt_sq.ring == ring_enum
                                and opt_sq.position == int(choice["position"])
                            ):
                                dest = opt_sq
                                break
                    if dest is None:
                        figure.has_moved = True
                        step_msgs.append(f"{figure.name} holds position.")
                    else:
                        step_msgs.extend(self._apply_figure_move(figure, cur_sq, dest))
            result = self._continue_movement_phase(step_msgs)
            result.events = list(self.events[ev_start:])
            self.last_phase_result = result
            return result

        if dtype == "scoring":
            shoot = bool(choice.get("shoot", choice.get("action") == "shoot"))
            self._interactive_shot_choice = shoot
            self.pending_decision = None
            result = self.execute_scoring_phase()
            self._interactive_shot_choice = None
            result.events = list(self.events[ev_start:])
            self.last_phase_result = result
            return result

        if dtype == "swoop_target":
            if self._combat_resume_state is None:
                self._combat_resume_state = {
                    "swooped_squares": set(),
                    "declined_swoopers": set(),
                    "swoop_targets": {},
                    "m2m_done": False,
                    "assaults_done": False,
                }
            fig_name = pending["figure"]
            if choice.get("skip") or choice.get("action") == "skip":
                self._combat_resume_state["declined_swoopers"].add(fig_name)
            else:
                tgt = choice.get("target")
                if tgt is None and "option_index" in choice:
                    opts = pending.get("options", [])
                    idx = int(choice["option_index"])
                    if 0 <= idx < len(opts):
                        tgt = opts[idx].get("target")
                if tgt:
                    self._combat_resume_state["swoop_targets"][fig_name] = str(tgt)
                else:
                    self._combat_resume_state["declined_swoopers"].add(fig_name)
            self.pending_decision = None
            result = self.execute_combat_phase(_resuming=True)
            result.events = list(self.events[ev_start:])
            self.last_phase_result = result
            return result

        if dtype == "escalate_m2m":
            escalate = bool(choice.get("escalate", choice.get("action") == "escalate"))
            step_msgs_m2m: List[str] = []
            if escalate:
                w_names = pending.get("winners", [pending.get("winner")])
                l_names = pending.get("losers", [pending.get("loser")])
                by_name = {f.name: f for f in self.all_figures()}
                for wn, ln in zip(w_names, l_names):
                    wf, lf = by_name.get(wn), by_name.get(ln)
                    if wf is not None and lf is not None and wf.is_standing and lf.is_standing:
                        wf.start_man_to_man(lf)
                        lf.start_man_to_man(wf)
                        msg = f"{wf.name} escalates to man-to-man with {lf.name}!"
                        step_msgs_m2m.append(msg)
                        self._log(msg)
            self.pending_decision = None
            result = self.execute_combat_phase(_resuming=True)
            result.messages = step_msgs_m2m + result.messages
            result.events = list(self.events[ev_start:])
            self.last_phase_result = result
            return result

        self.pending_decision = None
        return PhaseResult(self.current_phase or Phase.MOVEMENT, [])

    def execute_combat_phase(self, *, _resuming: bool = False) -> PhaseResult:
        messages: List[str] = []
        if self.current_initiative_sector is None:
            messages.append("No initiative sector available.")
            self._record_messages(messages)
            return PhaseResult(Phase.COMBAT, messages)

        if not _resuming or self._combat_resume_state is None:
            self._combat_resume_state = {
                "swooped_squares": set(),
                "declined_swoopers": set(),
                "swoop_targets": {},
                "m2m_done": False,
                "assaults_done": False,
            }
        cstate = self._combat_resume_state
        swooped_squares: set = cstate["swooped_squares"]
        declined_swoopers: set = cstate["declined_swoopers"]
        swoop_targets: Dict[str, str] = cstate["swoop_targets"]
        for sector_index in self.board.get_initiative_order(self.current_initiative_sector):
            sector = self.board.get_sector(sector_index)
            for square in self.board.squares_in_initiative_order(sector_index):
                if square.ring.value <= Ring.FLOOR.value or square.ring == Ring.CANNON:
                    continue
                lower_ring = Ring(square.ring.value - 1)
                lower_squares = [
                    tsq for tsq in sector.squares_in_ring(lower_ring)
                    if id(tsq) not in swooped_squares
                    and self.board.are_in_base_to_base_contact(square, tsq)
                ]
                if not lower_squares:
                    continue

                for figure in list(square.figures_in_square()):
                    if not figure.can_fight or getattr(figure, 'opted_out_of_combat', False):
                        continue
                    if getattr(figure, 'swooped_this_turn', False) or figure.name in declined_swoopers:
                        continue
                    if getattr(figure, 'is_biker', False) or getattr(figure, 'is_towed', False):
                        continue
                    moved_from = getattr(figure, 'moved_from_ring', None)
                    if moved_from is None or moved_from.value <= square.ring.value:
                        continue  # G39: must have moved down at least 1 ring
                    # AI doesn't make its own ball carrier dive-tackle and auto-fall
                    is_human_cb = (
                        self.human_combat_target_callback is not None
                        and self.is_human_side(getattr(figure, 'team', None))
                    )
                    is_human_prompt = (
                        self.interactive_mode
                        and self.tactical_prompts
                        and self.is_human_side(getattr(figure, 'team', None))
                    )
                    is_human_controlled = is_human_cb or is_human_prompt
                    if figure.has_ball and not is_human_controlled:
                        continue

                    for target_sq in lower_squares:
                        if id(target_sq) in swooped_squares:
                            continue
                        # G42: check for man-to-man pair in the target square below
                        m2m_figures = [
                            f for f in target_sq.figures_in_square()
                            if f is not figure
                            and getattr(f, 'status', None) == FigureStatus.MAN_TO_MAN
                        ]
                        if len(m2m_figures) >= 2 and any(
                            getattr(f, 'team', None) != getattr(figure, 'team', None) for f in m2m_figures
                        ):
                            if is_human_cb:
                                chosen = self.human_combat_target_callback(figure, m2m_figures)
                                if chosen is not None:
                                    messages.extend(
                                        self._resolve_swoop_vs_m2m_pair(figure, m2m_figures, target_sq)
                                    )
                                    swooped_squares.add(id(target_sq))
                                    break
                            continue

                        ctrl = self.controller_for(figure.team)
                        allow_biker_foul = (
                            (is_human_controlled and self.human_dirty_play)
                            or (not is_human_controlled and False)
                        )
                        opponents = [
                            f for f in target_sq.figures_in_square()
                            if f is not figure
                            and getattr(f, 'team', None) != getattr(figure, 'team', None)
                            and getattr(f, 'is_standing', False)
                            and (
                                is_human_cb
                                or allow_biker_foul
                                or not getattr(f, 'is_biker', False)
                                or (not is_human_controlled and ctrl.should_commit_foul(self, figure, f, "skater_attacks_biker"))
                            )
                        ]
                        if not opponents:
                            continue

                        if is_human_prompt and figure.name not in swoop_targets:
                            self._decision_seq += 1
                            self.pending_decision = {
                                "id": self._decision_seq,
                                "type": "swoop_target",
                                "team": figure.team.value,
                                "figure": figure.name,
                                "can_skip": True,
                                "options": [
                                    {
                                        "index": idx,
                                        "target": opp.name,
                                        "type": opp.figure_type.value,
                                        "combat": opp.combat,
                                        "has_ball": getattr(opp, "has_ball", False),
                                        "is_foul": getattr(opp, "is_biker", False),
                                    }
                                    for idx, opp in enumerate(opponents)
                                ],
                            }
                            self._record_messages(messages)
                            return PhaseResult(Phase.COMBAT, messages)

                        target = None
                        if figure.name in swoop_targets:
                            wanted = swoop_targets.pop(figure.name)
                            target = next((o for o in opponents if o.name == wanted), None)
                        elif is_human_cb:
                            target = self.human_combat_target_callback(figure, opponents)
                        if target is None:
                            target = self.controller_for(figure.team).choose_combat_target(self, figure, opponents)
                        if target is None:
                            target = max(
                                opponents,
                                key=lambda f: (getattr(f, 'has_ball', False), getattr(f, 'combat', 0)),
                            )
                        valid, _ = validate_swoop(figure, target, board=self.board)
                        if not valid:
                            continue
                        outcome = resolve_swoop(figure, target, board=self.board)
                        figure.swooped_this_turn = True
                        figure.has_fought = True
                        target.has_fought = True
                        if self.endurance_enabled:
                            for participant in (figure, target):
                                if not getattr(participant, 'is_biker', False):
                                    participant.endurance_used += 1
                                    participant.update_fatigue()
                        self._bump_stat(f"swoops_{figure.team.value}")
                        self._bump_fig_stat(figure, "swoops")
                        swooped_squares.add(id(target_sq))  # G40: one swoop per square per turn
                        messages.extend(outcome.messages)
                        messages.extend(self._apply_outcome_injuries(outcome))
                        messages.extend(self._apply_combat_penalties(outcome))
                        messages.extend(self._handle_dropped_balls(square))
                        messages.extend(self._handle_dropped_balls(target_sq))
                        if getattr(target, 'is_biker', False):
                            messages.extend(self._apply_biker_combat_consequences(target, outcome))
                        if getattr(figure, 'is_biker', False):
                            messages.extend(self._apply_biker_combat_consequences(figure, outcome))
                        break

        # G21-G26: Resolve ongoing man-to-man grapples before regular brawls
        if not cstate["m2m_done"]:
            cstate["m2m_done"] = True
            messages.extend(self._resolve_man_to_man_phase())

        # F20 / G27-G36: Resolve assaults against enemy-controlled squares
        if not cstate["assaults_done"]:
            cstate["assaults_done"] = True
            messages.extend(self._resolve_assaults_phase())

        for sector_index in self.board.get_initiative_order(self.current_initiative_sector):
            for square in self.board.squares_in_initiative_order(sector_index):
                home_figures = [
                    f for f in self._fight_ready_figures(square, TeamSide.HOME)
                    if not getattr(f, 'opted_out_of_combat', False)
                    and not getattr(f, 'is_biker', False)
                ]
                visitor_figures = [
                    f for f in self._fight_ready_figures(square, TeamSide.VISITOR)
                    if not getattr(f, 'opted_out_of_combat', False)
                    and not getattr(f, 'is_biker', False)
                ]

                if not home_figures or not visitor_figures:
                    continue

                # Rule G12: Determine attacker side by slot initiative order within the square
                # (moving figures entering the square initiate ahead of stationary defenders).
                eligible_ids = {id(f) for f in home_figures + visitor_figures}
                slot_ordered = [
                    slot.figure for slot in square.slots
                    if slot.figure is not None and id(slot.figure) in eligible_ids
                ]
                moving_ordered = [f for f in slot_ordered if getattr(f, 'has_moved', False)]
                initiator = (
                    moving_ordered[0] if moving_ordered
                    else (slot_ordered[0] if slot_ordered else home_figures[0])
                )
                if initiator.team == TeamSide.HOME:
                    attackers, defenders = home_figures, visitor_figures
                else:
                    attackers, defenders = visitor_figures, home_figures

                # Rule B3: Outnumbered / aggressive ball carrier may swing the ball as a weapon (+2, foul risk)
                for side_figs, opp_figs in ((attackers, defenders), (defenders, attackers)):
                    for bf in side_figs:
                        if getattr(bf, 'has_ball', False) and len(side_figs) <= len(opp_figs):
                            if self._is_actively_human_combat(bf.team):
                                if self.human_dirty_play:
                                    bf.use_ball_as_weapon = True
                            elif self.controller_for(bf.team).should_commit_foul(
                                self, bf, opp_figs[0], "ball_as_weapon"
                            ):
                                bf.use_ball_as_weapon = True

                outcome = resolve_brawl(attackers, defenders, board=self.board)
                if outcome.winner_side == 'attacker':
                    self._bump_stat(f"brawls_won_{attackers[0].team.value}")
                elif outcome.winner_side == 'defender':
                    self._bump_stat(f"brawls_won_{defenders[0].team.value}")
                for figure in attackers + defenders:
                    figure.has_fought = True
                    # H3: each combat subtracts 1 min from endurance
                    if self.endurance_enabled and not figure.is_biker:
                        figure.endurance_used += 1
                        figure.update_fatigue()
                messages.extend(outcome.messages)
                messages.extend(self._apply_outcome_injuries(outcome))
                messages.extend(self._apply_combat_penalties(outcome))
                messages.extend(self._handle_dropped_balls(square))
                messages.extend(self._apply_brawl_aftermath(attackers, defenders, square, outcome))
                if self.pending_decision is not None:
                    self._record_messages(messages)
                    return PhaseResult(Phase.COMBAT, messages)

                # E22-E26: check if any biker was involved
                for figure in attackers + defenders:
                    if getattr(figure, 'is_biker', False):
                        messages.extend(self._apply_biker_combat_consequences(figure, outcome))

                # F20: log when controlled square filtering occurred
                ctrl = square.controlling_team()
                if ctrl is not None:
                    messages.append(f"Square {square} controlled by {ctrl.value} during combat.")

        # Rules B6/B10, G55-G56: Occasional tactical fouls (cheap-shot on fallen opponent or hitting enemy biker)
        messages.extend(self._resolve_opportunistic_fouls_phase())
        self._combat_resume_state = None

        self._record_messages(messages)
        return PhaseResult(Phase.COMBAT, messages)

    def _scoring_distance(self, square: Square, attacking_team: TeamSide) -> Optional[int]:
        """Rule F1/F3: Return distance (0..2) if *square* touches the scoring line
        for *attacking_team*'s target goal, or None if not a legal scoring square."""
        goal_sector = self.goal_sector_for_team(attacking_team)
        if square.sector_index != goal_sector:
            return None
        target_goal_side = self.opponent_side(attacking_team)
        if square.ring == Ring.UPPER and square.is_goal and square.goal_side == target_goal_side:
            return 0
        if square.ring == Ring.MIDDLE and square.position == 1:
            return 1
        if square.ring == Ring.LOWER and square.position in (0, 1):
            return 2
        return None

    def _count_blocking_defenders(self, shooter_square: Square, shooter_team: TeamSide) -> int:
        """Rule F3/F7: Count standing opponents in shooter's square and in squares
        between shooter and the goal along the scoring line."""
        sector = self.board.get_sector(shooter_square.sector_index)
        count = 0
        for sq in sector.all_squares():
            if sq.ring == Ring.CANNON or sq.ring.value < shooter_square.ring.value:
                continue
            if sq is shooter_square or (sq.ring == Ring.UPPER and sq.is_goal) or (
                sq.ring == Ring.MIDDLE and sq.position == 1
            ):
                count += sum(
                    1 for opp in sq.figures_in_square()
                    if opp.team != shooter_team and opp.is_standing
                )
        return count

    def execute_scoring_phase(self) -> PhaseResult:
        messages: List[str] = self._enforce_biker_ball_handling()

        for figure in self.all_figures():
            if not figure.has_ball or not figure.can_score or figure.has_scored_attempt:
                continue
            # Rule F1: Ball MUST be activated for the shooter's team before attempting to score
            if not self.ball.is_activated or self.ball.activation_team != figure.team:
                continue
            square = self.board.find_square_of_figure(figure)
            if square is None:
                continue
            distance = self._scoring_distance(square, figure.team)
            if distance is None:
                continue

            standing_opponents = self._count_blocking_defenders(square, figure.team)

            from roozerball.engine.scoring import calculate_scoring_modifiers
            modifiers = calculate_scoring_modifiers(
                figure,
                standing_opponents=standing_opponents,
                distance=distance,
            )
            # Non-blocking interactive pause for human shot decision (v0.4+)
            if (
                self.interactive_mode
                and self.is_human_side(getattr(figure, 'team', None))
                and self._interactive_shot_choice is None
            ):
                self._decision_seq += 1
                self.pending_decision = {
                    "id": self._decision_seq,
                    "type": "scoring",
                    "team": figure.team.value,
                    "figure": figure.name,
                    "distance": distance,
                    "standing_opponents": standing_opponents,
                    "modifiers": modifiers,
                    "target": figure.skill + sum(v for _, v in modifiers),
                    "options": [{"action": "shoot"}, {"action": "hold"}],
                }
                self._record_messages(messages)
                return PhaseResult(Phase.SCORING, messages)

            # Human scoring callback or AI controller shot selection
            if self._interactive_shot_choice is not None:
                should_shoot = self._interactive_shot_choice
            elif self.human_scoring_callback is not None and self.is_human_side(getattr(figure, 'team', None)):
                should_shoot = self.human_scoring_callback(figure, modifiers)
            else:
                should_shoot = self.controller_for(figure.team).choose_scoring(self, figure, square, modifiers)
            if not should_shoot:
                figure.has_scored_attempt = True
                messages.append(
                    f"{figure.name} holds the ball, choosing not to shoot this turn."
                )
                continue

            figure.has_scored_attempt = True
            self._bump_stat(f"shots_{figure.team.value}")
            self._bump_fig_stat(figure, "shots")
            messages.append(
                f"--- Scoring attempt: {figure.name} ({figure.team.value}) "
                f"in goal sector (distance: {distance}, defenders blocking: {standing_opponents}) ---"
            )
            # Rule F6: Broken arm automatically drops ball before shooting
            if 'broken_arm' in getattr(figure, 'injuries', []):
                messages.append(f"{figure.name} has a broken arm and drops the ball before shooting!")
                messages.extend(self._drop_ball_from_carrier(figure))
                continue

            scoring_attempt = attempt_score(
                shooter=figure,
                standing_opponents=standing_opponents,
                distance=distance,
                ball_activated=self.ball.is_activated,
            )
            messages.extend(scoring_attempt.messages)
            offense_penalties = [
                event
                for event in self.turn_penalties
                if event.detected and event.figure.team == figure.team
            ]
            offense_penalties.extend(
                self._apply_biker_scoring_interference_penalties(
                    shooter=figure,
                    goal_square=square,
                    standing_opponents=standing_opponents,
                )
            )
            negated, negation_message = check_scoring_penalties(offense_penalties)
            if scoring_attempt.success and not negated:
                self.team_for_side(figure.team).add_score(1)
                self._bump_fig_stat(figure, "goals")
                h = self.home_team.score
                v = self.visitor_team.score
                messages.append(
                    f">>> GOAL! {figure.name} scores for {figure.team.value}! "
                    f"[{self.home_team.name} {h} - {v} {self.visitor_team.name}] <<<"
                )
                self.ball.reset()
                figure.drop_ball()
                self.field_reset_pending = True
            elif negated:
                messages.append(negation_message)
                self.ball.declare_dead()
                self.field_reset_pending = True
            elif scoring_attempt.missed_shot_result is not None:
                miss = scoring_attempt.missed_shot_result
                if miss.dead_ball:
                    self.ball.declare_dead()
                    self.field_reset_pending = True
                    messages.append("Missed shot creates a dead ball.")
                else:
                    # Rule F8-F9: Missed shot bounces left or right of the red line;
                    # shooter loses ball, nearby figures with an action may try to pick it up,
                    # otherwise it rolls downhill to the gutter next turn.
                    bounce_dir = miss.bounce_direction or "left"
                    bounce_pos = 2 if bounce_dir == "left" else 1
                    goal_sector = square.sector_index
                    self.ball.drop()
                    figure.drop_ball()
                    self.ball.sector_index = goal_sector
                    self.ball.ring = Ring.UPPER
                    self.ball.position = bounce_pos
                    self.ball.update_temperature()
                    bounce_sq = self.board.get_square(goal_sector, Ring.UPPER, bounce_pos)
                    messages.append(
                        f"Missed shot bounces {bounce_dir} into sector "
                        f"{self.board.get_sector(goal_sector).name} upper[{bounce_pos}]."
                    )
                    for candidate in bounce_sq.figures_in_square():
                        if candidate is figure:
                            continue
                        if self.ball.carrier is not None:
                            break
                        messages.extend(self._try_loose_ball_pickup(candidate, bounce_sq))

        if self.field_reset_pending:
            messages.append(self._reset_field("Scoring/dead-ball reset"))
            self.field_reset_pending = False

        self._record_messages(messages)
        return PhaseResult(Phase.SCORING, messages)

    def choose_movement_destination(self, figure: Any, current_square: Square) -> Optional[Square]:
        """Choose a destination for *figure* via human callback or team Controller."""
        options = self._movement_options_with_costs(figure, current_square)
        if not options:
            return None

        side = getattr(figure, 'team', TeamSide.HOME)
        if self.human_movement_callback is not None and self.is_human_side(side):
            result = self.human_movement_callback(figure, current_square, options)
            if result is not None:
                return result

        return self.controller_for(side).choose_movement(self, figure, current_square, options)

    def movement_options(self, figure: Any) -> List[Square]:
        return [square for square, _ in self.movement_options_with_costs(figure)]

    def movement_options_with_costs(self, figure: Any) -> List[tuple[Square, int]]:
        square = self.board.find_square_of_figure(figure)
        return self._movement_options_with_costs(figure, square)

    def all_figures(self, include_benched: bool = False) -> List[Any]:
        figures: List[Any] = []
        for team in self.teams:
            figures.extend(team.roster if include_benched else team.active_figures)
        return figures

    def team_for_side(self, side: TeamSide) -> Team:
        return self.home_team if side == TeamSide.HOME else self.visitor_team

    def opponent_side(self, side: TeamSide) -> TeamSide:
        return TeamSide.VISITOR if side == TeamSide.HOME else TeamSide.HOME

    def goal_sector_for_team(self, side: TeamSide) -> int:
        return self.board.visitor_goal_sector if side == TeamSide.HOME else self.board.home_goal_sector

    def match_result(self) -> str:
        if self.home_team.score == self.visitor_team.score:
            return "Draw"
        return self.home_team.name if self.home_team.score > self.visitor_team.score else self.visitor_team.name

    def snapshot(self) -> Dict[str, Any]:
        """Return a serializable match snapshot for the GUI."""
        return {
            "period": self.current_period,
            "time_remaining": self.time_remaining,
            "turn": self.turn_number,
            "phase": self.current_phase.value if self.current_phase else "setup",
            "initiative_sector": self.current_initiative_sector,
            "scores": {
                self.home_team.name: self.home_team.score,
                self.visitor_team.name: self.visitor_team.score,
            },
            "ball": {
                "state": self.ball.state.value,
                "temperature": self.ball.temperature.value,
                "speed": self.ball.speed,
                "sector_index": self.ball.sector_index,
                "ring": self.ball.ring.name.lower(),
                "position": self.ball.position,
                "carrier": getattr(self.ball.carrier, "name", None),
            },
        }

    def _apply_outcome_injuries(self, outcome: Any) -> List[str]:
        messages: List[str] = []
        for figure in self.all_figures():
            injury = outcome.injuries.get(id(figure))
            if injury is None:
                continue
            messages.extend(self._apply_injury_result(figure, injury))
        return messages

    def _apply_combat_penalties(self, outcome: Any) -> List[str]:
        messages: List[str] = []
        for figure, infraction in outcome.penalties:
            event = self.penalties.check_infraction(
                figure,
                infraction,
                ball_sector=self.ball.sector_index,
            )
            if event.detected:
                messages.append(self._enforce_penalty(event))
            else:
                messages.append(event.message)
        return messages

    def _attempt_stand(self, figure: Any) -> List[str]:
        if getattr(figure, "auto_stand_next_turn", False):
            figure.has_moved = True
            self._complete_stand_up(figure)
            return [f"{figure.name} recovers and automatically stands."]

        modifier = self._standing_modifier(figure)
        result = dice.skill_check(figure.skill, modifier)
        figure.has_moved = True
        if result.success:
            self._complete_stand_up(figure)
            return [f"{figure.name} stands up ({result.roll} vs {result.target})."]

        injury = dice.roll_injury_dice(fatality=False)
        figure.needs_stand_up = True
        figure.auto_stand_next_turn = injury.injury_type == "none"
        messages = [f"{figure.name} fails to stand ({result.roll} vs {result.target})."]
        messages.extend(self._apply_injury_result(figure, injury))
        if injury.injury_type == "none":
            messages.append(f"{figure.name} appears uninjured and will stand automatically next turn.")
        return messages

    @staticmethod
    def _complete_stand_up(figure: Any) -> None:
        figure.needs_stand_up = False
        figure.auto_stand_next_turn = False
        if figure.status == FigureStatus.FALLEN:
            figure.status = FigureStatus.STANDING

    def _return_ready_figures(self) -> List[str]:
        """T1/B16/D13: lineup figures off the track return once timers expire.

        Covers the penalty box and off-track bike repairs. (Previously this
        skipped every off-field figure because ``is_out_of_play`` is True
        whenever ``is_on_field`` is False, so nobody ever came back.)
        """
        messages: List[str] = []
        for figure in self.all_figures():
            if figure.is_on_field or not figure.is_ready_to_return():
                continue
            if figure.status in _PERMANENTLY_OUT or getattr(figure, 'is_ejected', False):
                continue
            team = self.team_for_side(figure.team)
            # Rule B11: Verify returning does not violate max field composition (5/2/3, 10 total)
            hypothetical = team.figures_on_field() + [figure]
            if self.penalties.check_field_composition(hypothetical):
                continue
            if not self._place_at_entry(figure):
                continue
            if figure.status not in (FigureStatus.SHAKEN, FigureStatus.BADLY_SHAKEN):
                figure.status = FigureStatus.STANDING
            figure.is_on_field = True
            figure.needs_stand_up = False
            figure.auto_stand_next_turn = False
            # E6: biker entering field moves at min speed
            if getattr(figure, 'is_biker', False):
                figure.entered_field_this_turn = True
            team = self.team_for_side(figure.team)
            if figure in team.penalty_box:
                team.penalty_box.remove(figure)
            messages.append(f"{figure.name} returns to play.")
        return messages

    def _place_at_entry(self, figure: Any) -> bool:
        """Place a figure entering from the infield at its team's track access."""
        sector_index = 0 if figure.team == TeamSide.HOME else 6
        for ring in (Ring.MIDDLE, Ring.LOWER, Ring.UPPER):
            for square in self.board.get_sector(sector_index).squares_in_ring(ring):
                if self.board.place_figure(figure, sector_index, ring, square.position):
                    return True
        return False

    # -----------------------------------------------------------------------
    # D14 substitutions + H3 rest rotation
    # -----------------------------------------------------------------------

    def _manage_substitutions(self) -> List[str]:
        """Rest tired or hurt figures, replace permanently-out figures, and
        rotate rested higher-rated starters back onto the track.

        * D13: benched figures recover once their shaken/rest time expires.
        * D14: an unconscious or dead figure removed from the track is
          replaced by the highest-rated ready substitute of the same type.
        * D11/H3 (when ``auto_substitutions`` is True): a shaken/injured figure,
          or one at its endurance limit, swaps with the best ready bench player,
          and rested higher-rated starters sub back on for lower-rated subs.
        Penalised figures are never replaced (B16).
        """
        messages: List[str] = []
        for team in self.teams:
            for figure in team.bench:
                if figure.is_ready_to_return() and figure.status in _RECOVERABLE:
                    figure.status = FigureStatus.STANDING

            # Always replace unconscious / dead figures (Rule D14)
            for figure in list(team.active_figures):
                if figure.is_on_field or figure.status not in _PERMANENTLY_OUT:
                    continue
                team.active_figures.remove(figure)
                if figure not in team.injured_out:
                    team.injured_out.append(figure)
                substitute = self._find_substitute(team, figure)
                if substitute is None:
                    continue
                team.bench.remove(substitute)
                team.active_figures.append(substitute)
                if self._place_at_entry(substitute):
                    substitute.is_on_field = True
                    self._bump_fig_stat(substitute, "sub_ins")
                    messages.append(f"{substitute.name} comes on for {figure.name}.")
                else:
                    substitute.is_on_field = False  # waits for space; returns via T1

            if not self.auto_substitutions:
                continue

            # 1. Sub out tired or hurt figures for the highest-rated ready sub
            for figure in list(team.figures_on_field()):
                reason = self._substitution_reason(figure)
                if reason is None:
                    continue
                substitute = self._find_substitute(team, figure)
                if substitute is None:
                    continue
                square = self.board.find_square_of_figure(figure)
                if square is None:
                    continue
                self._remove_from_board(figure)
                team.substitute(figure, substitute)
                self._bump_fig_stat(figure, "rests")
                self._bump_fig_stat(substitute, "sub_ins")
                if reason == "tired":
                    figure.rest_time = max(figure.rest_time, self._roll_rest_minutes())
                figure.rest()
                if not self.board.place_figure(
                    substitute, square.sector_index, square.ring, square.position
                ) and not self._place_at_entry(substitute):
                    substitute.is_on_field = False
                label = "needs a rest" if reason == "tired" else "leaves to recover"
                messages.append(f"{figure.name} {label}; {substitute.name} comes on.")

            # 2. Sub rested higher-rated stars back on in place of lower-rated subs
            for star in sorted(
                list(team.bench),
                key=lambda f: f.overall_rating,
                reverse=True,
            ):
                if getattr(star, 'is_biker', False):
                    continue
                if (
                    not star.is_ready_to_return()
                    or star.status in _PERMANENTLY_OUT
                    or star.status in _RECOVERABLE
                ):
                    continue
                star_kind = "skater" if star.is_skater else star.figure_type.value
                replaceable = [
                    f for f in team.figures_on_field()
                    if ("skater" if f.is_skater else f.figure_type.value) == star_kind
                    and not self._is_figure_busy(f)
                    and f.overall_rating < star.overall_rating
                ]
                if not replaceable:
                    continue
                lowest = min(replaceable, key=lambda f: (f.overall_rating, -f.endurance_used))
                square = self.board.find_square_of_figure(lowest)
                if square is None:
                    continue
                self._remove_from_board(lowest)
                team.substitute(lowest, star)
                self._bump_fig_stat(lowest, "rests")
                self._bump_fig_stat(star, "sub_ins")
                if lowest.endurance_used > 0:
                    lowest.rest()
                if not self.board.place_figure(
                    star, square.sector_index, square.ring, square.position
                ) and not self._place_at_entry(star):
                    star.is_on_field = False
                messages.append(
                    f"{star.name} returns from rest for {lowest.name}."
                )
        return messages

    @staticmethod
    def _is_figure_busy(figure: Any) -> bool:
        return bool(
            figure.has_ball
            or figure.is_towed
            or figure.tow_bar_holder
            or figure.status == FigureStatus.MAN_TO_MAN
            or figure.needs_stand_up
            or figure.is_being_carried
            or figure.is_carrying is not None
        )

    def _substitution_reason(self, figure: Any) -> Optional[str]:
        """Why an on-track figure should be rotated off, or None to keep it."""
        if getattr(figure, 'is_biker', False):
            return None
        if self._is_figure_busy(figure):
            return None
        if figure.status in _RECOVERABLE and (figure.shaken_time > 0 or figure.rest_time > 0):
            return "hurt"
        if self.endurance_enabled and figure.needs_rest:
            return "tired"
        return None

    @staticmethod
    def _find_substitute(team: Team, figure: Any) -> Optional[Any]:
        """D14: highest-rated ready bench figure of the same kind (skater/catcher/biker)."""
        def kind(f: Any) -> str:
            return "skater" if f.is_skater else f.figure_type.value

        candidates = [
            candidate for candidate in team.bench
            if kind(candidate) == kind(figure)
            and candidate.is_ready_to_return()
            and candidate.status not in _PERMANENTLY_OUT
            and candidate.status not in _RECOVERABLE
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda c: c.overall_rating)

    @staticmethod
    def _roll_rest_minutes() -> int:
        """H3: rest 3-6 minutes (d6, where 1-3 count as 3)."""
        return max(3, dice.roll_d6())

    def _resolve_ball_path(
        self,
        visited: Iterable[Dict[str, Any]],
        is_loose_dropped: bool = False,
    ) -> List[str]:
        messages: List[str] = []
        previously_fielded = is_loose_dropped or self.ball.is_dropped or (self.ball.fielding_team is not None)

        for square_info in visited:
            square = self.board.get_square(
                square_info["sector"],
                square_info["ring"],
                square_info["position"],
            )
            figures = square.figures_in_square()
            if not figures:
                continue

            # Rules F31-F33: Any figure or cycle thrown onto the cannon track hit by the ball
            if square.ring == Ring.CANNON:
                for fig in list(figures):
                    messages.extend(self._check_cannon_track_ball_hit(fig))
                continue

            # Rule A6 / D24 / D30: Fresh unfielded ball can only be fielded by an
            # upright catcher with an action (or a temporary skater-catcher at -3 if all 4 catchers are out).
            if not previously_fielded:
                catchers = [
                    f for f in figures
                    if f.is_on_field and f.is_standing and f.can_act
                    and (
                        f.can_field_ball
                        or (f.is_skater and self.team_for_side(f.team).can_field_with_regular_skater())
                    )
                ]
                if catchers:
                    catcher = max(catchers, key=lambda figure: figure.skill)
                    opposing_nearby = sum(
                        1 for f in figures
                        if f.team != catcher.team and f.is_standing
                    )
                    temp_pen = -3 if not catcher.is_catcher else 0
                    self.ball.sector_index = square.sector_index
                    self.ball.ring = square.ring
                    self.ball.position = square.position
                    catcher.has_acted = True
                    result = self.ball.attempt_field(
                        catcher,
                        opposing_nearby=opposing_nearby,
                        temp_catcher_penalty=temp_pen,
                    )
                    if result.success:
                        self._bump_fig_stat(catcher, "catches")
                    messages.append(f"{catcher.name}: {result.message}")
                    if result.injury_result is not None:
                        messages.extend(self._apply_injury_result(catcher, result.injury_result))
                    if result.success or result.bobbled:
                        break
                    continue

                # Rule T2 / C16: No catcher fielded it; skaters/bikers in square must dodge
                # (unless a standing teammate catcher is present in the square).
                for figure in figures:
                    if figure.is_catcher and figure.is_standing:
                        continue
                    teammate_catcher_present = any(
                        c.is_catcher and c.is_standing and c.team == figure.team
                        for c in figures
                    )
                    if teammate_catcher_present:
                        continue
                    avoid = dice.skill_check(figure.skill)
                    if avoid.success:
                        messages.append(f"{figure.name} avoids the ball.")
                        continue
                    figure.fall()
                    messages.append(f"{figure.name} is clipped by the ball and falls.")
                continue

            # Previously fielded / dropped loose ball rolling downhill (Rules C18-C19, F14):
            for figure in figures:
                if (
                    self.ball.carrier is None
                    and not getattr(figure, 'is_biker', False)
                    and figure.is_standing
                    and figure.can_act
                    and figure.is_on_field
                    and not figure.is_out_of_play
                ):
                    self.ball.sector_index = square.sector_index
                    self.ball.ring = square.ring
                    self.ball.position = square.position
                    pickup_msgs = self._try_loose_ball_pickup(figure, square)
                    if pickup_msgs:
                        messages.extend(pickup_msgs)
                        if self.ball.carrier is not None:
                            return messages
        return messages

    def _update_ball_carrier_progress(self, figure: Any, origin: Square, destination: Square) -> List[str]:
        self.ball.sector_index = destination.sector_index
        self.ball.ring = destination.ring
        self.ball.position = destination.position
        sector_steps = self.board.sector_distance(origin.sector_index, destination.sector_index)
        if destination.sector_index == origin.sector_index and destination.ring != origin.ring:
            sector_steps = 0

        messages: List[str] = []
        if sector_steps <= 0:
            return messages

        self.ball.carried_sector_progress += sector_steps
        if not self.ball.is_activated and self.ball.carried_sector_progress >= 12:
            messages.append(self.ball.activate(figure.team))
            self.ball.carried_sector_progress -= 12

        while self.ball.carried_sector_progress >= 12:
            self.ball.carried_sector_progress -= 12
            if self.ball.is_activated:
                self.ball.laps_since_activation += 1
                if self.ball.check_three_lap_limit():
                    messages.append("Three-lap limit reached; dead ball.")
                    break
        return messages

    def _enforce_ball_carrier_movement(
        self,
        initial_carrier: Any,
        initial_sector: Optional[int],
    ) -> List[str]:
        """Enforce Rule B2 after movement resolution.

        Returns no messages when there is no continuing carrier to check or when
        the carrier advanced into a new sector. A carrier may remain in the
        attacking goal sector for up to two consecutive turns to complete a
        scoring attempt; otherwise the ball goes dead immediately.

        Returns:
            A list of status messages describing a legal goal-sector hold or the
            dead-ball outcome. An empty list means no follow-up message was needed.
        """
        if initial_carrier is None or self.ball.carrier is not initial_carrier:
            return []

        if not initial_carrier.has_ball:
            return []

        current_square = self.board.find_square_of_figure(initial_carrier)
        if current_square is None:
            return []

        if initial_sector is not None and current_square.sector_index != initial_sector:
            self.ball.stationary_goal_turns = 0
            return []

        is_attacking_goal = self._scoring_distance(current_square, initial_carrier.team) is not None
        if is_attacking_goal:
            self.ball.stationary_goal_turns += 1
            if self.ball.stationary_goal_turns <= 2:
                return [
                    f"{initial_carrier.name} holds in the goal sector for a scoring attempt "
                    f"({self.ball.stationary_goal_turns}/2)."
                ]

        # Rule B2: If blocked in by enemy-controlled squares, winning a Marginal+
        # assault keeps the ball "in motion" even if the carrier stays in the sector.
        if getattr(initial_carrier, 'assaulted_controlled_square_this_turn', False):
            return [f"{initial_carrier.name} assaults a controlled square to keep the ball in motion."]

        self.ball.declare_dead()
        return ["Dead ball: the carrier failed to move into a new sector."]

    def _apply_injury_result(self, figure: Any, injury: Any) -> List[str]:
        messages: List[str] = [f"{figure.name}: {injury.details}"]
        injury_type = getattr(injury, "injury_type", "none")
        body_part = getattr(injury, "body_part", None)
        duration = getattr(injury, "duration", 0)

        if injury_type == "shaken":
            figure.status = FigureStatus.SHAKEN
            figure.shaken_time = duration
        elif injury_type == "badly_shaken":
            figure.status = FigureStatus.BADLY_SHAKEN
            figure.shaken_time = duration
        elif injury_type == "injured":
            figure.status = FigureStatus.INJURED
            figure.rest_time = duration
            if body_part:
                figure.injuries.append(f"injured_{body_part}")
                if "arm" in body_part:
                    figure.injuries.append("broken_arm")
        elif injury_type in ("unconscious", "dead"):
            figure.status = (
                FigureStatus.UNCONSCIOUS if injury_type == "unconscious" else FigureStatus.DEAD
            )
            figure.needs_stand_up = False
            figure.auto_stand_next_turn = False
            # Drop the ball *before* leaving the board so it lands where the
            # figure fell rather than defaulting to sector A.
            if figure.has_ball:
                messages.extend(self._drop_ball_from_carrier(figure))
            figure.is_on_field = False
            self._remove_from_board(figure)

        if figure.has_ball and figure.status != FigureStatus.STANDING:
            messages.extend(self._drop_ball_from_carrier(figure))
        return messages

    def _handle_dropped_balls(self, square: Square) -> List[str]:
        for figure in square.figures_in_square():
            if figure.has_ball and not figure.is_standing:
                return self._drop_ball_from_carrier(figure)
        return []

    def _drop_ball_from_carrier(self, figure: Any) -> List[str]:
        if self.ball.carrier is not figure:
            return []
        # F12: Last-second hand-off on fall — check for teammate in b2b contact
        carrier_sq = self.board.find_square_of_figure(figure)
        if carrier_sq is not None:
            best_receiver = None
            for team in self.teams:
                if getattr(team, 'side', None) != getattr(figure, 'team', None):
                    continue
                for fig in team.active_figures:
                    if fig is figure or not fig.is_on_field or fig.is_out_of_play:
                        continue
                    if not getattr(fig, 'is_skater', False):
                        continue
                    if not fig.is_standing:
                        continue
                    fig_sq = self.board.find_square_of_figure(fig)
                    if fig_sq is None:
                        continue
                    if self.board.are_in_base_to_base_contact(carrier_sq, fig_sq):
                        if best_receiver is None or fig.skill > best_receiver.skill:
                            best_receiver = fig
            if best_receiver is not None:
                result = dice.skill_check(best_receiver.skill, -2)
                if result.success:
                    figure.has_ball = False
                    best_receiver.has_ball = True
                    self.ball.carrier = best_receiver
                    self._bump_fig_stat(figure, "handoffs")
                    return [
                        f"{figure.name} last-second hand-off to {best_receiver.name} "
                        f"({result.roll} vs {result.target})."
                    ]
        message = self.ball.drop()
        figure.drop_ball()
        self.ball.sector_index = figure.sector_index or 0
        self.ball.ring = figure.ring or Ring.MIDDLE
        self.ball.position = figure.square_position or 0
        return [message]

    def _fight_ready_figures(self, square: Square, team_side: TeamSide) -> List[Any]:
        return [
            figure
            for figure in square.figures_in_square()
            if figure.team == team_side and figure.can_fight
        ]

    def _enforce_penalty(self, event: PenaltyEvent) -> str:
        figure = event.figure
        # Rule H4: in 2-minute compressed mode, 3-minute penalties round up to 4
        event.minutes = self.effective_penalty_minutes(event.minutes)
        self.turn_penalties.append(event)
        message = self.penalties.enforce_penalty(event)
        if event.detected:
            self._bump_fig_stat(figure, "penalties", 1)
            self._bump_fig_stat(figure, "pim", event.minutes)
        # A penalised ball carrier must give up the ball before leaving the
        # track, otherwise the ball stays attached to an off-board figure.
        if figure.has_ball:
            dropped = self._drop_ball_from_carrier(figure)
            if dropped:
                message = " ".join([message, *dropped])
        figure.is_on_field = False
        self._remove_from_board(figure)
        team = self.team_for_side(figure.team)
        # Rule H2 / B12: Ejected figures are removed from the game permanently
        if (
            getattr(figure, 'penalty_count', 0) >= self.penalties.ejection_threshold
            or event.infraction == 'attack_referee'
        ):
            figure.is_ejected = True
            if figure in team.active_figures:
                team.active_figures.remove(figure)
            if figure in team.penalty_box:
                team.penalty_box.remove(figure)
            if figure not in team.injured_out:
                team.injured_out.append(figure)
            return message
        if figure not in team.penalty_box:
            team.penalty_box.append(figure)
        return message

    def _remove_from_board(self, figure: Any) -> None:
        square = self.board.find_square_of_figure(figure)
        if square is not None:
            square.remove_figure(figure)
        # Break any links to figures still on the track.
        if figure.towed_by is not None or figure.is_towed:
            self._detach_tow_bar(figure)
        for towed in list(getattr(figure, 'towing', [])):
            self._detach_tow_bar(towed)
        partner = figure.man_to_man_partner
        if partner is not None:
            partner.end_man_to_man()
            figure.end_man_to_man()
        figure.sector_index = None
        figure.ring = None
        figure.square_position = None
        figure.slot_index = None

    def _reset_field(self, reason: str) -> str:
        for figure in self.all_figures(include_benched=True):
            figure.drop_ball()
            if figure.status in (FigureStatus.MAN_TO_MAN, FigureStatus.FALLEN):
                figure.status = FigureStatus.STANDING
            figure.needs_stand_up = False
            figure.auto_stand_next_turn = False
            figure.released_tow_bar_this_turn = False
            figure.goal_screen_lap = None
            # Detach any tow bars
            if getattr(figure, 'tow_bar_holder', False):
                figure.is_towed = False
                figure.tow_bar_holder = False
                figure.towed_by = None
            if hasattr(figure, 'towing'):
                figure.towing.clear()
            # Clear carrying state
            figure.is_being_carried = False
            figure.carried_by = None
            figure.is_carrying = None
        self.board.place_starting_positions(
            [figure for figure in self.home_team.figures_on_field()],
            [figure for figure in self.visitor_team.figures_on_field()],
        )
        self.ball.reset()
        return reason

    def _record_messages(self, messages: Iterable[str]) -> None:
        for message in messages:
            self._log(message)

    def _log(self, message: str) -> None:
        self.log.append(message)
        ev = classify_message_event(message, self.turn_number, self.current_period, self.current_phase)
        if ev is not None:
            self.events.append(ev)
            if ev.type == "ball_activated" and self.ball.activation_team is not None:
                self._bump_stat(f"activations_{self.ball.activation_team.value}")
            elif ev.type == "ball_stolen" and self.ball.fielding_team is not None:
                self._bump_stat(f"steals_{self.ball.fielding_team.value}")
            elif ev.type == "assault":
                # Tracked in _resolve_assaults_phase as well
                pass

    @staticmethod
    def _sector_gap(first: int, second: int) -> int:
        return min((first - second) % 12, (second - first) % 12)

    def _movement_options_with_costs(
        self,
        figure: Any,
        square: Optional[Square],
    ) -> List[tuple[Square, int]]:
        if square is None:
            return []
        opp_side = self.opponent_side(figure.team)
        # Rule F26: carrying an injured figure halves normal speed with no downhill bonus
        carrying = getattr(figure, 'is_carrying', None) is not None
        effective_speed = max(1, figure.speed // 2) if carrying else figure.speed
        results = []
        for candidate, cost in self.board.squares_in_range(square, effective_speed, figure.figure_type):
            if carrying and candidate.ring.value < square.ring.value and cost < 1:
                cost = 1  # no downhill speed bonus while carrying
            if not candidate.has_space_for(figure.figure_type):
                continue
            ctrl = candidate.controlling_team()
            if ctrl == opp_side:
                # F20: controlled square assault — log when filtering
                continue
            if self._is_biker_goal_restricted_square(figure, candidate):
                continue
            # E4: biker cannot pass through square if left slots all occupied
            if getattr(figure, 'is_biker', False) and not self._biker_can_pass_through(figure, candidate):
                continue
            results.append((candidate, cost))
        return results

    def _is_legal_movement_destination(self, figure: Any, origin: Square, destination: Square) -> bool:
        legal_destinations = {id(square) for square, _ in self._movement_options_with_costs(figure, origin)}
        return id(destination) in legal_destinations

    def _handle_illegal_movement(self, figure: Any, origin: Square, destination: Square) -> List[str]:
        clockwise_sector = self.board.prev_sector(origin.sector_index)
        if destination.sector_index != clockwise_sector:
            return [f"{figure.name} cannot move to an illegal destination and holds position."]

        offense_count = getattr(figure, "clockwise_offenses", 0) + 1
        setattr(figure, "clockwise_offenses", offense_count)
        infraction = "clockwise_movement_1st" if offense_count == 1 else "clockwise_movement_2nd"
        event = self.penalties.check_infraction(
            figure,
            infraction,
            ball_sector=self.ball.sector_index,
        )
        if event.detected:
            return [self._enforce_penalty(event)]
        return [event.message]

    def _standing_modifier(self, figure: Any) -> int:
        modifier = 0
        shaken_time = getattr(figure, "shaken_time", 0)
        if shaken_time > 0:
            modifier -= 1
            if shaken_time >= 4:
                modifier -= 1
        if any(injury.startswith("injured_") for injury in getattr(figure, "injuries", [])):
            modifier -= 1
        if "broken_arm" in getattr(figure, "injuries", []):
            modifier -= 1
        return modifier

    def _goal_adjacent_sectors(self, goal_sector: int) -> set[int]:
        return {
            goal_sector,
            self.board.prev_sector(goal_sector),
            self.board.next_sector(goal_sector),
        }

    def _is_biker_goal_restricted_square(self, figure: Any, square: Square) -> bool:
        if not getattr(figure, "is_biker", False):
            return False
        if square.ring != Ring.UPPER:
            return False
        restricted = self._goal_adjacent_sectors(self.board.home_goal_sector) | self._goal_adjacent_sectors(
            self.board.visitor_goal_sector
        )
        return square.sector_index in restricted

    def _apply_biker_scoring_interference_penalties(
        self,
        shooter: Any,
        goal_square: Square,
        standing_opponents: int,
    ) -> List[PenaltyEvent]:
        events: List[PenaltyEvent] = []
        for figure in self.all_figures():
            if figure.team != shooter.team or not getattr(figure, "is_biker", False) or not figure.is_on_field:
                continue
            square = self.board.find_square_of_figure(figure)
            if square is None or square.ring != Ring.UPPER:
                continue
            if square.sector_index not in self._goal_adjacent_sectors(goal_square.sector_index):
                continue
            event = self.penalties.check_infraction(
                figure,
                "biker_scoring_interference",
                ball_sector=self.ball.sector_index,
                during_scoring=True,
            )
            event.minutes = BIKER_SCORING_INTERFERENCE_BASE_PENALTY + (
                BIKER_SCORING_INTERFERENCE_PER_OPPONENT * standing_opponents
            )
            if event.detected:
                self._enforce_penalty(event)
            events.append(event)
        return events

    def _enforce_biker_ball_handling(self) -> List[str]:
        carrier = self.ball.carrier
        if carrier is None or not getattr(carrier, "is_biker", False):
            return []
        event = self.penalties.check_infraction(
            carrier,
            "biker_handles_ball",
            ball_sector=self.ball.sector_index,
        )
        messages: List[str] = []
        if event.detected:
            messages.append(self._enforce_penalty(event))
        else:
            messages.append(event.message)
        self.ball.declare_dead()
        messages.append("Dead ball: biker cannot legally handle the ball.")
        return messages

    # -----------------------------------------------------------------------
    # F21-F24: Obstacle skill check when entering a square
    # -----------------------------------------------------------------------

    def _check_obstacle_entry(self, figure: Any, square: Square) -> List[str]:
        """Rule F21-F24: skill check when entering a square with an obstacle."""
        messages: List[str] = []
        # F24: Cannot enter full or controlled squares (handled earlier by movement options)
        # F23: figure trying to stand is NOT an obstacle
        has_real_obstacle = square.is_obstacle_square()
        if not has_real_obstacle:
            # Check for obstacle figures that are truly obstacles (not F23 non-obstacles)
            for fig in square.figures_in_square():
                if fig is figure:
                    continue
                if (getattr(fig, 'status', None) in (FigureStatus.DEAD, FigureStatus.UNCONSCIOUS)
                        or (getattr(fig, 'status', None) == FigureStatus.INJURED
                            and not getattr(fig, 'needs_stand_up', False))):
                    has_real_obstacle = True
                    break
                # Fallen bike
                if (getattr(fig, 'is_biker', False)
                        and (getattr(fig, 'feet_down', False) or getattr(fig, 'cycle_damaged', False))):
                    has_real_obstacle = True
                    break
        if not has_real_obstacle:
            return messages

        # Catchers in same square protect teammates (T2 exception for unfielded ball)
        catchers_present = any(
            f.can_field_ball and f.is_on_field and f is not figure
            for f in square.figures_in_square()
            if getattr(f, 'team', None) == getattr(figure, 'team', None)
        )
        if catchers_present and getattr(figure, 'is_skater', False):
            return messages  # Protected

        result = dice.skill_check(getattr(figure, 'skill', 7))
        if not result.success:
            figure.fall()
            messages.append(
                f"{figure.name} fails obstacle check ({result.roll} vs {result.target}) — falls!")
            if figure.has_ball:
                messages.extend(self._drop_ball_from_carrier(figure))
        else:
            messages.append(f"{figure.name} clears obstacle ({result.roll} vs {result.target}).")
        return messages

    # -----------------------------------------------------------------------
    # F11-F13: Hand-off during movement / last-second / from prone
    # -----------------------------------------------------------------------

    def _check_handoff_opportunity(self, carrier: Any) -> List[str]:
        """Rule F11: Ball carrier may hand off to teammate in base-to-base contact.

        AI: hand off to best available skater in same square.
        """
        messages: List[str] = []
        if not carrier.has_ball:
            return messages
        carrier_sq = self.board.find_square_of_figure(carrier)
        if carrier_sq is None:
            return messages

        # F11: hand off to skater in same or adjacent square (base-to-base contact)
        best_target = None
        for team in self.teams:
            if getattr(team, 'side', None) != getattr(carrier, 'team', None):
                continue
            for fig in team.active_figures:
                if fig is carrier or not fig.is_on_field or fig.is_out_of_play:
                    continue
                if not getattr(fig, 'is_skater', False):
                    continue
                fig_sq = self.board.find_square_of_figure(fig)
                if fig_sq is None:
                    continue
                if self.board.are_in_base_to_base_contact(carrier_sq, fig_sq):
                    if best_target is None or fig.skill > best_target.skill:
                        best_target = fig

        if best_target is None:
            return messages

        # Only hand off if carrier is not a skater (catcher passes to skater)
        # or if carrier is fallen/prone (F13)
        carrier_is_catcher = getattr(carrier, 'is_catcher', False)
        carrier_is_fallen = getattr(carrier, 'is_fallen', False)
        if not carrier_is_catcher and not carrier_is_fallen:
            return messages  # Skater keeps ball unless manual hand-off in GUI

        # Check for opposing figures in same square (Rule D28 hand-off modifier)
        opp_in_sq = len([
            f for f in carrier_sq.figures_in_square()
            if getattr(f, 'team', None) != getattr(carrier, 'team', None)
            and getattr(f, 'is_standing', False)
        ])
        # Rule D28: No skill roll required unless opposing player in same square
        # or carrier is handing off from prone (Rule F13: -2 skill roll).
        if opp_in_sq == 0 and not carrier_is_fallen:
            carrier.has_ball = False
            best_target.has_ball = True
            self.ball.carrier = best_target
            self._bump_fig_stat(carrier, "handoffs")
            target_sq = self.board.find_square_of_figure(best_target)
            if target_sq is not None:
                self.ball.sector_index = target_sq.sector_index
                self.ball.ring = target_sq.ring
                self.ball.position = target_sq.position
            messages.append(f"{carrier.name} hands off to {best_target.name}.")
            return messages

        modifier = -opp_in_sq  # -1 per opponent in square
        if carrier_is_fallen:
            modifier -= 2
        if getattr(carrier, 'status', None) == FigureStatus.MAN_TO_MAN:
            modifier -= 2

        result = dice.skill_check(getattr(best_target, 'skill', 7), modifier)
        if result.success:
            carrier.has_ball = False
            best_target.has_ball = True
            self.ball.carrier = best_target
            self._bump_fig_stat(carrier, "handoffs")
            target_sq = self.board.find_square_of_figure(best_target)
            if target_sq is not None:
                self.ball.sector_index = target_sq.sector_index
                self.ball.ring = target_sq.ring
                self.ball.position = target_sq.position
            messages.append(
                f"{carrier.name} hands off to {best_target.name} "
                f"({result.roll} vs {result.target}).")
        else:
            messages.append(
                f"{carrier.name} failed hand-off to {best_target.name} "
                f"({result.roll} vs {result.target}) — ball dropped!")
            messages.extend(self._drop_ball_from_carrier(carrier))
        return messages

    # -----------------------------------------------------------------------
    # A11: Goal-tending prohibition
    # -----------------------------------------------------------------------

    def _check_goal_tending(self) -> List[str]:
        """Rule A11: Defense may not goal-tend.

        If defenders set up a screen at an activated goal sector but no scoring
        attempt happened this lap, they must chase and complete another lap before
        screening again.  We enforce this by logging the violation and marking the
        figures (AI will move them away next turn).

        Enhancement: defenders caught goal-tending have their cones removed
        (has_moved reset) forcing them to leave the goal area.
        """
        messages: List[str] = []
        if not self.ball.is_activated:
            return messages

        offense_side = self.ball.activation_team
        if offense_side is None:
            return messages
        defense_side = self.opponent_side(offense_side)

        goal_sector = self.goal_sector_for_team(offense_side)

        # Count defenders stopped in the goal sector upper ring
        for sector in self.board.sectors:
            if sector.index != goal_sector:
                continue
            for square in sector.rings.get(Ring.UPPER, []):
                if not square.is_goal:
                    continue
                screening_defenders = [
                    f for f in square.figures_in_square()
                    if getattr(f, 'team', None) == defense_side
                    and getattr(f, 'is_standing', False)
                ]
                if not screening_defenders:
                    continue
                # Check if the offense attempted a score this turn (Rule A11)
                scorer_attempted = any(
                    f.has_scored_attempt
                    for f in self.all_figures()
                    if getattr(f, 'team', None) == offense_side
                )
                if scorer_attempted:
                    break  # Shot was attempted — goal screen is legal

                # Screen with no shot attempted: flag defenders to chase next turn
                # without clearing has_moved (so they remain targetable in combat this turn).
                for df in screening_defenders:
                    lap = getattr(df, 'goal_screen_lap', None)
                    current_lap = self.ball.laps_since_activation
                    if lap == current_lap:
                        df.must_chase_lap = True
                        messages.append(
                            f"Goal-tending: {df.name} must chase and complete a lap before screening again.")
                    df.goal_screen_lap = current_lap  # mark this lap
        return messages

    # -----------------------------------------------------------------------
    # H3: Endurance tracking
    # -----------------------------------------------------------------------

    def _advance_endurance(self, figure: Any) -> None:
        """Rule H3: Track endurance depletion for active moving figures.

        Standing still = no endurance loss. Towed = no loss. Bikers = no loss.
        """
        if not self.endurance_enabled:
            return
        if not getattr(figure, 'is_on_field', False):
            return
        if getattr(figure, 'is_towed', False):
            return  # Towed skaters (on bike) don't deplete endurance
        if not getattr(figure, 'has_moved', False):
            return  # H3: standing still = no endurance loss
        if getattr(figure, 'is_biker', False):
            return  # H3: bikers do not need to rest
        figure.endurance_used += 1
        # The penalty is recomputed from endurance_used (not added to the
        # stat modifiers), so it can no longer compound every move.
        figure.update_fatigue()

    # -----------------------------------------------------------------------
    # Tow bar helpers (E9-E14)
    # -----------------------------------------------------------------------

    def _attach_tow_bar(self, biker: Any, skater: Any) -> List[str]:
        """Rule E9-E11, E14: Attach skater to biker tow bar."""
        messages: List[str] = []
        if getattr(skater, 'released_tow_bar_this_turn', False):
            return messages
        if len(getattr(biker, 'towing', [])) >= 3:
            messages.append(f"{biker.name} already towing max 3 skaters.")
            return messages
        biker.towing.append(skater)
        skater.is_towed = True
        skater.tow_bar_holder = True
        skater.towed_by = biker
        messages.append(f"{skater.name} grabs tow bar of {biker.name}.")
        return messages

    def _detach_tow_bar(self, skater: Any) -> List[str]:
        """Rule E12-E14: Detach skater from tow bar."""
        messages: List[str] = []
        biker = getattr(skater, 'towed_by', None)
        if biker is not None and skater in getattr(biker, 'towing', []):
            biker.towing.remove(skater)
        skater.is_towed = False
        skater.tow_bar_holder = False
        skater.released_tow_bar_this_turn = True
        skater.towed_by = None
        messages.append(f"{skater.name} releases tow bar.")
        return messages

    def detach_tow_bar(self, skater: Any) -> List[str]:
        """Public API for GUI to release a tow bar on demand."""
        return self._detach_tow_bar(skater)

    def attach_tow_bar(self, biker: Any, skater: Any) -> List[str]:
        """Public API for GUI to grab a tow bar on demand."""
        return self._attach_tow_bar(biker, skater)

    # -----------------------------------------------------------------------
    # E15-E18: Crash triggers
    # -----------------------------------------------------------------------

    def _check_bike_crash(self, biker: Any, square: Square, modifier: int = 0) -> List[str]:
        """Rule E15: Biker makes skill roll; failure triggers cycle chart."""
        messages: List[str] = []
        result = dice.skill_check(getattr(biker, 'skill', 7), modifier)
        if result.success:
            return messages
        # Failed skill check → roll cycle chart (E15)
        chart = dice.roll_cycle_chart(modifier)
        messages.append(f"{biker.name} crashes! Cycle chart: {chart.details}")
        if chart.thrown:
            # E16: towed skaters make skill check
            for skater in list(getattr(biker, 'towing', [])):
                tow_mod = -2 if chart.result in ('thrown', 'bad_wreck') else -4
                tow_result = dice.skill_check(getattr(skater, 'skill', 7), tow_mod)
                if not tow_result.success:
                    skater.fall()
                    messages.append(f"{skater.name} loses footing after crash!")
                messages.extend(self._detach_tow_bar(skater))
            biker.fall()
            biker.feet_down = True
            messages.append(f"{biker.name} thrown from bike!")
            if chart.result in ('bad_wreck', 'major_wreck'):
                injury = dice.roll_injury_dice(fatality=(chart.result == 'major_wreck'))
                messages.extend(self._apply_injury_result(biker, injury))
                biker.cycle_damaged = True
                if chart.result == 'major_wreck':
                    biker.cycle_badly_damaged = True
            # Rule F28-F29: Biker thrown on upper track has 50% chance to land on cannon track
            if square.ring == Ring.UPPER and biker.is_on_field and dice.roll_d6() >= 4:
                cannon_sq = self.board.get_square(square.sector_index, Ring.CANNON, min(square.position, 3))
                if self.board.move_figure(biker, cannon_sq):
                    messages.append(f"{biker.name} thrown onto the cannon track!")
            # E18: if no damage, biker can attempt to restart next turn
        elif chart.result in ('near_miss', 'skid'):
            # Skill check to stay upright
            stay_result = dice.skill_check(getattr(biker, 'skill', 7),
                                           -1 if chart.result == 'skid' else 0)
            if not stay_result.success:
                biker.fall()
                biker.feet_down = True
                messages.append(f"{biker.name} skids and falls!")
        return messages

    # -----------------------------------------------------------------------
    # E21: Damaged bike removal
    # -----------------------------------------------------------------------

    def _push_damaged_bike(self, biker: Any) -> int:
        """Rule E21: Return movement points for pushing damaged bike."""
        if getattr(biker, 'cycle_badly_damaged', False):
            return 2  # needs 2 figures, moves at 2 sq/turn
        if getattr(biker, 'cycle_damaged', False):
            return 3  # push at 3 sq/turn
        return 4  # on foot without bike: 4 sq/turn

    # -----------------------------------------------------------------------
    # E22-E26: Biker-specific combat rules
    # -----------------------------------------------------------------------

    def _check_biker_combat_legality(self, biker: Any) -> List[str]:
        """Rules E23-E26: Bikers cannot be legally attacked; penalties."""
        # E23: Any attack on biker draws penalty check (already in combat.py via G56)
        # E24: Biker scoring involvement prohibition
        # E25: Man-to-man auto cycle chart
        messages: List[str] = []
        if getattr(biker, 'status', None) == FigureStatus.MAN_TO_MAN:
            # E25: biker in man-to-man auto-rolls cycle chart at -1
            chart = dice.roll_cycle_chart(-1)
            messages.append(f"{biker.name} auto-rolls cycle chart (man-to-man): {chart.details}")
            if chart.thrown:
                partner = getattr(biker, 'man_to_man_partner', None)
                if partner is not None:
                    partner.end_man_to_man()
                biker.end_man_to_man()
                biker.fall()
                biker.feet_down = True
                messages.append(f"{biker.name} thrown from bike in man-to-man!")
        return messages

    # -----------------------------------------------------------------------
    # F14-F15: Loose ball pickup during ball movement
    # -----------------------------------------------------------------------

    def _try_loose_ball_pickup(self, figure: Any, square: Square) -> List[str]:
        """Rule F14/C19: Use action to attempt pickup of a dropped/bounced loose ball."""
        messages: List[str] = []
        if figure.has_acted or not figure.can_act or not figure.is_standing:
            return messages
        if not figure.is_on_field or figure.is_out_of_play:
            return messages
        if getattr(figure, 'is_biker', False):
            return messages  # Bikers cannot pick up ball

        prev_team = self.ball.activation_team or self.ball.fielding_team
        success, roll = self.ball.attempt_pickup(figure)
        figure.has_acted = True
        if success:
            self._bump_fig_stat(figure, "catches")
            self.ball.sector_index = square.sector_index
            self.ball.ring = square.ring
            self.ball.position = square.position
            messages.append(f"{figure.name} picks up loose ball (roll {roll})!")
            # Rule A12: Opposing team recovering a fielded ball steals possession
            # and must complete an activation lap from this sector.
            if prev_team is not None and figure.team != prev_team:
                messages.append(self.ball.steal(figure.team, square.sector_index))
        else:
            messages.append(f"{figure.name} fails to pick up ball (roll {roll}).")
        return messages

    # -----------------------------------------------------------------------
    # F26-F27: Carrying injured figures
    # -----------------------------------------------------------------------

    def _carry_figure(self, carrier: Any, injured: Any) -> List[str]:
        """Rule F26-F27: One figure carries an incapacitated teammate at half speed (no downhill bonus)."""
        messages: List[str] = []
        if not carrier.can_act:
            return messages
        carrier.has_acted = True
        injured.is_being_carried = True
        injured.carried_by = carrier
        carrier.is_carrying = injured
        messages.append(f"{carrier.name} carries {injured.name} (half speed).")
        return messages

    # -----------------------------------------------------------------------
    # F28-F33: Cannon track interactions
    # -----------------------------------------------------------------------

    def _check_cannon_track_ball_hit(self, figure: Any) -> List[str]:
        """Rules F31-F33: Ball hitting figure/cycle on cannon track."""
        messages: List[str] = []
        if self.ball.ring != Ring.CANNON:
            return messages

        biker = getattr(figure, 'is_biker', False)
        temp = self.ball.temperature
        sector_idx = figure.sector_index if figure.sector_index is not None else self.ball.sector_index

        if biker:
            # F32: Ball hitting cycle on cannon track (3-6 Big Explosion; Very Hot 5-6 Explosion)
            r = dice.roll_d6()
            if temp == BallTemp.VERY_HOT and r >= 3:
                square = self.board.find_square_of_figure(figure)
                if square:
                    square.is_on_fire = True
                messages.append(f"{figure.name}'s bike explodes on cannon track! Big Explosion!")
            elif temp == BallTemp.HOT and r >= 5:
                square = self.board.find_square_of_figure(figure)
                if square:
                    square.is_on_fire = True
                messages.append(f"{figure.name}'s bike explodes on cannon track!")
        else:
            # F31: Ball hitting figure on cannon track -> fatal with BDD
            if temp == BallTemp.VERY_HOT:
                injury = dice.roll_injury_dice(fatality=True, bdd=True)
                messages.append(f"Ball hits {figure.name} on cannon track (fatal w/ BDD)!")
                messages.extend(self._apply_injury_result(figure, injury))
            elif temp == BallTemp.HOT:
                injury = dice.roll_injury_dice(fatality=False)
                messages.append(f"Ball hits {figure.name} on cannon track (hot)!")
                messages.extend(self._apply_injury_result(figure, injury))
            else:
                injury = dice.roll_injury_dice(fatality=True, bdd=True)
                messages.append(f"Ball hits {figure.name} on cannon track!")
                messages.extend(self._apply_injury_result(figure, injury))

        # F33: Figure/cycle knocked down to top slot of upper track
        if figure.is_on_field:
            upper_sq = self.board.get_square(sector_idx, Ring.UPPER, 0)
            self.board.move_figure(figure, upper_sq)
            messages.append(f"{figure.name} knocked to upper track from cannon track hit.")
        return messages

    # -----------------------------------------------------------------------
    # G36: Goal sector push direction
    # -----------------------------------------------------------------------

    def _goal_push_direction(self, goal_sector: int) -> str:
        """Rule G36: 50% left, 50% right for pushes in goal sector."""
        return 'left' if dice.roll_d6() <= 3 else 'right'

    # -----------------------------------------------------------------------
    # E4: Biker passthrough check
    # -----------------------------------------------------------------------

    def _biker_can_pass_through(self, figure: Any, square: Square) -> bool:
        """E4: Biker cannot pass through square if left slots are all occupied.

        For 6-slot squares (floor): slots 0, 1, 2 are left side.
        For 4-slot squares (incline): slots 0, 2 are left side.
        """
        if not getattr(figure, 'is_biker', False):
            return True
        cap = square.capacity
        if cap >= SLOTS_FLOOR:
            left_slots = [0, 1, 2]
        else:
            left_slots = [0, 2]
        left_occupied = all(
            idx < len(square.slots) and square.slots[idx].figure is not None
            for idx in left_slots
        )
        return not left_occupied

    # -----------------------------------------------------------------------
    # E9-E14: Tow bar movement helpers
    # -----------------------------------------------------------------------

    def _process_tow_bar_grabs_before_move(self, biker: Any, current_square: Square) -> List[str]:
        """E11: Skaters can grab tow bar as bike starts moving."""
        messages: List[str] = []
        if len(getattr(biker, 'towing', [])) >= 3:
            return messages
        team = getattr(biker, 'team', None)
        candidates = []
        for fig in current_square.figures_in_square():
            if fig is biker:
                continue
            if getattr(fig, 'team', None) != team:
                continue
            if not getattr(fig, 'is_skater', False):
                continue
            if getattr(fig, 'has_moved', False):
                continue
            if getattr(fig, 'is_towed', False):
                continue
            if getattr(fig, 'released_tow_bar_this_turn', False):
                continue
            if not fig.is_standing:
                continue
            candidates.append(fig)

        if not candidates:
            return messages

        # Human callback or AI controller for tow bar selection
        chosen = None
        if self.human_tow_bar_callback is not None and self.is_human_side(team):
            chosen = self.human_tow_bar_callback(biker, candidates)
        elif team is not None:
            chosen = self.controller_for(team).choose_tow_bar(self, biker, candidates)

        attach_list = chosen if chosen is not None else candidates
        for fig in attach_list:
            if fig not in candidates:
                continue
            messages.extend(self._attach_tow_bar(biker, fig))
            if len(biker.towing) >= 3:
                break
        return messages

    def _move_towed_skaters(self, biker: Any, destination: Square) -> List[str]:
        """E12: Move towed skaters with the biker (advancing carried ball progress!)."""
        messages: List[str] = []
        for skater in list(getattr(biker, 'towing', [])):
            origin = self.board.find_square_of_figure(skater)
            if self.board.move_figure(skater, destination):
                skater.has_moved = True
                messages.append(f"{skater.name} towed to {destination}.")
                if skater.has_ball and origin is not None:
                    messages.extend(self._update_ball_carrier_progress(skater, origin, destination))
                    # Detach towed carrier once ball is activated on approach to goal so they can climb & shoot!
                    goal_sec = self.goal_sector_for_team(skater.team)
                    if (
                        self.ball.is_activated
                        and self.ball.activation_team == skater.team
                        and self.board.sector_distance(destination.sector_index, goal_sec) <= 3
                    ):
                        messages.extend(self._detach_tow_bar(skater))
            else:
                messages.extend(self._detach_tow_bar(skater))
                messages.append(f"{skater.name} detached — no space at destination.")
        return messages

    def _process_post_move_tow_grabs(self, biker: Any, destination: Square) -> List[str]:
        """E11/E14: Skaters at destination can grab bar after bike arrives (if they didn't just release)."""
        messages: List[str] = []
        if len(getattr(biker, 'towing', [])) >= 3:
            return messages
        team = getattr(biker, 'team', None)
        candidates = []
        for fig in destination.figures_in_square():
            if fig is biker:
                continue
            if getattr(fig, 'team', None) != team:
                continue
            if not getattr(fig, 'is_skater', False):
                continue
            if getattr(fig, 'is_towed', False):
                continue
            if getattr(fig, 'released_tow_bar_this_turn', False):
                continue
            if not fig.is_standing:
                continue
            candidates.append(fig)

        if not candidates:
            return messages

        chosen = None
        if self.human_tow_bar_callback is not None and self.is_human_side(team):
            chosen = self.human_tow_bar_callback(biker, candidates)
        elif team is not None:
            chosen = self.controller_for(team).choose_tow_bar(self, biker, candidates)

        attach_list = chosen if chosen is not None else candidates
        for fig in attach_list:
            if fig not in candidates:
                continue
            messages.extend(self._attach_tow_bar(biker, fig))
            if len(biker.towing) >= 3:
                break
        return messages

    # -----------------------------------------------------------------------
    # E15: Biker obstacle entry
    # -----------------------------------------------------------------------

    def _check_biker_obstacle_entry(self, biker: Any, square: Square) -> List[str]:
        """E15: Biker obstacle check routes to cycle chart instead of generic fall."""
        messages: List[str] = []
        if not square.is_obstacle_square():
            return messages
        messages.extend(self._check_bike_crash(biker, square))
        return messages

    # -----------------------------------------------------------------------
    # E22-E26: Biker combat consequences
    # -----------------------------------------------------------------------

    def _apply_biker_combat_consequences(self, biker: Any, outcome: Any) -> List[str]:
        """E22-E26: Apply biker-specific combat aftermath."""
        messages: List[str] = []
        if not getattr(biker, 'is_biker', False):
            return messages
        # E25: if biker in man-to-man, auto-roll cycle chart at -1
        messages.extend(self._check_biker_combat_legality(biker))
        return messages

    def _resolve_opportunistic_fouls_phase(self) -> List[str]:
        """Rules B6/B7/B10, G55-G56: Unfought AI figures occasionally gamble on illegal fouls."""
        if self.current_initiative_sector is None:
            return []
        messages: List[str] = []
        fouled_targets: set[int] = set()
        for sector_index in self.board.get_initiative_order(self.current_initiative_sector):
            for square in self.board.squares_in_initiative_order(sector_index):
                local_figs = square.figures_in_square()
                if not local_figs:
                    continue
                contact_squares = [square] + [
                    adj for adj in self.board._counterclockwise_adjacent_squares(square)
                    if self.board.are_in_base_to_base_contact(square, adj)
                ]
                nearby_figs = [f for sq in contact_squares for f in sq.figures_in_square()]
                for attacker in list(local_figs):
                    if (
                        not attacker.is_on_field
                        or not attacker.can_fight
                        or getattr(attacker, 'has_ball', False)
                        or getattr(attacker, 'opted_out_of_combat', False)
                    ):
                        continue
                    is_human_atk = self._is_actively_human_combat(attacker.team)
                    if is_human_atk and not self.human_dirty_play:
                        continue
                    is_atk_biker = getattr(attacker, 'is_biker', False)
                    if is_atk_biker and getattr(attacker, 'feet_down', False):
                        continue
                    ctrl = self.controller_for(attacker.team)
                    foul_target = None
                    foul_type = ""
                    for opp in nearby_figs:
                        if opp.team == attacker.team or not opp.is_on_field or id(opp) in fouled_targets:
                            continue
                        if is_atk_biker:
                            # Rule B7: Biker clotheslining an opposing standing skater/catcher
                            if not getattr(opp, 'is_biker', False) and opp.is_standing:
                                if is_human_atk or ctrl.should_commit_foul(self, attacker, opp, "biker_attacks"):
                                    foul_target = opp
                                    foul_type = "biker_attacks"
                                    break
                        else:
                            if getattr(opp, 'is_biker', False) and opp.is_standing:
                                if is_human_atk or ctrl.should_commit_foul(self, attacker, opp, "skater_attacks_biker"):
                                    foul_target = opp
                                    foul_type = "skater_attacks_biker"
                                    break
                            elif getattr(opp, 'is_fallen', False):
                                if is_human_atk or ctrl.should_commit_foul(self, attacker, opp, "attack_fallen"):
                                    foul_target = opp
                                    foul_type = "attack_fallen"
                                    break
                    if foul_target is None:
                        continue
                    fouled_targets.add(id(foul_target))
                    target_sq = self.board.find_square_of_figure(foul_target) or square
                    attacker.has_fought = True
                    foul_target.has_fought = True
                    if self.endurance_enabled and not is_atk_biker:
                        attacker.endurance_used += 1
                        attacker.update_fatigue()
                    messages.append(
                        f"Dirty play! {attacker.name} commits {foul_type.replace('_', ' ')} on {foul_target.name}!"
                    )
                    outcome = resolve_brawl([attacker], [foul_target], board=self.board)
                    messages.extend(outcome.messages)
                    messages.extend(self._apply_outcome_injuries(outcome))
                    messages.extend(self._apply_combat_penalties(outcome))
                    messages.extend(self._handle_dropped_balls(square))
                    if target_sq is not square:
                        messages.extend(self._handle_dropped_balls(target_sq))
                    if getattr(foul_target, 'is_biker', False):
                        messages.extend(self._apply_biker_combat_consequences(foul_target, outcome))
                    if is_atk_biker:
                        messages.extend(self._apply_biker_combat_consequences(attacker, outcome))
        return messages

    # -----------------------------------------------------------------------
    # H4: 2-minute time-compression mode
    # -----------------------------------------------------------------------

    @property
    def minutes_per_turn(self) -> int:
        """Rule H4: Default 1 min/turn; optional 2-min mode."""
        return getattr(self, '_minutes_per_turn', 1)

    def set_time_compression(self, enabled: bool) -> None:
        """Enable/disable H4 2-minute-per-turn mode."""
        self._minutes_per_turn = 2 if enabled else 1

    def effective_penalty_minutes(self, base_minutes: int) -> int:
        """H4: In 2-min mode, 3-minute penalties round up to 4."""
        if self.minutes_per_turn == 2 and base_minutes == 3:
            return COMPRESSED_PENALTY_MINUTES
        return base_minutes

    @property
    def real_time_limit(self) -> int:
        """H5: 3-hour real-time limit for a full match (in minutes)."""
        return REAL_TIME_LIMIT_HOURS * 60

    # -------------------------------------------------------------------
    # F16-F18: Pack detection and movement
    # -------------------------------------------------------------------

    def _detect_packs(self, initiative_sector: int) -> List[List[Any]]:
        """F16: Detect groups of 2-4 figures moving together.

        Figures must be same team, same ring, bases touching (adjacent sectors
        or same sector), all standing and ready to move.
        """
        unmoved = [
            f for f in self.board.figures_in_initiative_order(initiative_sector)
            if f.is_on_field and not f.is_out_of_play and not f.has_moved
            and f.is_standing and not getattr(f, 'is_towed', False)
        ]
        used: set = set()
        packs: List[List[Any]] = []
        for fig in unmoved:
            if id(fig) in used:
                continue
            fig_sq = self.board.find_square_of_figure(fig)
            if fig_sq is None:
                continue
            group = [fig]
            used.add(id(fig))
            for other in unmoved:
                if id(other) in used:
                    continue
                if getattr(other, 'team', None) != getattr(fig, 'team', None):
                    continue
                other_sq = self.board.find_square_of_figure(other)
                if other_sq is None:
                    continue
                if other_sq.ring != fig_sq.ring:
                    continue
                # Check adjacency to any member already in the group
                for member in group:
                    m_sq = self.board.find_square_of_figure(member)
                    if m_sq and self.board.are_in_base_to_base_contact(m_sq, other_sq):
                        group.append(other)
                        used.add(id(other))
                        break
                if len(group) >= 4:
                    break
            if len(group) >= 2:
                packs.append(group)
        return packs

    def _move_pack(self, pack: List[Any]) -> List[str]:
        """F17-F18: Move pack as a unit at slowest member's speed."""
        messages: List[str] = []
        if not pack:
            return messages
        # F18: bike-tow packs move at cycle speed
        has_biker = any(getattr(f, 'is_biker', False) for f in pack)
        if has_biker:
            slowest_speed = max(f.speed for f in pack if getattr(f, 'is_biker', False))
        else:
            slowest_speed = min(f.speed for f in pack)
        leader = pack[0]
        leader_sq = self.board.find_square_of_figure(leader)
        if leader_sq is None:
            return messages
        dest = self.choose_movement_destination(leader, leader_sq)
        if dest is None:
            return messages
        names = ", ".join(getattr(f, 'name', '?') for f in pack)
        messages.append(f"Pack ({names}) moves together at speed {slowest_speed}.")
        for fig in pack:
            fig_sq = self.board.find_square_of_figure(fig)
            if fig_sq is None:
                continue
            if self.board.move_figure(fig, dest):
                fig.has_moved = True
                # F17: obstacle skill check for each pack member
                if dest.is_obstacle_square():
                    messages.extend(self._check_obstacle_entry(fig, dest))
        return messages

    # -------------------------------------------------------------------
    # F22: Classify obstacle type
    # -------------------------------------------------------------------

    @staticmethod
    def _classify_obstacle(square: Square) -> Optional[str]:
        """F22: Return the type of obstacle in a square, or None.

        Possible return values:
        - ``'fire'`` — square is on fire
        - ``'fallen_bike'`` — downed motorcycle on the track
        - ``'sprawled_figure'`` — dead, unconscious or injured figure
        - ``'generic'`` — unspecified obstacle marker
        - ``None`` — no obstacle present
        """
        if square.is_on_fire:
            return 'fire'
        for fig in square.figures_in_square():
            status = getattr(fig, 'status', None)
            if getattr(fig, 'is_biker', False) and (
                    getattr(fig, 'feet_down', False)
                    or getattr(fig, 'cycle_damaged', False)):
                return 'fallen_bike'
            if status in (FigureStatus.DEAD, FigureStatus.UNCONSCIOUS):
                return 'sprawled_figure'
            if (status in (FigureStatus.INJURED, FigureStatus.BADLY_SHAKEN)
                    and not getattr(fig, 'needs_stand_up', False)):
                return 'sprawled_figure'
        if square.has_obstacle:
            return 'generic'
        return None

    # -------------------------------------------------------------------
    # F25: Optional random obstacle slot (stub — not activated by default)
    # -------------------------------------------------------------------

    def _maybe_add_random_obstacle(self) -> List[str]:
        """F25: Optionally place a random obstacle. Disabled by default."""
        if not getattr(self, '_random_obstacles_enabled', False):
            return []
        sector = rng.random.randint(0, 11)
        ring = rng.random.choice([Ring.LOWER, Ring.MIDDLE, Ring.UPPER])
        sq = self.board.get_square(sector, ring, 0)
        sq.has_obstacle = True
        sq.obstacle_type = 'random'
        return [f"Random obstacle placed in sector {sector}, {ring.name.lower()} ring."]

    # -------------------------------------------------------------------
    # G42: Swoop vs man-to-man pair
    # -------------------------------------------------------------------

    def _resolve_swoop_vs_m2m_pair(
        self, swooper: Any, targets: List[Any], square: Square
    ) -> List[str]:
        """G42: When a swoop targets a square with a man-to-man pair,
        both figures are attacked. Risk of injuring own teammate."""
        messages: List[str] = []
        for target in targets:
            valid, reason = validate_swoop(swooper, target, board=self.board)
            if not valid:
                continue
            outcome = resolve_swoop(swooper, target, board=self.board)
            swooper.swooped_this_turn = True
            swooper.has_fought = True
            target.has_fought = True
            messages.extend(outcome.messages)
            messages.extend(self._apply_outcome_injuries(outcome))
            messages.extend(self._apply_combat_penalties(outcome))
            # G42: warn if target is a teammate (friendly fire)
            if getattr(target, 'team', None) == getattr(swooper, 'team', None):
                messages.append(
                    f"WARNING: {swooper.name} swooped own teammate {target.name}!")
        messages.extend(self._handle_dropped_balls(square))
        return messages

    # -------------------------------------------------------------------
    # Wired rule helpers (G16-G36, E6-E7, B5, H1)
    # -------------------------------------------------------------------

    def _select_biker_speed(self, biker: Any, current_square: Square) -> None:
        """Rules E6-E7: Choose biker speed (<=6 allows 90° ring change to reach teammates)."""
        next_sec = self.board.next_sector(current_square.sector_index)
        teammates_same_ring = any(
            f.team == biker.team and f.is_skater and f.is_standing and not f.is_towed
            for sq in self.board.get_sector(current_square.sector_index).squares_in_ring(current_square.ring)
            for f in sq.figures_in_square()
        )
        if teammates_same_ring:
            biker.chosen_speed = None  # full speed straight ahead
            return
        for ring in (Ring.LOWER, Ring.MIDDLE, Ring.UPPER):
            if abs(ring.value - current_square.ring.value) != 1:
                continue
            has_teammate = any(
                f.team == biker.team and f.is_skater and f.is_standing and not f.is_towed
                for sq in self.board.get_sector(next_sec).squares_in_ring(ring)
                for f in sq.figures_in_square()
            )
            if has_teammate:
                biker.chosen_speed = BIKE_MAX_TURN_SPEED
                return
        biker.chosen_speed = None

    def _process_man_to_man_drift(self) -> List[str]:
        """Rules G21-G23: Locked man-to-man pairs drift 3 -> 2 -> 1 -> 0 squares forward."""
        messages: List[str] = []
        processed: set = set()
        if self.current_initiative_sector is None:
            return messages
        for figure in list(self.board.figures_in_initiative_order(self.current_initiative_sector)):
            if id(figure) in processed or figure.status != FigureStatus.MAN_TO_MAN:
                continue
            partner = figure.man_to_man_partner
            if (
                partner is None
                or not partner.is_on_field
                or not figure.is_on_field
                or not partner.is_standing
                or not figure.is_standing
                or partner.status != FigureStatus.MAN_TO_MAN
            ):
                if partner is not None:
                    partner.end_man_to_man()
                figure.end_man_to_man()
                continue
            processed.add(id(figure))
            processed.add(id(partner))
            sq = self.board.find_square_of_figure(figure)
            if sq is None or sq.ring == Ring.CANNON:
                figure.has_moved = True
                partner.has_moved = True
                continue
            drift = max(0, getattr(figure, 'man_to_man_drift', 0))
            cur_sq = sq
            for _ in range(drift):
                nxt = self.board.step_square_forward(cur_sq, 1)
                if (nxt.capacity - nxt.occupied_slots) < (figure.slots_required + partner.slots_required):
                    break
                self.board.move_figure(figure, nxt)
                self.board.move_figure(partner, nxt)
                cur_sq = nxt
                if cur_sq.is_obstacle_square():
                    for grappler in (figure, partner):
                        chk = dice.skill_check(grappler.skill, -2)
                        if not chk.success:
                            grappler.fall()
                            messages.append(
                                f"{grappler.name} trips on obstacle while grappling ({chk.roll} vs {chk.target})!"
                            )
                            if grappler.has_ball:
                                messages.extend(self._drop_ball_from_carrier(grappler))
                    if figure.is_fallen or partner.is_fallen:
                        figure.end_man_to_man()
                        partner.end_man_to_man()
                        break
            if cur_sq is not sq:
                messages.append(f"{figure.name} & {partner.name} grapple-drift to {cur_sq}.")
                for grappler in (figure, partner):
                    if grappler.has_ball:
                        messages.extend(self._update_ball_carrier_progress(grappler, sq, cur_sq))
            figure.has_moved = True
            partner.has_moved = True
        return messages

    def _resolve_man_to_man_phase(self) -> List[str]:
        """Rules G21-G26: Resolve ongoing man-to-man fights; break off when one falls."""
        messages: List[str] = []
        if self.current_initiative_sector is None:
            return messages
        processed: set = set()
        for figure in list(self.board.figures_in_initiative_order(self.current_initiative_sector)):
            if id(figure) in processed or figure.status != FigureStatus.MAN_TO_MAN or figure.has_fought:
                continue
            partner = figure.man_to_man_partner
            if partner is None or partner.has_fought or not partner.is_on_field or not figure.is_on_field:
                figure.end_man_to_man()
                continue
            processed.add(id(figure))
            processed.add(id(partner))
            sq = self.board.find_square_of_figure(figure)
            outcome = resolve_man_to_man(figure, partner, board=self.board)
            figure.has_fought = True
            partner.has_fought = True
            if self.endurance_enabled:
                for grappler in (figure, partner):
                    if not grappler.is_biker:
                        grappler.endurance_used += 1
                        grappler.update_fatigue()
            messages.extend(outcome.messages)
            messages.extend(self._apply_outcome_injuries(outcome))
            messages.extend(self._apply_combat_penalties(outcome))
            if sq is not None:
                messages.extend(self._handle_dropped_balls(sq))
            if figure.is_fallen or partner.is_fallen or not figure.is_on_field or not partner.is_on_field:
                figure.end_man_to_man()
                partner.end_man_to_man()
        return messages

    def _resolve_assaults_phase(self) -> List[str]:
        """Rules F20, G27-G36: Attackers adjacent to an enemy-controlled square assault it."""
        messages: List[str] = []
        if self.current_initiative_sector is None:
            return messages
        assaulted_targets: set = set()
        for sector_index in self.board.get_initiative_order(self.current_initiative_sector):
            for square in self.board.squares_in_initiative_order(sector_index):
                for atk_side in (TeamSide.HOME, TeamSide.VISITOR):
                    opp_side = self.opponent_side(atk_side)
                    attackers = [
                        f for f in self._fight_ready_figures(square, atk_side)
                        if not f.opted_out_of_combat and not f.is_biker
                    ]
                    if not attackers:
                        continue
                    if self._fight_ready_figures(square, opp_side):
                        continue
                    candidate_targets = [
                        adj for adj in self.board._counterclockwise_adjacent_squares(square)
                        if id(adj) not in assaulted_targets
                        and adj.controlling_team() == opp_side
                        and self.board.are_in_base_to_base_contact(square, adj)
                    ]
                    if not candidate_targets:
                        continue
                    goal_sec = self.goal_sector_for_team(atk_side)
                    carrier_here = any(f.has_ball for f in attackers)
                    target_sq = next(
                        (
                            t for t in candidate_targets
                            if carrier_here or t.sector_index == goal_sec or len(attackers) >= 2
                        ),
                        None,
                    )
                    if target_sq is None:
                        continue
                    defenders = [
                        f for f in self._fight_ready_figures(target_sq, opp_side)
                        if not f.is_biker
                    ]
                    if not defenders:
                        continue

                    assaulted_targets.add(id(target_sq))
                    self._bump_stat(f"assaults_{atk_side.value}")
                    for bf in attackers[:4]:
                        if (
                            getattr(bf, 'has_ball', False)
                            and not self._is_actively_human_combat(bf.team)
                            and self.controller_for(bf.team).should_commit_foul(
                                self, bf, defenders[0], "ball_as_weapon"
                            )
                        ):
                            bf.use_ball_as_weapon = True
                    outcome = resolve_assault(attackers, defenders, board=self.board)
                    for participant in attackers[:4] + defenders[:4]:
                        participant.has_fought = True
                        if self.endurance_enabled and not participant.is_biker:
                            participant.endurance_used += 1
                            participant.update_fatigue()
                    messages.extend(outcome.messages)
                    messages.extend(self._apply_outcome_injuries(outcome))
                    messages.extend(self._apply_combat_penalties(outcome))
                    messages.extend(self._handle_dropped_balls(square))
                    messages.extend(self._handle_dropped_balls(target_sq))
                    messages.extend(self._apply_combat_ball_retention(attackers[:4], defenders[:4], outcome, target_sq))

                    if (
                        outcome.winner_side == 'attacker'
                        and outcome.assault_result != AssaultResult.FAILS
                    ):
                        for f in attackers[:4]:
                            if f.has_ball:
                                f.assaulted_controlled_square_this_turn = True
                        messages.extend(
                            self._apply_assault_positions(attackers[:4], defenders[:4], square, target_sq, outcome)
                        )
        return messages

    def _apply_assault_positions(
        self,
        attackers: List[Any],
        defenders: List[Any],
        atk_sq: Square,
        target_sq: Square,
        outcome: Any,
    ) -> List[str]:
        """Rules G31-G36: Push losers / advance winners into assaulted square."""
        messages: List[str] = []
        standing_atk = [f for f in attackers if f.is_standing and f.is_on_field]
        res = outcome.assault_result

        if res == AssaultResult.MARGINAL:
            if standing_atk and target_sq.has_space_for(standing_atk[0].figure_type):
                mover = standing_atk[0]
                if self.board.move_figure(mover, target_sq):
                    messages.append(f"{mover.name} pushes into {target_sq}.")
                    if mover.has_ball:
                        messages.extend(self._update_ball_carrier_progress(mover, atk_sq, target_sq))
            return messages

        if res in (AssaultResult.BREAKTHROUGH_BLOCK, AssaultResult.CRUSH):
            if target_sq.is_goal and target_sq.goal_side is not None:
                direction = self._goal_push_direction(target_sq.sector_index)
                push_sq = (
                    self.board.step_square_forward(target_sq, 1)
                    if direction == 'left'
                    else self.board.step_square_backward(target_sq, 1)
                )
                messages.append(f"Goal sector push direction: {direction}.")
            else:
                push_sq = self.board.step_square_backward(target_sq, 1)
            if push_sq.controlling_team() != attackers[0].team:
                for loser in list(defenders):
                    if loser.is_on_field and push_sq.has_space_for(loser.figure_type):
                        self.board.move_figure(loser, push_sq)

        limit = 2 if res == AssaultResult.DECISIVE else len(standing_atk)
        moved_in = 0
        for mover in standing_atk:
            if moved_in >= limit:
                break
            if not target_sq.has_space_for(mover.figure_type):
                fallback = self.board.step_square_backward(target_sq, 1)
                for loser in list(defenders):
                    if loser.is_on_field and fallback.has_space_for(loser.figure_type):
                        self.board.move_figure(loser, fallback)
                        break
            if target_sq.has_space_for(mover.figure_type) and self.board.move_figure(mover, target_sq):
                moved_in += 1
                if mover.has_ball:
                    messages.extend(self._update_ball_carrier_progress(mover, atk_sq, target_sq))
        if moved_in:
            messages.append(f"{moved_in} attacker(s) take over {target_sq}.")
        return messages

    def _apply_brawl_aftermath(
        self,
        attackers: List[Any],
        defenders: List[Any],
        square: Square,
        outcome: Any,
    ) -> List[str]:
        """Rules G16-G20 + Combat Table * footnote (ball retention & steal)."""
        messages: List[str] = []
        messages.extend(self._apply_combat_ball_retention(attackers, defenders, outcome, square))

        if outcome.winner_side == 'tie':
            return messages
        winners = attackers if outcome.winner_side == 'attacker' else defenders
        losers = defenders if outcome.winner_side == 'attacker' else attackers
        standing_winners = [f for f in winners if f.is_standing and f.is_on_field]
        standing_losers = [f for f in losers if f.is_standing and f.is_on_field]

        if outcome.brawl_result == CombatResult.MARGINAL and standing_winners and standing_losers:
            w_side = standing_winners[0].team
            if self.interactive_mode and self.tactical_prompts and self.is_human_side(w_side):
                self._decision_seq += 1
                self.pending_decision = {
                    "id": self._decision_seq,
                    "type": "escalate_m2m",
                    "team": w_side.value,
                    "winner": standing_winners[0].name,
                    "loser": standing_losers[0].name,
                    "winners": [w.name for w in standing_winners],
                    "losers": [l.name for l in standing_losers],
                }
                return messages
            if self.human_escalate_callback is not None and self.is_human_side(w_side):
                escalate = bool(self.human_escalate_callback(standing_winners[0], standing_losers[0]))
            else:
                escalate = self.controller_for(w_side).choose_escalate(self, standing_winners[0], standing_losers[0])
            if escalate:
                for w, l in zip(standing_winners, standing_losers):
                    w.start_man_to_man(l)
                    l.start_man_to_man(w)
                    messages.append(f"{w.name} escalates to man-to-man with {l.name}!")

        elif outcome.brawl_result == CombatResult.BREAKAWAY and square.ring != Ring.CANNON:
            loser_team = losers[0].team
            winner_team = winners[0].team
            if not square.is_controlled_by(loser_team):
                back_sq = self.board.step_square_backward(square, 1)
                fwd_sq = self.board.step_square_forward(square, 1)
                if back_sq.controlling_team() != winner_team:
                    for l_fig in list(losers):
                        if l_fig.is_on_field and back_sq.has_space_for(l_fig.figure_type):
                            self.board.move_figure(l_fig, back_sq)
                if fwd_sq.controlling_team() != loser_team:
                    for w_fig in standing_winners:
                        if fwd_sq.has_space_for(w_fig.figure_type) and self.board.move_figure(w_fig, fwd_sq):
                            if w_fig.has_ball:
                                messages.extend(self._update_ball_carrier_progress(w_fig, square, fwd_sq))
        return messages

    def _apply_combat_ball_retention(
        self,
        attackers: List[Any],
        defenders: List[Any],
        outcome: Any,
        square: Square,
    ) -> List[str]:
        """Combat Table * footnote + Rule A12: At diff >= 6, active participants holding
        the ball must roll skill to keep it (losers auto-drop at 15+); winners may steal."""
        messages: List[str] = []
        diff = abs(outcome.difference)
        if diff < 6:
            return messages
        losers = defenders if outcome.winner_side == 'attacker' else attackers
        winners = attackers if outcome.winner_side == 'attacker' else defenders
        for participant in attackers + defenders:
            if not participant.has_ball or not participant.is_standing:
                continue
            if diff >= 15 and participant in losers:
                messages.append(f"{participant.name} loses grip on the ball in the crush!")
                messages.extend(self._drop_ball_from_carrier(participant))
            else:
                hold = dice.skill_check(participant.skill)
                if not hold.success:
                    messages.append(
                        f"{participant.name} fumbles the ball in combat ({hold.roll} vs {hold.target})!"
                    )
                    messages.extend(self._drop_ball_from_carrier(participant))
            if self.ball.carrier is None and self.ball.state == BallState.ON_TRACK:
                for w_fig in winners:
                    if w_fig.is_standing and w_fig.can_act and not w_fig.is_biker:
                        messages.extend(self._try_loose_ball_pickup(w_fig, square))
                        if self.ball.carrier is not None:
                            break
        return messages

    def _enforce_stopped_figures_limit(self) -> List[str]:
        """Rule B5: Max 2 stopped figures per team (exception: activated goal defensive screen)."""
        messages: List[str] = []
        for team in self.teams:
            candidates = list(team.figures_on_field())
            if self.ball.is_activated and self.ball.activation_team is not None and team.side != self.ball.activation_team:
                defended_goal = self.goal_sector_for_team(self.ball.activation_team)
                candidates = [
                    f for f in candidates
                    if f.sector_index != defended_goal or f.is_biker
                ]
            excess = self.penalties.check_stopped_figures(candidates)
            for offender in excess:
                event = self.penalties.check_infraction(
                    offender,
                    "extra_stopped_figure",
                    ball_sector=self.ball.sector_index,
                )
                if event.detected:
                    messages.append(self._enforce_penalty(event))
                else:
                    messages.append(event.message)
        return messages

    def _run_stretcher_bearers(self) -> List[str]:
        """Rule H1: Optional stretcher bearers clear sprawled/injured figures on lower/middle rings."""
        messages: List[str] = []
        if not hasattr(self, '_stretcher_bearers'):
            self._stretcher_bearers = {
                TeamSide.HOME: StretcherBearer(team=TeamSide.HOME, name="Home Stretcher Bearers"),
                TeamSide.VISITOR: StretcherBearer(team=TeamSide.VISITOR, name="Visitor Stretcher Bearers"),
            }
        for side, bearer in self._stretcher_bearers.items():
            bearer.reset_turn()
            team = self.team_for_side(side)
            sprawled = [
                f for f in team.figures_on_field()
                if f.ring in (Ring.FLOOR, Ring.LOWER, Ring.MIDDLE)
                and f.status in (FigureStatus.INJURED, FigureStatus.BADLY_SHAKEN)
                and (f.rest_time > 0 or f.shaken_time > 0)
                and not self._is_figure_busy(f)
            ]
            if sprawled:
                patient = sprawled[0]
                bearer.has_moved = True
                patient.is_on_field = False
                self._remove_from_board(patient)
                messages.append(f"{bearer.name} evacuate {patient.name} to the infield.")
        return messages
