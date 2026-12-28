## GameController — Main 3D scene controller with interactive 3D picking (v0.5+).
extends Node3D

const ArenaBuilderScript = preload("res://scripts/arena_builder.gd")
const FigureManagerScript = preload("res://scripts/figure_manager.gd")
const BallVisualScript = preload("res://scripts/ball_visual.gd")
const CameraRigScript = preload("res://scripts/camera_rig.gd")
const StadiumAtmosphereScript = preload("res://scripts/stadium_atmosphere.gd")
const HudScript = preload("res://scripts/hud.gd")
const SoundFXScript = preload("res://scripts/sound_fx.gd")

var arena: Node3D = null
var figures: Node3D = null
var ball: Node3D = null
var camera_rig: Node3D = null
var hud: CanvasLayer = null
var atmosphere: Node3D = null
var sound_fx: Node = null

var auto_play := false
var _auto_timer: Timer = null
const AUTO_INTERVAL := 0.55

var _pending_decision: Dictionary = {}
var _selected_figure_name: String = ""


func _ready() -> void:
	arena = ArenaBuilderScript.new()
	arena.name = "Arena"
	add_child(arena)
	arena.build()

	atmosphere = StadiumAtmosphereScript.new()
	atmosphere.name = "Atmosphere"
	add_child(atmosphere)
	atmosphere.build()

	figures = FigureManagerScript.new()
	figures.name = "Figures"
	figures.arena = arena
	add_child(figures)

	ball = BallVisualScript.new()
	ball.name = "Ball"
	ball.arena = arena
	add_child(ball)

	camera_rig = CameraRigScript.new()
	camera_rig.name = "CameraRig"
	add_child(camera_rig)

	_setup_lighting()

	hud = HudScript.new()
	hud.name = "HUD"
	add_child(hud)
	if hud.has_signal("auto_play_toggled"):
		hud.auto_play_toggled.connect(_set_auto_play)
	if hud.has_signal("sub_requested"):
		hud.sub_requested.connect(_request_selected_sub)
	if hud.has_signal("mute_toggled"):
		hud.mute_toggled.connect(_toggle_mute)

	sound_fx = SoundFXScript.new()
	sound_fx.name = "SoundFX"
	add_child(sound_fx)

	_auto_timer = Timer.new()
	_auto_timer.wait_time = AUTO_INTERVAL
	_auto_timer.one_shot = false
	_auto_timer.timeout.connect(_on_auto_tick)
	add_child(_auto_timer)

	if GameBridge:
		GameBridge.state_updated.connect(_on_state_updated)
		GameBridge.game_over.connect(_on_game_over)
		GameBridge.engine_ready.connect(_on_engine_ready)

	var all_args := OS.get_cmdline_args() + OS.get_cmdline_user_args()
	var auto_turns := 0
	for arg in all_args:
		if arg.begins_with("--screenshot-turns="):
			auto_turns = int(arg.substr(19))
		elif arg == "--screenshot-closeup":
			camera_rig.current_mode = camera_rig.Mode.FOLLOW_PLAYER
			camera_rig.follow_close_distance = 6.2
	for arg in all_args:
		if arg.begins_with("--screenshot="):
			var shot_path := arg.substr(13)
			if auto_turns > 0:
				GameBridge.engine_ready.connect(func() -> void:
					for _t in range(auto_turns):
						GameBridge.play_turn()
				)
			get_tree().create_timer(2.8).timeout.connect(func() -> void:
				await RenderingServer.frame_post_draw
				get_viewport().get_texture().get_image().save_png(shot_path)
				get_tree().quit()
			)
			break


func _on_engine_ready() -> void:
	GameBridge.request_board_state()


