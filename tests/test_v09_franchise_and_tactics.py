"""Tests for v0.9 Graphical Franchise Mode & v0.95 Human Tactical Controls."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from roozerball.engine.constants import FigureStatus, Phase, Ring, TeamSide
from roozerball.engine.game import Game
from roozerball.league import LeagueManager


class FranchiseModeTests(unittest.TestCase):
    def test_lineup_swap_live_fixture_offseason_upgrades_and_next_season(self) -> None:
        league = LeagueManager(
            team_names=["Wombats", "Dropbears", "Redbacks", "Taipans"],
            seed=42,
            time_compression=True,
            user_team="Wombats",
        )
        wombats = league.teams_by_name["Wombats"]

        # Swap a starter skater with a bench sub skater
        starter_skater = next(f for f in wombats.active_figures if f.is_skater)
        bench_skater = next(f for f in wombats.bench if f.is_skater)
        ok, msg = league.swap_lineup_players("Wombats", starter_skater.name, bench_skater.name)
        self.assertTrue(ok, msg)
        self.assertIn(bench_skater.name, [f.name for f in wombats.active_figures])
        self.assertIn(starter_skater.name, [f.name for f in wombats.bench])

        # Reject cross-role swap (skater vs biker)
        bench_biker = next(f for f in wombats.bench if f.is_biker)
        bad_ok, _ = league.swap_lineup_players("Wombats", bench_skater.name, bench_biker.name)
        self.assertFalse(bad_ok)

        # Launch Round 1 live match for Wombats while auto-simming the other fixture
        ctx = league.start_live_round_for_team("Wombats")
        self.assertIsNotNone(ctx)
        assert ctx is not None
        self.assertEqual(len(league.results), 1)
        live_game: Game = ctx["game"]
        self.assertTrue(live_game.interactive_mode)
        self.assertTrue(live_game.tactical_prompts)

        # Finish the live game programmatically and finalize into league standings
        live_game.interactive_mode = False
        while not live_game.game_over:
            live_game.play_turn()
        summary = league.finalize_live_fixture(ctx)
        self.assertEqual(len(league.results), 2)
        self.assertEqual(summary.round_number, 1)

        # Simulate rest of regular season + playoffs, then prepare interactive H13 upgrades
        league.play_full_regular_season()
        league.play_playoffs()
        self.assertIsNotNone(league.champion)
        pending = league.prepare_interactive_offseason("Wombats")
        self.assertGreater(len(pending), 0)

        # Spend 1 manual upgrade point on a qualifying Wombats player
        up_fig_name = next(iter(pending.keys()))
        up_fig = next(f for f in wombats.roster if f.name == up_fig_name)
        for stat in ("skill", "combat", "toughness"):
            before = getattr(up_fig, f"base_{stat}")
            spent, _ = league.spend_player_upgrade("Wombats", up_fig_name, stat)
            if spent:
                self.assertEqual(getattr(up_fig, f"base_{stat}"), before + 1)
                break
        else:
            self.fail("Expected at least one stat below cap for upgrade test")

        # Advance to Season 2 (Rule H14)
        league.start_next_season()
        self.assertEqual(league.season.season_number, 2)
        self.assertEqual(league.current_round, 0)
        self.assertIsNone(league.champion)

    def test_season_hub_overlay_headless_render_and_tabs(self) -> None:
        import pygame

        from roozerball.gui_tier4.season_ui import SeasonHubOverlay

        pygame.init()
        surf = pygame.Surface((1500, 940))
        league = LeagueManager(seed=7, time_compression=True, user_team="Wombats")
        hub = SeasonHubOverlay(league, on_start_live_match=lambda _ctx: None, on_close=lambda: None)
        for tab in ("standings", "roster", "leaders"):
            hub._set_tab(tab)
            hub.draw(surf)
        self.assertEqual(hub.tab, "leaders")


class HumanTacticalControlsTests(unittest.TestCase):
    def test_manual_substitute_and_dirty_play_persistence(self) -> None:
        game = Game(
            "Wombats",
            "Dropbears",
            seed=101,
            human_sides={TeamSide.HOME},
            interactive_mode=True,
            tactical_prompts=True,
        )
        self.assertFalse(game.human_dirty_play)
        self.assertTrue(game.toggle_human_dirty_play())

        # Save/restore round-trip preserves tactical_prompts and human_dirty_play
        restored = Game.from_dict(game.to_dict())
        self.assertTrue(restored.tactical_prompts)
        self.assertTrue(restored.human_dirty_play)

        on_field_skater = next(f for f in game.home_team.figures_on_field() if f.is_skater)
        cands = game.available_bench_subs_for(on_field_skater)
        self.assertGreater(len(cands), 0)
        chosen_sub = cands[0]
        ok, msg = game.manual_substitute(on_field_skater, chosen_sub)
        self.assertTrue(ok, msg)
        self.assertTrue(chosen_sub.is_on_field)
        self.assertFalse(on_field_skater.is_on_field)

    def test_human_swoop_target_pause_skip_and_execute(self) -> None:
        game = Game(
            "Wombats",
            "Dropbears",
            seed=55,
            human_sides={TeamSide.HOME},
            interactive_mode=True,
            tactical_prompts=True,
        )
        game.board.clear_all_figures()
        for f in game.all_figures(include_benched=True):
            f.is_on_field = False

        swooper = next(f for f in game.home_team.active_figures if f.is_skater)
        victim = next(f for f in game.visitor_team.active_figures if f.is_skater)
        swooper.is_on_field = True
        victim.is_on_field = True
        game.board.place_figure(swooper, 2, Ring.MIDDLE, 0)
        game.board.place_figure(victim, 2, Ring.LOWER, 0)
        swooper.moved_from_ring = Ring.UPPER  # moved downhill into Ring.MIDDLE
        game.current_initiative_sector = 2
        game.current_phase = Phase.COMBAT

        # 1) Combat phase pauses with pending_decision == swoop_target
        game.execute_combat_phase()
        self.assertIsNotNone(game.pending_decision)
        assert game.pending_decision is not None
        self.assertEqual(game.pending_decision["type"], "swoop_target")
        self.assertEqual(game.pending_decision["figure"], swooper.name)

        # 2) Human chooses to skip swoop -> stays upright!
        game.submit_decision({"skip": True})
        self.assertIsNone(game.pending_decision)
        self.assertFalse(swooper.swooped_this_turn)
        self.assertTrue(swooper.is_standing)

        # 3) Reset turn flags and test executing the swoop via submit_decision
        swooper.has_fought = False
        victim.has_fought = False
        swooper.moved_from_ring = Ring.UPPER
        game.execute_combat_phase()
        self.assertIsNotNone(game.pending_decision)
        res = game.submit_decision({"target": victim.name})
        self.assertIsNone(game.pending_decision)
        self.assertTrue(swooper.swooped_this_turn)
        self.assertTrue(any("swoop" in m.lower() for m in res.messages) or swooper.is_fallen)


if __name__ == "__main__":
    unittest.main()
