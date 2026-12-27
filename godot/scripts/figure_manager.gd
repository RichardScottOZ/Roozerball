## FigureManager — Articulated 3D voxel/retro men, women & motorcycles (v0.8+).
##
## Replaces plain capsules/boxes with procedural blocky 3D characters:
## - Men & women skaters/catchers/riders (varied skin tones, ponytails/hair,
##   helmets, aero visors, shoulder pads, chest protectors & catcher mitts).
## - Articulated arms & roller-skate legs with live skating stride, idle ready
##   stance, grapple punches, and sprawled knockdowns.
## - 3D retro motorcycles with spinning wheels, handlebars, exhausts, headlight,
##   seated rider, and glowing 3D tow-bar cables.
## - Polar circular-arc skating along the banked track (never cuts across the
##   central cannon pit) with tangential forward facing and bank tilt.
class_name FigureManager
extends Node3D

const ANGULAR_LERP_SPEED := 7.5
const RADIAL_LERP_SPEED := 7.5

const TEAM_COLORS := {
	"home": Color(0.14, 0.50, 0.88),
	"visitor": Color(0.88, 0.18, 0.18),
}

const TEAM_TRIM_COLORS := {
	"home": Color(0.75, 0.90, 1.0),
	"visitor": Color(1.0, 0.82, 0.35),
}

const SKIN_TONES := [
	Color(0.96, 0.80, 0.69),
	Color(0.89, 0.69, 0.54),
	Color(0.76, 0.54, 0.38),
	Color(0.56, 0.37, 0.25),
	Color(0.38, 0.25, 0.17),
]

const HAIR_COLORS := [
	Color(0.15, 0.11, 0.09),
	Color(0.42, 0.24, 0.12),
	Color(0.82, 0.66, 0.28),
	Color(0.68, 0.24, 0.14),
	Color(0.22, 0.78, 0.88),
]

const TYPE_LABELS := {
	"bruiser": "B",
	"speeder": "S",
	"catcher": "C",
	"biker":   "K",
}

## Dictionary keyed by figure name -> Node3D root.
var _figures: Dictionary = {}
## Polar & animation state per figure name -> Dictionary.
var _anim_state: Dictionary = {}
## Latest metadata per figure name -> Dictionary.
var _figure_info: Dictionary = {}

var _tow_root: Node3D = null
var _time_sec: float = 0.0

## Reference to ArenaBuilder for coordinate & banked height queries.
var arena: Node3D = null


func _ready() -> void:
	_tow_root = Node3D.new()
	_tow_root.name = "TowCables"
	add_child(_tow_root)


func _process(delta: float) -> void:
	_time_sec += delta
	for fig_name in _figures:
		var node: Node3D = _figures[fig_name]
		var st: Dictionary = _anim_state.get(fig_name, {})
		if st.is_empty():
			continue

		var cur_a: float = float(st["cur_angle"])
		var tgt_a: float = float(st["tgt_angle"])
		var cur_r: float = float(st["cur_radius"])
		var tgt_r: float = float(st["tgt_radius"])

		var diff_a := wrapf(tgt_a - cur_a, -PI, PI)
		var step_t := clampf(delta * ANGULAR_LERP_SPEED, 0.0, 1.0)
		var new_a := cur_a + diff_a * step_t
		var new_r := lerpf(cur_r, tgt_r, clampf(delta * RADIAL_LERP_SPEED, 0.0, 1.0))

		var arc_vel: float = absf(diff_a) * new_r + absf(tgt_r - cur_r)
		st["cur_angle"] = new_a
		st["cur_radius"] = new_r
		st["phase"] = float(st["phase"]) + delta * (11.0 if arc_vel > 0.2 else 3.2)

		var surf_y := 0.0
		if arena != null and arena.has_method("surface_height_at_radius"):
			surf_y = float(arena.surface_height_at_radius(new_r))
		node.position = Vector3(cos(new_a) * new_r, surf_y, sin(new_a) * new_r)

		# Orient tangentially counter-clockwise (decreasing angle: tangent = (sin(a), 0, -cos(a)))
		var fwd := Vector3(sin(new_a), 0.0, -cos(new_a)).normalized()
		var inward := Vector3(-cos(new_a), 0.0, -sin(new_a)).normalized()
		var bank_deg := _bank_angle_for_radius(new_r)
		var up_vec := (Vector3.UP + inward * tan(deg_to_rad(bank_deg))).normalized()
		var right_vec := fwd.cross(up_vec).normalized()
		var ortho_up := right_vec.cross(fwd).normalized()
		node.basis = Basis(right_vec, ortho_up, -fwd).orthonormalized()

		_animate_character_pose(node, _figure_info.get(fig_name, {}), float(st["phase"]), arc_vel)

	_rebuild_tow_cables()


