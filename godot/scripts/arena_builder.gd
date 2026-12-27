## ArenaBuilder — Procedurally generates the 3D circular banked track (v0.5+).
##
## Improvements in v0.5:
## - Continuous banked ring heights (no gaps between rings; figures & ball sit ON
##   the inclined surface instead of clipping underneath).
## - Merged single ArrayMesh for all 120 track squares (using vertex colours) and
##   single ArrayMesh for the 64-segment outer wall (~184 draw calls -> 2!).
## - Fixed tangential goal crossbar orientation.
## - Analytic ray-to-banked-surface 3D picking & glowing destination markers for
##   human-interactive 3D play.
class_name ArenaBuilder
extends Node3D

const NUM_SECTORS := 12
const SECTOR_NAMES := ["A","B","C","D","E","F","G","H","I","J","K","L"]
const RING_ORDER := ["floor", "lower", "middle", "upper"]

const RING_RADII := {
	"floor":  [3.0,  5.5],
	"lower":  [5.5,  8.5],
	"middle": [8.5, 12.0],
	"upper":  [12.0, 16.0],
}

const RING_INCLINE := {
	"floor":  0.0,
	"lower":  11.0,
	"middle": 19.0,
	"upper":  27.0,
}

const SQUARES_PER_RING := {
	"floor":  1,
	"lower":  2,
	"middle": 3,
	"upper":  4,
}

const ARC_SUBDIVISIONS := 4

## Continuous inner/outer heights computed from RING_INCLINE in _compute_ring_heights()
static var RING_HEIGHTS := {
	"floor":  0.0,
	"lower":  0.0,
	"middle": 0.58,
	"upper":  1.79,
}
var _ring_inner_y: Dictionary = {}
var _ring_outer_y: Dictionary = {}

const HOME_COLOR := Color(0.12, 0.47, 0.71)
const VISITOR_COLOR := Color(0.84, 0.15, 0.16)

const RING_COLORS := {
	"floor":  Color(0.14, 0.24, 0.42),
	"lower":  Color(0.28, 0.22, 0.38),
	"middle": Color(0.38, 0.27, 0.17),
	"upper":  Color(0.19, 0.36, 0.25),
}

const WALL_RADIUS := 16.4
const WALL_HEIGHT := 2.2

var square_anchors: Dictionary = {}
var goal_markers: Dictionary = {}
var _highlight_root: Node3D = null


func build() -> void:
	_compute_ring_heights()
	_build_track_surface_merged()
	_build_outer_wall_merged()
	_build_goals()
	_build_cannon_turret()
	_build_floor_surface()
	_highlight_root = Node3D.new()
	_highlight_root.name = "MoveHighlights"
	add_child(_highlight_root)


func _compute_ring_heights() -> void:
	var cur_y := 0.0
	for ring_name in RING_ORDER:
		var r_in: float = RING_RADII[ring_name][0]
		var r_out: float = RING_RADII[ring_name][1]
		var inc: float = RING_INCLINE[ring_name]
		_ring_inner_y[ring_name] = cur_y
		RING_HEIGHTS[ring_name] = cur_y
		var next_y := cur_y + (r_out - r_in) * tan(deg_to_rad(inc))
		_ring_outer_y[ring_name] = next_y
		cur_y = next_y


## Exact banked track height at radial distance *r* from the arena origin.
func surface_height_at_radius(r: float) -> float:
	for ring_name in RING_ORDER:
		var r_in: float = RING_RADII[ring_name][0]
		var r_out: float = RING_RADII[ring_name][1]
		if r >= r_in and r <= r_out:
			var t := clampf((r - r_in) / maxf(0.001, r_out - r_in), 0.0, 1.0)
			return lerpf(_ring_inner_y[ring_name], _ring_outer_y[ring_name], t)
	if r < 3.0:
		return 0.0
	return float(_ring_outer_y.get("upper", 3.8))


