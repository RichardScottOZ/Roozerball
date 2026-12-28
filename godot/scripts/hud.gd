## HUD — Resolution-independent 2D overlay & interactive controls for Godot 3D (v0.5+).
##
## Improvements in v0.5:
## - Proper Control anchors so panels adapt to any window resolution / aspect ratio.
## - Interactive toolbar (Step, Play Turn, Auto, Undo, Mode HvC/CvC/Hot-Seat, AI difficulty, New Match).
## - Interactive Decision Banner (click highlighted 3D square or Skip Move; Shoot / Hold Ball buttons).
## - Selected figure inspector + fixed penalty-box VBox layout (with minutes) + BBCode escaping.
extends CanvasLayer

signal auto_play_toggled(enabled: bool)
signal sub_requested
signal mute_toggled

var _root: Control = null
var _scoreboard_label: Label = null
var _phase_label: Label = null
var _log_box: RichTextLabel = null
var _penalty_list: VBoxContainer = null
var _inspector_label: Label = null
var _decision_panel: PanelContainer = null
var _decision_label: Label = null
var _shoot_btn: Button = null
var _hold_btn: Button = null
var _skip_move_btn: Button = null
var _swoop_btn: Button = null
var _skip_swoop_btn: Button = null
var _escalate_btn: Button = null
var _no_escalate_btn: Button = null
var _auto_btn: Button = null
var _undo_btn: Button = null
var _dirty_btn: Button = null
var _mute_btn: Button = null
var _mode_btn: Button = null
var _ai_btn: Button = null
var _bridge_status_label: Label = null

var _modes := ["cvc", "hvc", "hvh"]
var _mode_labels := {"cvc": "Mode: Watch (CvC)", "hvc": "Mode: Play (HvC)", "hvh": "Mode: Hot-Seat (2P)"}
var _mode_idx := 0

var _ais := ["easy:balanced", "normal:balanced", "hard:aggressive"]
var _ai_labels := {"easy:balanced": "AI: Easy", "normal:balanced": "AI: Normal", "hard:aggressive": "AI: Hard"}
var _ai_idx := 1

const PANEL_BG := Color(0.05, 0.05, 0.12, 0.86)
const ACCENT := Color(0.92, 0.27, 0.38)
const TEXT_COLOR := Color(0.92, 0.92, 0.95)
const HOME_COLOR := Color(0.35, 0.68, 1.0)
const VISITOR_COLOR := Color(1.0, 0.38, 0.38)


func _ready() -> void:
	layer = 1
	_build_ui()

	if GameBridge:
		GameBridge.state_updated.connect(_on_state_updated)
		GameBridge.bridge_error.connect(_on_bridge_error)
		GameBridge.engine_ready.connect(_on_engine_ready)
		GameBridge.engine_status.connect(_on_engine_status)


