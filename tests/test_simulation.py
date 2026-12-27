"""Whole-match simulation tests.

Unit tests check rules in isolation; these tests play complete seeded
matches and check invariants that only show up over a full game (fatigue,
players returning, substitutions, ball ownership, reproducibility).
"""
import unittest

from roozerball.engine.constants import (
    BallState, FigureStatus, MAX_BIKERS, MAX_CATCHERS, MAX_SKATERS,
)
from roozerball.engine.game import Game
from roozerball.engine.penalties import PenaltyEvent

SEEDS = (1, 2, 3, 4)


def _play_full_match(seed):
    """Play a seeded match, checking invariants after every turn."""
    game = Game("Wombats", "Dropbears", seed=seed, undo_enabled=False)
    log, violations, speed_by_quarter = [], [], {0: [], 1: [], 2: [], 3: []}
    turns = 0
    while not game.game_over and turns < 200:
        for result in game.play_turn():
            log.extend(result.messages)
        turns += 1
        violations.extend(f"seed {seed} turn {turns}: {v}" for v in _invariant_violations(game))
        skaters = [f for f in game.all_figures() if f.is_on_field and not f.is_biker]
        if skaters:
            speed_by_quarter[min(3, (turns - 1) // 15)].append(
                sum(f.speed for f in skaters) / len(skaters)
            )
    return {
        "game": game,
        "turns": turns,
        "log": log,
        "violations": violations,
        "speed": {q: sum(v) / len(v) for q, v in speed_by_quarter.items() if v},
    }


def _invariant_violations(game):
    problems = []
    seen = {}
    for sector in game.board.sectors:
        for square in sector.all_squares():
            for figure in square.figures_in_square():
                if id(figure) in seen:
                    problems.append(f"{figure.name} occupies two squares")
                seen[id(figure)] = figure
                if not figure.is_on_field:
                    problems.append(f"{figure.name} is on the board but marked off-field")
    for team in game.teams:
        on_field = team.figures_on_field()
        counts = (
            sum(f.is_skater for f in on_field),
            sum(f.is_catcher for f in on_field),
            sum(f.is_biker for f in on_field),
        )
        if counts[0] > MAX_SKATERS or counts[1] > MAX_CATCHERS or counts[2] > MAX_BIKERS:
            problems.append(f"{team.name} fields too many of a type: {counts}")
        for figure in team.roster:
            if figure.speed < 0 or figure.skill < 0:
                problems.append(f"{figure.name} has negative stats")
    carrier = game.ball.carrier
    if carrier is not None and game.ball.state == BallState.FIELDED:
        if game.board.find_square_of_figure(carrier) is None:
            problems.append(f"ball carrier {carrier.name} is not on the board")
        if not carrier.has_ball:
            problems.append(f"ball carrier {carrier.name} does not have has_ball set")
    return problems


class FullMatchSimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matches = [_play_full_match(seed) for seed in SEEDS]

    def test_matches_complete(self):
        for match in self.matches:
            self.assertTrue(match["game"].game_over)
            self.assertLessEqual(match["turns"], 70)

    def test_invariants_hold_every_turn(self):
        violations = [v for m in self.matches for v in m["violations"]]
        self.assertEqual(violations[:10], [])

    def test_players_do_not_grind_to_a_halt(self):
        """H3 fatigue must not compound: speed late in the match stays close to the start."""
        for match in self.matches:
            first, last = match["speed"][0], match["speed"][3]
            self.assertGreaterEqual(last, 0.8 * first, f"speed fell {first:.2f} -> {last:.2f}")

    def test_tired_players_are_rotated(self):
        rests = sum(" needs a rest; " in line for m in self.matches for line in m["log"])
        self.assertGreater(rests, 0)

    def test_swoops_happen(self):
        """Cross-ring swoops (G37-G43) happen naturally during simulated matches."""
        swoops = sum("swoop" in line.lower() for m in self.matches for line in m["log"])
        self.assertGreater(swoops, 0)


class DeterminismTests(unittest.TestCase):
    def _run(self, seed, turns=12):
        game = Game("A", "B", seed=seed)
        log = []
        for _ in range(turns):
            for result in game.play_turn():
                log.extend(result.messages)
        stats = [(f.name, f.base_skill, f.base_combat, f.base_toughness) for f in game.home_team.roster]
        return log, stats, (game.home_team.score, game.visitor_team.score)

    def test_same_seed_replays_identically(self):
        self.assertEqual(self._run(11), self._run(11))

    def test_different_seeds_diverge(self):
        self.assertNotEqual(self._run(11)[0], self._run(12)[0])


class FatigueTests(unittest.TestCase):
    def setUp(self):
        self.game = Game(seed=5)
        self.skater = next(f for f in self.game.home_team.active_figures if f.is_skater)

    def test_fatigue_penalty_does_not_compound(self):
        limit = self.skater.max_endurance
        base_speed = self.skater.speed
        self.skater.endurance_used = limit + 1
        for _ in range(5):
            self.skater.update_fatigue()
        self.assertEqual(self.skater.fatigue_penalty, 1)
        self.assertEqual(self.skater.speed, base_speed - 1)
        self.skater.endurance_used = 2 * limit + 1
        self.skater.update_fatigue()
        self.assertEqual(self.skater.fatigue_penalty, 2)

    def test_fatigue_does_not_touch_stat_modifiers(self):
        self.skater.endurance_used = self.skater.max_endurance * 3
        self.skater.update_fatigue()
        self.assertEqual(self.skater.speed_mod, 0)
        self.assertEqual(self.skater.skill_mod, 0)

    def test_bikers_do_not_tire(self):
        biker = next(f for f in self.game.home_team.active_figures if f.is_biker)
        biker.endurance_used = 100
        biker.update_fatigue()
        self.assertEqual(biker.fatigue_penalty, 0)
        self.assertFalse(biker.needs_rest)

    def test_tired_skater_is_substituted_and_rests(self):
        team = self.game.home_team
        self.skater.endurance_used = self.skater.max_endurance
        self.game.execute_clock_phase()
        self.assertFalse(self.skater.is_on_field)
        self.assertIn(self.skater, team.bench)
        self.assertGreaterEqual(self.skater.rest_time, 2)  # rolled 3-6, then one clock tick
        self.assertEqual(self.skater.endurance_used, 0)
        self.assertEqual(sum(f.is_skater for f in team.figures_on_field()), MAX_SKATERS)

    def test_starters_out_rate_bench_and_return_after_rest(self):
        """Starters have higher ratings than bench subs and sub back on once rested."""
        team = self.game.home_team
        starters = [f for f in team.active_figures if f.is_skater]
        bench_skaters = [f for f in team.bench if f.is_skater]
        self.assertGreaterEqual(
            min(f.overall_rating for f in starters),
            max(f.overall_rating for f in bench_skaters),
        )
        best_starter = max(starters, key=lambda f: f.overall_rating)
        # Force a guaranteed higher rating than every bench skater
        best_starter.base_skill = 11
        best_starter.base_combat = 10
        best_starter.base_toughness = 11
        best_starter.endurance_used = best_starter.max_endurance
        self.game.execute_clock_phase()
        self.assertIn(best_starter, team.bench)
        # Tick down rest until ready; star should sub back on for lower-rated sub
        while best_starter.rest_time > 0:
            self.game.execute_clock_phase()
        self.assertTrue(best_starter.is_on_field)
        self.assertIn(best_starter, team.active_figures)

    def test_auto_substitutions_disabled_causes_late_game_fatigue(self):
        """When auto_substitutions=False, tired skaters stay on the track and slow down."""
        game = Game(seed=5, auto_substitutions=False)
        skater = next(f for f in game.home_team.active_figures if f.is_skater)
        base_spd = skater.speed
        skater.endurance_used = skater.max_endurance + 1
        skater.update_fatigue()
        game.execute_clock_phase()
        self.assertTrue(skater.is_on_field)
        self.assertEqual(skater.speed, base_spd - 1)


class ReturnToPlayTests(unittest.TestCase):
    def setUp(self):
        self.game = Game(seed=9)
        self.team = self.game.home_team
        self.skater = next(f for f in self.team.active_figures if f.is_skater)

    def _penalise(self, figure, minutes=2):
        event = PenaltyEvent(figure, "test", minutes, True)
        return self.game._enforce_penalty(event)

    def test_penalised_figure_returns_when_time_is_served(self):
        self._penalise(self.skater, minutes=2)
        self.assertFalse(self.skater.is_on_field)
        self.assertIn(self.skater, self.team.penalty_box)
        self.assertEqual(self.skater.penalty_time, 2)
        self.game.execute_clock_phase()
        self.assertFalse(self.skater.is_on_field)
        self.game.execute_clock_phase()
        self.assertTrue(self.skater.is_on_field)
        self.assertNotIn(self.skater, self.team.penalty_box)
        self.assertIsNotNone(self.game.board.find_square_of_figure(self.skater))

    def test_penalised_figure_is_not_substituted(self):
        self._penalise(self.skater, minutes=4)
        self.game.execute_clock_phase()
        self.assertEqual(sum(f.is_skater for f in self.team.figures_on_field()), MAX_SKATERS - 1)

    def test_penalised_ball_carrier_drops_the_ball(self):
        self.skater.pick_up_ball()
        self.game.ball.carrier = self.skater
        self.game.ball.state = BallState.FIELDED
        self._penalise(self.skater)
        self.assertFalse(self.skater.has_ball)
        self.assertIsNot(self.game.ball.carrier, self.skater)

    def test_unconscious_figure_is_replaced(self):
        catcher = next(f for f in self.team.active_figures if f.is_catcher)
        catcher.status = FigureStatus.UNCONSCIOUS
        catcher.is_on_field = False
        self.game._remove_from_board(catcher)
        self.game.execute_clock_phase()
        self.assertIn(catcher, self.team.injured_out)
        self.assertNotIn(catcher, self.team.active_figures)
        self.assertEqual(sum(f.is_catcher for f in self.team.figures_on_field()), MAX_CATCHERS)


if __name__ == "__main__":
    unittest.main()