func _build_track_surface_merged() -> void:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)

	for sector_idx in range(NUM_SECTORS):
		var angle_start := sector_idx * (TAU / NUM_SECTORS)
		var angle_end := (sector_idx + 1) * (TAU / NUM_SECTORS)

		for ring_name in RING_ORDER:
			var r_in: float = RING_RADII[ring_name][0]
			var r_out: float = RING_RADII[ring_name][1]
			var y_in: float = _ring_inner_y[ring_name]
			var y_out: float = _ring_outer_y[ring_name]
			var sq_count: int = SQUARES_PER_RING[ring_name]
			var base_color: Color = RING_COLORS[ring_name]

			for sq_pos in range(sq_count):
				var frac_start := float(sq_pos) / float(sq_count)
				var frac_end := float(sq_pos + 1) / float(sq_count)
				var a0 := angle_start + frac_start * (angle_end - angle_start)
				var a1 := angle_start + frac_end * (angle_end - angle_start)

				# Subtle checker shade between adjacent squares so boundaries are crisp
				var shade := 1.06 if ((sector_idx + sq_pos) % 2 == 0) else 0.94
				var sq_col := Color(base_color.r * shade, base_color.g * shade, base_color.b * shade)
				if ring_name == "upper" and (sector_idx == 0 or sector_idx == 6):
					var gcol := HOME_COLOR if sector_idx == 0 else VISITOR_COLOR
					sq_col = sq_col.lerp(gcol, 0.38)

				for step in range(ARC_SUBDIVISIONS):
					var t0 := float(step) / float(ARC_SUBDIVISIONS)
					var t1 := float(step + 1) / float(ARC_SUBDIVISIONS)
					var sa := a0 + t0 * (a1 - a0)
					var ea := a0 + t1 * (a1 - a0)

					var p0 := Vector3(cos(sa) * r_in,  y_in,  sin(sa) * r_in)
					var p1 := Vector3(cos(ea) * r_in,  y_in,  sin(ea) * r_in)
					var p2 := Vector3(cos(ea) * r_out, y_out, sin(ea) * r_out)
					var p3 := Vector3(cos(sa) * r_out, y_out, sin(sa) * r_out)

					st.set_color(sq_col)
					st.add_vertex(p0)
					st.add_vertex(p2)
					st.add_vertex(p1)
					st.add_vertex(p0)
					st.add_vertex(p3)
					st.add_vertex(p2)

				var mid_angle := (a0 + a1) * 0.5
				var mid_r := (r_in + r_out) * 0.5
				var mid_y := (y_in + y_out) * 0.5
				var anchor := Node3D.new()
				anchor.position = Vector3(cos(mid_angle) * mid_r, mid_y, sin(mid_angle) * mid_r)
				anchor.name = "Anchor_%s_%s_%d" % [SECTOR_NAMES[sector_idx], ring_name, sq_pos]
				add_child(anchor)
				square_anchors["%d_%s_%d" % [sector_idx, ring_name, sq_pos]] = anchor

	st.generate_normals()
	var track_inst := MeshInstance3D.new()
	track_inst.name = "MergedTrackSurface"
	track_inst.mesh = st.commit()
	var mat := StandardMaterial3D.new()
	mat.vertex_color_use_as_albedo = true
	mat.roughness = 0.82
	mat.metallic = 0.06
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	track_inst.material_override = mat
	add_child(track_inst)


func _build_outer_wall_merged() -> void:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var base_y: float = _ring_outer_y["upper"]
	var segments := 64
	for i in range(segments):
		var a0 := float(i) / segments * TAU
		var a1 := float(i + 1) / segments * TAU
		var p0 := Vector3(cos(a0) * WALL_RADIUS, base_y - 0.2, sin(a0) * WALL_RADIUS)
		var p1 := Vector3(cos(a1) * WALL_RADIUS, base_y - 0.2, sin(a1) * WALL_RADIUS)
		var p2 := Vector3(cos(a1) * WALL_RADIUS, base_y + WALL_HEIGHT, sin(a1) * WALL_RADIUS)
		var p3 := Vector3(cos(a0) * WALL_RADIUS, base_y + WALL_HEIGHT, sin(a0) * WALL_RADIUS)
		var normal := Vector3(cos((a0 + a1) * 0.5), 0.0, sin((a0 + a1) * 0.5)).normalized()
		st.set_normal(normal)
		st.add_vertex(p0)
		st.add_vertex(p1)
		st.add_vertex(p2)
		st.add_vertex(p0)
		st.add_vertex(p2)
		st.add_vertex(p3)

	var inst := MeshInstance3D.new()
	inst.name = "MergedOuterWall"
	inst.mesh = st.commit()
	var mat := StandardMaterial3D.new()
	mat.albedo_color = Color(0.45, 0.45, 0.52)
	mat.roughness = 0.6
	mat.metallic = 0.3
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	inst.material_override = mat
	add_child(inst)


