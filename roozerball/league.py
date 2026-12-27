"""Full 10-team League & Playoff Season runner built on engine.season (v0.7+).

Implements Rules H10–H14 across a complete 10-round schedule using the
official Australian league teams from ``docs/league_teams.md``:
standings table, team-by-team & player-by-player starter/sub rotation tracking,
between-game repairs & suspensions, 4-team playoffs + Grand Final (with
sudden-death overtime), off-season stat progression, and full report exports
(``.txt``, ``.json``, ``_teams.csv``, and ``_players.csv``).
"""
from __future__ import annotations

import csv
import datetime
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from roozerball.engine import rng
from roozerball.engine.constants import FigureStatus, TeamSide
from roozerball.engine.controllers import AIController
from roozerball.engine.game import Game
from roozerball.engine.season import Season
from roozerball.engine.team import Team

DEFAULT_LEAGUE_TEAMS: Tuple[str, ...] = (
    "Wombats",
    "Dropbears",
    "Super-roos",
    "Platypi",
    "Bunyips",
    "Rainbow Serpents",
    "Great Whites",
    "Crocs",
    "Funnelwebs",
    "Geckos",
)

TEAM_AI_PROFILES: Tuple[str, ...] = (
    "hard:balanced",
    "hard:aggressive",
    "normal:aggressive",
    "normal:defensive",
    "normal:balanced",
    "hard:defensive",
    "normal:aggressive",
    "normal:balanced",
    "easy:aggressive",
    "easy:balanced",
)


@dataclass
class MatchSummary:
    round_number: int
    home_name: str
    visitor_name: str
    home_score: int
    visitor_score: int
    stage: str = "regular"  # "regular" | "semifinal" | "grand_final"
    overtime: bool = False
    home_shots: int = 0
    visitor_shots: int = 0
    home_penalties: int = 0
    visitor_penalties: int = 0


def _fig_speed_display(fig: Any) -> str:
    if getattr(fig, "is_biker", False):
        return f"2/{getattr(fig, 'max_bike_speed', 12)}"
    return str(fig.base_speed)


