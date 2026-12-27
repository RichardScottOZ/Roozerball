"""Full 10-team League & Playoff Season runner built on engine.season (v0.7+).

Implements Rules H10–H14 across a complete 10-round schedule using the
official Australian league teams from ``docs/league_teams.md``:
standings table, per-figure scoring & casualty tracking, between-game repairs &
suspensions, 4-team playoffs + Grand Final (with sudden-death overtime), and
off-season stat progression & veteran aging.
"""
from __future__ import annotations

from dataclasses import dataclass, field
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


@dataclass
class LeagueManager:
    """Orchestrates a multi-team Roozerball season and playoffs."""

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

        for idx, name in enumerate(self.team_names):
            team = Team(side=TeamSide.HOME, name=name)
            team.generate_roster()
            team.select_starting_lineup()
            self.teams_by_name[name] = team
            self.ai_by_name[name] = TEAM_AI_PROFILES[idx % len(TEAM_AI_PROFILES)]
            self.season.add_team(team)

        self.schedule: List[List[Tuple[str, str]]] = self._build_10_game_schedule()
        self.current_round: int = 0
        self.results: List[MatchSummary] = []
        self.champion: Optional[str] = None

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

        match_msgs: List[str] = []
        guard = 0
        while not game.game_over and guard < 240:
            for res in game.play_turn():
                match_msgs.extend(res.messages)
            guard += 1

        overtime = False
        if not allow_draw and game.home_team.score == game.visitor_team.score:
            overtime = True
            # Sudden-death extra period(s) until a goal separates the teams
            ot_turns = 0
            game.game_over = False
            game.time_remaining = 20
            while game.home_team.score == game.visitor_team.score and ot_turns < 60:
                game.game_over = False
                if game.time_remaining <= 1:
                    game.time_remaining = 20
                for res in game.play_turn():
                    match_msgs.extend(res.messages)
                ot_turns += 1
            if game.home_team.score == game.visitor_team.score:
                # Tiebreaker shoot-off coin/skill edge to higher seed (home)
                game.home_team.add_score(1)

        h_score, v_score = game.home_team.score, game.visitor_team.score

        # Sync rosters & stats back to persistent League teams
        self._sync_post_match(game.home_team, home_src, match_msgs)
        self._sync_post_match(game.visitor_team, vis_src, match_msgs)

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
        )

    @staticmethod
    def _prepare_team_for_match(source: Team, match_team: Team, side: TeamSide) -> None:
        available = [
            f for f in source.roster
            if f.status != FigureStatus.DEAD and getattr(f, "games_suspended", 0) <= 0
        ]
        for f in available:
            f.team = side
            f.status = FigureStatus.STANDING
            f.is_ejected = False
            f.penalty_time = 0
            f.shaken_time = 0
            f.rest_time = 0
            f.rest()
            f.reset_turn()
        match_team.roster = list(available)
        match_team.penalty_box.clear()
        match_team.injured_out.clear()
        match_team.score = 0
        match_team.select_starting_lineup()

    def _sync_post_match(self, match_team: Team, source: Team, messages: List[str]) -> None:
        rec = self.season.records[source.name]
        for fig in match_team.active_figures:
            rec.figure_games[fig.name] = rec.figure_games.get(fig.name, 0) + 1
        for line in messages:
            if ">>> GOAL! " in line:
                # Format: >>> GOAL! <Name> scores for <side>! ...
                after = line.split(">>> GOAL! ", 1)[1]
                scorer = after.split(" scores for ", 1)[0].strip()
                if any(f.name == scorer for f in source.roster):
                    rec.figure_points[scorer] = rec.figure_points.get(scorer, 0) + 1

    def standings_table(self) -> List[Dict[str, Any]]:
        rows = []
        for name, rec in self.season.records.items():
            gp = max(1, rec.games_played)
            rows.append({
                "team": name,
                "gp": rec.games_played,
                "w": rec.wins,
                "l": rec.losses,
                "t": rec.draws,
                "pf": rec.points_scored,
                "pa": rec.points_allowed,
                "diff": rec.points_scored - rec.points_allowed,
                "win_pct": round((rec.wins + 0.5 * rec.draws) / gp, 3),
            })
        rows.sort(key=lambda r: (r["w"] * 2 + r["t"], r["diff"], r["pf"]), reverse=True)
        return rows

    def format_standings(self) -> str:
        lines = [
            f"=== Roozerball League Standings (Season {self.season.season_number}, Round {self.current_round}/{len(self.schedule)}) ===",
            f"{'#':>2}  {'Team':<18} {'GP':>2}  {'W':>2} {'L':>2} {'T':>2}  {'PF':>3} {'PA':>3} {'DIFF':>4}",
            "-" * 52,
        ]
        for rank, r in enumerate(self.standings_table(), 1):
            lines.append(
                f"{rank:>2}  {r['team']:<18} {r['gp']:>2}  {r['w']:>2} {r['l']:>2} {r['t']:>2}  "
                f"{r['pf']:>3} {r['pa']:>3} {r['diff']:>+4}"
            )
        return "\n".join(lines)