func _build_ui() -> void:
	_root = Control.new()
	_root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_root)

	# ── Top-left: Phase + Action Toolbar ─────────────────────────────
	var top_left := _make_anchored_panel(0.0, 0.0, 0.0, 0.0, 12, 12, 620, 122)
	var tl_vbox := VBoxContainer.new()
	tl_vbox.add_theme_constant_override("separation", 6)
	top_left.add_child(tl_vbox)

	_phase_label = Label.new()
	_phase_label.text = "Phase: Setup"
	_phase_label.add_theme_font_size_override("font_size", 18)
	_phase_label.add_theme_color_override("font_color", ACCENT)
	tl_vbox.add_child(_phase_label)

	var row1 := HBoxContainer.new()
	row1.add_theme_constant_override("separation", 6)
	tl_vbox.add_child(row1)

	var step_btn := _make_btn("Next Phase", func(): GameBridge.advance_phase())
	var turn_btn := _make_btn("Play Turn", func(): GameBridge.play_turn())
	_auto_btn = _make_btn("Auto: OFF", func(): auto_play_toggled.emit(_auto_btn.text == "Auto: OFF"))
	_undo_btn = _make_btn("Undo", func(): GameBridge.undo())
	var save_btn := _make_btn("Save", func(): GameBridge.save_game())
	var load_btn := _make_btn("Load", func(): GameBridge.load_game())
	var export_btn := _make_btn("Export Log", func(): GameBridge.export_log())
	_mute_btn = _make_btn("SFX: ON", func(): mute_toggled.emit())
	for b in [step_btn, turn_btn, _auto_btn, _undo_btn, save_btn, load_btn, export_btn, _mute_btn]:
		row1.add_child(b)

	var row2 := HBoxContainer.new()
	row2.add_theme_constant_override("separation", 6)
	tl_vbox.add_child(row2)

	_mode_btn = _make_btn(_mode_labels[_modes[_mode_idx]], _cycle_mode)
	_ai_btn = _make_btn(_ai_labels[_ais[_ai_idx]], _cycle_ai)
	_dirty_btn = _make_btn("Dirty: OFF", func(): GameBridge.toggle_dirty_play())
	var sub_btn := _make_btn("Sub Best", func(): sub_requested.emit())
	var new_btn := _make_btn("New Match", _start_configured_match)
	for b in [_mode_btn, _ai_btn, _dirty_btn, sub_btn, new_btn]:
		row2.add_child(b)

	# ── Top-centre: Scoreboard ───────────────────────────────────────
	var score_panel := _make_anchored_panel(0.5, 0.0, 0.5, 0.0, -250, 12, 250, 96)
	_scoreboard_label = Label.new()
	_scoreboard_label.text = "WOMBATS  0 — 0  DROPBEARS"
	_scoreboard_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_scoreboard_label.add_theme_font_size_override("font_size", 24)
	_scoreboard_label.add_theme_color_override("font_color", TEXT_COLOR)
	score_panel.add_child(_scoreboard_label)

	# ── Top-centre (below scoreboard): Interactive Decision Banner ───
	_decision_panel = _make_anchored_panel(0.5, 0.0, 0.5, 0.0, -270, 116, 270, 188)
	_decision_panel.visible = false
	var dec_hbox := HBoxContainer.new()
	dec_hbox.add_theme_constant_override("separation", 10)
	_decision_panel.add_child(dec_hbox)

	_decision_label = Label.new()
	_decision_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_decision_label.add_theme_font_size_override("font_size", 15)
	_decision_label.add_theme_color_override("font_color", Color(0.3, 0.95, 1.0))
	dec_hbox.add_child(_decision_label)

	_shoot_btn = _make_btn("Shoot!", func(): GameBridge.submit_decision({"action": "shoot"}))
	_hold_btn = _make_btn("Hold Ball", func(): GameBridge.submit_decision({"action": "hold"}))
	_skip_move_btn = _make_btn("Hold Position", func(): GameBridge.submit_decision({"skip": true}))
	_swoop_btn = _make_btn("Swoop Target!", func(): GameBridge.submit_decision({"option_index": 0}))
	_skip_swoop_btn = _make_btn("Skip Swoop", func(): GameBridge.submit_decision({"skip": true}))
	_escalate_btn = _make_btn("Lock Man-to-Man", func(): GameBridge.submit_decision({"escalate": true}))
	_no_escalate_btn = _make_btn("Skate Clear", func(): GameBridge.submit_decision({"escalate": false}))
	for db in [_shoot_btn, _hold_btn, _skip_move_btn, _swoop_btn, _skip_swoop_btn, _escalate_btn, _no_escalate_btn]:
		dec_hbox.add_child(db)

	# ── Bottom-left: Scrolling Game Log ──────────────────────────────
	var log_panel := _make_anchored_panel(0.0, 1.0, 0.0, 1.0, 12, -360, 520, -12)
	_log_box = RichTextLabel.new()
	_log_box.bbcode_enabled = true
	_log_box.scroll_following = true
	_log_box.add_theme_font_size_override("normal_font_size", 14)
	_log_box.add_theme_color_override("default_color", TEXT_COLOR)
	log_panel.add_child(_log_box)

	# ── Top-right: Selected Figure Inspector + Penalty Box ───────────
	var right_panel := _make_anchored_panel(1.0, 0.0, 1.0, 0.0, -350, 12, -12, 430)
	var right_vbox := VBoxContainer.new()
	right_vbox.add_theme_constant_override("separation", 8)
	right_panel.add_child(right_vbox)

	var insp_title := Label.new()
	insp_title.text = "Selected Figure (click track)"
	insp_title.add_theme_font_size_override("font_size", 16)
	insp_title.add_theme_color_override("font_color", ACCENT)
	right_vbox.add_child(insp_title)

	_inspector_label = Label.new()
	_inspector_label.text = "Click any figure on the 3D track to inspect stats."
	_inspector_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_inspector_label.add_theme_font_size_override("font_size", 13)
	_inspector_label.add_theme_color_override("font_color", TEXT_COLOR)
	right_vbox.add_child(_inspector_label)

	var sep := HSeparator.new()
	right_vbox.add_child(sep)

	var pen_title := Label.new()
	pen_title.text = "Penalty / Recovery Box"
	pen_title.add_theme_font_size_override("font_size", 16)
	pen_title.add_theme_color_override("font_color", ACCENT)
	right_vbox.add_child(pen_title)

	_penalty_list = VBoxContainer.new()
	right_vbox.add_child(_penalty_list)

	# ── Bottom-right: Controls Help ──────────────────────────────────
	var ctrl_panel := _make_anchored_panel(1.0, 1.0, 1.0, 1.0, -350, -190, -12, -12)
	var ctrl_lbl := Label.new()
	ctrl_lbl.text = (
		"[LMB] Select figure / pick move square\n"
		+ "[Space] Next Phase   [T] Play Turn   [A] Auto\n"
		+ "[X] Dirty Play   [B] Sub Selected   [M] Mute SFX\n"
		+ "[Ctrl+E] Export Log   [Ctrl+Z/Y] Undo/Redo\n"
		+ "[1-5] Cameras   [RMB/MMB drag] Orbit/tilt"
	)
	ctrl_lbl.add_theme_font_size_override("font_size", 13)
	ctrl_lbl.add_theme_color_override("font_color", Color(0.68, 0.70, 0.80))
	ctrl_panel.add_child(ctrl_lbl)

	# ── Bridge status banner ─────────────────────────────────────────
	_bridge_status_label = Label.new()
	_bridge_status_label.text = "Connecting to Python engine…"
	_bridge_status_label.add_theme_font_size_override("font_size", 15)
	_bridge_status_label.add_theme_color_override("font_color", Color(1.0, 0.75, 0.25))
	_bridge_status_label.anchor_left = 0.5
	_bridge_status_label.anchor_right = 0.5
	_bridge_status_label.offset_left = -280
	_bridge_status_label.offset_right = 280
	_bridge_status_label.offset_top = 195
	_bridge_status_label.offset_bottom = 360
	_bridge_status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_root.add_child(_bridge_status_label)