func _bank_angle_for_radius(r: float) -> float:
	if r < 5.5:
		return 0.0
	if r < 8.5:
		return 11.0
	if r < 12.0:
		return 19.0
	return 27.0


# ── public API ───────────────────────────────────────────────────────

func update_from_state(board_data: Array, _home_team: Dictionary, _visitor_team: Dictionary) -> void:
	var figure_states: Dictionary = {}

	for sq in board_data:
		var sector_idx: int = int(sq.get("sector", 0))
		var ring_name: String = str(sq.get("ring", "middle"))
		var position: int = int(sq.get("position", 0))
		var figures: Array = sq.get("figures", [])
		for i in range(figures.size()):
			var fig: Dictionary = figures[i]
			var fig_name: String = str(fig.get("name", "Unknown"))
			figure_states[fig_name] = {
				"type": str(fig.get("type", "bruiser")),
				"team": str(fig.get("team", "home")),
				"status": str(fig.get("status", "standing")),
				"is_fallen": bool(fig.get("is_fallen", false)),
				"has_ball": bool(fig.get("has_ball", false)),
				"is_towed": bool(fig.get("is_towed", false)),
				"towed_by": fig.get("towed_by", null),
				"sector_index": sector_idx,
				"ring": ring_name,
				"position": position,
				"slot_offset": i,
				"slot_count": figures.size(),
			}

	for fig_name in figure_states:
		var info: Dictionary = figure_states[fig_name]
		_figure_info[fig_name] = info
		var is_new := not _figures.has(fig_name)
		if is_new:
			_create_figure_node(fig_name, info)

		if arena != null:
			var base_pos: Vector3 = arena.get_square_world_pos(
				info["sector_index"], info["ring"], info["position"]
			)
			var base_a := atan2(base_pos.z, base_pos.x)
			var base_r := Vector2(base_pos.x, base_pos.z).length()

			# Spread multiple figures neatly within the square without colliding
			var slot_off: int = int(info["slot_offset"])
			var slot_cnt: int = maxi(1, int(info["slot_count"]))
			var radial_spread := 0.0
			var angular_spread := 0.0
			if slot_cnt > 1:
				radial_spread = ((slot_off % 2) - 0.5) * 0.62
				angular_spread = (float(slot_off) - float(slot_cnt - 1) * 0.5) * (0.34 / maxf(4.0, base_r))

			var tgt_a := base_a + angular_spread
			var tgt_r := clampf(base_r + radial_spread, 3.3, 15.6)

			if is_new or not _anim_state.has(fig_name):
				var surf_y: float = float(arena.surface_height_at_radius(tgt_r))
				_anim_state[fig_name] = {
					"cur_angle": tgt_a,
					"cur_radius": tgt_r,
					"tgt_angle": tgt_a,
					"tgt_radius": tgt_r,
					"phase": float(_name_hash(fig_name) % 100) * 0.06,
				}
				_figures[fig_name].position = Vector3(cos(tgt_a) * tgt_r, surf_y, sin(tgt_a) * tgt_r)
			else:
				_anim_state[fig_name]["tgt_angle"] = tgt_a
				_anim_state[fig_name]["tgt_radius"] = tgt_r

		_update_figure_visual(fig_name, info)

	var to_remove: Array[String] = []
	for fig_name in _figures:
		if not figure_states.has(fig_name):
			to_remove.append(fig_name)
	for fig_name in to_remove:
		(_figures[fig_name] as Node3D).queue_free()
		_figures.erase(fig_name)
		_anim_state.erase(fig_name)
		_figure_info.erase(fig_name)


