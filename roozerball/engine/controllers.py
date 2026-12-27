"""Pluggable team controllers and configurable AI for Roozerball (v0.3+).

Separates decision-making (Easy / Normal / Hard AI, Aggressive / Balanced /
Defensive tactical profiles, human callbacks, hot-seat, and remote IPC) from
the core rules state machine in :mod:`roozerball.engine.game`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Tuple, TYPE_CHECKING

from roozerball.engine import rng
from roozerball.engine.constants import (
    BallState,
    FigureStatus,
    Ring,
    TeamSide,
)

if TYPE_CHECKING:
    from roozerball.engine.board import Square
    from roozerball.engine.game import Game


DIFFICULTIES = ("easy", "normal", "hard")
PROFILES = ("balanced", "aggressive", "defensive")


class Controller:
    """Decision interface for one team side."""

    is_human: bool = False

    def choose_movement(
        self,
        game: "Game",
        figure: Any,
        current_square: "Square",
        options: List[Tuple["Square", int]],
    ) -> Optional["Square"]:
        raise NotImplementedError

    def choose_combat_target(
        self,
        game: "Game",
        attacker: Any,
        opponents: List[Any],
    ) -> Optional[Any]:
        return None

    def choose_escalate(
        self,
        game: "Game",
        winner: Any,
        loser: Any,
    ) -> bool:
        return False

    def choose_tow_bar(
        self,
        game: "Game",
        biker: Any,
        candidates: List[Any],
    ) -> Optional[List[Any]]:
        return None

    def choose_scoring(
        self,
        game: "Game",
        shooter: Any,
        square: "Square",
        modifiers: List[Tuple[str, int]],
    ) -> bool:
        return True

    def should_commit_foul(
        self,
        game: "Game",
        attacker: Any,
        target: Any,
        foul_type: str,
    ) -> bool:
        return False

    def choose_packs(
        self,
        game: "Game",
        candidate_packs: List[List[Any]],
    ) -> Optional[List[int]]:
        return None


@dataclass
class AIController(Controller):
    """Tactical computer coach with configurable difficulty and personality."""

    difficulty: str = "normal"   # "easy" | "normal" | "hard"
    profile: str = "balanced"    # "balanced" | "aggressive" | "defensive"
    is_human: bool = False

    def __post_init__(self) -> None:
        self.difficulty = self.difficulty.lower()
        self.profile = self.profile.lower()
        if self.difficulty not in DIFFICULTIES:
            raise ValueError(f"Unknown difficulty {self.difficulty!r}; expected one of {DIFFICULTIES}")
        if self.profile not in PROFILES:
            raise ValueError(f"Unknown profile {self.profile!r}; expected one of {PROFILES}")

    @classmethod
    def from_spec(cls, spec: str) -> "AIController":
        """Parse ``'hard'`` or ``'hard:aggressive'`` into an :class:`AIController`."""
        parts = [p.strip().lower() for p in spec.split(":", 1)]
        diff = parts[0] if parts[0] else "normal"
        prof = parts[1] if len(parts) > 1 and parts[1] else "balanced"
        return cls(difficulty=diff, profile=prof)

    # ------------------------------------------------------------------
    # Movement
    # ------------------------------------------------------------------

    def choose_movement(
        self,
        game: "Game",
        figure: Any,
        current_square: "Square",
        options: List[Tuple["Square", int]],
    ) -> Optional["Square"]:
        reachable = [sq for sq, _ in options]
        if not reachable:
            return None

        # A11: Forced goal-tending chase overrides everything
        if getattr(figure, "must_chase_lap", False):
            chase_opts = [sq for sq in reachable if sq.sector_index != current_square.sector_index]
            if chase_opts:
                return max(
                    chase_opts,
                    key=lambda sq: game.board.sector_distance(current_square.sector_index, sq.sector_index),
                )

        # Easy AI occasionally makes a noisy/unfocused move (never when holding the ball at goal)
        if self.difficulty == "easy" and not figure.has_ball and rng.random.random() < 0.35:
            moving = [sq for sq in reachable if sq.sector_index != current_square.sector_index] or reachable
            return rng.random.choice(moving)

        if figure.has_ball:
            return self._choose_ball_carrier_move(game, figure, current_square, reachable)

        # Catcher (or D30 emergency skater-catcher) intercepting an unfielded ball
        team = game.team_for_side(figure.team)
        can_field = figure.can_field_ball or (
            figure.is_skater and team.can_field_with_regular_skater()
        )
        if (
            game.ball.carrier is None
            and game.ball.state in (BallState.IN_CANNON, BallState.ON_TRACK)
            and can_field
        ):
            return self._choose_ball_intercept_move(game, figure, current_square, reachable)

        # Loose dropped ball on track: nearby non-bikers race to recover/steal it
        if (
            game.ball.carrier is None
            and game.ball.state == BallState.ON_TRACK
            and not getattr(figure, "is_biker", False)
            and self.difficulty != "easy"
        ):
            gap = game._sector_gap(current_square.sector_index, game.ball.sector_index)
            if gap <= 4:
                return min(
                    reachable,
                    key=lambda sq: (
                        game._sector_gap(sq.sector_index, game.ball.sector_index),
                        abs(sq.ring.value - game.ball.ring.value),
                    ),
                )

        # Skater helping teammate catcher carry/hand off the ball
        carrier = game.ball.carrier
        if (
            carrier is not None
            and getattr(carrier, "team", None) == figure.team
            and getattr(carrier, "is_catcher", False)
            and getattr(figure, "is_skater", False)
        ):
            carrier_sq = game.board.find_square_of_figure(carrier)
            if carrier_sq is not None:
                return max(
                    reachable,
                    key=lambda sq: (
                        game.board.are_in_base_to_base_contact(sq, carrier_sq),
                        -game._sector_gap(sq.sector_index, game.board.next_sector(carrier_sq.sector_index)),
                        sq.ring in (Ring.MIDDLE, Ring.LOWER),
                    ),
                )

        # Hard / Defensive AI: Goal screening when opponent has an activated ball
        opp_side = game.opponent_side(figure.team)
        if (
            self.difficulty == "hard" or self.profile == "defensive"
        ) and not getattr(figure, "is_biker", False):
            if game.ball.is_activated and game.ball.activation_team == opp_side:
                defended_goal = game.goal_sector_for_team(opp_side)
                screeners = sum(
                    1 for f in team.figures_on_field()
                    if f is not figure and f.sector_index == defended_goal and f.ring == Ring.UPPER
                )
                max_screen = 3 if self.profile == "defensive" else 2
                if screeners < max_screen and figure.combat >= 7:
                    if current_square.sector_index == defended_goal and current_square.ring == Ring.UPPER:
                        return None  # Hold screen on goal square!
                    return min(
                        reachable,
                        key=lambda sq: (
                            game.board.sector_distance(sq.sector_index, defended_goal),
                            sq.ring != Ring.UPPER,
                        ),
                    )

        # Swoop hunting (Normal / Hard, amplified for Aggressive profile)
        if (
            self.difficulty != "easy"
            and not getattr(figure, "is_biker", False)
            and current_square.ring.value >= Ring.MIDDLE.value
        ):
            allow_non_carrier_swoop = (self.profile != "defensive")
            best_sq = None
            best_key = (0, -99)
            for sq in reachable:
                score = self._swoop_opportunity_score(game, figure, current_square, sq, allow_non_carrier_swoop)
                if score > 0:
                    key = (score, game.board.sector_distance(current_square.sector_index, sq.sector_index))
                    if key > best_key:
                        best_key = key
                        best_sq = sq
            if best_sq is not None:
                return best_sq

        # Hard AI: Skaters link up with friendly bikers for high-speed tows;
        # Bikers position onto rings with unmoved skaters (especially the ball carrier).
        if self.difficulty == "hard":
            if getattr(figure, "is_biker", False):
                return self._choose_hard_biker_move(game, figure, current_square, reachable)
            tow_sq = self._choose_tow_linkup_move(game, figure, current_square, reachable)
            if tow_sq is not None:
                return tow_sq

        goal_sector = game.goal_sector_for_team(figure.team)
        # Prefer climbing to UPPER occasionally in Normal/Hard so swoops & downhill runs stay primed
        prefer_high = (self.profile == "aggressive" or self.difficulty == "hard")
        return max(
            reachable,
            key=lambda sq: (
                game.board.sector_distance(current_square.sector_index, sq.sector_index),
                sq.ring == Ring.UPPER if prefer_high else sq.ring in (Ring.MIDDLE, Ring.UPPER),
                -game.board.sector_distance(sq.sector_index, goal_sector),
            ),
        )

    def _choose_ball_carrier_move(
        self,
        game: "Game",
        figure: Any,
        current_square: "Square",
        reachable: List["Square"],
    ) -> "Square":
        goal_sector = game.goal_sector_for_team(figure.team)

        if getattr(figure, "is_catcher", False):
            skater_squares = [
                sq for sq in (
                    game.board.find_square_of_figure(f)
                    for f in game.team_for_side(figure.team).figures_on_field()
                    if f.is_skater and f.is_standing
                )
                if sq is not None
            ]
            moving_opts = [sq for sq in reachable if sq.sector_index != current_square.sector_index] or reachable
            return max(
                moving_opts,
                key=lambda sq: (
                    any(game.board.are_in_base_to_base_contact(sq, tsq) for tsq in skater_squares),
                    game.board.sector_distance(current_square.sector_index, sq.sector_index),
                    sq.ring == Ring.MIDDLE,
                ),
            )

        def _activates_on(sq: "Square") -> bool:
            if game.ball.is_activated and game.ball.activation_team == figure.team:
                return True
            steps = game.board.sector_distance(current_square.sector_index, sq.sector_index)
            return (game.ball.carried_sector_progress + steps) >= 12

        if not any(_activates_on(sq) for sq in reachable):
            moving_opts = [sq for sq in reachable if sq.sector_index != current_square.sector_index] or reachable
            if self.difficulty == "easy":
                # Easy AI doesn't exploit downhill rings during activation lap
                return max(
                    moving_opts,
                    key=lambda sq: (
                        sq.ring == current_square.ring,
                        game.board.sector_distance(current_square.sector_index, sq.sector_index),
                    ),
                )
            return max(
                moving_opts,
                key=lambda sq: (
                    game.board.sector_distance(current_square.sector_index, sq.sector_index),
                    -self._enemy_count(sq, figure.team) if self.difficulty == "hard" else 0,
                    sq.ring in (Ring.LOWER, Ring.MIDDLE),
                ),
            )

        def _is_legal_b2_move(sq: "Square") -> bool:
            if sq.sector_index != current_square.sector_index:
                return True
            if game.ball.stationary_goal_turns >= 2:
                return False
            return game._scoring_distance(sq, figure.team) is not None

        candidates = [sq for sq in reachable if _is_legal_b2_move(sq)] or reachable

        def _shot_quality(sq: "Square") -> int:
            dist = game._scoring_distance(sq, figure.team)
            return (3 - dist) if dist is not None else 0

        return max(
            candidates,
            key=lambda sq: (
                _activates_on(sq) and _shot_quality(sq) == 3,
                -self._enemy_count(sq, figure.team) if (self.difficulty == "hard" and _shot_quality(sq) > 0) else 0,
                _activates_on(sq) and _shot_quality(sq),
                _activates_on(sq),
                -game.board.sector_distance(sq.sector_index, goal_sector),
                sq.ring.value if game.board.sector_distance(sq.sector_index, goal_sector) <= 4 else (sq.ring == Ring.UPPER),
            ),
        )

    def _choose_ball_intercept_move(
        self,
        game: "Game",
        figure: Any,
        current_square: "Square",
        reachable: List["Square"],
    ) -> "Square":
        if self.difficulty == "easy":
            return min(
                reachable,
                key=lambda sq: game._sector_gap(sq.sector_index, game.ball.sector_index),
            )
        target_ring = Ring.UPPER if game.ball.ring == Ring.CANNON else game.ball.ring
        lead_sectors = min(4, max(1, game.ball.speed // 4))
        intercept_sector = (game.ball.sector_index - lead_sectors) % 12
        return min(
            reachable,
            key=lambda sq: (
                abs(sq.ring.value - target_ring.value),
                game._sector_gap(sq.sector_index, intercept_sector),
            ),
        )

    def _choose_hard_biker_move(
        self,
        game: "Game",
        biker: Any,
        current_square: "Square",
        reachable: List["Square"],
    ) -> "Square":
        goal_sector = game.goal_sector_for_team(biker.team)
        # If towing the ball carrier and ball is activated, deliver them right next to goal_sector!
        towing_carrier = any(getattr(t, "has_ball", False) for t in getattr(biker, "towing", []))
        if towing_carrier and game.ball.is_activated:
            approach_sector = game.board.prev_sector(goal_sector)
            return min(
                reachable,
                key=lambda sq: (
                    game._sector_gap(sq.sector_index, approach_sector),
                    sq.ring != Ring.MIDDLE,
                ),
            )
        # Otherwise maximize distance while landing where teammates can grab the tow bar
        team_squares = {
            id(sq)
            for sq in (
                game.board.find_square_of_figure(f)
                for f in game.team_for_side(biker.team).figures_on_field()
                if f.is_skater and f.is_standing and not f.is_towed
            )
            if sq is not None
        }
        return max(
            reachable,
            key=lambda sq: (
                id(sq) in team_squares,
                game.board.sector_distance(current_square.sector_index, sq.sector_index),
                sq.ring == Ring.MIDDLE,
            ),
        )

    def _choose_tow_linkup_move(
        self,
        game: "Game",
        skater: Any,
        current_square: "Square",
        reachable: List["Square"],
    ) -> Optional["Square"]:
        if getattr(skater, "released_tow_bar_this_turn", False):
            return None
        if (
            getattr(skater, "has_ball", False)
            and game.ball.is_activated
            and game.ball.activation_team == skater.team
            and game.board.sector_distance(
                current_square.sector_index, game.goal_sector_for_team(skater.team)
            ) <= 4
        ):
            return None
        # Rule E11: A skater can finish on/behind an ALREADY-MOVED bike to grab tow bar
        moved_biker_sqs = [
            game.board.find_square_of_figure(b)
            for b in game.team_for_side(skater.team).figures_on_field()
            if b.is_biker and b.has_moved and not b.feet_down and len(b.towing) < 2
        ]
        valid_biker_sqs = {id(sq): sq for sq in moved_biker_sqs if sq is not None}
        if not valid_biker_sqs:
            return None
        matches = [
            sq for sq in reachable
            if id(sq) in valid_biker_sqs
            and game.board.sector_distance(current_square.sector_index, sq.sector_index) >= 3
        ]
        if not matches:
            return None
        return max(
            matches,
            key=lambda sq: game.board.sector_distance(current_square.sector_index, sq.sector_index),
        )

    @staticmethod
    def _enemy_count(square: "Square", friendly_side: TeamSide) -> int:
        return sum(
            1 for f in square.figures_in_square()
            if f.team != friendly_side and f.is_standing
        )

    def _swoop_opportunity_score(
        self,
        game: "Game",
        figure: Any,
        current_square: "Square",
        candidate_sq: "Square",
        allow_non_carrier: bool,
    ) -> int:
        if candidate_sq.ring.value >= current_square.ring.value or candidate_sq.ring.value <= Ring.FLOOR.value:
            return 0
        lower_ring = Ring(candidate_sq.ring.value - 1)
        best = 0
        for tsq in game.board.get_sector(candidate_sq.sector_index).squares_in_ring(lower_ring):
            if not game.board.are_in_base_to_base_contact(candidate_sq, tsq):
                continue
            for opp in tsq.figures_in_square():
                if opp.team == figure.team or not opp.is_standing or opp.is_biker:
                    continue
                if opp.has_ball:
                    best = max(best, 10)
                elif allow_non_carrier:
                    margin = figure.combat + 2 - opp.combat
                    if self.profile == "aggressive" or margin >= (1 if self.difficulty == "hard" else 0):
                        best = max(best, 3 + max(0, margin))
        return best

    # ------------------------------------------------------------------
    # Combat, Escalation, Towing, Scoring
    # ------------------------------------------------------------------

    def choose_combat_target(
        self,
        game: "Game",
        attacker: Any,
        opponents: List[Any],
    ) -> Optional[Any]:
        if not opponents:
            return None
        if self.difficulty == "easy":
            return rng.random.choice(opponents)
        if self.difficulty == "hard":
            # Prioritise enemy ball carrier, then vulnerable / favorable win-margin targets
            return max(
                opponents,
                key=lambda opp: (
                    getattr(opp, "has_ball", False),
                    attacker.combat - getattr(opp, "combat", 6),
                    -getattr(opp, "skill", 7),
                ),
            )
        return max(
            opponents,
            key=lambda opp: (getattr(opp, "has_ball", False), getattr(opp, "combat", 0)),
        )

    def choose_escalate(
        self,
        game: "Game",
        winner: Any,
        loser: Any,
    ) -> bool:
        if self.difficulty == "easy":
            return False
        # Lock up the opposing ball carrier in man-to-man!
        if getattr(loser, "has_ball", False) and not getattr(winner, "has_ball", False):
            return True
        if self.profile == "aggressive" and not getattr(winner, "has_ball", False):
            return winner.combat > loser.combat
        return False

    def choose_tow_bar(
        self,
        game: "Game",
        biker: Any,
        candidates: List[Any],
    ) -> Optional[List[Any]]:
        if not candidates:
            return []
        goal_sec = game.goal_sector_for_team(biker.team)
        filtered = []
        for f in candidates:
            if getattr(f, "released_tow_bar_this_turn", False):
                continue
            # Don't trap an activated ball carrier on a middle-ring bike right in front of goal!
            if (
                getattr(f, "has_ball", False)
                and game.ball.is_activated
                and game.ball.activation_team == f.team
                and f.sector_index is not None
                and game.board.sector_distance(f.sector_index, goal_sec) <= 4
            ):
                continue
            filtered.append(f)
        if not filtered:
            return []
        if self.difficulty == "easy":
            return filtered[:1]
        # Prioritise towing the ball carrier (when far from goal / activating) and high-skill skaters
        ranked = sorted(
            filtered,
            key=lambda f: (getattr(f, "has_ball", False), f.skill, f.speed),
            reverse=True,
        )
        max_tow = 2 if self.difficulty == "hard" else 3
        return ranked[:max_tow]

    def choose_scoring(
        self,
        game: "Game",
        shooter: Any,
        square: "Square",
        modifiers: List[Tuple[str, int]],
    ) -> bool:
        if self.difficulty in ("easy", "normal"):
            return True
        # Hard AI checks target roll: if shot chance is tiny (e.g. prone -4 or distant/screened)
        # and there's time left in the period & laps/hold turns remaining, wait for a better look!
        target = shooter.skill + sum(val for _, val in modifiers)
        can_hold = (
            game.time_remaining > 2
            and game.ball.laps_since_activation < 2
            and game.ball.stationary_goal_turns < 1
        )
        if target <= 4 and can_hold and (shooter.is_fallen or square.ring != Ring.UPPER):
            return False
        return True

    def should_commit_foul(
        self,
        game: "Game",
        attacker: Any,
        target: Any,
        foul_type: str,
    ) -> bool:
        """Decide whether to gamble on an occasional illegal play (Rules B3, B6, B10, B14)."""
        team = game.team_for_side(attacker.team)
        # Don't risk leaving the team 3+ players short-handed
        if len(team.penalty_box) >= 2:
            return False
        # Avoid fouling out near ejection limit unless aggressive
        if (
            self.profile != "aggressive"
            and getattr(attacker, "penalty_count", 0) >= game.penalties.ejection_threshold - 1
        ):
            return False
        # Never risk an offense-side penalty in the goal sector when about to score (Rule B9 negates goals!)
        if (
            game.ball.is_activated
            and game.ball.activation_team == attacker.team
            and getattr(attacker, "sector_index", None) == game.goal_sector_for_team(attacker.team)
        ):
            return False

        if self.profile == "aggressive":
            prob = 0.08
        elif self.profile == "defensive":
            prob = 0.012
        else:
            prob = 0.032

        # Far side of track away from Tower Controller (Rule B14: -2 ref roll!)
        atk_sec = getattr(attacker, "sector_index", None)
        ball_sec = getattr(game.ball, "sector_index", None)
        if atk_sec is not None and ball_sec is not None and game._sector_gap(atk_sec, ball_sec) >= 5:
            prob += 0.035

        # High-value target: opposing ball carrier or biker towing skaters / carrier
        target_towing = getattr(target, "towing", [])
        if getattr(target, "has_ball", False) or any(getattr(t, "has_ball", False) for t in target_towing):
            prob += 0.075
        elif foul_type == "skater_attacks_biker" and target_towing:
            prob += 0.03

        return rng.random.random() < prob