func _process(_delta: float) -> void:
	# Keep follow cameras locked to live interpolated node positions (fixes 1-turn camera lag!)
	if camera_rig == null or ball == null or figures == null:
		return
	camera_rig.ball_world_pos = ball.global_position
	var ball_data: Dictionary = GameBridge.state.get("ball", {}) if GameBridge else {}
	var carrier_name = ball_data.get("carrier", null)
	if carrier_name is String and carrier_name != "":
		var cp: Vector3 = figures.get_figure_world_pos(carrier_name)
		camera_rig.follow_target_pos = cp if cp != Vector3.ZERO else ball.global_position
	else:
		camera_rig.follow_target_pos = ball.global_position


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("advance_phase"):
		GameBridge.advance_phase()
	elif event.is_action_pressed("play_turn"):
		GameBridge.play_turn()
	elif event.is_action_pressed("toggle_auto"):
		_set_auto_play(not auto_play)
	elif event is InputEventKey and event.pressed and not event.echo:
		var ke := event as InputEventKey
		if ke.keycode == KEY_Z and ke.ctrl_pressed:
			GameBridge.undo()
		elif ke.keycode == KEY_Y and ke.ctrl_pressed:
			GameBridge.redo()
		elif ke.keycode == KEY_S and ke.ctrl_pressed:
			GameBridge.save_game()
		elif ke.keycode == KEY_O and ke.ctrl_pressed:
			GameBridge.load_game()
		elif ke.keycode == KEY_E and ke.ctrl_pressed:
			GameBridge.export_log()
		elif ke.keycode == KEY_X and not ke.ctrl_pressed:
			GameBridge.toggle_dirty_play()
		elif ke.keycode == KEY_B and not ke.ctrl_pressed:
			_request_selected_sub()
		elif ke.keycode == KEY_M and not ke.ctrl_pressed:
			_toggle_mute()
		elif ke.keycode == KEY_ESCAPE and not _pending_decision.is_empty():
			if str(_pending_decision.get("type", "")) == "movement":
				GameBridge.submit_decision({"skip": true})
	elif event is InputEventMouseButton and event.pressed:
		var mb := event as InputEventMouseButton
		if mb.button_index == MOUSE_BUTTON_LEFT:
			_handle_board_click(mb.position)


func _handle_board_click(screen_pos: Vector2) -> void:
	var cam := get_viewport().get_camera_3d()
	if cam == null or arena == null:
		return
	var origin := cam.project_ray_origin(screen_pos)
	var dir := cam.project_ray_normal(screen_pos)
	var hit: Dictionary = arena.ray_pick_square(origin, dir)
	if hit.is_empty():
		return

	var sec := int(hit["sector"])
	var ring_name := str(hit["ring"])
	var pos := int(hit["position"])

	# 1. If a movement decision is pending and user clicked a legal option, submit it!
	if not _pending_decision.is_empty() and str(_pending_decision.get("type", "")) == "movement":
		var options: Array = _pending_decision.get("options", [])
		for opt in options:
			if (
				int(opt.get("sector", -1)) == sec
				and str(opt.get("ring", "")) == ring_name
				and int(opt.get("position", -1)) == pos
			):
				GameBridge.submit_decision({"option_index": int(opt["index"])})
				return

	# 2. Otherwise inspect any figure in that clicked square!
	var board_data: Array = GameBridge.state.get("board", [])
	for sq in board_data:
		if int(sq.get("sector", -1)) == sec and str(sq.get("ring", "")) == ring_name and int(sq.get("position", -1)) == pos:
			var sq_figs: Array = sq.get("figures", [])
			if sq_figs.size() > 0:
				var picked: Dictionary = sq_figs[0]
				_selected_figure_name = str(picked.get("name", ""))
				if hud and hud.has_method("set_selected_figure"):
					hud.set_selected_figure(picked)
			break


func _set_auto_play(enabled: bool) -> void:
	auto_play = enabled
	if auto_play:
		_auto_timer.start()
	else:
		_auto_timer.stop()
	if hud and hud.has_method("set_auto_play"):
		hud.set_auto_play(auto_play)


func _on_auto_tick() -> void:
	if GameBridge.state.get("game_over", false) or GameBridge.state.get("pending_decision", null) != null:
		_set_auto_play(false)
		return
	GameBridge.advance_phase()


