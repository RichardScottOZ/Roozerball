"""Tests for v0.4 persistence (save/load, undo/redo, structured events, stats, pending decisions)."""
import tempfile
import unittest
from pathlib import Path

from roozerball.engine.constants import BallState, Phase, Ring, TeamSide
from roozerball.engine.game import Game


class PersistenceAndUndoTests(unittest.TestCase):
    def test_save_and_load_json_preserves_exact_future_timeline(self):
        """Saving mid-match and reloading reproduces the exact remaining match."""
        g1 = Game("Wombats", "Dropbears", seed=42)
        for _ in range(8):
            g1.play_turn()

        with tempfile.TemporaryDirectory() as tmp:
            save_path = Path(tmp) / "match.json"
            g1.save_json(save_path)

            # Advance g1 for 6 more turns
            g1_log = []
            for _ in range(6):
                for res in g1.play_turn():
                    g1_log.extend(res.messages)
            g1_scores = (g1.home_team.score, g1.visitor_team.score)

            # Load g2 from save_path and advance 6 turns -> must match identically!
            g2 = Game.load_json(save_path)
            g2_log = []
            for _ in range(6):
                for res in g2.play_turn():
                    g2_log.extend(res.messages)
            g2_scores = (g2.home_team.score, g2.visitor_team.score)

        self.assertEqual(g1_scores, g2_scores)
        self.assertEqual(g1_log, g2_log)

    def test_undo_and_redo_restore_exact_state(self):
        game = Game("Wombats", "Dropbears", seed=7)
        for _ in range(3):
            game.play_turn()
        before = game.to_dict(include_rng=True)

        res1 = game.advance_phase()
        self.assertTrue(game.can_undo)
        self.assertTrue(game.undo())
        self.assertEqual(game.turn_number, before["turn_number"])
        self.assertEqual(game.phase_index, before["phase_index"])

        # Redo or re-advancing reproduces the exact same phase result!
        self.assertTrue(game.can_redo)
        self.assertTrue(game.redo())
        self.assertEqual(game.log[-1], res1.messages[-1])

    def test_structured_events_and_match_stats(self):
        game = Game("Wombats", "Dropbears", seed=3, undo_enabled=False)
        while not game.game_over:
            game.play_turn()
        self.assertGreater(len(game.events), 10)
        event_types = {e.type for e in game.events}
        self.assertIn("cannon_fire", event_types)
        self.assertIn("game_over", event_types)

        stats = game.match_stats()
        self.assertTrue(stats["game_over"])
        self.assertEqual(stats["home"]["score"], game.home_team.score)
        self.assertEqual(stats["visitor"]["score"], game.visitor_team.score)

    def test_full_match_log_has_no_cutoff_and_exports_cleanly(self):
        """Full match log keeps every line from Turn 1 to Game Over with zero arbitrary cutoffs."""
        game = Game("Wombats", "Dropbears", seed=11, undo_enabled=False)
        while not game.game_over:
            game.play_turn()

        self.assertGreater(len(game.log), 600)
        self.assertEqual(game.log[0], "Match ready.")
        self.assertIn("Turn 1 begins.", game.log)
        self.assertTrue(any("Game over" in line for line in game.log[-5:]))

        with tempfile.TemporaryDirectory() as tmp:
            txt_path = game.export_match_log(tmp)
            self.assertTrue(txt_path.exists())
            json_path = txt_path.with_suffix(".json")
            self.assertTrue(json_path.exists())
            text = txt_path.read_text(encoding="utf-8")
            self.assertIn("ROOZERBALL MATCH LOG:", text)
            self.assertIn("Turn 1 begins.", text)
            self.assertIn(game.log[-1], text)


class PendingDecisionStateMachineTests(unittest.TestCase):
    def test_interactive_movement_pauses_and_resumes_via_submit_decision(self):
        game = Game("Wombats", "Dropbears", seed=15, interactive_mode=True)
        # Advance CLOCK -> BALL -> INITIATIVE -> MOVEMENT (pauses on first Home figure!)
        results = game.play_turn()
        self.assertEqual(game.current_phase, Phase.MOVEMENT)
        self.assertIsNotNone(game.pending_decision)
        self.assertEqual(game.pending_decision["type"], "movement")
        self.assertEqual(game.pending_decision["team"], "home")

        # Submit decisions until movement phase finishes
        guard = 0
        while game.pending_decision is not None and guard < 25:
            opts = game.pending_decision["options"]
            game.submit_decision({"option_index": 0} if opts else {"skip": True})
            guard += 1

        self.assertIsNone(game.pending_decision)
        self.assertLess(guard, 25)

    def test_interactive_scoring_pauses_for_shot_choice(self):
        game = Game("Wombats", "Dropbears", seed=19, interactive_mode=True)
        skater = next(f for f in game.home_team.active_figures if f.is_skater)
        game.board.clear_all_figures()
        game.board.clear_figure_positions(game.all_figures(include_benched=True))
        game.board.place_figure(skater, game.board.visitor_goal_sector, Ring.UPPER, 0)
        skater.pick_up_ball()
        game.ball.carrier = skater
        game.ball.state = BallState.FIELDED
        game.ball.activate(TeamSide.HOME)
        game.current_phase = Phase.SCORING
        game.phase_index = 5

        res = game.execute_scoring_phase()
        self.assertIsNotNone(game.pending_decision)
        self.assertEqual(game.pending_decision["type"], "scoring")

        # Choose to hold the ball
        hold_res = game.submit_decision({"action": "hold"})
        self.assertIsNone(game.pending_decision)
        self.assertIn("holds the ball", " ".join(hold_res.messages))
        self.assertTrue(skater.has_ball)


if __name__ == "__main__":
    unittest.main()