func _cycle_mode() -> void:
	_mode_idx = (_mode_idx + 1) % _modes.size()
	_mode_btn.text = _mode_labels[_modes[_mode_idx]]


func _cycle_ai() -> void:
	_ai_idx = (_ai_idx + 1) % _ais.size()
	_ai_btn.text = _ai_labels[_ais[_ai_idx]]


func _start_configured_match() -> void:
	GameBridge.new_game("Wombats", "Dropbears", _modes[_mode_idx], _ais[_ai_idx])


func _on_state_updated(state: Dictionary) -> void:
	set_bridge_status(true)
	_update_scoreboard(state)
	_update_phase(state)
	_update_log(state)
	_update_penalty_box(state)
	_update_decision_banner(state)
	if _undo_btn:
		_undo_btn.disabled = not bool(state.get("can_undo", false))
	if _dirty_btn:
		_dirty_btn.text = "Dirty: ON" if bool(state.get("human_dirty_play", false)) else "Dirty: OFF"
	if state.has("exported_log_path"):
		show_toast("Exported full log: " + str(state["exported_log_path"]))
	elif state.has("sub_message"):
		show_toast(str(state["sub_message"]))


func show_toast(msg: String) -> void:
	if _bridge_status_label:
		_bridge_status_label.add_theme_color_override("font_color", Color(0.35, 0.95, 0.65))
		_bridge_status_label.text = msg


func set_muted(is_muted: bool) -> void:
	if _mute_btn:
		_mute_btn.text = "SFX: OFF" if is_muted else "SFX: ON"


func _update_scoreboard(state: Dictionary) -> void:
	var ht: Dictionary = state.get("home_team", {})
	var vt: Dictionary = state.get("visitor_team", {})
	var home_name: String = ht.get("name", "Home")
	var visitor_name: String = vt.get("name", "Visitor")
	var home_score: int = int(ht.get("score", 0))
	var visitor_score: int = int(vt.get("score", 0))
	var period: int = int(state.get("period", 1))
	var time_rem: int = int(state.get("time_remaining", 20))
	var ball_info: Dictionary = state.get("ball", {})
	var bstate: String = str(ball_info.get("state", "not_in_play")).to_upper()

	if _scoreboard_label:
		_scoreboard_label.text = "%s  %d  —  %d  %s\nPeriod %d  |  %d:00  |  Ball: %s" % [
			home_name, home_score, visitor_score, visitor_name, period, time_rem, bstate
		]