func get_figure_world_pos(fig_name: String) -> Vector3:
	var node: Node3D = _figures.get(fig_name)
	if node == null:
		return Vector3.ZERO
	return node.global_position


func highlight_figure(fig_name: String, color: Color) -> void:
	var node: Node3D = _figures.get(fig_name)
	if node == null:
		return
	var ring_inst := node.get_node_or_null("SelectRing") as MeshInstance3D
	if ring_inst and ring_inst.material_override:
		var mat := ring_inst.material_override as StandardMaterial3D
		mat.albedo_color = Color(color.r, color.g, color.b, 0.85)
		mat.emission = color
		ring_inst.visible = true


func clear_highlight(fig_name: String) -> void:
	var node: Node3D = _figures.get(fig_name)
	if node == null:
		return
	var ring_inst := node.get_node_or_null("SelectRing") as MeshInstance3D
	if ring_inst:
		var has_ball: bool = bool(_figure_info.get(fig_name, {}).get("has_ball", false))
		ring_inst.visible = has_ball


# ── procedural 3D voxel men, women & motorcycles ─────────────────────

func _name_hash(s: String) -> int:
	var h: int = 5381
	for i in range(s.length()):
		h = ((h << 5) + h + s.unicode_at(i)) & 0x7FFFFFFF
	return h


func _make_box(size: Vector3, mat: Material, pos: Vector3 = Vector3.ZERO, node_name: String = "") -> MeshInstance3D:
	var bm := BoxMesh.new()
	bm.size = size
	var mi := MeshInstance3D.new()
	if node_name != "":
		mi.name = node_name
	mi.mesh = bm
	mi.position = pos
	mi.material_override = mat
	return mi


func _make_cyl(radius: float, height: float, mat: Material, pos: Vector3 = Vector3.ZERO, node_name: String = "") -> MeshInstance3D:
	var cm := CylinderMesh.new()
	cm.top_radius = radius
	cm.bottom_radius = radius
	cm.height = height
	cm.radial_segments = 12
	var mi := MeshInstance3D.new()
	if node_name != "":
		mi.name = node_name
	mi.mesh = cm
	mi.position = pos
	mi.material_override = mat
	return mi


func _make_mat(col: Color, rough: float = 0.55, metal: float = 0.12, emit_energy: float = 0.0) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.albedo_color = col
	m.roughness = rough
	m.metallic = metal
	if emit_energy > 0.0:
		m.emission_enabled = true
		m.emission = col
		m.emission_energy_multiplier = emit_energy
	return m


func _create_figure_node(fig_name: String, info: Dictionary) -> void:
	var root := Node3D.new()
	root.name = fig_name.replace(" ", "_")

	var h := _name_hash(fig_name)
	var is_female := (h % 2) == 1
	var skin_col: Color = SKIN_TONES[(h / 2) % SKIN_TONES.size()]
	var hair_col: Color = HAIR_COLORS[(h / 7) % HAIR_COLORS.size()]
	var fig_type: String = str(info.get("type", "bruiser"))
	var team: String = str(info.get("team", "home"))
	var jersey_col: Color = TEAM_COLORS.get(team, TEAM_COLORS["home"])
	var trim_col: Color = TEAM_TRIM_COLORS.get(team, Color.WHITE)

	var jersey_mat := _make_mat(jersey_col, 0.48, 0.15)
	jersey_mat.resource_name = "JerseyMat"
	root.set_meta("jersey_mat", jersey_mat)
	root.set_meta("base_jersey_col", jersey_col)

	var trim_mat := _make_mat(trim_col, 0.4, 0.25)
	var skin_mat := _make_mat(skin_col, 0.72, 0.0)
	var hair_mat := _make_mat(hair_col, 0.75, 0.0)
	var dark_mat := _make_mat(Color(0.14, 0.15, 0.19), 0.65, 0.25)
	var chrome_mat := _make_mat(Color(0.78, 0.82, 0.88), 0.22, 0.85)
	var visor_col := Color(0.2, 0.92, 1.0) if team == "home" else Color(1.0, 0.75, 0.15)
	var visor_mat := _make_mat(visor_col, 0.2, 0.4, 1.2)

	var pose_root := Node3D.new()
	pose_root.name = "PoseRoot"
	pose_root.scale = Vector3(1.22, 1.22, 1.22)
	root.add_child(pose_root)

	if fig_type == "biker":
		_build_voxel_biker(pose_root, is_female, jersey_mat, trim_mat, skin_mat, hair_mat, dark_mat, chrome_mat, visor_mat)
	else:
		_build_voxel_skater(pose_root, fig_type, is_female, jersey_mat, trim_mat, skin_mat, hair_mat, dark_mat, chrome_mat, visor_mat)

	# Glowing base ring (shown for ball carrier or selected figure)
	var sel_ring := _make_cyl(0.46, 0.04, _make_mat(Color(1.0, 0.88, 0.2, 0.85), 0.3, 0.1, 2.0), Vector3(0, 0.03, 0), "SelectRing")
	(sel_ring.material_override as StandardMaterial3D).transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	sel_ring.visible = false
	root.add_child(sel_ring)

	# Role + ball billboard badge above helmet
	var label := Label3D.new()
	label.name = "Label"
	label.text = TYPE_LABELS.get(fig_type, "?")
	label.font_size = 42
	label.pixel_size = 0.012
	label.position = Vector3(0, 1.56 if fig_type != "biker" else 1.48, 0)
	label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	label.modulate = Color.WHITE
	label.outline_size = 7
	root.add_child(label)

	add_child(root)
	_figures[fig_name] = root


