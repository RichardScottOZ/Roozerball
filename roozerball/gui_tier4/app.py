"""Unified Pygame application for Roozerball (v0.6+).

Consolidates Tiers 2–4 into one application with:
  * Quality presets (Low = Tier 2 fast 2D, Medium = Tier 3, High = Tier 4 realistic)
  * Fixed right/middle-drag pan and single-step mousewheel zoom
  * Cached movement options (no per-frame Dijkstra recomputation)
  * Non-blocking pending_decision state machine (supports CvC, HvC, and 2-Player Hot-Seat!)
  * Configurable AI difficulty (Easy / Normal / Hard)
  * Undo / Redo (Ctrl+Z / Ctrl+Y), JSON Save / Load (Ctrl+S / Ctrl+O), Post-Match Stats
  * WebAssembly / pygbag-compatible ``mainloop_async()`` coroutine
"""
from __future__ import annotations

import asyncio
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame

from roozerball.engine.constants import TeamSide
from roozerball.engine.controllers import AIController
from roozerball.engine.game import Game
from roozerball.engine.persistence import GameEvent, restore_game_from_dict
from roozerball.gui_tier4.constants import (
    BG_COLOR,
    FPS,
    MODE_CVC,
    MODE_HVC,
    SHAKE_CANNON_MAGNITUDE,
    SHAKE_CRASH_MAGNITUDE,
    SHAKE_GOAL_MAGNITUDE,
    WINDOW_HEIGHT,
    WINDOW_TITLE,
    WINDOW_WIDTH,
)
from roozerball.gui_tier4.renderer import BoardRenderer, _slot_center, _square_center
from roozerball.gui_tier4.season_ui import SeasonHubOverlay
from roozerball.gui_tier4.ui import (
    BenchSubDialog,
    ControlBar,
    GameOverDialog,
    MessageDialog,
    NewMatchDialog,
    ScoringDialog,
    SidePanel,
    TacticalChoiceDialog,
    TeamGenDialog,
    clear_dice_log,
)
from roozerball.league import LeagueManager

def _default_quicksave_path() -> Path:
    try:
        return Path.home() / ".roozerball" / "quicksave.json"
    except Exception:
        return Path("/tmp/roozerball_quicksave.json")


MODE_HVH = "Hot-Seat (2P)"
AI_PRESETS = ("easy:balanced", "normal:balanced", "hard:aggressive")
QUICKSAVE_PATH = _default_quicksave_path()