@dataclass
class LeagueManager:
    """Orchestrates a multi-team Roozerball season, playoffs, and full analytics export."""

    team_names: List[str] = field(default_factory=lambda: list(DEFAULT_LEAGUE_TEAMS))
    seed: Optional[int] = None
    time_compression: bool = False

    def __post_init__(self) -> None:
        if len(self.team_names) < 2 or len(self.team_names) % 2 != 0:
            raise ValueError("League requires an even number of at least 2 teams.")
        if self.seed is not None:
            rng.seed(self.seed)

        self.season = Season()
        self.teams_by_name: Dict[str, Team] = {}
        self.ai_by_name: Dict[str, str] = {}
        self.team_season_stats: Dict[str, Dict[str, int]] = {}
        self.player_season_stats: Dict[str, Dict[str, Dict[str, Any]]] = {}

        for idx, name in enumerate(self.team_names):
            team = Team(side=TeamSide.HOME, name=name)
            team.generate_roster()
            team.select_starting_lineup()
            self.teams_by_name[name] = team
            self.ai_by_name[name] = TEAM_AI_PROFILES[idx % len(TEAM_AI_PROFILES)]
            self.season.add_team(team)

            self.team_season_stats[name] = {
                "matches_total": 0,
                "shots": 0,
                "goals": 0,
                "opp_shots": 0,
                "opp_goals": 0,
                "possession_turns": 0,
                "opp_possession_turns": 0,
                "activations": 0,
                "swoops": 0,
                "assaults": 0,
                "brawls_won": 0,
                "steals": 0,
                "penalties": 0,
                "pim": 0,
                "casualties": 0,
                "sub_ins": 0,
                "rests": 0,
            }
            starter_ids = {id(f) for f in team.active_figures}
            pdict: Dict[str, Dict[str, Any]] = {}
            for fig in team.roster:
                pdict[fig.name] = {
                    "team": name,
                    "name": fig.name,
                    "type": fig.figure_type.value,
                    "origin_role": "Starter" if id(fig) in starter_ids else "Sub",
                    "initial_rating": fig.overall_rating,
                    "initial_stats": (
                        _fig_speed_display(fig),
                        fig.base_skill,
                        fig.base_combat,
                        fig.base_toughness,
                    ),
                    "gp": 0,
                    "gs": 0,
                    "regular_gp": 0,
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
                    "games_missed": 0,
                }
            self.player_season_stats[name] = pdict

        self.schedule: List[List[Tuple[str, str]]] = self._build_10_game_schedule()
        self.current_round: int = 0
        self.results: List[MatchSummary] = []
        self.champion: Optional[str] = None
        self.progression_log: List[str] = []

    def _build_10_game_schedule(self) -> List[List[Tuple[str, str]]]:
        """Circle-method round-robin (N-1 rounds) + rivalry rematch round to reach 10 games."""
        names = list(self.team_names)
        n = len(names)
        rounds: List[List[Tuple[str, str]]] = []
        rot = list(names)
        for r in range(n - 1):
            pairings: List[Tuple[str, str]] = []
            for i in range(n // 2):
                a, b = rot[i], rot[n - 1 - i]
                pairings.append((a, b) if (r + i) % 2 == 0 else (b, a))
            rounds.append(pairings)
            rot = [rot[0], rot[-1], *rot[1:-1]]

        # Top up to 10 rounds (Rule H10: 10-game regular season)
        while len(rounds) < 10:
            base = rounds[len(rounds) % (n - 1)]
            rounds.append([(v, h) for h, v in base])
        return rounds[:10]

    def play_next_round(self) -> List[MatchSummary]:
        """Simulate the next scheduled regular-season round."""
        if self.current_round >= len(self.schedule):
            return []
        round_num = self.current_round + 1
        pairings = self.schedule[self.current_round]
        self.current_round += 1

        summaries: List[MatchSummary] = []
        for home_name, vis_name in pairings:
            summary = self._play_fixture(home_name, vis_name, round_num, stage="regular", allow_draw=True)
            summaries.append(summary)
            self.results.append(summary)
        return summaries

    def play_full_regular_season(self) -> List[MatchSummary]:
        played: List[MatchSummary] = []
        while self.current_round < len(self.schedule):
            played.extend(self.play_next_round())
        return played

    def play_playoffs(self) -> List[MatchSummary]:
        """Run 4-team playoffs (Semifinals #1v#4, #2v#3 + Grand Final) and crown a champion."""
        seeds = self.season.determine_playoffs()
        playoff_matches: List[MatchSummary] = []
        if len(seeds) < 2:
            self.champion = seeds[0] if seeds else None
            return playoff_matches

        if len(seeds) >= 4:
            sf1 = self._play_fixture(seeds[0], seeds[3], self.current_round + 1, stage="semifinal", allow_draw=False)
            sf2 = self._play_fixture(seeds[1], seeds[2], self.current_round + 1, stage="semifinal", allow_draw=False)
            playoff_matches.extend([sf1, sf2])
            self.results.extend([sf1, sf2])
            w1 = sf1.home_name if sf1.home_score > sf1.visitor_score else sf1.visitor_name
            w2 = sf2.home_name if sf2.home_score > sf2.visitor_score else sf2.visitor_name
            finalists = (w1, w2)
        else:
            finalists = (seeds[0], seeds[1])

        gf = self._play_fixture(
            finalists[0], finalists[1], self.current_round + 2, stage="grand_final", allow_draw=False
        )
        playoff_matches.append(gf)
        self.results.append(gf)
        self.champion = gf.home_name if gf.home_score > gf.visitor_score else gf.visitor_name
        return playoff_matches

    def apply_offseason_progression(self) -> List[str]:
        """Run Rule H13 end-of-season stat progression once and record the upgrades."""
        if not self.progression_log:
            self.progression_log = self.season.apply_stat_progression()
        return list(self.progression_log)

    def _play_fixture(
        self,
        home_name: str,
        visitor_name: str,
        round_num: int,
        *,
        stage: str,
        allow_draw: bool,
    ) -> MatchSummary:
        home_src = self.teams_by_name[home_name]
        vis_src = self.teams_by_name[visitor_name]

        game = Game(
            home_name=home_name,
            visitor_name=visitor_name,
            home_controller=AIController.from_spec(self.ai_by_name[home_name]),
            visitor_controller=AIController.from_spec(self.ai_by_name[visitor_name]),
            undo_enabled=False,
        )
        if self.time_compression:
            game.set_time_compression(True)

        # Transfer persistent season rosters into the match sides
        self._prepare_team_for_match(home_src, game.home_team, TeamSide.HOME)
        self._prepare_team_for_match(vis_src, game.visitor_team, TeamSide.VISITOR)
        game._reset_field("Season fixture kickoff")
        game.init_figure_stats()

        guard = 0
        while not game.game_over and guard < 240:
            game.play_turn()
            guard += 1

        overtime = False
        if not allow_draw and game.home_team.score == game.visitor_team.score:
            overtime = True
            ot_turns = 0
            game.game_over = False
            game.time_remaining = 20
            while game.home_team.score == game.visitor_team.score and ot_turns < 60:
                game.game_over = False
                if game.time_remaining <= 1:
                    game.time_remaining = 20
                game.play_turn()
                ot_turns += 1
            if game.home_team.score == game.visitor_team.score:
                game.home_team.add_score(1)

        mstats = game.match_stats()
        h_score, v_score = game.home_team.score, game.visitor_team.score

        self._record_post_match_analytics(home_src, mstats["home"], mstats["visitor"], mstats["players"]["home"], stage)
        self._record_post_match_analytics(vis_src, mstats["visitor"], mstats["home"], mstats["players"]["visitor"], stage)

        if stage == "regular":
            self.season.records[home_name].record_game(h_score, v_score)
            self.season.records[visitor_name].record_game(v_score, h_score)

        self.season.between_games(home_src)
        self.season.between_games(vis_src)

        return MatchSummary(
            round_number=round_num,
            home_name=home_name,
            visitor_name=visitor_name,
            home_score=h_score,
            visitor_score=v_score,
            stage=stage,
            overtime=overtime,
            home_shots=mstats["home"]["shots"],
            visitor_shots=mstats["visitor"]["shots"],
            home_penalties=mstats["home"]["penalties"],
            visitor_penalties=mstats["visitor"]["penalties"],
        )

    def _prepare_team_for_match(self, source: Team, match_team: Team, side: TeamSide) -> None:
        available = []
        pstats = self.player_season_stats[source.name]
        for f in source.roster:
            if f.status == FigureStatus.DEAD or getattr(f, "games_suspended", 0) > 0:
                if f.name in pstats:
                    pstats[f.name]["games_missed"] += 1
                continue
            f.team = side
            f.status = FigureStatus.STANDING
            f.is_ejected = False
            f.penalty_time = 0
            f.penalty_count = 0
            f.shaken_time = 0
            f.rest_time = 0
            f.speed_mod = 0
            f.skill_mod = 0
            f.combat_mod = 0
            f.toughness_mod = 0
            f.needs_stand_up = False
            f.auto_stand_next_turn = False
            f.is_towed = False
            f.tow_bar_holder = False
            f.towed_by = None
            if hasattr(f, "towing"):
                f.towing.clear()
            f.rest()
            f.reset_turn()
            available.append(f)

        match_team.roster = list(available)
        match_team.penalty_box.clear()
        match_team.injured_out.clear()
        match_team.score = 0
        match_team.select_starting_lineup()

    def _record_post_match_analytics(
        self,
        source: Team,
        own_team_stats: Dict[str, Any],
        opp_team_stats: Dict[str, Any],
        player_rows: List[Dict[str, Any]],
        stage: str,
    ) -> None:
        tacc = self.team_season_stats[source.name]
        tacc["matches_total"] += 1
        tacc["shots"] += int(own_team_stats["shots"])
        tacc["goals"] += int(own_team_stats["score"])
        tacc["opp_shots"] += int(opp_team_stats["shots"])
        tacc["opp_goals"] += int(opp_team_stats["score"])
        tacc["possession_turns"] += int(own_team_stats["possession_turns"])
        tacc["opp_possession_turns"] += int(opp_team_stats["possession_turns"])
        tacc["activations"] += int(own_team_stats["activations"])
        tacc["swoops"] += int(own_team_stats["swoops"])
        tacc["assaults"] += int(own_team_stats["assaults"])
        tacc["brawls_won"] += int(own_team_stats["brawls_won"])
        tacc["steals"] += int(own_team_stats["steals"])
        tacc["penalties"] += int(own_team_stats["penalties"])
        tacc["pim"] += int(own_team_stats["pim"])
        tacc["casualties"] += int(own_team_stats["casualties"])
        tacc["sub_ins"] += int(own_team_stats["rotation"]["total_sub_ins"])
        tacc["rests"] += int(own_team_stats["rotation"]["total_rests"])

        rec = self.season.records[source.name]
        pdict = self.player_season_stats[source.name]
        for prow in player_rows:
            name = prow["name"]
            if name not in pdict:
                continue
            ps = pdict[name]
            if prow["started"]:
                ps["gs"] += 1
            if prow["appeared"]:
                ps["gp"] += 1
                if stage == "regular":
                    ps["regular_gp"] += 1
                    rec.figure_games[name] = rec.figure_games.get(name, 0) + 1
            ps["minutes"] += int(prow["minutes"])
            ps["sub_ins"] += int(prow["sub_ins"])
            ps["rests"] += int(prow["rests"])
            ps["goals"] += int(prow["goals"])
            ps["shots"] += int(prow["shots"])
            ps["catches"] += int(prow["catches"])
            ps["handoffs"] += int(prow["handoffs"])
            ps["swoops"] += int(prow["swoops"])
            ps["penalties"] += int(prow["penalties"])
            ps["pim"] += int(prow["pim"])
            if prow["goals"] > 0:
                rec.figure_points[name] = rec.figure_points.get(name, 0) + int(prow["goals"])

    def standings_table(self) -> List[Dict[str, Any]]:
        rows = []
        for name, rec in self.season.records.items():
            gp = max(1, rec.games_played)
            tacc = self.team_season_stats[name]
            mtot = max(1, tacc["matches_total"])
            poss_denom = max(1, tacc["possession_turns"] + tacc["opp_possession_turns"])
            pstats = list(self.player_season_stats[name].values())
            team_obj = self.teams_by_name[name]
            fig_lookup = {f.name: f for f in team_obj.roster}

            rot_starters = [p for p in pstats if p["origin_role"] == "Starter" and p["type"] != "biker"]
            rot_subs = [p for p in pstats if p["origin_role"] == "Sub" and p["type"] != "biker"]
            st_final_rtg = [fig_lookup[p["name"]].overall_rating for p in rot_starters if p["name"] in fig_lookup]
            sb_final_rtg = [fig_lookup[p["name"]].overall_rating for p in rot_subs if p["name"] in fig_lookup]

            rows.append({
                "team": name,
                "ai_profile": self.ai_by_name[name],
                "gp": rec.games_played,
                "matches_total": tacc["matches_total"],
                "w": rec.wins,
                "l": rec.losses,
                "t": rec.draws,
                "pf": rec.points_scored,
                "pa": rec.points_allowed,
                "diff": rec.points_scored - rec.points_allowed,
                "win_pct": round((rec.wins + 0.5 * rec.draws) / gp, 3),
                "shots": tacc["shots"],
                "goals_all_stages": tacc["goals"],
                "shot_accuracy_pct": round(100.0 * tacc["goals"] / tacc["shots"], 1) if tacc["shots"] else 0.0,
                "possession_pct": round(100.0 * tacc["possession_turns"] / poss_denom, 1),
                "activations": tacc["activations"],
                "swoops": tacc["swoops"],
                "assaults": tacc["assaults"],
                "brawls_won": tacc["brawls_won"],
                "steals": tacc["steals"],
                "penalties": tacc["penalties"],
                "pim": tacc["pim"],
                "casualties": tacc["casualties"],
                "sub_ins_per_game": round(tacc["sub_ins"] / mtot, 1),
                "rests_per_game": round(tacc["rests"] / mtot, 1),
                "starter_avg_rating": round(sum(st_final_rtg) / max(1, len(st_final_rtg)), 2),
                "sub_avg_rating": round(sum(sb_final_rtg) / max(1, len(sb_final_rtg)), 2),
                "starter_mpg": round(
                    sum(p["minutes"] for p in rot_starters) / max(1, len(rot_starters) * mtot), 1
                ),
                "sub_mpg": round(
                    sum(p["minutes"] for p in rot_subs) / max(1, len(rot_subs) * mtot), 1
                ),
                "subs_with_minutes": sum(1 for p in rot_subs if p["minutes"] > 0),
            })
        rows.sort(key=lambda r: (r["w"], r["diff"], r["pf"]), reverse=True)
        return rows

    def format_standings(self) -> str:
        lines = [
            f"=== Roozerball League Standings (Season {self.season.season_number}, Round {self.current_round}/{len(self.schedule)}) ===",
            f"{'#':>2}  {'Team':<18} {'AI':<16} {'GP':>2}  {'W':>2} {'L':>2} {'T':>2}  {'PF':>3} {'PA':>3} {'DIFF':>4}",
            "-" * 70,
        ]
        for rank, r in enumerate(self.standings_table(), 1):
            lines.append(
                f"{rank:>2}  {r['team']:<18} {r['ai_profile']:<16} {r['gp']:>2}  "
                f"{r['w']:>2} {r['l']:>2} {r['t']:>2}  {r['pf']:>3} {r['pa']:>3} {r['diff']:>+4}"
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Full League & Team-by-Team Roster / Sub Rotation Analytics & Export
    # ------------------------------------------------------------------

    def compile_player_table(self, team_name: Optional[str] = None) -> List[Dict[str, Any]]:
        """Compile enriched season rows for all players (or a single team)."""
        type_order = {"bruiser": 0, "speeder": 1, "catcher": 2, "biker": 3}
        names = [team_name] if team_name is not None else [r["team"] for r in self.standings_table()]
        out: List[Dict[str, Any]] = []

        for tname in names:
            team_obj = self.teams_by_name[tname]
            mtot = max(1, self.team_season_stats[tname]["matches_total"])
            fig_lookup = {f.name: f for f in team_obj.roster}
            rows: List[Dict[str, Any]] = []
            for fname, ps in self.player_season_stats[tname].items():
                fig = fig_lookup.get(fname)
                init_spd, init_skl, init_com, init_tgh = ps["initial_stats"]
                if fig is not None:
                    cur_rtg = fig.overall_rating
                    cur_skl, cur_com, cur_tgh = fig.base_skill, fig.base_combat, fig.base_toughness
                    spd_disp = _fig_speed_display(fig)
                    status_str = (
                        "DEAD"
                        if fig.status == FigureStatus.DEAD
                        else (f"susp({fig.games_suspended}g)" if getattr(fig, "games_suspended", 0) > 0 else "healthy")
                    )
                else:
                    cur_rtg = ps["initial_rating"]
                    cur_skl, cur_com, cur_tgh = init_skl, init_com, init_tgh
                    spd_disp = init_spd
                    status_str = "inactive"

                upgrades = []
                if cur_skl > init_skl:
                    upgrades.append(f"+{cur_skl - init_skl} SKL")
                if cur_com > init_com:
                    upgrades.append(f"+{cur_com - init_com} COM")
                if cur_tgh > init_tgh:
                    upgrades.append(f"+{cur_tgh - init_tgh} TGH")

                rows.append({
                    "team": tname,
                    "name": fname,
                    "origin_role": ps["origin_role"],
                    "type": ps["type"],
                    "initial_rating": ps["initial_rating"],
                    "final_rating": cur_rtg,
                    "rating_delta": cur_rtg - ps["initial_rating"],
                    "speed_display": spd_disp,
                    "base_skill": cur_skl,
                    "base_combat": cur_com,
                    "base_toughness": cur_tgh,
                    "upgrades": ", ".join(upgrades),
                    "team_matches": self.team_season_stats[tname]["matches_total"],
                    "gp": ps["gp"],
                    "regular_gp": ps["regular_gp"],
                    "gs": ps["gs"],
                    "games_missed": ps["games_missed"],
                    "minutes": ps["minutes"],
                    "mpg_team": round(ps["minutes"] / mtot, 1),
                    "mpg_played": round(ps["minutes"] / max(1, ps["gp"]), 1) if ps["gp"] else 0.0,
                    "sub_ins": ps["sub_ins"],
                    "rests": ps["rests"],
                    "goals": ps["goals"],
                    "shots": ps["shots"],
                    "shot_accuracy_pct": round(100.0 * ps["goals"] / ps["shots"], 1) if ps["shots"] else 0.0,
                    "catches": ps["catches"],
                    "handoffs": ps["handoffs"],
                    "swoops": ps["swoops"],
                    "penalties": ps["penalties"],
                    "pim": ps["pim"],
                    "status": status_str,
                })

            rows.sort(
                key=lambda r: (
                    0 if r["origin_role"] == "Starter" else 1,
                    type_order.get(r["type"], 9),
                    -r["final_rating"],
                    r["name"],
                )
            )
            out.extend(rows)
        return out

    def compile_league_stats(self) -> Dict[str, Any]:
        """Return the complete structured league report dictionary."""
        standings = self.standings_table()
        all_players = self.compile_player_table()
        teams_detail = {
            r["team"]: {
                "summary": r,
                "players": [p for p in all_players if p["team"] == r["team"]],
            }
            for r in standings
        }
        return {
            "season_number": self.season.season_number,
            "seed": self.seed,
            "time_compression": self.time_compression,
            "rounds_played": self.current_round,
            "champion": self.champion,
            "standings": standings,
            "fixtures": [
                {
                    "round": m.round_number,
                    "stage": m.stage,
                    "home": m.home_name,
                    "visitor": m.visitor_name,
                    "home_score": m.home_score,
                    "visitor_score": m.visitor_score,
                    "overtime": m.overtime,
                    "home_shots": m.home_shots,
                    "visitor_shots": m.visitor_shots,
                    "home_penalties": m.home_penalties,
                    "visitor_penalties": m.visitor_penalties,
                }
                for m in self.results
            ],
            "progression_log": list(self.progression_log),
            "teams": teams_detail,
        }

    def format_league_report(self) -> str:
        """Build a full human-readable season report with team-by-team starter/sub breakdowns."""
        standings = self.standings_table()
        all_players = self.compile_player_table()

        lines: List[str] = [
            "=" * 118,
            f"ROOZERBALL FULL LEAGUE & ROSTER ANALYTICS REPORT (Season {self.season.season_number})",
            f"Teams: {len(self.team_names)} | Regular Rounds: {self.current_round}/{len(self.schedule)} | "
            f"Total Matches Played: {len(self.results)} | Champion: {self.champion or 'TBD'}",
            "=" * 118,
            "",
            self.format_standings(),
            "",
            "TEAM TACTICAL & STARTER-vs-SUB ROTATION SUMMARY (All Matches incl. Playoffs)",
            "-" * 118,
            f"{'Team':<18} {'AI':<15} {'GM':>2} {'GF-GA':<7} {'SH(ACC%)':<11} {'POSS%':>5} "
            f"{'SWP':>4} {'ASLT':>4} {'PEN(PIM)':>9}  "
            f"{'StartRTG/MPG':<13} {'SubRTG/MPG':<12} {'SubsUsed':>8} {'Rests/Gm':>8}",
        ]
        for r in standings:
            gf_ga = f"{r['goals_all_stages']}-{r['pa']}"
            sh_acc = f"{r['shots']}({r['shot_accuracy_pct']}%)"
            pen_pim = f"{r['penalties']}({r['pim']}m)"
            st_col = f"{r['starter_avg_rating']:.1f}/{r['starter_mpg']:.1f}m"
            sb_col = f"{r['sub_avg_rating']:.1f}/{r['sub_mpg']:.1f}m"
            subs_col = f"{r['subs_with_minutes']}/7"
            lines.append(
                f"{r['team']:<18} {r['ai_profile']:<15} {r['matches_total']:>2} {gf_ga:<7} {sh_acc:<11} "
                f"{r['possession_pct']:>4.1f}% {r['swoops']:>4} {r['assaults']:>4} {pen_pim:>9}  "
                f"{st_col:<13} {sb_col:<12} {subs_col:>8} {r['rests_per_game']:>8.1f}"
            )

        # League Leaders
        top_scorers = sorted(all_players, key=lambda p: (p["goals"], p["shots"], p["minutes"]), reverse=True)[:10]
        top_subs = sorted(
            (p for p in all_players if p["origin_role"] == "Sub"),
            key=lambda p: (p["minutes"], p["goals"], p["sub_ins"]),
            reverse=True,
        )[:10]
        top_pim = sorted(all_players, key=lambda p: (p["pim"], p["penalties"]), reverse=True)[:8]

        lines.extend([
            "",
            "LEAGUE LEADERS — TOP SCORERS",
            "-" * 118,
        ])
        for idx, p in enumerate(top_scorers, 1):
            lines.append(
                f"  {idx:>2}. {p['name']:<22} ({p['team']:<16}, {p['origin_role']:<7}, RTG {p['final_rating']}) — "
                f"{p['goals']} goals on {p['shots']} shots ({p['shot_accuracy_pct']}%), {p['minutes']} min ({p['gp']} GP)"
            )

        lines.extend([
            "",
            "LEAGUE LEADERS — TOP BENCH SUBS BY TRACK MINUTES",
            "-" * 118,
        ])
        for idx, p in enumerate(top_subs, 1):
            lines.append(
                f"  {idx:>2}. {p['name']:<22} ({p['team']:<16}, {p['type']:<7}, RTG {p['initial_rating']}→{p['final_rating']}) — "
                f"{p['minutes']} min across {p['gp']} GP ({p['gs']} GS, {p['sub_ins']} sub-ins), {p['goals']}G/{p['shots']}SH"
            )

        if any(p["pim"] > 0 for p in top_pim):
            lines.extend([
                "",
                "LEAGUE LEADERS — PENALTY MINUTES (SIN BIN)",
                "-" * 118,
            ])
            for idx, p in enumerate([x for x in top_pim if x["pim"] > 0], 1):
                lines.append(
                    f"  {idx:>2}. {p['name']:<22} ({p['team']:<16}, {p['type']:<7}) — "
                    f"{p['penalties']} penalties ({p['pim']} min)"
                )

        # Playoff results
        playoffs = [m for m in self.results if m.stage != "regular"]
        if playoffs:
            lines.extend(["", "PLAYOFF BRACKET RESULTS", "-" * 118])
            for m in playoffs:
                ot = " (OT)" if m.overtime else ""
                lbl = "Grand Final" if m.stage == "grand_final" else "Semifinal  "
                lines.append(
                    f"  {lbl}: {m.home_name} {m.home_score} - {m.visitor_score} {m.visitor_name}{ot}  "
                    f"(Shots {m.home_shots}-{m.visitor_shots}, Pen {m.home_penalties}-{m.visitor_penalties})"
                )

        # Full Team-by-Team 20-Player Rosters
        lines.extend([
            "",
            "=" * 118,
            "TEAM-BY-TEAM FULL 20-PLAYER ROSTER, SUB ROTATION & RATING PROGRESSION",
            "=" * 118,
        ])
        for r in standings:
            tname = r["team"]
            tplayers = [p for p in all_players if p["team"] == tname]
            lines.extend([
                "",
                f"### {tname.upper()} ({r['ai_profile']}) — Record {r['w']}-{r['l']}-{r['t']} | "
                f"PF-PA {r['pf']}-{r['pa']} | Skater/Catcher Starters {r['starter_avg_rating']:.1f} RTG ({r['starter_mpg']:.1f} MPG) "
                f"vs Subs {r['sub_avg_rating']:.1f} RTG ({r['sub_mpg']:.1f} MPG)",
                "-" * 118,
                f"  {'Player':<22} {'Role':<7} {'Type':<7} {'RTG':<7} {'SPD/SKL/COM/TGH':<15} "
                f"{'GP':>2} {'GS':>2} {'MIN':>4} {'MPG':>5} {'IN':>3} {'RST':>3} "
                f"{'G':>2} {'SH':>2} {'CT':>2} {'HO':>2} {'SWP':>3} {'PEN(PIM)':>8} {'MISS':>4}  {'H13 / Status'}",
            ])
            for p in tplayers:
                rtg_str = (
                    f"{p['initial_rating']}→{p['final_rating']}"
                    if p["rating_delta"] != 0
                    else f"{p['final_rating']}"
                )
                stat_str = f"{p['speed_display']}/{p['base_skill']}/{p['base_combat']}/{p['base_toughness']}"
                pen_str = f"{p['penalties']}({p['pim']}m)" if p["penalties"] else "0"
                notes = p["upgrades"] if p["upgrades"] else p["status"]
                if p["upgrades"] and p["status"] != "healthy":
                    notes = f"{p['upgrades']} [{p['status']}]"
                lines.append(
                    f"  {p['name']:<22} {p['origin_role']:<7} {p['type']:<7} {rtg_str:<7} {stat_str:<15} "
                    f"{p['gp']:>2} {p['gs']:>2} {p['minutes']:>4} {p['mpg_team']:>5.1f} {p['sub_ins']:>3} {p['rests']:>3} "
                    f"{p['goals']:>2} {p['shots']:>2} {p['catches']:>2} {p['handoffs']:>2} {p['swoops']:>3} "
                    f"{pen_str:>8} {p['games_missed']:>4}  {notes}"
                )

        if self.progression_log:
            lines.extend([
                "",
                f"OFF-SEASON H13 STAT PROGRESSION LOG ({len(self.progression_log)} awards)",
                "-" * 118,
            ])
            for item in self.progression_log:
                lines.append(f"  * {item}")

        lines.append("")
        return "\n".join(lines)

    def export_league_stats(self, directory: str | Path = "logs") -> Dict[str, Path]:
        """Export full league report (.txt), structured data (.json), and CSVs (_teams.csv, _players.csv)."""
        out_dir = Path(directory)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = f"roozerball_league_s{self.season.season_number}_{stamp}"

        txt_path = out_dir / f"{stem}.txt"
        json_path = out_dir / f"{stem}.json"
        teams_csv = out_dir / f"{stem}_teams.csv"
        players_csv = out_dir / f"{stem}_players.csv"

        txt_path.write_text(self.format_league_report(), encoding="utf-8")
        compiled = self.compile_league_stats()
        json_path.write_text(json.dumps(compiled, indent=2), encoding="utf-8")

        team_rows = compiled["standings"]
        if team_rows:
            with teams_csv.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(team_rows[0].keys()))
                writer.writeheader()
                writer.writerows(team_rows)

        player_rows = self.compile_player_table()
        if player_rows:
            with players_csv.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(player_rows[0].keys()))
                writer.writeheader()
                writer.writerows(player_rows)

        return {
            "txt": txt_path,
            "json": json_path,
            "teams_csv": teams_csv,
            "players_csv": players_csv,
        }