func _build_voxel_skater(
	pose_root: Node3D,
	fig_type: String,
	is_female: bool,
	jersey_mat: StandardMaterial3D,
	trim_mat: StandardMaterial3D,
	skin_mat: StandardMaterial3D,
	hair_mat: StandardMaterial3D,
	dark_mat: StandardMaterial3D,
	chrome_mat: StandardMaterial3D,
	visor_mat: StandardMaterial3D,
) -> void:
	var torso_w := 0.36 if fig_type == "bruiser" else (0.27 if is_female else 0.31)
	var waist_w := 0.23 if is_female else 0.28
	var torso_d := 0.20 if fig_type == "bruiser" else 0.17

	# Hips / shorts
	pose_root.add_child(_make_box(Vector3(waist_w, 0.14, torso_d), dark_mat, Vector3(0, 0.44, 0), "Hips"))

	# Jersey torso + chest stripe
	pose_root.add_child(_make_box(Vector3(torso_w, 0.32, torso_d), jersey_mat, Vector3(0, 0.66, 0), "Torso"))
	pose_root.add_child(_make_box(Vector3(torso_w + 0.01, 0.07, torso_d + 0.01), trim_mat, Vector3(0, 0.68, 0)))

	# Role-specific torso armor
	if fig_type == "bruiser":
		pose_root.add_child(_make_box(Vector3(0.14, 0.11, 0.23), trim_mat, Vector3(-(torso_w * 0.5 + 0.04), 0.78, 0)))
		pose_root.add_child(_make_box(Vector3(0.14, 0.11, 0.23), trim_mat, Vector3(torso_w * 0.5 + 0.04, 0.78, 0)))
	elif fig_type == "catcher":
		# Ribbed padded chest guard
		pose_root.add_child(_make_box(Vector3(torso_w * 0.85, 0.26, 0.05), dark_mat, Vector3(0, 0.66, -torso_d * 0.5 - 0.02)))

	# Head + Helmet + Hair/Ponytail
	var head := Node3D.new()
	head.name = "HeadPivot"
	head.position = Vector3(0, 0.84, 0)
	head.add_child(_make_box(Vector3(0.22, 0.21, 0.22), skin_mat, Vector3(0, 0.11, 0)))
	# Helmet shell
	head.add_child(_make_box(Vector3(0.25, 0.11, 0.25), jersey_mat, Vector3(0, 0.19, 0)))
	head.add_child(_make_box(Vector3(0.24, 0.13, 0.13), jersey_mat, Vector3(0, 0.12, 0.06)))
	# Eyes or aero visor
	if fig_type == "speeder":
		head.add_child(_make_box(Vector3(0.23, 0.06, 0.03), visor_mat, Vector3(0, 0.13, -0.115)))
		head.add_child(_make_box(Vector3(0.06, 0.05, 0.27), trim_mat, Vector3(0, 0.25, 0.02)))
	elif fig_type == "catcher":
		head.add_child(_make_box(Vector3(0.22, 0.03, 0.03), chrome_mat, Vector3(0, 0.10, -0.12)))
		head.add_child(_make_box(Vector3(0.22, 0.03, 0.03), chrome_mat, Vector3(0, 0.05, -0.12)))
	else:
		# 8-bit pixel eyes + bruiser crest
		head.add_child(_make_box(Vector3(0.04, 0.04, 0.02), dark_mat, Vector3(-0.05, 0.13, -0.11)))
		head.add_child(_make_box(Vector3(0.04, 0.04, 0.02), dark_mat, Vector3(0.05, 0.13, -0.11)))
		if not is_female:
			head.add_child(_make_box(Vector3(0.05, 0.07, 0.22), hair_mat, Vector3(0, 0.26, 0)))

	if is_female:
		# Voxel ponytail streaming out behind the helmet!
		head.add_child(_make_box(Vector3(0.08, 0.08, 0.09), hair_mat, Vector3(0, 0.11, 0.15)))
		head.add_child(_make_box(Vector3(0.07, 0.15, 0.08), hair_mat, Vector3(0, 0.01, 0.19)))
	else:
		head.add_child(_make_box(Vector3(0.22, 0.06, 0.05), hair_mat, Vector3(0, 0.06, 0.11)))
	pose_root.add_child(head)

	# Articulated Left & Right Arms (+ Catcher's Mitt / Held Steel Ball!)
	var arm_x := torso_w * 0.5 + 0.07
	for side_idx in range(2):
		var is_left := (side_idx == 0)
		var sx := -arm_x if is_left else arm_x
		var arm_piv := Node3D.new()
		arm_piv.name = "LeftArm" if is_left else "RightArm"
		arm_piv.position = Vector3(sx, 0.78, 0)
		arm_piv.add_child(_make_box(Vector3(0.10, 0.16, 0.10), jersey_mat, Vector3(0, -0.07, 0)))
		arm_piv.add_child(_make_box(Vector3(0.09, 0.15, 0.09), skin_mat, Vector3(0, -0.21, 0)))
		if is_left and fig_type == "catcher":
			# Oversized 8-bit catcher's webbing mitt!
			var mitt_mat := _make_mat(Color(0.55, 0.32, 0.14), 0.7, 0.1)
			arm_piv.add_child(_make_box(Vector3(0.16, 0.18, 0.14), mitt_mat, Vector3(-0.02, -0.30, -0.04)))
		if not is_left:
			# Mini glowing steel ball in right hand when carrying the ball
			var held_ball := MeshInstance3D.new()
			held_ball.name = "HeldBall"
			var sp := SphereMesh.new()
			sp.radius = 0.085
			sp.height = 0.17
			held_ball.mesh = sp
			held_ball.position = Vector3(0.02, -0.30, -0.07)
			held_ball.material_override = _make_mat(Color(1.0, 0.65, 0.15), 0.15, 0.85, 2.5)
			held_ball.visible = false
			arm_piv.add_child(held_ball)
		pose_root.add_child(arm_piv)

	# Articulated Left & Right Legs with Roller Skates & Wheels!
	for side_idx in range(2):
		var is_left := (side_idx == 0)
		var lx := -0.09 if is_left else 0.09
		var leg_piv := Node3D.new()
		leg_piv.name = "LeftLeg" if is_left else "RightLeg"
		leg_piv.position = Vector3(lx, 0.39, 0)
		leg_piv.add_child(_make_box(Vector3(0.11, 0.22, 0.11), skin_mat, Vector3(0, -0.11, 0)))
		# Skate boot
		leg_piv.add_child(_make_box(Vector3(0.12, 0.11, 0.20), jersey_mat, Vector3(0, -0.27, -0.03)))
		# Roller skate chassis + front/back wheels
		leg_piv.add_child(_make_box(Vector3(0.13, 0.03, 0.22), chrome_mat, Vector3(0, -0.34, -0.03)))
		for wz: float in [-0.10, 0.04]:
			var wh := _make_cyl(0.035, 0.15, dark_mat, Vector3(0, -0.365, wz))
			wh.rotation_degrees.z = 90.0
			leg_piv.add_child(wh)
		pose_root.add_child(leg_piv)


