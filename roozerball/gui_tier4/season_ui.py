"""Graphical Season & Franchise Hub UI for Pygame-CE & WebAssembly (v0.9+).

Provides a full-screen interactive Season Hub inside the main game window:
  * Tab 1 — Standings & Schedule: 10-team table, next round fixtures,
    [Play My Match Live], [Sim Next Round], [Sim Season/Playoffs], [Export Stats]
  * Tab 2 — My Roster & Lineup (20 Players): click any Starter and Sub of the
    same role group to swap starting lineup vs bench, inspect ratings/minutes/
    injuries, and click [+SKL] / [+COM] / [+TGH] buttons during the H13 Off-Season!
  * Tab 3 — League Leaders & Playoffs: Top Scorers, Top Bench Subs, Sin-Bin
    leaders, Playoff Bracket results, and [Start Next Season (H14)]!
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

import pygame

from roozerball.gui_tier4.constants import (
    FONT_SIZE_BODY,
    FONT_SIZE_HEADER,
    FONT_SIZE_SMALL,
    FONT_SIZE_TITLE,
    PANEL_BG,
    PANEL_BORDER,
    TEXT_ACCENT,
    TEXT_DANGER,
    TEXT_HIGHLIGHT,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    TEXT_SUCCESS,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
)
from roozerball.gui_tier4.ui import Button, _draw_rounded_rect, _font, _mono
from roozerball.league import LeagueManager


class SeasonHubOverlay:
    """Full-window graphical Franchise & League Manager screen."""

    def __init__(
        self,
        league: LeagueManager,
        on_start_live_match: Callable[[Dict[str, Any]], None],
        on_close: Callable[[], None],
    ) -> None:
        self.league = league
        self._on_start_live_match = on_start_live_match
        self._on_close = on_close

        self.tab: str = "standings"  # "standings" | "roster" | "leaders"
        self.status_banner: str = (
            f"Managing {self.user_team} — Season {self.league.season.season_number}"
        )
        self._selected_roster_player: Optional[str] = None
        self._click_zones: List[Tuple[pygame.Rect, Callable[[], None]]] = []
        self.buttons: List[Button] = []
        self._rebuild_buttons()

    @property
    def user_team(self) -> str:
        return self.league.user_team or self.league.team_names[0]

    def _set_tab(self, tab_name: str) -> None:
        self.tab = tab_name
        self._selected_roster_player = None
        self._rebuild_buttons()

    def _cycle_user_team(self) -> None:
        names = self.league.team_names
        idx = (names.index(self.user_team) + 1) % len(names) if self.user_team in names else 0
        self.league.user_team = names[idx]
        self._selected_roster_player = None
        self.status_banner = f"Switched franchise club to {self.user_team}!"
        self._rebuild_buttons()

    def _rebuild_buttons(self) -> None:
        self.buttons = [
            Button(pygame.Rect(30, 56, 175, 30), "1. Standings & Round", lambda: self._set_tab("standings")),
            Button(pygame.Rect(215, 56, 185, 30), "2. My Roster & Subs", lambda: self._set_tab("roster")),
            Button(pygame.Rect(410, 56, 185, 30), "3. Leaders & Playoffs", lambda: self._set_tab("leaders")),
            Button(pygame.Rect(615, 56, 170, 30), f"Club: {self.user_team[:11]}", self._cycle_user_team),
            Button(pygame.Rect(WINDOW_WIDTH - 155, 16, 125, 32), "Back to Match", self._on_close),
        ]

        stage, pairings = self.league.next_round_pairings()
        user_in_stage = any(self.user_team in pair for pair in pairings)

        if stage != "offseason":
            if user_in_stage:
                self.buttons.append(
                    Button(pygame.Rect(805, 56, 170, 30), "Play My Match Live", self._play_my_match)
                )
            btn_lbl = "Sim Next Round" if stage == "regular" else f"Sim {stage.replace('_', ' ').title()}"
            self.buttons.append(
                Button(pygame.Rect(985, 56, 155, 30), btn_lbl, self._sim_next_stage)
            )
            self.buttons.append(
                Button(pygame.Rect(1150, 56, 155, 30), "Sim Rest of Season", self._sim_to_offseason)
            )
        else:
            self.buttons.append(
                Button(pygame.Rect(805, 56, 220, 30), "Start Next Season (H14)", self._advance_next_season)
            )

        self.buttons.append(
            Button(pygame.Rect(1315, 56, 155, 30), "Export League CSV", self._export_league)
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _play_my_match(self) -> None:
        ctx = self.league.start_live_round_for_team(self.user_team)
        if ctx is None:
            self._check_offseason_ready()
            self._rebuild_buttons()
            return
        self._on_start_live_match(ctx)

    def _sim_next_stage(self) -> None:
        stage, pairings = self.league.next_round_pairings()
        if stage == "regular":
            matches = self.league.play_next_round()
            scores = ", ".join(f"{m.home_name} {m.home_score}-{m.visitor_score} {m.visitor_name}" for m in matches)
            self.status_banner = f"Round {self.league.current_round} complete: {scores}"
        elif stage in ("semifinal", "grand_final"):
            round_num = len(self.league.schedule) + (1 if stage == "semifinal" else 2)
            played = []
            for h, v in pairings:
                sm = self.league._play_fixture(h, v, round_num, stage=stage, allow_draw=False)
                self.league.results.append(sm)
                played.append(sm)
            self.league._update_playoff_bracket_after_stage(stage)
            scores = ", ".join(f"{m.home_name} {m.home_score}-{m.visitor_score} {m.visitor_name}" for m in played)
            self.status_banner = f"{stage.replace('_', ' ').title()}: {scores}"
        self._check_offseason_ready()
        self._rebuild_buttons()

    def _sim_to_offseason(self) -> None:
        if self.league.current_round < len(self.league.schedule):
            self.league.play_full_regular_season()
        while True:
            stage, _ = self.league.next_round_pairings()
            if stage == "offseason":
                break
            self._sim_next_stage()
        self._check_offseason_ready()
        self.status_banner = (
            f"Season {self.league.season.season_number} Champion: {self.league.champion}! "
            f"Check 'My Roster & Subs' to spend any H13 stat upgrades."
        )
        self._rebuild_buttons()

    def _check_offseason_ready(self) -> None:
        stage, _ = self.league.next_round_pairings()
        if stage == "offseason":
            pend = self.league.prepare_interactive_offseason(human_team=self.user_team)
            if pend:
                self.status_banner = (
                    f"Champion: {self.league.champion}! {self.user_team} earned {sum(pend.values())} H13 stat upgrades "
                    f"— open '2. My Roster & Subs' to assign +SKL/+COM/+TGH!"
                )

    def _advance_next_season(self) -> None:
        msgs = self.league.start_next_season()
        self.status_banner = msgs[-1] if msgs else f"Season {self.league.season.season_number} started!"
        self._rebuild_buttons()

    def _export_league(self) -> None:
        paths = self.league.export_league_stats()
        self.status_banner = f"Exported league report & 200-player CSV to {paths['txt']}"

    def on_live_match_completed(self, summary: Any) -> None:
        ot = " (OT)" if getattr(summary, "overtime", False) else ""
        self.status_banner = (
            f"Final: {summary.home_name} {summary.home_score} - {summary.visitor_score} {summary.visitor_name}{ot}!"
        )
        self._check_offseason_ready()
        self._rebuild_buttons()

    def _on_roster_row_clicked(self, player_name: str) -> None:
        if self._selected_roster_player is None:
            self._selected_roster_player = player_name
            self.status_banner = f"Selected {player_name} — click a matching Starter/Sub to swap lineup spots."
            return
        if self._selected_roster_player == player_name:
            self._selected_roster_player = None
            self.status_banner = "Cleared selection."
            return
        ok, msg = self.league.swap_lineup_players(self.user_team, self._selected_roster_player, player_name)
        self._selected_roster_player = None
        self.status_banner = msg

    def _on_spend_upgrade(self, fig_name: str, stat: str) -> None:
        ok, msg = self.league.spend_player_upgrade(self.user_team, fig_name, stat)
        self.status_banner = msg

    # ------------------------------------------------------------------
    # Input & Rendering
    # ------------------------------------------------------------------

    def handle_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.MOUSEMOTION:
            for btn in self.buttons:
                btn.handle_motion(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for btn in self.buttons:
                if btn.rect.collidepoint(event.pos) and btn.callback is not None:
                    btn.callback()
                    return
            for rect, cb in list(self._click_zones):
                if rect.collidepoint(event.pos):
                    cb()
                    return
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self._on_close()

    def draw(self, surface: pygame.Surface) -> None:
        self._click_zones.clear()
        backdrop = pygame.Surface((WINDOW_WIDTH, WINDOW_HEIGHT), pygame.SRCALPHA)
        backdrop.fill((10, 14, 24, 246))
        surface.blit(backdrop, (0, 0))

        font_hdr = _font(FONT_SIZE_HEADER, bold=True)
        font_title = _font(FONT_SIZE_TITLE, bold=True)
        font_body = _font(FONT_SIZE_BODY)

        title = font_hdr.render(
            f"ROOZERBALL FRANCHISE & LEAGUE HUB — SEASON {self.league.season.season_number}",
            True,
            TEXT_ACCENT,
        )
        surface.blit(title, (30, 18))

        champ_txt = f"Champion: {self.league.champion}" if self.league.champion else f"Round {self.league.current_round}/{len(self.league.schedule)}"
        sub = font_title.render(f"Your Club: {self.user_team}   |   {champ_txt}", True, TEXT_HIGHLIGHT)
        surface.blit(sub, (650, 20))

        for btn in self.buttons:
            btn.draw(surface)

        # Status banner bar
        banner_rect = pygame.Rect(30, 94, WINDOW_WIDTH - 60, 28)
        _draw_rounded_rect(surface, (20, 28, 46), banner_rect, 6)
        _draw_rounded_rect(surface, PANEL_BORDER, banner_rect, 6, 1)
        b_surf = font_body.render(self.status_banner[:135], True, TEXT_HIGHLIGHT)
        surface.blit(b_surf, (42, 100))

        if self.tab == "standings":
            self._draw_standings_tab(surface)
        elif self.tab == "roster":
            self._draw_roster_tab(surface)
        else:
            self._draw_leaders_tab(surface)

    def _draw_standings_tab(self, surface: pygame.Surface) -> None:
        left_rect = pygame.Rect(30, 132, 910, WINDOW_HEIGHT - 152)
        right_rect = pygame.Rect(955, 132, WINDOW_WIDTH - 985, WINDOW_HEIGHT - 152)
        _draw_rounded_rect(surface, PANEL_BG, left_rect, 8)
        _draw_rounded_rect(surface, PANEL_BORDER, left_rect, 8, 1)
        _draw_rounded_rect(surface, PANEL_BG, right_rect, 8)
        _draw_rounded_rect(surface, PANEL_BORDER, right_rect, 8, 1)

        f_hdr = _font(FONT_SIZE_TITLE, bold=True)
        mono = _mono(FONT_SIZE_SMALL)
        mono_b = _mono(FONT_SIZE_SMALL, bold=True)

        surface.blit(f_hdr.render("League Standings & Starter/Sub Minutes", True, TEXT_ACCENT), (46, 144))
        header = (
            f"{'#':>2} {'Team':<17} {'AI':<15} {'GP':>2} {'W-L-T':<7} {'PF-PA':<6} {'DIFF':>4} "
            f"{'SH%':>5} {'PEN':>3}  {'StartRTG/MPG':<12} {'SubRTG/MPG':<11}"
        )
        surface.blit(mono_b.render(header, True, TEXT_SECONDARY), (46, 174))

        y = 198
        for idx, r in enumerate(self.league.standings_table(), 1):
            is_user = r["team"] == self.user_team
            if is_user:
                hl = pygame.Rect(40, y - 2, 890, 22)
                pygame.draw.rect(surface, (32, 54, 88), hl, border_radius=4)
            wlt = f"{r['w']}-{r['l']}-{r['t']}"
            pfpa = f"{r['pf']}-{r['pa']}"
            st_c = f"{r['starter_avg_rating']:.1f}/{r['starter_mpg']:.1f}m"
            sb_c = f"{r['sub_avg_rating']:.1f}/{r['sub_mpg']:.1f}m"
            line = (
                f"{idx:>2} {r['team']:<17} {r['ai_profile']:<15} {r['gp']:>2} {wlt:<7} {pfpa:<6} "
                f"{r['diff']:>+4} {r['shot_accuracy_pct']:>4.0f}% {r['penalties']:>3}  {st_c:<12} {sb_c:<11}"
            )
            col = TEXT_HIGHLIGHT if is_user else (TEXT_SUCCESS if idx <= 4 else TEXT_PRIMARY)
            surface.blit((mono_b if is_user else mono).render(line, True, col), (46, y))
            y += 26

        surface.blit(
            _font(FONT_SIZE_SMALL).render("Top 4 clubs (green) qualify for the Semifinals & Grand Final.", True, TEXT_SECONDARY),
            (46, y + 10),
        )

        # Right card: Next Fixtures + Recent Results
        stage, pairings = self.league.next_round_pairings()
        stage_lbl = (
            f"Upcoming Round {self.league.current_round + 1} Fixtures"
            if stage == "regular"
            else f"Stage: {stage.replace('_', ' ').title()}"
        )
        surface.blit(f_hdr.render(stage_lbl, True, TEXT_ACCENT), (972, 144))
        ry = 176
        if pairings:
            for h, v in pairings:
                mine = self.user_team in (h, v)
                col = TEXT_HIGHLIGHT if mine else TEXT_PRIMARY
                prefix = ">> " if mine else "   "
                surface.blit(mono_b.render(f"{prefix}{h:<18} vs  {v}", True, col), (972, ry))
                ry += 22
        else:
            surface.blit(mono.render("Season complete! Ready for H13 Upgrades / Next Season.", True, TEXT_SUCCESS), (972, ry))
            ry += 24

        ry += 16
        surface.blit(f_hdr.render("Recent Match Results", True, TEXT_ACCENT), (972, ry))
        ry += 28
        for m in reversed(self.league.results[-16:]):
            ot = " (OT)" if m.overtime else ""
            tag = "GF" if m.stage == "grand_final" else ("SF" if m.stage == "semifinal" else f"R{m.round_number}")
            mine = self.user_team in (m.home_name, m.visitor_name)
            line = f"[{tag:<3}] {m.home_name:<16} {m.home_score:>2} - {m.visitor_score:<2} {m.visitor_name:<16}{ot}"
            surface.blit(mono.render(line, True, TEXT_HIGHLIGHT if mine else TEXT_SECONDARY), (972, ry))
            ry += 20
            if ry > WINDOW_HEIGHT - 44:
                break

    def _draw_roster_tab(self, surface: pygame.Surface) -> None:
        card = pygame.Rect(30, 132, WINDOW_WIDTH - 60, WINDOW_HEIGHT - 152)
        _draw_rounded_rect(surface, PANEL_BG, card, 8)
        _draw_rounded_rect(surface, PANEL_BORDER, card, 8, 1)

        f_hdr = _font(FONT_SIZE_TITLE, bold=True)
        mono = _mono(FONT_SIZE_SMALL)
        mono_b = _mono(FONT_SIZE_SMALL, bold=True)

        pend_map = self.league.pending_upgrades.get(self.user_team, {})
        pend_total = sum(pend_map.values())
        hint = (
            f"Click any Starter and Sub of the same role to swap lineup spots!   "
            f"{'(Pending H13 Upgrades: ' + str(pend_total) + ' — click +SKL/+COM/+TGH!)' if pend_total else ''}"
        )
        surface.blit(f_hdr.render(f"{self.user_team} — 20-Player Roster & Lineup Manager", True, TEXT_ACCENT), (46, 142))
        surface.blit(_font(FONT_SIZE_BODY).render(hint, True, TEXT_HIGHLIGHT), (500, 144))

        hdr = (
            f"{'Lineup':<8} {'Player':<22} {'Type':<8} {'RTG':<7} {'SPD/SKL/COM/TGH':<16} "
            f"{'GP':>2} {'GS':>2} {'MIN':>4} {'MPG':>5} {'IN':>3} {'RST':>3} "
            f"{'G':>2} {'SH':>2} {'CT':>2} {'SWP':>3} {'PEN(PIM)':>8}  {'Status / H13'}"
        )
        surface.blit(mono_b.render(hdr, True, TEXT_SECONDARY), (46, 174))

        starters_set = set(self.league.custom_starters.get(self.user_team, []))
        players = self.league.compile_player_table(team_name=self.user_team)
        players.sort(
            key=lambda p: (
                0 if p["name"] in starters_set else 1,
                {"bruiser": 0, "speeder": 1, "catcher": 2, "biker": 3}.get(p["type"], 9),
                -p["final_rating"],
            )
        )

        y = 198
        for p in players:
            pname = p["name"]
            is_st = pname in starters_set
            is_sel = pname == self._selected_roster_player
            row_rect = pygame.Rect(42, y - 2, 1140, 24)
            if is_sel:
                pygame.draw.rect(surface, (58, 92, 145), row_rect, border_radius=4)
            elif is_st:
                pygame.draw.rect(surface, (24, 38, 62), row_rect, border_radius=4)

            self._click_zones.append((row_rect, lambda n=pname: self._on_roster_row_clicked(n)))

            role_lbl = "STARTER" if is_st else "SUB"
            rtg_s = f"{p['initial_rating']}->{p['final_rating']}" if p["rating_delta"] else str(p["final_rating"])
            stats_s = f"{p['speed_display']}/{p['base_skill']}/{p['base_combat']}/{p['base_toughness']}"
            pen_s = f"{p['penalties']}({p['pim']}m)" if p["penalties"] else "0"
            note_s = p["upgrades"] if p["upgrades"] else p["status"]
            line = (
                f"{role_lbl:<8} {pname:<22} {p['type']:<8} {rtg_s:<7} {stats_s:<16} "
                f"{p['gp']:>2} {p['gs']:>2} {p['minutes']:>4} {p['mpg_team']:>5.1f} {p['sub_ins']:>3} {p['rests']:>3} "
                f"{p['goals']:>2} {p['shots']:>2} {p['catches']:>2} {p['swoops']:>3} {pen_s:>8}  {note_s}"
            )
            col = TEXT_SUCCESS if is_st else TEXT_PRIMARY
            if p["status"] != "healthy":
                col = TEXT_DANGER
            surface.blit((mono_b if is_st else mono).render(line, True, col), (46, y + 2))

            # H13 interactive upgrade buttons if player has unspent progression points
            pts = pend_map.get(pname, 0)
            if pts > 0:
                bx = 1195
                for stat_key, lbl in (("skill", "+SKL"), ("combat", "+COM"), ("toughness", "+TGH")):
                    brect = pygame.Rect(bx, y - 1, 58, 21)
                    _draw_rounded_rect(surface, (36, 98, 64), brect, 4)
                    _draw_rounded_rect(surface, (110, 235, 155), brect, 4, 1)
                    surface.blit(mono_b.render(lbl, True, (255, 255, 255)), (bx + 8, y + 2))
                    self._click_zones.append(
                        (brect, lambda n=pname, sk=stat_key: self._on_spend_upgrade(n, sk))
                    )
                    bx += 64

            y += 27

    def _draw_leaders_tab(self, surface: pygame.Surface) -> None:
        card = pygame.Rect(30, 132, WINDOW_WIDTH - 60, WINDOW_HEIGHT - 152)
        _draw_rounded_rect(surface, PANEL_BG, card, 8)
        _draw_rounded_rect(surface, PANEL_BORDER, card, 8, 1)

        f_hdr = _font(FONT_SIZE_TITLE, bold=True)
        mono = _mono(FONT_SIZE_SMALL)
        all_p = self.league.compile_player_table()

        top_g = sorted(all_p, key=lambda p: (p["goals"], p["shots"], p["minutes"]), reverse=True)[:12]
        top_sub = sorted(
            (p for p in all_p if p["origin_role"] == "Sub"),
            key=lambda p: (p["minutes"], p["goals"], p["sub_ins"]),
            reverse=True,
        )[:12]
        top_pim = sorted(all_p, key=lambda p: (p["pim"], p["penalties"]), reverse=True)[:10]

        surface.blit(f_hdr.render("Top Goal Scorers", True, TEXT_ACCENT), (48, 148))
        y = 178
        for i, p in enumerate(top_g, 1):
            col = TEXT_HIGHLIGHT if p["team"] == self.user_team else TEXT_PRIMARY
            surface.blit(
                mono.render(
                    f"{i:>2}. {p['name']:<21} ({p['team']:<15}) RTG {p['final_rating']:>2} | "
                    f"{p['goals']:>2}G / {p['shots']:>2}SH ({p['minutes']}m)",
                    True,
                    col,
                ),
                (48, y),
            )
            y += 22

        surface.blit(f_hdr.render("Top Impact Bench Subs (Track Minutes)", True, TEXT_ACCENT), (540, 148))
        y = 178
        for i, p in enumerate(top_sub, 1):
            col = TEXT_HIGHLIGHT if p["team"] == self.user_team else TEXT_PRIMARY
            surface.blit(
                mono.render(
                    f"{i:>2}. {p['name']:<21} ({p['team']:<15}) RTG {p['final_rating']:>2} | "
                    f"{p['minutes']:>3}m ({p['sub_ins']} in, {p['goals']}G)",
                    True,
                    col,
                ),
                (540, y),
            )
            y += 22

        surface.blit(f_hdr.render("Sin-Bin Leaders (PIM) & Playoffs", True, TEXT_ACCENT), (1040, 148))
        y = 178
        for i, p in enumerate(top_pim, 1):
            if p["pim"] <= 0:
                continue
            col = TEXT_DANGER if p["team"] == self.user_team else TEXT_PRIMARY
            surface.blit(
                mono.render(f"{i:>2}. {p['name']:<20} ({p['team']:<12}) {p['penalties']} pen ({p['pim']}m)", True, col),
                (1040, y),
            )
            y += 21

        y += 18
        playoffs = [m for m in self.league.results if m.stage != "regular"]
        surface.blit(f_hdr.render("Playoff Bracket", True, TEXT_SUCCESS), (1040, y))
        y += 28
        if not playoffs:
            surface.blit(mono.render("Complete 10 regular rounds to seed Top 4 Playoffs.", True, TEXT_SECONDARY), (1040, y))
        else:
            for m in playoffs:
                ot = " (OT)" if m.overtime else ""
                lbl = "Grand Final" if m.stage == "grand_final" else "Semifinal  "
                surface.blit(
                    mono.render(f"{lbl}: {m.home_name} {m.home_score}-{m.visitor_score} {m.visitor_name}{ot}", True, TEXT_HIGHLIGHT),
                    (1040, y),
                )
                y += 22
