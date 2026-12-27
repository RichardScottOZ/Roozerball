"""Tests for v0.3 Controllers, AI difficulty/profiles, and headless simulation CLI."""
import unittest

from roozerball.engine.constants import TeamSide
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


if __name__ == "__main__":
    unittest.main()