func _build_voxel_biker(
	pose_root: Node3D,
	is_female: bool,
	jersey_mat: StandardMaterial3D,
	trim_mat: StandardMaterial3D,
	skin_mat: StandardMaterial3D,
	hair_mat: StandardMaterial3D,
	dark_mat: StandardMaterial3D,
	chrome_mat: StandardMaterial3D,
	visor_mat: StandardMaterial3D,
) -> void:
	# 1. Retro-futuristic 3D Motorcycle (facing -Z forward)
	var bike := Node3D.new()
	bike.name = "BikeFrame"

	for wheel_idx in range(2):
		var is_front := (wheel_idx == 0)
		var wz := -0.44 if is_front else 0.42
		var wpiv := Node3D.new()
		wpiv.name = "FrontWheel" if is_front else "RearWheel"
		wpiv.position = Vector3(0, 0.20, wz)
		var tyre := _make_cyl(0.20, 0.14, dark_mat)
		tyre.rotation_degrees.z = 90.0
		wpiv.add_child(tyre)
		var hub := _make_cyl(0.10, 0.16, chrome_mat)
		hub.rotation_degrees.z = 90.0
		wpiv.add_child(hub)
		# Spoke bar so wheel rotation is visibly obvious!
		wpiv.add_child(_make_box(Vector3(0.17, 0.04, 0.26), trim_mat))
		bike.add_child(wpiv)

	# Engine block + team fairing + saddle
	bike.add_child(_make_box(Vector3(0.24, 0.22, 0.56), dark_mat, Vector3(0, 0.26, 0.0)))
	bike.add_child(_make_box(Vector3(0.28, 0.18, 0.44), jersey_mat, Vector3(0, 0.41, -0.06)))
	bike.add_child(_make_box(Vector3(0.29, 0.05, 0.45), trim_mat, Vector3(0, 0.44, -0.06)))
	bike.add_child(_make_box(Vector3(0.22, 0.08, 0.30), dark_mat, Vector3(0, 0.44, 0.22)))

	# Front forks, handlebars & glowing headlight
	var forks := _make_box(Vector3(0.18, 0.38, 0.07), chrome_mat, Vector3(0, 0.42, -0.35))
	forks.rotation_degrees.x = 22.0
	bike.add_child(forks)
	bike.add_child(_make_box(Vector3(0.48, 0.05, 0.05), chrome_mat, Vector3(0, 0.62, -0.26)))
	var lamp_mat := _make_mat(Color(1.0, 0.95, 0.72), 0.1, 0.2, 3.0)
	bike.add_child(_make_box(Vector3(0.14, 0.10, 0.06), lamp_mat, Vector3(0, 0.52, -0.44)))

	# Twin rear chrome exhausts + tow bar hitch loop
	for ex_x: float in [-0.14, 0.14]:
		var pipe := _make_cyl(0.035, 0.42, chrome_mat, Vector3(ex_x, 0.25, 0.38))
		pipe.rotation_degrees.x = 78.0
		bike.add_child(pipe)
	bike.add_child(_make_box(Vector3(0.26, 0.04, 0.12), trim_mat, Vector3(0, 0.34, 0.60)))
	pose_root.add_child(bike)

	# 2. Seated Rider (man or woman leaning forward gripping handlebars!)
	var rider := Node3D.new()
	rider.name = "Rider"
	rider.position = Vector3(0, 0.48, 0.16)
	var torso_w := 0.26 if is_female else 0.30
	var torso := _make_box(Vector3(torso_w, 0.30, 0.17), jersey_mat, Vector3(0, 0.16, -0.05))
	torso.rotation_degrees.x = -22.0
	rider.add_child(torso)

	var head := Node3D.new()
	head.position = Vector3(0, 0.34, -0.12)
	head.add_child(_make_box(Vector3(0.21, 0.20, 0.21), jersey_mat, Vector3(0, 0.09, 0)))
	head.add_child(_make_box(Vector3(0.20, 0.07, 0.03), visor_mat, Vector3(0, 0.09, -0.105)))
	if is_female:
		head.add_child(_make_box(Vector3(0.07, 0.14, 0.08), hair_mat, Vector3(0, 0.02, 0.14)))
	rider.add_child(head)

	for sx: float in [-0.18, 0.18]:
		var arm := _make_box(Vector3(0.09, 0.28, 0.09), jersey_mat, Vector3(sx, 0.16, -0.22))
		arm.rotation_degrees.x = -58.0
		rider.add_child(arm)
		var leg := _make_box(Vector3(0.10, 0.26, 0.10), dark_mat, Vector3(sx * 0.85, -0.08, -0.05))
		leg.rotation_degrees.x = 28.0
		rider.add_child(leg)
	pose_root.add_child(rider)