func _update_phase(state: Dictionary) -> void:
	if _phase_label == null:
		return
	var phase: String = str(state.get("phase", "setup"))
	var turn: int = int(state.get("turn", 0))
	var init_sector = state.get("initiative_sector")
	var sector_str := ""
	if init_sector != null and init_sector is int and init_sector >= 0 and init_sector < 12:
		var names := ["A","B","C","D","E","F","G","H","I","J","K","L"]
		sector_str = " (Sec %s)" % names[init_sector]
	_phase_label.text = "Turn %d  |  %s%s" % [turn, phase.to_upper(), sector_str]
	if state.get("game_over", false):
		_phase_label.text += "  —  GAME OVER (%s)" % str(state.get("winner", "Draw"))


func _update_decision_banner(state: Dictionary) -> void:
	var pending = state.get("pending_decision", null)
	if pending == null or typeof(pending) != TYPE_DICTIONARY:
		_decision_panel.visible = false
		return
	_decision_panel.visible = true
	for db in [_shoot_btn, _hold_btn, _skip_move_btn, _swoop_btn, _skip_swoop_btn, _escalate_btn, _no_escalate_btn]:
		if db:
			db.visible = false
	var dtype := str(pending.get("type", ""))
	var fig := str(pending.get("figure", ""))
	if dtype == "movement":
		var n_opts: int = (pending.get("options", []) as Array).size()
		_decision_label.text = "Your Move: %s — click one of %d highlighted track squares" % [fig, n_opts]
		_skip_move_btn.visible = true
	elif dtype == "scoring":
		var tgt := int(pending.get("target", 7))
		_decision_label.text = "Scoring Chance: %s (need 2d6 <= %d)" % [fig, tgt]
		_shoot_btn.visible = true
		_hold_btn.visible = true
	elif dtype == "swoop_target":
		var opts: Array = pending.get("options", [])
		var first_tgt := str(opts[0].get("target", "Opponent")) if opts.size() > 0 else "Opponent"
		_decision_label.text = "Swoop Chance: %s (+2 COM, swooper falls)" % fig
		_swoop_btn.text = "Swoop %s!" % first_tgt
		_swoop_btn.visible = true
		_skip_swoop_btn.visible = true
	elif dtype == "escalate_m2m":
		var w := str(pending.get("winner", "Winner"))
		var l := str(pending.get("loser", "Opponent"))
		_decision_label.text = "Marginal Brawl (%s vs %s): Lock Man-to-Man?" % [w, l]
		_escalate_btn.visible = true
		_no_escalate_btn.visible = true


func set_selected_figure(fig: Dictionary) -> void:
	if _inspector_label == null:
		return
	_inspector_label.text = (
		"%s (%s, %s)\nSPD %d  |  SKL %d  |  COM %d  |  TGH %d\nStatus: %s%s  |  Endurance: %d/%d"
		% [
			str(fig.get("name", "?")),
			str(fig.get("team", "?")).to_upper(),
			str(fig.get("type", "?")),
			int(fig.get("speed", 0)),
			int(fig.get("skill", 0)),
			int(fig.get("combat", 0)),
			int(fig.get("toughness", 0)),
			str(fig.get("status", "standing")),
			" [BALL]" if bool(fig.get("has_ball", false)) else "",
			int(fig.get("endurance_used", 0)),
			int(fig.get("max_endurance", 10)),
		]
	)