class Tier4App:
    """Unified Desktop & Web UI for Roozerball with Low / Medium / High presets."""

    def __init__(
        self,
        game: Optional[Game] = None,
        quality: str = "high",
        net_client: Optional[Any] = None,
        embedded_server: Optional[Any] = None,
    ) -> None:
        pygame.init()
        pygame.display.set_caption(f"{WINDOW_TITLE} (v1.1)")
        if sys.platform == "emscripten":
            _flags = 0
        else:
            _flags = pygame.RESIZABLE
            if hasattr(pygame, "SCALED"):
                _flags |= pygame.SCALED
        self.screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT), _flags)
        self.clock = pygame.time.Clock()
        self.running = True

        self.game_mode: str = MODE_CVC
        self.ai_index: int = 1  # normal:balanced
        self.game = game or self._create_game("Wombats", "Dropbears")
        self.selected_figure: Optional[Any] = None

        self.renderer = BoardRenderer()
        self.renderer.post_processor.set_quality(quality)
        self.panel = SidePanel()
        self.control_bar = ControlBar()
        self._active_dialog: Optional[Any] = None
        self._season_hub: Optional[SeasonHubOverlay] = None
        self._league: Optional[LeagueManager] = None
        self._live_league_ctx: Optional[Dict[str, Any]] = None
        self._net_client: Optional[Any] = net_client
        self._embedded_server: Optional[Any] = embedded_server
        if self._net_client is not None:
            self.game_mode = "Online (connecting...)"

        # Audio hook (wired automatically in v0.7 if roozerball.audio is present)
        self.audio: Optional[Any] = None
        try:
            from roozerball.audio import SoundManager
            self.audio = SoundManager()
        except Exception:
            self.audio = None

        self._interaction_mode: Optional[str] = None
        self._tow_selected_biker: Optional[Any] = None
        self._prev_figure_positions: Dict[int, Tuple[int, int]] = {}
        self._game_over_handled: bool = False

        # Cached movement options key -> List[(Square, int)]
        self._move_cache_key: Optional[Tuple[int, int, int, int]] = None
        self._move_cache_opts: Optional[List[Tuple[Any, int]]] = None

        clear_dice_log()

        self.control_bar.build({
            "New": self.new_match_dialog,
            "Season": self.toggle_season_hub,
            "Next Phase": self.next_phase,
            "Play Turn": self.play_turn,
            "Undo": self.undo_step,
            "Sub": self.open_bench_sub_dialog,
            "Dirty": self.toggle_dirty_play,
            "Log": self.export_log,
            "Sprites": self.toggle_sprites,
            "Quality": self.cycle_quality,
            "Grab Tow": self._start_tow_attach,
            "Drop Tow": self._start_tow_detach,
        })
        self._refresh_banner()

    def _create_game(self, home_name: str, visitor_name: str) -> Game:
        ai_spec = AI_PRESETS[self.ai_index]
        if self.game_mode == MODE_HVC:
            human_sides = {TeamSide.HOME}
            interactive = True
        elif self.game_mode == MODE_HVH:
            human_sides = {TeamSide.HOME, TeamSide.VISITOR}
            interactive = True
        else:
            human_sides = set()
            interactive = False
        return Game(
            home_name=home_name,
            visitor_name=visitor_name,
            home_controller=AIController.from_spec(ai_spec),
            visitor_controller=AIController.from_spec(ai_spec),
            human_sides=human_sides,
            interactive_mode=interactive,
            tactical_prompts=interactive,
        )

    # ------------------------------------------------------------------
    # Synchronous & WebAssembly/pygbag async main loops
    # ------------------------------------------------------------------

    def mainloop(self) -> None:
        try:
            while self.running:
                dt_ms = self.clock.tick(FPS)
                self._handle_events()
                self._update(dt_ms)
                self._draw()
                pygame.display.flip()
        finally:
            self._shutdown_network()
            pygame.quit()

    async def mainloop_async(self) -> None:
        """Async main loop for pygbag / browser WebAssembly builds."""
        try:
            while self.running:
                dt_ms = self.clock.tick(FPS)
                self._handle_events()
                self._update(dt_ms)
                self._draw()
                pygame.display.flip()
                await asyncio.sleep(0)
        finally:
            self._shutdown_network()
            pygame.quit()

    def _shutdown_network(self) -> None:
        if self._net_client is not None:
            self._net_client.close()
        if self._embedded_server is not None:
            self._embedded_server.stop()

    # ------------------------------------------------------------------
    # Events (fixed pan & single-step mousewheel zoom!)
    # ------------------------------------------------------------------

    def _handle_events(self) -> None:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
                return

            if self._active_dialog is not None:
                self._active_dialog.handle_event(event)
                if self._active_dialog.done:
                    dlg = self._active_dialog
                    self._active_dialog = None
                    self._on_dialog_closed(dlg)
                continue

            if self._season_hub is not None:
                self._season_hub.handle_event(event)
                continue

            if event.type == pygame.MOUSEMOTION:
                self.control_bar.handle_motion(event.pos)
                buttons = pygame.mouse.get_pressed()
                if buttons[1] or buttons[2]:
                    self.renderer.camera.pan(event.rel[0], event.rel[1])

            elif event.type == pygame.MOUSEBUTTONDOWN:
                if event.button == 1:
                    self._on_left_click(event.pos)

            elif event.type == pygame.MOUSEWHEEL:
                mx, _ = pygame.mouse.get_pos()
                if mx >= 910:
                    self.panel.scroll_log(event.y, len(self.game.log))
                elif event.y > 0:
                    self.renderer.camera.zoom_in()
                elif event.y < 0:
                    self.renderer.camera.zoom_out()

            elif event.type == pygame.KEYDOWN:
                self._on_key(event)

    def _on_left_click(self, pos: Tuple[int, int]) -> None:
        if pos[1] < 52:
            self.control_bar.handle_click(pos)
            return

        # Non-blocking pending movement decision click!
        pending = self.game.pending_decision
        if pending is not None and pending.get("type") == "movement":
            if self._net_client is not None and pending.get("team") != self._net_client.role:
                return
            sq = self.renderer.move_option_at(pos[0], pos[1])
            if sq is not None:
                choice = {
                    "sector": sq.sector_index,
                    "ring": sq.ring.name.lower(),
                    "position": sq.position,
                }
                if self._net_client is not None:
                    self._net_client.send({"action": "submit_decision", "choice": choice})
                    return
                old_scores = dict(self.game.snapshot()["scores"])
                res = self.game.submit_decision(choice)
                self._invalidate_move_cache()
                self._trigger_phase_effects(res, old_scores)
                self._sync_pending_prompt()
                return

        if self._interaction_mode in ("tow_attach", "tow_detach"):
            fig = self.renderer.figure_at(pos[0], pos[1])
            if fig is not None:
                self._handle_tow_click(fig)
            else:
                self._interaction_mode = None
                self._tow_selected_biker = None
                self._refresh_banner()
            return

        fig = self.renderer.figure_at(pos[0], pos[1])
        self.selected_figure = fig

    def _on_key(self, event: pygame.event.Event) -> None:
        mods = pygame.key.get_mods()
        ctrl = bool(mods & pygame.KMOD_CTRL)

        if ctrl and event.key == pygame.K_z:
            self.undo_step()
            return
        if ctrl and event.key == pygame.K_y:
            if self.game.redo():
                self._invalidate_move_cache()
                self._sync_pending_prompt()
            return
        if ctrl and event.key == pygame.K_e:
            if mods & pygame.KMOD_SHIFT:
                paths = self.game.export_match_stats()
                self.control_bar.set_interaction(f"Exported player stats CSV: {paths['csv']}")
            else:
                self.export_log()
            return
        if ctrl and event.key == pygame.K_s:
            saved = self.game.save_json(QUICKSAVE_PATH)
            self.control_bar.set_interaction(f"Saved match to {saved}")
            return
        if ctrl and event.key == pygame.K_o:
            if QUICKSAVE_PATH.exists():
                self.game = Game.load_json(QUICKSAVE_PATH)
                self._invalidate_move_cache()
                self.control_bar.set_interaction(f"Loaded match from {QUICKSAVE_PATH}")
            return

        if event.key == pygame.K_ESCAPE:
            pending = self.game.pending_decision
            if pending is not None and pending.get("type") == "movement":
                if self._net_client is not None:
                    if pending.get("team") == self._net_client.role:
                        self._net_client.send({"action": "submit_decision", "choice": {"skip": True}})
                    return
                res = self.game.submit_decision({"skip": True})
                self._invalidate_move_cache()
                self._trigger_phase_effects(res, dict(self.game.snapshot()["scores"]))
                self._sync_pending_prompt()
            elif self._interaction_mode:
                self._interaction_mode = None
                self._tow_selected_biker = None
                self._refresh_banner()
        elif event.key == pygame.K_n:
            self.next_phase()
        elif event.key == pygame.K_p:
            self.play_turn()
        elif event.key == pygame.K_f:
            if self.game.ball.carrier is not None:
                self.renderer.camera.follow(self.game.ball.carrier)
        elif event.key == pygame.K_r:
            self.renderer.camera.reset()
        elif event.key == pygame.K_i:
            self.renderer.isometric = not self.renderer.isometric
        elif event.key == pygame.K_v:
            self.toggle_sprites()
        elif event.key == pygame.K_q:
            self.cycle_quality()
        elif event.key == pygame.K_l:
            self.toggle_season_hub()
        elif event.key == pygame.K_b:
            self.open_bench_sub_dialog()
        elif event.key == pygame.K_x:
            self.toggle_dirty_play()
        elif event.key == pygame.K_g:
            self._cycle_game_mode()
        elif event.key == pygame.K_d:
            self._cycle_ai_difficulty()
        elif event.key == pygame.K_m and self.audio is not None:
            muted = self.audio.toggle_mute()
            self.control_bar.set_interaction("Audio: MUTED" if muted else "Audio: ON")

    def toggle_sprites(self) -> None:
        self.renderer.retro_sprites = not self.renderer.retro_sprites
        style = "8-BIT CHARACTERS" if self.renderer.retro_sprites else "BOARD TOKENS"
        self.control_bar.set_interaction(f"Figure Style: {style}  (press V to toggle)")

    def cycle_quality(self) -> None:
        q = self.renderer.post_processor.cycle_quality()
        self.control_bar.set_interaction(f"Graphics Quality: {q.upper()}  (press Q to cycle)")

    def _cycle_game_mode(self) -> None:
        modes = (MODE_CVC, MODE_HVC, MODE_HVH)
        idx = (modes.index(self.game_mode) + 1) % len(modes) if self.game_mode in modes else 0
        self.game_mode = modes[idx]
        self.game = self._create_game(self.game.home_team.name, self.game.visitor_team.name)
        self._game_over_handled = False
        self._invalidate_move_cache()
        self._refresh_banner()

    def _cycle_ai_difficulty(self) -> None:
        self.ai_index = (self.ai_index + 1) % len(AI_PRESETS)
        spec = AI_PRESETS[self.ai_index]
        self.game.home_controller = AIController.from_spec(spec)
        self.game.visitor_controller = AIController.from_spec(spec)
        self._refresh_banner()

    def _refresh_banner(self) -> None:
        if self.game.pending_decision is not None:
            return
        ai_name = AI_PRESETS[self.ai_index].split(":")[0].upper()
        q = self.renderer.post_processor.quality.upper()
        style = "8-BIT" if self.renderer.retro_sprites else "TOKENS"
        dirty = "DIRTY:ON" if getattr(self.game, "human_dirty_play", False) else "DIRTY:OFF"
        fran = f" | S{self._league.season.season_number}" if self._live_league_ctx and self._league else ""
        self.control_bar.set_interaction(
            f"{self.game_mode}{fran} | AI:{ai_name}[D] | {dirty}[X] | Sub[B] | Season[L] | {style}[V] | {q}[Q]"
        )

    # ------------------------------------------------------------------
    # Update & Draw (cached movement options)
    # ------------------------------------------------------------------

    def _invalidate_move_cache(self) -> None:
        self._move_cache_key = None
        self._move_cache_opts = None

    def _get_cached_move_options(self, fig: Any) -> List[Tuple[Any, int]]:
        key = (id(fig), self.game.turn_number, self.game.phase_index, len(self.game.log))
        if self._move_cache_key != key or self._move_cache_opts is None:
            self._move_cache_key = key
            self._move_cache_opts = self.game.movement_options_with_costs(fig)
        return self._move_cache_opts

    def _update(self, dt_ms: float) -> None:
        self._poll_network()
        self.renderer.update(dt_ms, self.game)
        self.control_bar.update_state(self.game, self.game_mode)
        self._emit_movement_particles()

    def _poll_network(self) -> None:
        if self._net_client is None:
            return
        for pkt in self._net_client.poll():
            ptype = pkt.get("type")
            if ptype in ("welcome", "state"):
                old_scores = dict(self.game.snapshot()["scores"])
                restore_game_from_dict(self.game, pkt["state"])
                self.game.pending_decision = pkt.get("pending_decision")
                role = self._net_client.role.upper()
                peers = len(pkt.get("players_connected", {}))
                self.game_mode = f"Online ({role}, {peers}P)"
                self._invalidate_move_cache()
                self.panel.reset_log_scroll()
                if pkt.get("messages") or pkt.get("events"):
                    class _NetRes:
                        messages = pkt.get("messages", [])
                        events = [GameEvent(**e) for e in pkt.get("events", []) if isinstance(e, dict)]
                    self._trigger_phase_effects(_NetRes(), old_scores)
                self._sync_pending_prompt()
                self._check_game_over()
            elif ptype == "roster":
                role = self._net_client.role.upper()
                peers = len(pkt.get("players_connected", {}))
                self.game_mode = f"Online ({role}, {peers}P)"
                self._refresh_banner()
            elif ptype == "error":
                self.control_bar.set_interaction(f"Net: {pkt.get('error', '')}")

    def _emit_movement_particles(self) -> None:
        for fig in self.game.all_figures():
            if not fig.is_on_field:
                continue
            sq = self.game.board.find_square_of_figure(fig)
            if sq is None:
                continue
            fid = id(fig)
            wx, wy = _slot_center(sq, fig.slot_index or 0)
            prev = self._prev_figure_positions.get(fid)
            self._prev_figure_positions[fid] = (int(wx), int(wy))
            if prev is None:
                continue
            if fig.has_moved and getattr(fig, "is_biker", False) and fig.speed >= 4:
                if (int(wx), int(wy)) != prev:
                    angle = math.atan2(wy - prev[1], wx - prev[0])
                    self.renderer.emit_exhaust_particles(wx, wy, angle)

    def _draw(self) -> None:
        self.screen.fill(BG_COLOR)

        active_fig = self.selected_figure
        move_opts = None
        pending = self.game.pending_decision
        if pending is not None and pending.get("type") == "movement":
            fig_name = pending.get("figure")
            pfig = next((f for f in self.game.all_figures() if f.name == fig_name), None)
            if pfig is not None:
                active_fig = pfig
                move_opts = self._get_cached_move_options(pfig)
        elif active_fig is not None:
            move_opts = self._get_cached_move_options(active_fig)

        self.renderer.draw(self.screen, self.game, active_fig, move_opts)
        self.panel.draw(self.screen, self.game, active_fig, self.game_mode)
        self.control_bar.draw(self.screen)

        if self._season_hub is not None:
            self._season_hub.draw(self.screen)

        if self._active_dialog is not None:
            self._active_dialog.draw(self.screen)

    # ------------------------------------------------------------------
    # Non-blocking Dialogs & Pending Decisions
    # ------------------------------------------------------------------

    def _on_dialog_closed(self, dialog: Any) -> None:
        if isinstance(dialog, NewMatchDialog):
            if dialog.result_mode is None:
                return
            self._live_league_ctx = None
            self.game_mode = dialog.result_mode
            self.game = self._create_game(dialog.result_home_name, dialog.result_visitor_name)
            self._game_over_handled = False
            self.selected_figure = None
            self._prev_figure_positions.clear()
            self._invalidate_move_cache()
            clear_dice_log()
            self.renderer.camera.reset()
            self._refresh_banner()
        elif isinstance(dialog, ScoringDialog):
            if self._net_client is not None:
                self._net_client.send({"action": "submit_decision", "choice": {"shoot": bool(dialog.result)}})
                return
            old_scores = dict(self.game.snapshot()["scores"])
            res = self.game.submit_decision({"shoot": bool(dialog.result)})
            self._invalidate_move_cache()
            self._trigger_phase_effects(res, old_scores)
            self._sync_pending_prompt()
            self._check_game_over()
        elif isinstance(dialog, TacticalChoiceDialog):
            if self._net_client is not None:
                self._net_client.send({"action": "submit_decision", "choice": dialog.choice_payload})
                return
            old_scores = dict(self.game.snapshot()["scores"])
            res = self.game.submit_decision(dialog.choice_payload)
            self._invalidate_move_cache()
            self._trigger_phase_effects(res, old_scores)
            self._sync_pending_prompt()
            self._check_game_over()
        elif isinstance(dialog, BenchSubDialog):
            if dialog.selected_sub is not None:
                if self._net_client is not None:
                    self._net_client.send({
                        "action": "manual_substitute",
                        "on_field": dialog.on_field_fig.name,
                        "bench": dialog.selected_sub.name,
                    })
                    return
                ok, msg = self.game.manual_substitute(dialog.on_field_fig, dialog.selected_sub)
                self._invalidate_move_cache()
                if ok:
                    self.selected_figure = dialog.selected_sub
                self.control_bar.set_interaction(msg)
        elif isinstance(dialog, MessageDialog) and self._live_league_ctx is not None and self.game.game_over:
            # Return to Season Hub after reviewing post-match box score!
            self._live_league_ctx = None
            self.open_season_hub()
        elif isinstance(dialog, TeamGenDialog):
            if dialog.result_team is not None:
                self.game.home_team.roster = dialog.result_team.roster
                for f in self.game.home_team.roster:
                    f.team = TeamSide.HOME
                self.game.home_team.select_starting_lineup()
                self.game.setup_match()
                self._game_over_handled = False
                self._invalidate_move_cache()

    def _sync_pending_prompt(self) -> None:
        pending = self.game.pending_decision
        if pending is None:
            self._refresh_banner()
            return
        if self._net_client is not None and pending.get("team") != self._net_client.role:
            other = str(pending.get("team", "opponent")).upper()
            self.control_bar.set_interaction(
                f"[ONLINE - YOU ARE {self._net_client.role.upper()}] Waiting for {other} ({pending.get('type')})..."
            )
            return
        if pending.get("type") == "movement":
            fig_name = pending.get("figure", "Figure")
            team_lbl = str(pending.get("team", "home")).upper()
            pfig = next((f for f in self.game.all_figures() if f.name == fig_name), None)
            if pfig is not None:
                self.selected_figure = pfig
            self.control_bar.set_interaction(
                f"[{team_lbl} TURN] Click a highlighted destination for {fig_name} (or press Esc to hold)"
            )
        elif pending.get("type") == "scoring":
            fig_name = pending.get("figure", "")
            shooter = next((f for f in self.game.all_figures() if f.name == fig_name), None)
            if shooter is not None:
                self._active_dialog = ScoringDialog(shooter, pending.get("modifiers", []))
        elif pending.get("type") in ("swoop_target", "escalate_m2m"):
            self._active_dialog = TacticalChoiceDialog(pending)

    # ------------------------------------------------------------------
    # Franchise / Season Hub & Human Tactical Controls (v0.9 + v0.95)
    # ------------------------------------------------------------------

    def toggle_season_hub(self) -> None:
        if self._season_hub is not None:
            self._season_hub = None
            self._refresh_banner()
        else:
            self.open_season_hub()

    def open_season_hub(self) -> None:
        if self._league is None:
            self._league = LeagueManager(user_team="Wombats")
        self._season_hub = SeasonHubOverlay(
            self._league,
            on_start_live_match=self._start_franchise_live_match,
            on_close=self.toggle_season_hub,
        )

    def _start_franchise_live_match(self, ctx: Dict[str, Any]) -> None:
        self._live_league_ctx = ctx
        self._season_hub = None
        self.game_mode = MODE_HVC
        self.game = ctx["game"]
        self._game_over_handled = False
        self.selected_figure = None
        self._prev_figure_positions.clear()
        self._invalidate_move_cache()
        clear_dice_log()
        self.renderer.camera.reset()
        self.control_bar.set_interaction(
            f"FRANCHISE R{ctx['round_number']} ({ctx['stage'].upper()}): "
            f"Playing as {ctx['human_team']} — press Next Phase [N] or Play Turn [P]!"
        )

    def toggle_dirty_play(self) -> None:
        if self._net_client is not None:
            self._net_client.send({"action": "toggle_dirty_play"})
            return
        if not self.game.human_sides:
            self._active_dialog = MessageDialog(
                "Dirty Play [X]",
                "Switch to Human vs Computer or Hot-Seat [G] (or launch a Franchise Match [L])\n"
                "to toggle human dirty play / opportunistic fouls.",
            )
            return
        on = self.game.toggle_human_dirty_play()
        state = "ON (cheap-shots, biker hits & ball-weapon enabled — watch the Referee!)" if on else "OFF (clean play)"
        self.control_bar.set_interaction(f"Human Dirty Play: {state}")

    def open_bench_sub_dialog(self) -> None:
        if not self.game.human_sides:
            self._active_dialog = MessageDialog(
                "Tactical Substitution [B]",
                "Switch to Human vs Computer or Hot-Seat [G] to make manual bench substitutions.",
            )
            return
        fig = self.selected_figure
        if fig is None or not getattr(fig, "is_on_field", False) or not self.game.is_human_side(fig.team):
            self._active_dialog = MessageDialog(
                "Tactical Substitution [B]",
                "Click one of your on-track figures first, then press Sub [B]\n"
                "to swap them with a rested bench substitute of the same role!",
            )
            return
        cands = self.game.available_bench_subs_for(fig)
        if not cands:
            self._active_dialog = MessageDialog(
                "No Ready Substitute",
                f"No rested bench substitute is currently available for {fig.name}\n"
                "(or this figure is carrying the ball / towed / fallen / grappling).",
            )
            return
        self._active_dialog = BenchSubDialog(fig, cands)

    # ------------------------------------------------------------------
    # Game actions
    # ------------------------------------------------------------------

    def new_match_dialog(self) -> None:
        self._active_dialog = NewMatchDialog()

    def open_team_gen(self) -> None:
        self._active_dialog = TeamGenDialog(TeamSide.HOME, self.game.home_team.name)

    def undo_step(self) -> None:
        if self.game.undo():
            self._game_over_handled = self.game.game_over
            self._invalidate_move_cache()
            self._sync_pending_prompt()
            self.control_bar.set_interaction("Undid last phase / move.")

    def export_log(self) -> Optional[Path]:
        try:
            out_path = self.game.export_match_log()
            if sys.platform == "emscripten":
                self.control_bar.set_interaction(f"Downloading {out_path.name} ({len(self.game.log)} log lines)")
            else:
                self.control_bar.set_interaction(f"Exported log: {out_path} ({len(self.game.log)} lines)")
            return out_path
        except Exception as exc:
            self.control_bar.set_interaction(f"Log export error: {exc}")
            return None

    def next_phase(self) -> None:
        if self.game.game_over:
            self._show_game_over_if_needed()
            return
        if self.game.pending_decision is not None:
            self._sync_pending_prompt()
            return
        if self._net_client is not None:
            self._net_client.send({"action": "advance_phase"})
            return
        old_scores = dict(self.game.snapshot()["scores"])
        result = self.game.advance_phase()
        self.panel.reset_log_scroll()
        self._invalidate_move_cache()
        self._trigger_phase_effects(result, old_scores)
        self._sync_pending_prompt()
        self._check_game_over()

    def play_turn(self) -> None:
        if self.game.game_over:
            self._show_game_over_if_needed()
            return
        if self.game.pending_decision is not None:
            self._sync_pending_prompt()
            return
        if self._net_client is not None:
            self._net_client.send({"action": "play_turn"})
            return
        old_scores = dict(self.game.snapshot()["scores"])
        results = self.game.play_turn()
        self.panel.reset_log_scroll()
        self._invalidate_move_cache()
        for result in results:
            self._trigger_phase_effects(result, old_scores)
        self._sync_pending_prompt()
        self._check_game_over()

    def _trigger_phase_effects(self, result: Any, old_scores: Dict[str, int]) -> None:
        if result is None:
            return
        if self.audio is not None:
            self.audio.play_for_events(getattr(result, "events", []))
        for msg in result.messages:
            lower = msg.lower()
            if "cannon" in lower and "fire" in lower:
                self.renderer.emit_cannon_particles()
                self.renderer.trigger_shake(SHAKE_CANNON_MAGNITUDE)
            if "crashes" in lower or "thrown" in lower or "falls" in lower:
                for fig in self.game.all_figures():
                    if fig.name in msg:
                        sq = self.game.board.find_square_of_figure(fig)
                        if sq is not None:
                            x, y = _square_center(sq)
                            self.renderer.emit_crash_particles(x, y)
                            self.renderer.emit_dust_particles(x, y)
                            self.renderer.trigger_shake(SHAKE_CRASH_MAGNITUDE)
                        break
        new_scores = self.game.snapshot()["scores"]
        for name in new_scores:
            if new_scores.get(name, 0) > old_scores.get(name, 0):
                self.renderer.emit_goal_particles()
                self.renderer.trigger_shake(SHAKE_GOAL_MAGNITUDE)
                break

    def _check_game_over(self) -> None:
        if self.game.game_over and not self._game_over_handled:
            self._game_over_handled = True
            if self._live_league_ctx is not None and self._league is not None:
                self._league.finalize_live_fixture(self._live_league_ctx)
                if self._league.champion is not None:
                    self._league.prepare_interactive_offseason(self._league.user_team)
            saved_log = self.export_log()
            self._show_game_over_if_needed(saved_log)

    def _show_game_over_if_needed(self, saved_log: Optional[Path] = None) -> None:
        stats = self.game.match_stats()
        h, v = stats["home"], stats["visitor"]
        log_note = ""
        if saved_log is not None:
            if sys.platform == "emscripten":
                log_note = f"\nLog downloaded: {saved_log.name} ({len(self.game.log)} lines)"
            else:
                log_note = f"\nLog saved: {saved_log} ({len(self.game.log)} lines)"
        summary = (
            f"Winner: {self.game.match_result()}  ({h['name']} {h['score']} - {v['score']} {v['name']})\n"
            f"Possession: {h['possession_pct']}% vs {v['possession_pct']}%  |  "
            f"Shots (Acc): {h['shots']} ({h['shot_accuracy_pct']}%) vs {v['shots']} ({v['shot_accuracy_pct']}%)\n"
            f"Swoops: {h['swoops']}-{v['swoops']}  |  Assaults: {h['assaults']}-{v['assaults']}  |  "
            f"Steals: {h['steals']}-{v['steals']}{log_note}"
        )
        self._active_dialog = MessageDialog("Match Complete — Post-Game Stats", summary)

    # ------------------------------------------------------------------
    # Tow bar interaction
    # ------------------------------------------------------------------

    def _start_tow_attach(self) -> None:
        if self.game_mode == MODE_CVC:
            self._active_dialog = MessageDialog(
                "Tow Bar", "Switch to Human vs Computer or Hot-Seat [G] to control tow bars."
            )
            return
        self._interaction_mode = "tow_attach"
        self.control_bar.set_interaction("Click a friendly biker to attach a tow bar...")

    def _start_tow_detach(self) -> None:
        if self.game_mode == MODE_CVC:
            self._active_dialog = MessageDialog(
                "Tow Bar", "Switch to Human vs Computer or Hot-Seat [G] to control tow bars."
            )
            return
        self._interaction_mode = "tow_detach"
        self.control_bar.set_interaction("Click a towed friendly skater to release tow bar...")

    def _handle_tow_click(self, figure: Any) -> None:
        if self._interaction_mode == "tow_attach":
            if self._tow_selected_biker is None:
                if not getattr(figure, "is_biker", False) or not self.game.is_human_side(figure.team):
                    self.control_bar.set_interaction("Please click a human-controlled BIKER first.")
                    return
                self._tow_selected_biker = figure
                self.control_bar.set_interaction(f"Now click a teammate skater for {figure.name}'s tow bar...")
            else:
                if not getattr(figure, "is_skater", False) or figure.team != self._tow_selected_biker.team:
                    self.control_bar.set_interaction("Please click a teammate SKATER.")
                    return
                msgs = self.game.attach_tow_bar(self._tow_selected_biker, figure)
                for m in msgs:
                    self.game.log.append(m)
                self._tow_selected_biker = None
                self._interaction_mode = None
                self._refresh_banner()
        elif self._interaction_mode == "tow_detach":
            if not getattr(figure, "is_towed", False) or not self.game.is_human_side(figure.team):
                self.control_bar.set_interaction("That figure is not a human-controlled towed skater.")
                return
            msgs = self.game.detach_tow_bar(figure)
            for m in msgs:
                self.game.log.append(m)
            self._interaction_mode = None
            self._refresh_banner()


def launch(
    quality: str = "high",
    host_port: Optional[int] = None,
    join_addr: Optional[str] = None,
) -> None:
    """Entry point for ``python -m roozerball.gui_tier4`` (and console script ``roozerball``)."""
    embedded_srv = None
    net_cli = None
    if host_port is not None:
        from roozerball.net import EmbeddedServerThread, RoozerballNetClient
        embedded_srv = EmbeddedServerThread(host="0.0.0.0", port=host_port)
        actual_port = embedded_srv.start()
        net_cli = RoozerballNetClient("127.0.0.1", actual_port, preferred_role="home")
        net_cli.connect()
    elif join_addr is not None:
        from roozerball.net import RoozerballNetClient, parse_host_port
        h, p = parse_host_port(join_addr)
        net_cli = RoozerballNetClient(h, p)
        net_cli.connect()

    app = Tier4App(quality=quality, net_client=net_cli, embedded_server=embedded_srv)
    app.mainloop()


if __name__ == "__main__":
    launch()