func _animate_character_pose(node: Node3D, info: Dictionary, phase: float, arc_vel: float) -> void:
	var pose_root := node.get_node_or_null("PoseRoot") as Node3D
	if pose_root == null:
		return

	var status: String = str(info.get("status", "standing"))
	var fig_type: String = str(info.get("type", "bruiser"))
	var is_down := bool(info.get("is_fallen", false)) or (status in ["fallen", "unconscious", "dead"])

	if is_down:
		pose_root.rotation_degrees = Vector3(0.0, 0.0, 84.0)
		pose_root.position.y = 0.12
		return

	pose_root.position.y = 0.0
	if status == "injured":
		pose_root.rotation_degrees = Vector3(8.0, 0.0, 14.0)
	else:
		pose_root.rotation_degrees = Vector3.ZERO

	if fig_type == "biker":
		var bike := pose_root.get_node_or_null("BikeFrame") as Node3D
		if bike:
			var spin_rate := 1.8 if arc_vel > 0.2 else 0.15
			for wname in ["FrontWheel", "RearWheel"]:
				var wh := bike.get_node_or_null(wname) as Node3D
				if wh:
					wh.rotation.x = -phase * spin_rate
			# Subtle engine vibration + lean into curve when moving fast
			pose_root.position.y = absf(sin(phase * 2.5)) * 0.015
			if arc_vel > 0.25:
				pose_root.rotation_degrees.z = -10.0
		return

	# Skater / Catcher articulated limbs
	var l_leg := pose_root.get_node_or_null("LeftLeg") as Node3D
	var r_leg := pose_root.get_node_or_null("RightLeg") as Node3D
	var l_arm := pose_root.get_node_or_null("LeftArm") as Node3D
	var r_arm := pose_root.get_node_or_null("RightArm") as Node3D
	var has_ball: bool = bool(info.get("has_ball", false))

	if status == "man_to_man":
		# Grappling / trading punches!
		var punch := sin(phase * 2.6) * 0.85
		if l_arm:
			l_arm.rotation = Vector3(0.9 + punch, 0.0, 0.15)
		if r_arm:
			r_arm.rotation = Vector3(0.9 - punch, 0.0, -0.15)
		if l_leg:
			l_leg.rotation = Vector3(0.18, 0.0, 0.08)
		if r_leg:
			r_leg.rotation = Vector3(-0.18, 0.0, -0.08)
	elif arc_vel > 0.18:
		# Active roller-skating stride!
		var swing := sin(phase) * 0.68
		var push_out := maxf(0.0, sin(phase)) * 0.18
		var push_out_r := maxf(0.0, -sin(phase)) * 0.18
		pose_root.rotation_degrees.x = -12.0  # Athletic forward skate lean
		pose_root.position.y = absf(cos(phase)) * 0.04
		if l_leg:
			l_leg.rotation = Vector3(swing, 0.0, push_out)
		if r_leg:
			r_leg.rotation = Vector3(-swing, 0.0, -push_out_r)
		if l_arm:
			l_arm.rotation = Vector3(-swing * 0.8, 0.0, 0.10)
		if r_arm:
			r_arm.rotation = Vector3(0.45 if has_ball else swing * 0.8, 0.0, -0.10)
	else:
		# Ready derby crouch + subtle idle bob
		var bob := sin(phase) * 0.025
		pose_root.position.y = bob
		pose_root.rotation_degrees.x = -5.0
		if l_leg:
			l_leg.rotation = Vector3(0.08, 0.0, 0.05)
		if r_leg:
			r_leg.rotation = Vector3(-0.08, 0.0, -0.05)
		if l_arm:
			l_arm.rotation = Vector3(0.15 + bob * 2.0, 0.0, 0.12)
		if r_arm:
			r_arm.rotation = Vector3(0.55 if has_ball else (-0.12 - bob * 2.0), 0.0, -0.12)