func _update_log(state: Dictionary) -> void:
	if _log_box == null:
		return
	var log_lines: Array = state.get("log", [])
	_log_box.clear()
	for line in log_lines:
		var raw: String = str(line)
		var safe := _escape_bbcode(raw)
		if "GOAL!" in raw or "Goal!" in raw:
			_log_box.append_text("[color=#4bf58c][b]%s[/b][/color]\n" % safe)
		elif "scoring attempt" in raw.to_lower():
			_log_box.append_text("[color=#ffd241][b]%s[/b][/color]\n" % safe)
		elif raw.begins_with("Miss! Roll") or "missed shot" in raw.to_lower() or "goal negated" in raw.to_lower():
			_log_box.append_text("[color=#ff7d5f]%s[/color]\n" % safe)
		elif "ball activated for" in raw.to_lower():
			_log_box.append_text("[color=#5adcff]%s[/color]\n" % safe)
		elif "Brawl" in raw or "Swoop" in raw or "Assault" in raw or "Man-to-man" in raw:
			_log_box.append_text("[color=#ff7777]%s[/color]\n" % safe)
		elif "Cannon" in raw:
			_log_box.append_text("[color=#ff9944]%s[/color]\n" % safe)
		elif "penalty" in raw.to_lower() or "EJECTED" in raw:
			_log_box.append_text("[color=#ff4444]%s[/color]\n" % safe)
		else:
			_log_box.append_text("%s\n" % safe)


func _update_penalty_box(state: Dictionary) -> void:
	if _penalty_list == null:
		return
	for child in _penalty_list.get_children():
		child.queue_free()

	var pbox: Dictionary = state.get("penalty_box", {})
	var any_shown := false
	for side in ["home", "visitor"]:
		var figures: Array = pbox.get(side, [])
		if figures.is_empty():
			continue
		any_shown = true
		var header := Label.new()
		header.text = side.to_upper()
		header.add_theme_font_size_override("font_size", 14)
		header.add_theme_color_override("font_color", HOME_COLOR if side == "home" else VISITOR_COLOR)
		_penalty_list.add_child(header)
		for fig in figures:
			var entry := Label.new()
			entry.text = "  %s (%d:00)" % [str(fig.get("name", "?")), int(fig.get("penalty_time", 0))]
			entry.add_theme_font_size_override("font_size", 13)
			entry.add_theme_color_override("font_color", TEXT_COLOR)
			_penalty_list.add_child(entry)

	if not any_shown:
		var empty_lbl := Label.new()
		empty_lbl.text = "None"
		empty_lbl.add_theme_font_size_override("font_size", 13)
		empty_lbl.add_theme_color_override("font_color", Color(0.6, 0.6, 0.68))
		_penalty_list.add_child(empty_lbl)


func set_auto_play(enabled: bool) -> void:
	if _auto_btn:
		_auto_btn.text = "Auto: ON" if enabled else "Auto: OFF"


func set_bridge_status(connected: bool, error_msg: String = "") -> void:
	if _bridge_status_label == null:
		return
	if connected and error_msg == "":
		_bridge_status_label.text = ""
	elif error_msg != "":
		_bridge_status_label.text = "Bridge Error: " + error_msg
		_bridge_status_label.add_theme_color_override("font_color", Color(1.0, 0.35, 0.35))


func _on_bridge_error(message: String) -> void:
	set_bridge_status(false, message)


func _on_engine_ready() -> void:
	set_bridge_status(true)


func _on_engine_status(message: String) -> void:
	if _bridge_status_label and not GameBridge.is_ready:
		_bridge_status_label.text = message


static func _escape_bbcode(text: String) -> String:
	return text.replace("[", "[lb]")


func _make_btn(label_text: String, callback: Callable) -> Button:
	var btn := Button.new()
	btn.text = label_text
	btn.add_theme_font_size_override("font_size", 13)
	btn.pressed.connect(callback)
	return btn


func _make_anchored_panel(
	al: float, at: float, ar: float, ab: float,
	ol: float, ot: float, oright: float, ob: float
) -> PanelContainer:
	var panel := PanelContainer.new()
	panel.anchor_left = al
	panel.anchor_top = at
	panel.anchor_right = ar
	panel.anchor_bottom = ab
	panel.offset_left = ol
	panel.offset_top = ot
	panel.offset_right = oright
	panel.offset_bottom = ob
	var style := StyleBoxFlat.new()
	style.bg_color = PANEL_BG
	style.corner_radius_top_left = 8
	style.corner_radius_top_right = 8
	style.corner_radius_bottom_left = 8
	style.corner_radius_bottom_right = 8
	style.border_width_top = 1
	style.border_color = Color(1, 1, 1, 0.12)
	style.content_margin_left = 12
	style.content_margin_right = 12
	style.content_margin_top = 8
	style.content_margin_bottom = 8
	panel.add_theme_stylebox_override("panel", style)
	_root.add_child(panel)
	return panel
