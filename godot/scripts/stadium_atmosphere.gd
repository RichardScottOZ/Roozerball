## StadiumAtmosphere — Batched crowd stands, MultiMesh spectators, and dust (v0.5+).
##
## Merges all 192 stand segments into 1 ArrayMesh and all 200 crowd figures into
## 1 MultiMeshInstance3D (~392 draw calls reduced to 2!).
class_name StadiumAtmosphere
extends Node3D

const ArenaBuilderScript = preload("res://scripts/arena_builder.gd")

const NUM_SECTORS := 12
const SECTOR_NAMES := ["A","B","C","D","E","F","G","H","I","J","K","L"]
const STAND_INNER_R := 17.2
const STAND_OUTER_R := 25.0
const STAND_BASE_Y := 4.4
const STAND_TOP_Y := 9.0
const STAND_COLOR := Color(0.18, 0.18, 0.24)
const CROWD_COLOR := Color(0.45, 0.38, 0.30)


func build() -> void:
	_build_stands_batched()
	_build_sector_labels()
	_build_ambient_particles()


func _build_stands_batched() -> void:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var tiers := 4
	var segments := 48
	for tier_idx in range(tiers):
		var frac0 := float(tier_idx) / float(tiers)
		var frac1 := float(tier_idx + 1) / float(tiers)
		var r_in := STAND_INNER_R + frac0 * (STAND_OUTER_R - STAND_INNER_R)
		var r_out := STAND_INNER_R + frac1 * (STAND_OUTER_R - STAND_INNER_R)
		var y_in := STAND_BASE_Y + frac0 * (STAND_TOP_Y - STAND_BASE_Y)
		var y_out := STAND_BASE_Y + frac1 * (STAND_TOP_Y - STAND_BASE_Y)
		var col := STAND_COLOR.lerp(CROWD_COLOR, frac0 * 0.5)
		for i in range(segments):
			var a0 := float(i) / segments * TAU
			var a1 := float(i + 1) / segments * TAU
			var p0 := Vector3(cos(a0) * r_in,  y_in,  sin(a0) * r_in)
			var p1 := Vector3(cos(a1) * r_in,  y_in,  sin(a1) * r_in)
			var p2 := Vector3(cos(a1) * r_out, y_out, sin(a1) * r_out)
			var p3 := Vector3(cos(a0) * r_out, y_out, sin(a0) * r_out)
			st.set_color(col)
			st.set_normal(Vector3.UP)
			st.add_vertex(p0)
			st.add_vertex(p2)
			st.add_vertex(p1)
			st.add_vertex(p0)
			st.add_vertex(p3)
			st.add_vertex(p2)

	var stands_inst := MeshInstance3D.new()
	stands_inst.name = "MergedStands"
	stands_inst.mesh = st.commit()
	var stand_mat := StandardMaterial3D.new()
	stand_mat.vertex_color_use_as_albedo = true
	stand_mat.roughness = 0.9
	stand_mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	stands_inst.material_override = stand_mat
	add_child(stands_inst)

	# Single MultiMeshInstance3D for all 200 spectators!
	var crowd_count := 200
	var box := BoxMesh.new()
	box.size = Vector3(0.22, 0.52, 0.18)
	var crowd_mat := StandardMaterial3D.new()
	crowd_mat.vertex_color_use_as_albedo = true
	crowd_mat.roughness = 0.85
	box.material = crowd_mat

	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	mm.mesh = box
	mm.instance_count = crowd_count

	for idx in range(crowd_count):
		var angle := randf() * TAU
		var r := STAND_INNER_R + randf() * (STAND_OUTER_R - STAND_INNER_R)
		var tier_frac := (r - STAND_INNER_R) / (STAND_OUTER_R - STAND_INNER_R)
		var y := STAND_BASE_Y + tier_frac * (STAND_TOP_Y - STAND_BASE_Y) + 0.42
		var pos := Vector3(cos(angle) * r, y, sin(angle) * r)
		var xform := Transform3D(Basis(), pos).looking_at(Vector3(0, y * 0.5, 0), Vector3.UP)
		mm.set_instance_transform(idx, xform)
		mm.set_instance_color(idx, Color.from_hsv(randf(), 0.5, 0.45 + randf() * 0.28))

	var mm_inst := MultiMeshInstance3D.new()
	mm_inst.name = "CrowdMultiMesh"
	mm_inst.multimesh = mm
	add_child(mm_inst)


func _build_sector_labels() -> void:
	for i in range(NUM_SECTORS):
		var angle := i * (TAU / NUM_SECTORS) + (TAU / 24.0)
		var r: float = ArenaBuilderScript.WALL_RADIUS + 0.5
		var label := Label3D.new()
		label.text = SECTOR_NAMES[i]
		label.font_size = 72
		label.pixel_size = 0.01
		label.position = Vector3(cos(angle) * r, 5.8, sin(angle) * r)
		label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		label.modulate = Color(0.85, 0.85, 0.95, 0.8)
		label.outline_size = 4
		add_child(label)


func _build_ambient_particles() -> void:
	var particles := GPUParticles3D.new()
	particles.name = "AmbientDust"
	particles.amount = 150
	particles.lifetime = 8.0
	particles.visibility_aabb = AABB(Vector3(-20, -1, -20), Vector3(40, 15, 40))

	var mat := ParticleProcessMaterial.new()
	mat.emission_shape = ParticleProcessMaterial.EMISSION_SHAPE_BOX
	mat.emission_box_extents = Vector3(18, 6, 18)
	mat.direction = Vector3(0, 0.2, 0)
	mat.spread = 180.0
	mat.initial_velocity_min = 0.05
	mat.initial_velocity_max = 0.15
	mat.gravity = Vector3(0, -0.02, 0)
	mat.scale_min = 0.02
	mat.scale_max = 0.06
	mat.color = Color(1.0, 0.95, 0.85, 0.3)
	particles.process_material = mat

	var quad := QuadMesh.new()
	quad.size = Vector2(0.1, 0.1)
	particles.draw_pass_1 = quad
	add_child(particles)
