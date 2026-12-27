"""CLI & Interactive League Season Mode for Roozerball (v0.7+).

Usage::

    py -m roozerball.season_cli --sim-all --seed 42
    py -m roozerball --season
"""
from __future__ import annotations

import argparse
from typing import List, Optional

from roozerball.league import DEFAULT_LEAGUE_TEAMS, LeagueManager


def _print_and_export(league: LeagueManager, out_dir: str, do_export: bool) -> None:
    prog = league.apply_offseason_progression()
    if prog:
        print(f"Off-season H13 stat progressions awarded: {len(prog)}")
    if do_export:
        paths = league.export_league_stats(directory=out_dir)
        print("\nExported full league & team-by-team player stats:")
        print(f"  Report (.txt)      : {paths['txt']}")
        print(f"  JSON   (.json)     : {paths['json']}")
        print(f"  Teams  (.csv)      : {paths['teams_csv']}")
        print(f"  Players (.csv)     : {paths['players_csv']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Roozerball 10-Team League & Playoff Season Mode")
    parser.add_argument("--teams", type=int, default=10, help="Even number of teams (2..10, default 10)")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed for reproducible season")
    parser.add_argument("--compressed", action="store_true", help="Use H4 2-minute compressed turns")
    parser.add_argument(
        "--sim-all",
        action="store_true",
        help="Simulate the full regular season, playoffs, off-season progression, and export full stats",
    )
    parser.add_argument(
        "--out-dir",
        default="logs",
        help="Directory to write exported league stats (.txt, .json, _teams.csv, _players.csv)",
    )
    parser.add_argument(
        "--no-export",
        action="store_true",
        help="Skip writing league stats export files to disk",
    )
    args = parser.parse_args(argv)

    count = max(2, min(len(DEFAULT_LEAGUE_TEAMS), args.teams - (args.teams % 2)))
    league = LeagueManager(
        team_names=list(DEFAULT_LEAGUE_TEAMS[:count]),
        seed=args.seed,
        time_compression=args.compressed,
    )

    if args.sim_all:
        league.play_full_regular_season()
        print(league.format_standings())
        print("\n=== Playoffs ===")
        for m in league.play_playoffs():
            ot = " (OT)" if m.overtime else ""
            label = "Grand Final" if m.stage == "grand_final" else "Semifinal"
            print(f"  {label}: {m.home_name} {m.home_score} - {m.visitor_score} {m.visitor_name}{ot}")
        print(f"\nChampion: {league.champion}")
        _print_and_export(league, args.out_dir, not args.no_export)
        return 0

    # Interactive terminal season loop
    print("Welcome to Roozerball League Mode!")
    while league.current_round < len(league.schedule):
        print("\n" + league.format_standings())
        try:
            cmd = input(
                "\nPress [Enter] to play next round, [A] to sim remaining season, [E] to export stats now, or [Q] to quit: "
            ).strip().lower()
        except EOFError:
            cmd = "a"
        if cmd == "q":
            return 0
        if cmd == "e":
            paths = league.export_league_stats(directory=args.out_dir)
            print(f"  Exported current league report to {paths['txt']}")
            continue
        if cmd == "a":
            league.play_full_regular_season()
            break
        matches = league.play_next_round()
        for m in matches:
            print(f"  Rd {m.round_number}: {m.home_name} {m.home_score} - {m.visitor_score} {m.visitor_name}")

    print("\n" + league.format_standings())
    print("\n=== Playoffs ===")
    for m in league.play_playoffs():
        ot = " (OT)" if m.overtime else ""
        label = "Grand Final" if m.stage == "grand_final" else "Semifinal"
        print(f"  {label}: {m.home_name} {m.home_score} - {m.visitor_score} {m.visitor_name}{ot}")
    print(f"\nSeason {league.season.season_number} Champion: {league.champion}!")
    _print_and_export(league, args.out_dir, not args.no_export)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
