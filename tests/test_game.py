import unittest
from unittest.mock import patch

from roozerball.engine.ball import Ball
from roozerball.engine.constants import BallState, FigureStatus, Ring, TeamSide
from roozerball.engine.dice import CheckResult, InjuryResult, MissedShotResult
from roozerball.engine.game import Game


class GamePhaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.game = Game("Wombats", "Dropbears")

    def test_fallen_figure_attempts_to_stand_successfully(self) -> None:
        figure = self.game.home_team.active_figures[0]
        figure.status = FigureStatus.FALLEN
        self.game.current_initiative_sector = figure.sector_index

        with patch("roozerball.engine.game.dice.skill_check", return_value=CheckResult(True, 6, 7)):
            result = self.game.execute_movement_phase()

        self.assertIn("stands up", " ".join(result.messages))
        self.assertEqual(figure.status, FigureStatus.STANDING)
        self.assertTrue(figure.has_moved)

    def test_fallen_figure_failed_stand_applies_injury(self) -> None:
        figure = self.game.home_team.active_figures[0]
        figure.status = FigureStatus.FALLEN
        self.game.current_initiative_sector = figure.sector_index

        with patch("roozerball.engine.game.dice.skill_check", return_value=CheckResult(False, 11, 7)):
            with patch(
                "roozerball.engine.game.dice.roll_injury_dice",
                return_value=InjuryResult("shaken", 2, "body", "shaken result"),
            ):
                result = self.game.execute_movement_phase()

        self.assertIn("fails to stand", " ".join(result.messages))
        self.assertEqual(figure.status, FigureStatus.SHAKEN)
        self.assertEqual(figure.shaken_time, 2)
        self.assertTrue(figure.needs_stand_up)

    def test_fallen_figure_with_no_injury_failure_auto_stands_next_turn(self) -> None:
        figure = self.game.home_team.active_figures[0]
        figure.fall()
        self.game.current_initiative_sector = figure.sector_index

        with patch("roozerball.engine.game.dice.skill_check", return_value=CheckResult(False, 10, 7)):
            with patch(
                "roozerball.engine.game.dice.roll_injury_dice",
                return_value=InjuryResult("none", 0, None, "no injury"),
            ):
                first = self.game.execute_movement_phase()

        self.assertIn("will stand automatically next turn", " ".join(first.messages))
        self.assertTrue(figure.needs_stand_up)
        self.assertTrue(figure.auto_stand_next_turn)

        figure.has_moved = False
        second = self.game.execute_movement_phase()
        self.assertIn("automatically stands", " ".join(second.messages))
        self.assertFalse(figure.needs_stand_up)
        self.assertEqual(figure.status, FigureStatus.STANDING)

    def test_shaken_prone_figure_continues_standing_attempts(self) -> None:
        figure = self.game.home_team.active_figures[0]
        figure.status = FigureStatus.SHAKEN
        figure.shaken_time = 2
        figure.needs_stand_up = True
        self.game.current_initiative_sector = figure.sector_index

        # First stand attempt fails, second attempt (next turn) succeeds.
        with patch("roozerball.engine.game.dice.skill_check", side_effect=[CheckResult(False, 9, 6), CheckResult(True, 4, 6)]):
            with patch(
                "roozerball.engine.game.dice.roll_injury_dice",
                return_value=InjuryResult("none", 0, None, "no injury"),
            ):
                first = self.game.execute_movement_phase()
                figure.has_moved = False
                second = self.game.execute_movement_phase()

        self.assertIn("fails to stand", " ".join(first.messages))
        self.assertIn("stands", " ".join(second.messages))
        self.assertFalse(figure.needs_stand_up)

    def test_ball_path_avoidance_success_and_failure(self) -> None:
        figure = self.game.home_team.active_figures[0]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(figure, 0, Ring.MIDDLE, 0)
        path = [{"sector": 0, "ring": Ring.MIDDLE, "position": 0}]

        with patch("roozerball.engine.game.dice.skill_check", return_value=CheckResult(True, 5, 7)):
            messages = self.game._resolve_ball_path(path)
        self.assertIn("avoids the ball", " ".join(messages))
        self.assertEqual(figure.status, FigureStatus.STANDING)

        figure.status = FigureStatus.STANDING
        with patch("roozerball.engine.game.dice.skill_check", return_value=CheckResult(False, 11, 7)):
            messages = self.game._resolve_ball_path(path)
        self.assertIn("falls", " ".join(messages))
        self.assertEqual(figure.status, FigureStatus.FALLEN)

    def test_three_lap_limit_sets_dead_ball(self) -> None:
        figure = self.game.home_team.active_figures[0]
        origin = self.game.board.get_square(0, Ring.MIDDLE, 0)
        destination = self.game.board.get_square(1, Ring.MIDDLE, 0)
        self.game.board.place_figure(figure, 0, Ring.MIDDLE, 0)

        figure.pick_up_ball()
        self.game.ball = Ball(
            state=BallState.FIELDED,
            carrier=figure,
            ring=Ring.MIDDLE,
            sector_index=origin.sector_index,
            position=origin.position,
            is_activated=True,
            laps_since_activation=2,
            carried_sector_progress=11,
        )

        messages = self.game._update_ball_carrier_progress(figure, origin, destination)

        self.assertIn("Three-lap limit reached", " ".join(messages))
        self.assertEqual(self.game.ball.state, BallState.DEAD)
        self.assertFalse(self.game.field_reset_pending)

    def test_ball_carrier_must_enter_new_sector_or_ball_goes_dead(self) -> None:
        figure = self.game.home_team.active_figures[0]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(figure, 0, Ring.MIDDLE, 0)
        self.game.ball.state = BallState.FIELDED
        self.game.ball.carrier = figure
        figure.pick_up_ball()
        self.game.current_initiative_sector = figure.sector_index

        with patch.object(self.game, "choose_movement_destination", return_value=self.game.board.get_square(0, Ring.UPPER, 0)):
            result = self.game.execute_movement_phase()

        self.assertIn("failed to move into a new sector", " ".join(result.messages))
        self.assertEqual(self.game.ball.state, BallState.DEAD)

    def test_ball_carrier_can_hold_goal_sector_for_up_to_two_turns(self) -> None:
        figure = self.game.home_team.active_figures[0]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(figure, self.game.board.visitor_goal_sector, Ring.UPPER, 0)
        self.game.ball.state = BallState.FIELDED
        self.game.ball.carrier = figure
        figure.pick_up_ball()
        self.game.current_initiative_sector = figure.sector_index

        goal_square = self.game.board.get_square(self.game.board.visitor_goal_sector, Ring.UPPER, 0)
        with patch.object(self.game, "choose_movement_destination", return_value=goal_square):
            first = self.game.execute_movement_phase()
        self.assertIn("holds in the goal sector", " ".join(first.messages))
        self.assertEqual(self.game.ball.state, BallState.FIELDED)

        figure.has_moved = False
        with patch.object(self.game, "choose_movement_destination", return_value=goal_square):
            second = self.game.execute_movement_phase()
        self.assertIn("holds in the goal sector", " ".join(second.messages))
        self.assertEqual(self.game.ball.state, BallState.FIELDED)

        figure.has_moved = False
        with patch.object(self.game, "choose_movement_destination", return_value=goal_square):
            third = self.game.execute_movement_phase()
        self.assertIn("failed to move into a new sector", " ".join(third.messages))
        self.assertEqual(self.game.ball.state, BallState.DEAD)

    def test_dead_ball_from_ball_phase_does_not_queue_field_reset(self) -> None:
        self.game.ball.state = BallState.ON_TRACK
        self.game.ball.speed = 1
        self.game.ball.sector_index = 0
        self.game.ball.ring = Ring.MIDDLE
        self.game.ball.turns_since_fired = 6

        result = self.game.execute_ball_phase()

        self.assertIn("teams hold their places", " ".join(result.messages))
        self.assertEqual(self.game.ball.state, BallState.DEAD)
        self.assertFalse(self.game.field_reset_pending)

    def test_successful_goal_still_resets_the_field(self) -> None:
        figure = self.game.home_team.active_figures[0]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(figure, self.game.board.visitor_goal_sector, Ring.UPPER, 0)
        self.game.ball.state = BallState.FIELDED
        self.game.ball.carrier = figure
        self.game.ball.sector_index = figure.sector_index
        self.game.ball.ring = figure.ring
        self.game.ball.position = figure.square_position
        self.game.ball.activate(TeamSide.HOME)
        figure.pick_up_ball()

        with patch("roozerball.engine.scoring.dice.roll_2d6", return_value=2):
            result = self.game.execute_scoring_phase()

        self.assertIn("scores for home", " ".join(result.messages))
        self.assertIn("Scoring/dead-ball reset", " ".join(result.messages))
        self.assertEqual(self.game.home_team.score, 1)
        self.assertEqual(self.game.ball.state, BallState.NOT_IN_PLAY)
        self.assertFalse(self.game.field_reset_pending)

    def test_unactivated_ball_cannot_score(self) -> None:
        """Rule F1: A skater in the goal square cannot score until the ball is activated."""
        figure = self.game.home_team.active_figures[0]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(figure, self.game.board.visitor_goal_sector, Ring.UPPER, 0)
        self.game.ball.state = BallState.FIELDED
        self.game.ball.carrier = figure
        self.game.ball.is_activated = False
        figure.pick_up_ball()

        with patch("roozerball.engine.scoring.dice.roll_2d6", return_value=2):
            result = self.game.execute_scoring_phase()

        self.assertEqual(self.game.home_team.score, 0)
        self.assertTrue(figure.has_ball)
        self.assertNotIn("GOAL", " ".join(result.messages))

    def test_missed_shot_bounce_drops_ball_left_or_right(self) -> None:
        """Rule F8: Non-dead missed shot drops ball into left/right goal square instead of staying on shooter."""
        figure = self.game.home_team.active_figures[0]
        figure.base_skill = 7
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        goal_sector = self.game.board.visitor_goal_sector
        self.game.board.place_figure(figure, goal_sector, Ring.UPPER, 0)
        self.game.ball.state = BallState.FIELDED
        self.game.ball.carrier = figure
        self.game.ball.activate(TeamSide.HOME)
        figure.pick_up_ball()

        with patch("roozerball.engine.scoring.dice.roll_2d6", return_value=12):
            with patch("roozerball.engine.scoring.dice.roll_missed_shot", return_value=MissedShotResult(False, "left")):
                result = self.game.execute_scoring_phase()

        self.assertIn("bounces left", " ".join(result.messages))
        self.assertFalse(figure.has_ball)
        self.assertIsNone(self.game.ball.carrier)
        self.assertEqual(self.game.ball.state, BallState.ON_TRACK)
        self.assertTrue(self.game.ball.is_dropped)
        self.assertEqual((self.game.ball.sector_index, self.game.ball.ring, self.game.ball.position), (goal_sector, Ring.UPPER, 2))

    def test_brawl_attacker_side_follows_slot_and_movement_initiative(self) -> None:
        """Rule G12: Visitor moving into a stationary Home defender attacks as ATK, not always Home."""
        home_skater = next(f for f in self.game.home_team.active_figures if f.is_skater)
        vis_skater = next(f for f in self.game.visitor_team.active_figures if f.is_skater)
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(home_skater, 2, Ring.MIDDLE, 0)
        self.game.board.place_figure(vis_skater, 2, Ring.MIDDLE, 0)
        home_skater.has_moved = False  # stationary
        vis_skater.has_moved = True    # moving attacker
        self.game.current_initiative_sector = 2

        seen_attackers = []
        orig_resolve = __import__("roozerball.engine.combat", fromlist=["resolve_brawl"]).resolve_brawl

        def spy_brawl(atk, defs, board=None):
            seen_attackers.append(atk[0].team)
            return orig_resolve(atk, defs, board=board)

        with patch("roozerball.engine.game.resolve_brawl", side_effect=spy_brawl):
            self.game.execute_combat_phase()

        self.assertEqual(seen_attackers, [TeamSide.VISITOR])

    def test_cross_ring_swoop_resolves(self) -> None:
        """Rule G37-G43: Figure that dropped down a ring can swoop an opponent one ring below."""
        swooper = next(f for f in self.game.home_team.active_figures if f.is_skater)
        target = next(f for f in self.game.visitor_team.active_figures if f.is_skater)
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(swooper, 3, Ring.MIDDLE, 1)
        self.game.board.place_figure(target, 3, Ring.LOWER, 0)
        swooper.moved_from_ring = Ring.UPPER
        swooper.has_moved = True
        target.has_moved = True
        self.game.current_initiative_sector = 3

        result = self.game.execute_combat_phase()

        self.assertIn("swoops and falls", " ".join(result.messages))
        self.assertTrue(swooper.swooped_this_turn)
        self.assertTrue(swooper.is_fallen)

    def test_man_to_man_drift_and_combat_resolution(self) -> None:
        """Rules G21-G23: Locked man-to-man pair drifts forward and resolves via resolve_man_to_man."""
        h = next(f for f in self.game.home_team.active_figures if f.is_skater)
        v = next(f for f in self.game.visitor_team.active_figures if f.is_skater)
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(h, 2, Ring.MIDDLE, 0)
        self.game.board.place_figure(v, 2, Ring.MIDDLE, 0)
        h.start_man_to_man(v)
        v.start_man_to_man(h)
        self.game.current_initiative_sector = 2

        mv = self.game.execute_movement_phase()
        self.assertIn("grapple-drift", " ".join(mv.messages))
        # 3 squares forward on MIDDLE (3 squares/sector) moves sector 2 pos 0 -> sector 3 pos 0
        self.assertEqual(h.sector_index, 3)
        self.assertEqual(v.sector_index, 3)

        cb = self.game.execute_combat_phase()
        self.assertIn("Man-to-man:", " ".join(cb.messages))

    def test_assault_against_enemy_controlled_square(self) -> None:
        """Rules F20, G27-G35: Blocked carrier assaults an enemy-controlled forward square."""
        h1, h2 = [f for f in self.game.home_team.active_figures if f.is_skater][:2]
        v1, v2, v3 = [f for f in self.game.visitor_team.active_figures if f.is_skater][:3]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        # Place h1 (with ball), h2 at sector 2 MIDDLE pos 2; enemy controls sector 3 MIDDLE pos 0 (3/4 slots > 50%)
        self.game.board.place_figure(h1, 2, Ring.MIDDLE, 2)
        self.game.board.place_figure(h2, 2, Ring.MIDDLE, 2)
        for vf in (v1, v2, v3):
            self.game.board.place_figure(vf, 3, Ring.MIDDLE, 0)
        h1.pick_up_ball()
        self.game.ball.carrier = h1
        self.game.ball.state = BallState.FIELDED
        for f in (h1, h2, v1, v2, v3):
            f.has_moved = True
        self.game.current_initiative_sector = 2

        with patch("roozerball.engine.combat.dice.roll_2d6", side_effect=[12, 2, 4, 4, 4]):
            with patch("roozerball.engine.combat.dice.skill_check", return_value=CheckResult(True, 4, 8)):
                cb = self.game.execute_combat_phase()

        self.assertIn("Assault:", " ".join(cb.messages))
        self.assertTrue(h1.assaulted_controlled_square_this_turn)

    def test_ejection_permanently_removes_figure(self) -> None:
        """Rule H2: Figure reaching penalty ejection threshold is permanently ejected."""
        from roozerball.engine.penalties import PenaltyEvent
        skater = next(f for f in self.game.home_team.active_figures if f.is_skater)
        skater.penalty_count = self.game.penalties.ejection_threshold - 1
        msg = self.game._enforce_penalty(PenaltyEvent(skater, "attack_fallen", 3, True))
        self.assertIn("EJECTED", msg)
        self.assertTrue(skater.is_ejected)
        self.assertNotIn(skater, self.game.home_team.penalty_box)
        self.assertNotIn(skater, self.game.home_team.active_figures)

    def test_two_minute_time_compression_ticks_clock_and_rounds_penalties(self) -> None:
        """Rule H4: 2-minute compressed turns tick 2 min/turn and round 3-min penalties to 4."""
        from roozerball.engine.penalties import PenaltyEvent
        self.game.set_time_compression(True)
        skater = next(f for f in self.game.home_team.active_figures if f.is_skater)
        self.game._enforce_penalty(PenaltyEvent(skater, "attack_fallen", 3, True))
        self.assertEqual(skater.penalty_time, 4)
        self.game.execute_clock_phase()  # turn 1 starts period at 20:00, ticks timers by 2
        self.assertEqual(skater.penalty_time, 2)
        self.game.execute_clock_phase()  # turn 2 advances clock to 18:00, penalty reaches 0 and returns
        self.assertEqual(self.game.time_remaining, 18)
        self.assertTrue(skater.is_on_field)

    def test_cannon_track_ball_hit_knocks_figure_to_upper_track(self) -> None:
        """Rules F31-F33: Figure thrown onto cannon track is hit by cannonball and knocked to Upper."""
        skater = next(f for f in self.game.home_team.active_figures if f.is_skater)
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(skater, 4, Ring.CANNON, 0)
        self.game.ball.ring = Ring.CANNON
        self.game.ball.state = BallState.IN_CANNON

        with patch("roozerball.engine.game.dice.roll_injury_dice", return_value=InjuryResult("shaken", 2, "body", "shaken")):
            msgs = self.game._resolve_ball_path([{"sector": 4, "ring": Ring.CANNON, "position": 0}])

        self.assertIn("knocked to upper track", " ".join(msgs))
        self.assertEqual(skater.ring, Ring.UPPER)

    def test_movement_options_do_not_offer_clockwise_destinations(self) -> None:
        figure = self.game.home_team.active_figures[0]
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(figure, 0, Ring.MIDDLE, 0)

        options = self.game.movement_options(figure)
        clockwise_sector = self.game.board.prev_sector(0)

        self.assertTrue(options)
        self.assertFalse(any(square.sector_index == clockwise_sector for square in options))

    def test_biker_movement_options_exclude_goal_restricted_upper_track(self) -> None:
        biker = next(figure for figure in self.game.home_team.active_figures if figure.is_biker)
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(biker, 5, Ring.UPPER, 0)

        options = self.game.movement_options(biker)
        restricted = {11, 0, 1, 5, 6, 7}
        self.assertFalse(any(square.ring == Ring.UPPER and square.sector_index in restricted for square in options))

    def test_biker_holding_ball_is_penalized_and_creates_dead_ball(self) -> None:
        biker = next(figure for figure in self.game.home_team.active_figures if figure.is_biker)
        self.game.board.clear_all_figures()
        self.game.board.clear_figure_positions(self.game.all_figures(include_benched=True))
        self.game.board.place_figure(biker, 2, Ring.MIDDLE, 0)
        biker.pick_up_ball()
        self.game.ball.state = BallState.FIELDED
        self.game.ball.carrier = biker
        self.game.current_initiative_sector = 2

        with patch("roozerball.engine.penalties.dice.referee_check", return_value=CheckResult(True, 5, 8)):
            result = self.game.execute_movement_phase()

        self.assertIn("biker cannot legally handle the ball", " ".join(result.messages).lower())
        self.assertEqual(self.game.ball.state, BallState.DEAD)
        self.assertFalse(biker.has_ball)


if __name__ == "__main__":
    unittest.main()