func _on_state_updated(state: Dictionary) -> void:
	var board_data: Array = state.get("board", [])
	var home_team: Dictionary = state.get("home_team", {})
	var visitor_team: Dictionary = state.get("visitor_team", {})
	figures.update_from_state(board_data, home_team, visitor_team)

	var ball_data: Dictionary = state.get("ball", {})
	ball.update_from_state(ball_data)

	var ball_sector = ball_data.get("sector_index", -1)
	if ball_sector is int and ball_sector >= 0:
		camera_rig.focus_sector = ball_sector

	# Highlight active pending movement options in 3D
	var pending = state.get("pending_decision", null)
	if pending != null and typeof(pending) == TYPE_DICTIONARY:
		_pending_decision = pending
		if str(pending.get("type", "")) == "movement":
			arena.show_move_highlights(pending.get("options", []))
			var active_fig := str(pending.get("figure", ""))
			figures.highlight_figure(active_fig, Color(0.2, 1.0, 1.0))
		else:
			arena.clear_move_highlights()
	else:
		_pending_decision = {}
		arena.clear_move_highlights()

	if state.has("phase_result"):
		var pr: Dictionary = state["phase_result"]
		if sound_fx != null:
			if pr.has("phases"):
				for sub_pr in pr["phases"]:
					if typeof(sub_pr) == TYPE_DICTIONARY:
						sound_fx.play_for_phase_result(sub_pr)
			else:
				sound_fx.play_for_phase_result(pr)
		if pr.has("messages"):
			for msg in pr["messages"]:
				if ">>> GOAL!" in str(msg) or "GOAL!" in str(msg):
					_flash_goal_effect()
					break


func _request_selected_sub() -> void:
	GameBridge.manual_substitute(_selected_figure_name)


func _toggle_mute() -> void:
	if sound_fx == null:
		return
	var is_muted: bool = bool(sound_fx.toggle_mute())
	if hud and hud.has_method("set_muted"):
		hud.set_muted(is_muted)


func _on_game_over(_winner: String) -> void:
	_set_auto_play(false)


func _setup_lighting() -> void:
	var env := WorldEnvironment.new()
	env.name = "WorldEnv"
	var environment := Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.04, 0.05, 0.09)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.45, 0.48, 0.58)
	environment.ambient_light_energy = 0.55
	environment.tonemap_mode = Environment.TONE_MAPPER_ACES
	environment.glow_enabled = true
	environment.glow_intensity = 0.35
	environment.glow_bloom = 0.15
	environment.fog_enabled = false
	env.environment = environment
	add_child(env)

	var key_light := DirectionalLight3D.new()
	key_light.name = "OverheadKeyLight"
	key_light.rotation_degrees = Vector3(-65, 25, 0)
	key_light.light_energy = 1.15
	key_light.light_color = Color(1.0, 0.97, 0.92)
	add_child(key_light)

	var floodlight_positions := [
		Vector3(22, 18, 0),
		Vector3(-22, 18, 0),
		Vector3(0, 18, 22),
		Vector3(0, 18, -22),
	]
	for i in range(floodlight_positions.size()):
		var light := SpotLight3D.new()
		light.name = "Floodlight_%d" % i
		light.position = floodlight_positions[i]
		light.light_energy = 1.35
		light.light_color = Color(1.0, 0.95, 0.85)
		light.spot_range = 55.0
		light.spot_angle = 50.0
		add_child(light)
		light.look_at(Vector3.ZERO, Vector3.UP)

		var rig := MeshInstance3D.new()
		var box := BoxMesh.new()
		box.size = Vector3(1.0, 0.5, 1.0)
		rig.mesh = box
		rig.position = floodlight_positions[i] + Vector3(0, 0.5, 0)
		var mat := StandardMaterial3D.new()
		mat.albedo_color = Color(0.3, 0.3, 0.35)
		mat.metallic = 0.5
		rig.material_override = mat
		add_child(rig)

	var dir_light := DirectionalLight3D.new()
	dir_light.name = "MoonLight"
	dir_light.rotation_degrees = Vector3(-40, 30, 0)
	dir_light.light_energy = 0.8
	dir_light.light_color = Color(0.6, 0.65, 0.8)
	add_child(dir_light)


func _flash_goal_effect() -> void:
	var flash := ColorRect.new()
	flash.color = Color(1, 1, 0.7, 0.35)
	flash.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var cl := CanvasLayer.new()
	cl.layer = 10
	cl.add_child(flash)
	add_child(cl)
	var tween := create_tween()
	tween.tween_property(flash, "color:a", 0.0, 0.5)
	tween.tween_callback(cl.queue_free)