func _build_goals() -> void:
	var base_y: float = _ring_outer_y["upper"]
	for goal_sector: int in [0, 6]:
		var a_start := goal_sector * (TAU / NUM_SECTORS)
		var a_end := (goal_sector + 1) * (TAU / NUM_SECTORS)
		var mid_a := (a_start + a_end) * 0.5

		var goal_node := Node3D.new()
		goal_node.name = "Goal_%s" % ("Home" if goal_sector == 0 else "Visitor")

		var post_height := 1.8
		var post_radius := 0.08
		var goal_width := 1.5
		var goal_color: Color = HOME_COLOR if goal_sector == 0 else VISITOR_COLOR

		var post_positions: Array[Vector3] = []
		for offset: float in [-1.0, 1.0]:
			var post_angle := mid_a + offset * (goal_width / WALL_RADIUS)
			var ppos := Vector3(
				cos(post_angle) * WALL_RADIUS,
				base_y + post_height * 0.5,
				sin(post_angle) * WALL_RADIUS
			)
			post_positions.append(ppos)
			var post := _create_cylinder(post_radius, post_height, goal_color)
			post.position = ppos
			goal_node.add_child(post)

		# Crossbar spanning tangentially between the two goalposts!
		var span := post_positions[0].distance_to(post_positions[1])
		var crossbar := _create_cylinder(post_radius * 0.85, span, goal_color)
		var top_mid := (post_positions[0] + post_positions[1]) * 0.5
		top_mid.y = base_y + post_height
		crossbar.position = top_mid
		var tangent := (post_positions[1] - post_positions[0]).normalized()
		crossbar.basis = Basis(
			tangent.cross(Vector3.UP).normalized(),
			tangent,
			Vector3.UP
		).orthonormalized()
		goal_node.add_child(crossbar)

		var glow := _create_goal_glow(mid_a, base_y, goal_color)
		goal_node.add_child(glow)

		add_child(goal_node)
		goal_markers[goal_sector] = goal_node


func _build_cannon_turret() -> void:
	var turret := Node3D.new()
	turret.name = "CannonTurret"
	var pedestal := _create_cylinder(0.6, 2.5, Color(0.25, 0.25, 0.3))
	pedestal.position = Vector3(0, 1.25, 0)
	turret.add_child(pedestal)
	var barrel := _create_cylinder(0.15, 2.0, Color(0.4, 0.35, 0.3))
	barrel.position = Vector3(0, 2.5, -0.8)
	barrel.rotation_degrees.x = -30.0
	turret.add_child(barrel)
	add_child(turret)


func _build_floor_surface() -> void:
	var disc := _create_disc(3.0, Color(0.08, 0.35, 0.40))
	add_child(disc)


# ── interactive 3D move highlights & analytic ray picking ────────────

func clear_move_highlights() -> void:
	if _highlight_root == null:
		return
	for child in _highlight_root.get_children():
		child.queue_free()


func show_move_highlights(options: Array) -> void:
	clear_move_highlights()
	if _highlight_root == null:
		return
	for opt in options:
		if typeof(opt) != TYPE_DICTIONARY:
			continue
		var sec := int(opt.get("sector", 0))
		var ring_name := str(opt.get("ring", "middle"))
		var pos := int(opt.get("position", 0))
		var is_goal := bool(opt.get("is_goal", false))
		var wpos := get_square_world_pos(sec, ring_name, pos)

		var ring_mesh := CylinderMesh.new()
		ring_mesh.top_radius = 0.55
		ring_mesh.bottom_radius = 0.55
		ring_mesh.height = 0.08
		var inst := MeshInstance3D.new()
		inst.mesh = ring_mesh
		inst.position = wpos + Vector3(0, 0.08, 0)
		var col := Color(1.0, 0.85, 0.15, 0.78) if is_goal else Color(0.15, 0.95, 1.0, 0.72)
		var mat := StandardMaterial3D.new()
		mat.albedo_color = col
		mat.emission_enabled = true
		mat.emission = col
		mat.emission_energy_multiplier = 2.2
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		inst.material_override = mat
		_highlight_root.add_child(inst)


## Analytic ray-march against the radially-symmetric banked surface y = surface_height_at_radius(r).
## Returns {"sector": int, "ring": String, "position": int} or an empty Dictionary if missed.
func ray_pick_square(ray_origin: Vector3, ray_dir: Vector3) -> Dictionary:
	var dir := ray_dir.normalized()
	var prev_t := 0.5
	var prev_diff := (ray_origin.y + dir.y * prev_t) - surface_height_at_radius(
		Vector2(ray_origin.x + dir.x * prev_t, ray_origin.z + dir.z * prev_t).length()
	)
	for step in range(1, 140):
		var t := 0.5 + float(step) * 0.55
		var p := ray_origin + dir * t
		var r := Vector2(p.x, p.z).length()
		var diff := p.y - surface_height_at_radius(r)
		if prev_diff >= 0.0 and diff <= 0.0:
			# Linear refinement between prev_t and t
			var alpha := prev_diff / maxf(0.0001, prev_diff - diff)
			var hit := ray_origin + dir * lerpf(prev_t, t, alpha)
			return world_to_track_square(hit)
		prev_t = t
		prev_diff = diff
	return {}


