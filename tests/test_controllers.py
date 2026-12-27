"""Tests for v0.3 Controllers, AI difficulty/profiles, and headless simulation CLI."""
import unittest

from roozerball.engine.constants import BallState, Ring, TeamSide
from roozerball.engine.controllers import AIController
from roozerball.engine.game import Game
from roozerball.sim import run_simulation


class ControllerTests(unittest.TestCase):
    def test_from_spec_parses_difficulty_and_profile(self):
        ctrl = AIController.from_spec("hard:aggressive")
        self.assertEqual(ctrl.difficulty, "hard")
        self.assertEqual(ctrl.profile, "aggressive")

        default_prof = AIController.from_spec("easy")
        self.assertEqual(default_prof.difficulty, "easy")
        self.assertEqual(default_prof.profile, "balanced")

    def test_invalid_difficulty_or_profile_raises(self):
        with self.assertRaises(ValueError):
            AIController(difficulty="impossible")
        with self.assertRaises(ValueError):
            AIController(profile="reckless")

    def test_hot_seat_human_sides_accepts_visitor(self):
        game = Game(human_sides={TeamSide.HOME, TeamSide.VISITOR})
        self.assertTrue(game.is_human_side(TeamSide.HOME))
        self.assertTrue(game.is_human_side(TeamSide.VISITOR))

    def test_hard_ai_outscores_easy_ai_in_series(self):
        """Hard AI should outperform Easy AI across a seeded series."""
        summary = run_simulation(
            matches=12,
            home_ai="hard:balanced",
            visitor_ai="easy:balanced",
            seed=10,
        )
        self.assertGreaterEqual(summary["avg_home_goals"], summary["avg_visitor_goals"])
        self.assertGreaterEqual(summary["home_wins"], summary["visitor_wins"])

    def test_towed_activated_carrier_detaches_near_goal_without_regrab(self):
        """Rule E14: A towed activated ball carrier detaching near goal must not immediately re-grab."""
        game = Game("Home", "Visitor", seed=5)
        game.board.clear_all_figures()
        game.board.clear_figure_positions(game.all_figures(include_benched=True))

        biker = next(f for f in game.home_team.active_figures if f.is_biker)
        skater = next(f for f in game.home_team.active_figures if f.is_skater)
        # Visitor goal is sector 6 (G); place biker + towed carrier at sector 7 (H -> F/E approach)
        game.board.place_figure(biker, 8, Ring.MIDDLE, 0)
        game.board.place_figure(skater, 8, Ring.MIDDLE, 0)
        game._attach_tow_bar(biker, skater)
        skater.pick_up_ball()
        game.ball.carrier = skater
        game.ball.state = BallState.FIELDED
        game.ball.activate(TeamSide.HOME)

        dest = game.board.get_square(6, Ring.MIDDLE, 0)
        game.board.move_figure(biker, dest)
        msgs = game._move_towed_skaters(biker, dest)
        msgs.extend(game._process_post_move_tow_grabs(biker, dest))

        self.assertFalse(skater.is_towed)
        self.assertTrue(skater.released_tow_bar_this_turn)
        self.assertNotIn("grabs tow bar", " ".join(msgs))

    def test_ball_carrier_in_goal_sector_avoids_illegal_same_sector_dead_ball(self):
        """AI carrier on FLOOR in opponent goal sector must not pick a non-scoring same-sector B2 dead-ball square."""
        game = Game("Home", "Visitor", seed=9)
        game.board.clear_all_figures()
        game.board.clear_figure_positions(game.all_figures(include_benched=True))

        skater = next(f for f in game.visitor_team.active_figures if f.is_skater)
        # Home goal is sector 0 (A); place Visitor carrier on A floor[0]
        game.board.place_figure(skater, 0, Ring.FLOOR, 0)
        skater.pick_up_ball()
        game.ball.carrier = skater
        game.ball.state = BallState.FIELDED
        game.ball.activate(TeamSide.VISITOR)
        game.current_initiative_sector = 0

        res = game.execute_movement_phase()
        self.assertNotIn("failed to move into a new sector", " ".join(res.messages))
        self.assertEqual(game.ball.state, BallState.FIELDED)

    def test_opportunistic_foul_triggers_referee_check_and_penalty_box(self):
        """AI tactical foul against a fallen opponent runs referee detection and penalty enforcement."""
        from unittest.mock import patch
        from roozerball.engine.constants import FigureStatus

        game = Game(
            "Home",
            "Visitor",
            seed=12,
            home_controller=AIController.from_spec("normal:aggressive"),
        )
        game.board.clear_all_figures()
        game.board.clear_figure_positions(game.all_figures(include_benched=True))

        attacker = next(f for f in game.home_team.active_figures if f.is_skater)
        fallen = next(f for f in game.visitor_team.active_figures if f.is_skater)
        fallen.fall()
        self.assertEqual(fallen.status, FigureStatus.FALLEN)

        game.board.place_figure(attacker, 4, Ring.LOWER, 0)
        game.board.place_figure(fallen, 4, Ring.LOWER, 0)
        game.current_initiative_sector = 4

        with patch.object(game.home_controller, "should_commit_foul", return_value=True):
            with patch("roozerball.engine.penalties.dice.referee_check") as mock_ref:
                mock_ref.return_value.success = True
                mock_ref.return_value.roll = 5
                mock_ref.return_value.target = 8
                res = game.execute_combat_phase()

        joined = " ".join(res.messages)
        self.assertIn("Dirty play!", joined)
        self.assertIn("to penalty box for 3 min", joined)
        self.assertIn(attacker, game.home_team.penalty_box)
        self.assertFalse(attacker.is_on_field)


if __name__ == "__main__":
    unittest.main()