func _update_figure_visual(fig_name: String, info: Dictionary) -> void:
	var node: Node3D = _figures.get(fig_name)
	if node == null:
		return

	var status: String = str(info.get("status", "standing"))
	var has_ball: bool = bool(info.get("has_ball", false))
	var jersey_mat := node.get_meta("jersey_mat", null) as StandardMaterial3D
	var base_col: Color = node.get_meta("base_jersey_col", TEAM_COLORS["home"])

	if jersey_mat != null:
		var col := base_col
		if status in ["unconscious", "dead"]:
			col = Color(0.32, 0.32, 0.35)
		elif status in ["fallen", "injured"]:
			col = col.darkened(0.35)
		elif status in ["shaken", "badly_shaken"]:
			col = col.darkened(0.18)
		jersey_mat.albedo_color = col
		if has_ball:
			jersey_mat.emission_enabled = true
			jersey_mat.emission = Color(1.0, 0.85, 0.2)
			jersey_mat.emission_energy_multiplier = 0.65
		else:
			jersey_mat.emission_enabled = false

	# Toggle held mini steel ball & base glow ring
	var pose_root := node.get_node_or_null("PoseRoot")
	if pose_root:
		var r_arm := pose_root.get_node_or_null("RightArm")
		if r_arm:
			var held := r_arm.get_node_or_null("HeldBall") as Node3D
			if held:
				held.visible = has_ball

	var sel_ring := node.get_node_or_null("SelectRing") as MeshInstance3D
	if sel_ring:
		sel_ring.visible = has_ball
		if has_ball and sel_ring.material_override:
			var rmat := sel_ring.material_override as StandardMaterial3D
			rmat.albedo_color = Color(1.0, 0.85, 0.15, 0.85)
			rmat.emission = Color(1.0, 0.85, 0.15)

	var label := node.get_node_or_null("Label") as Label3D
	if label:
		var lbl_text: String = TYPE_LABELS.get(str(info.get("type", "bruiser")), "?")
		if has_ball:
			lbl_text += " ●"
		label.text = lbl_text