func world_to_track_square(world_pos: Vector3) -> Dictionary:
	var r := Vector2(world_pos.x, world_pos.z).length()
	var matched_ring := ""
	for ring_name in RING_ORDER:
		if r >= RING_RADII[ring_name][0] and r <= RING_RADII[ring_name][1]:
			matched_ring = ring_name
			break
	if matched_ring == "":
		return {}
	var angle := atan2(world_pos.z, world_pos.x)
	if angle < 0.0:
		angle += TAU
	var sector_span := TAU / float(NUM_SECTORS)
	var sector_idx := clampi(int(floor(angle / sector_span)), 0, NUM_SECTORS - 1)
	var local_frac := (angle - float(sector_idx) * sector_span) / sector_span
	var sq_count: int = SQUARES_PER_RING[matched_ring]
	var sq_pos := clampi(int(floor(local_frac * float(sq_count))), 0, sq_count - 1)
	return {
		"sector": sector_idx,
		"ring": matched_ring,
		"position": sq_pos,
	}


# ── geometry helpers ─────────────────────────────────────────────────

func _create_cylinder(radius: float, height: float, color: Color) -> MeshInstance3D:
	var mesh := CylinderMesh.new()
	mesh.top_radius = radius
	mesh.bottom_radius = radius
	mesh.height = height
	mesh.radial_segments = 16
	var inst := MeshInstance3D.new()
	inst.mesh = mesh
	var mat := StandardMaterial3D.new()
	mat.albedo_color = color
	mat.roughness = 0.5
	mat.metallic = 0.3
	inst.material_override = mat
	return inst


func _create_goal_glow(angle: float, base_y: float, color: Color) -> MeshInstance3D:
	var mesh := BoxMesh.new()
	mesh.size = Vector3(2.0, 0.05, 2.0)
	var inst := MeshInstance3D.new()
	inst.mesh = mesh
	inst.position = Vector3(
		cos(angle) * (WALL_RADIUS - 1.0),
		base_y - 0.1,
		sin(angle) * (WALL_RADIUS - 1.0)
	)
	var mat := StandardMaterial3D.new()
	mat.albedo_color = Color(color.r, color.g, color.b, 0.4)
	mat.emission_enabled = true
	mat.emission = color
	mat.emission_energy_multiplier = 2.0
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	inst.material_override = mat
	return inst


func _create_disc(radius: float, color: Color) -> MeshInstance3D:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	st.set_color(color)
	st.set_normal(Vector3.UP)
	var segments := 48
	for i in range(segments):
		var a0 := float(i) / segments * TAU
		var a1 := float(i + 1) / segments * TAU
		st.add_vertex(Vector3.ZERO)
		st.add_vertex(Vector3(cos(a1) * radius, 0, sin(a1) * radius))
		st.add_vertex(Vector3(cos(a0) * radius, 0, sin(a0) * radius))
	var inst := MeshInstance3D.new()
	inst.mesh = st.commit()
	var mat := StandardMaterial3D.new()
	mat.albedo_color = color
	mat.roughness = 0.7
	mat.emission_enabled = true
	mat.emission = color
	mat.emission_energy_multiplier = 0.6
	inst.material_override = mat
	return inst


func get_square_world_pos(sector_idx: int, ring_name: String, position: int) -> Vector3:
	var key := "%d_%s_%d" % [sector_idx, ring_name, position]
	if square_anchors.has(key):
		return (square_anchors[key] as Node3D).global_position
	var r_in: float = RING_RADII.get(ring_name, [8.5, 12.0])[0]
	var r_out: float = RING_RADII.get(ring_name, [8.5, 12.0])[1]
	var sq_count: int = SQUARES_PER_RING.get(ring_name, 1)
	var angle_start := sector_idx * (TAU / NUM_SECTORS)
	var angle_end := (sector_idx + 1) * (TAU / NUM_SECTORS)
	var frac_mid := (float(position) + 0.5) / float(sq_count)
	var mid_angle := angle_start + frac_mid * (angle_end - angle_start)
	var mid_r := (r_in + r_out) * 0.5
	return Vector3(cos(mid_angle) * mid_r, surface_height_at_radius(mid_r), sin(mid_angle) * mid_r)
