"""Headless match simulator and AI balance harness for Roozerball (v0.3+).

Usage examples::

    py -m roozerball.sim --matches 100
    py -m roozerball.sim --matches 100 --home-ai hard:aggressive --visitor-ai easy:balanced
"""
from __future__ import annotations

import argparse
import collections
import time
from typing import Dict, Any

from roozerball.engine.controllers import AIController
from roozerball.engine.game import Game


def run_simulation(
    matches: int = 100,
    home_ai: str = "normal:balanced",
    visitor_ai: str = "normal:balanced",
    seed: int = 0,
    time_compression: bool = False,
    auto_substitutions: bool = True,
) -> Dict[str, Any]:
    """Simulate *matches* seeded games and return aggregate balance metrics."""
    home_ctrl = AIController.from_spec(home_ai)
    vis_ctrl = AIController.from_spec(visitor_ai)

    outcomes: collections.Counter = collections.Counter()
    events: collections.Counter = collections.Counter()
    home_goals = 0
    visitor_goals = 0
    zero_goal_games = 0
    max_total_goals = 0

    t0 = time.perf_counter()
    for i in range(matches):
        game = Game(
            "Home",
            "Visitor",
            seed=seed + i,
            home_controller=home_ctrl,
            visitor_controller=vis_ctrl,
            auto_substitutions=auto_substitutions,
            undo_enabled=False,
        )
        if time_compression:
            game.set_time_compression(True)

        full_log = []
        turns = 0
        while not game.game_over and turns < 300:
            for res in game.play_turn():
                full_log.extend(res.messages)
            turns += 1

        h, v = game.home_team.score, game.visitor_team.score
        home_goals += h
        visitor_goals += v
        total = h + v
        max_total_goals = max(max_total_goals, total)
        if total == 0:
            zero_goal_games += 1

        if h > v:
            outcomes["home"] += 1
        elif v > h:
            outcomes["visitor"] += 1
        else:
            outcomes["draw"] += 1

        text = "\n".join(full_log).lower()
        for key, token in (
            ("fields", "caught!"),
            ("handoffs", "hands off"),
            ("activations", "ball activated"),
            ("shots", "scoring attempt"),
            ("goals", ">>> goal!"),
            ("bounces", "missed shot bounces"),
            ("steals", "ball stolen"),
            ("swoops", "swoops and falls"),
            ("assaults", "assault:"),
            ("man_to_man", "man-to-man:"),
            ("penalties", "to penalty box"),
        ):
            events[key] += text.count(token)

    elapsed = time.perf_counter() - t0
    denom = max(1, matches)
    shots = events["shots"]
    return {
        "matches": matches,
        "home_ai": f"{home_ctrl.difficulty}:{home_ctrl.profile}",
        "visitor_ai": f"{vis_ctrl.difficulty}:{vis_ctrl.profile}",
        "elapsed_sec": round(elapsed, 2),
        "ms_per_match": round(elapsed * 1000.0 / denom, 1),
        "home_wins": outcomes["home"],
        "visitor_wins": outcomes["visitor"],
        "draws": outcomes["draw"],
        "home_win_pct": round(100.0 * outcomes["home"] / denom, 1),
        "visitor_win_pct": round(100.0 * outcomes["visitor"] / denom, 1),
        "draw_pct": round(100.0 * outcomes["draw"] / denom, 1),
        "avg_total_goals": round((home_goals + visitor_goals) / denom, 2),
        "avg_home_goals": round(home_goals / denom, 2),
        "avg_visitor_goals": round(visitor_goals / denom, 2),
        "max_total_goals": max_total_goals,
        "zero_goal_games": zero_goal_games,
        "shot_accuracy_pct": round(100.0 * events["goals"] / shots, 1) if shots else 0.0,
        "per_match": {k: round(v / denom, 2) for k, v in events.items()},
    }


def main(argv: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Roozerball headless match simulator & balance harness")
    parser.add_argument("--matches", type=int, default=50, help="Number of seeded matches to simulate")
    parser.add_argument("--home-ai", default="normal:balanced", help="Home AI spec, e.g. hard:aggressive")
    parser.add_argument("--visitor-ai", default="normal:balanced", help="Visitor AI spec, e.g. easy:balanced")
    parser.add_argument("--seed", type=int, default=0, help="Starting RNG seed")
    parser.add_argument("--compressed", action="store_true", help="Use H4 2-minute compressed turns")
    parser.add_argument("--no-auto-subs", action="store_true", help="Disable H3 automatic rest substitutions")
    args = parser.parse_args(argv)

    summary = run_simulation(
        matches=args.matches,
        home_ai=args.home_ai,
        visitor_ai=args.visitor_ai,
        seed=args.seed,
        time_compression=args.compressed,
        auto_substitutions=not args.no_auto_subs,
    )
    print(
        f"Roozerball Simulation ({summary['matches']} matches, "
        f"{summary['elapsed_sec']}s, {summary['ms_per_match']} ms/match)"
    )
    print(f"  Home ({summary['home_ai']}) vs Visitor ({summary['visitor_ai']})")
    print(
        f"  W-D-L (Home): {summary['home_wins']}-{summary['draws']}-{summary['visitor_wins']} "
        f"({summary['home_win_pct']}% / {summary['draw_pct']}% / {summary['visitor_win_pct']}%)"
    )
    print(
        f"  Goals/match : {summary['avg_total_goals']} "
        f"(Home {summary['avg_home_goals']} - Visitor {summary['avg_visitor_goals']}, "
        f"max {summary['max_total_goals']}, 0-0: {summary['zero_goal_games']}, "
        f"shot acc: {summary['shot_accuracy_pct']}%)"
    )
    pm = summary["per_match"]
    print(
        "  Events/match: "
        + ", ".join(f"{k}={v}" for k, v in pm.items())
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