func _rebuild_tow_cables() -> void:
	if _tow_root == null:
		return
	for child in _tow_root.get_children():
		child.queue_free()

	for fig_name in _figure_info:
		var info: Dictionary = _figure_info[fig_name]
		if not bool(info.get("is_towed", false)):
			continue
		var biker_name = info.get("towed_by", null)
		if biker_name == null or not (biker_name is String) or not _figures.has(biker_name) or not _figures.has(fig_name):
			continue
		var p_skater: Vector3 = (_figures[fig_name] as Node3D).position + Vector3(0, 0.52, 0)
		var p_biker: Vector3 = (_figures[biker_name] as Node3D).position + Vector3(0, 0.42, 0)
		var span := p_skater.distance_to(p_biker)
		if span < 0.05 or span > 12.0:
			continue
		var cable := _make_cyl(0.03, span, _make_mat(Color(0.2, 1.0, 0.45), 0.2, 0.1, 2.2))
		cable.position = (p_skater + p_biker) * 0.5
		var dir := (p_biker - p_skater).normalized()
		var ref := Vector3.UP if absf(dir.dot(Vector3.UP)) < 0.95 else Vector3.RIGHT
		var side := dir.cross(ref).normalized()
		var fwd := side.cross(dir).normalized()
		cable.basis = Basis(side, dir, fwd).orthonormalized()
		_tow_root.add_child(cable)
