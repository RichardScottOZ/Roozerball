## SoundFX — Zero-asset procedural 16-bit PCM stereo sound synthesiser for Godot 3D (v1.0+).
##
## Synthesises retro/arcade stadium sound cues (cannon boom, goal horn & chord, referee whistle,
## cycle crash, brawl thud, ball catch/activation chime) directly into AudioStreamWAV buffers.
extends Node

const SAMPLE_RATE := 22050
const POOL_SIZE := 6

var muted: bool = false
var _clips: Dictionary = {}
var _players: Array[AudioStreamPlayer] = []
var _cursor: int = 0


func _ready() -> void:
	for i in range(POOL_SIZE):
		var p := AudioStreamPlayer.new()
		p.name = "SFXPlayer_%d" % i
		p.volume_db = -5.0
		add_child(p)
		_players.append(p)
	_build_clips()


func toggle_mute() -> bool:
	muted = not muted
	return muted


func play(cue: String) -> void:
	if muted or not _clips.has(cue) or _players.is_empty():
		return
	var player: AudioStreamPlayer = _players[_cursor]
	_cursor = (_cursor + 1) % _players.size()
	player.stream = _clips[cue]
	player.play()


func play_for_phase_result(pr: Dictionary) -> void:
	if muted or pr.is_empty():
		return
	var played: Dictionary = {}
	var events: Array = pr.get("events", [])
	for ev in events:
		if typeof(ev) != TYPE_DICTIONARY:
			continue
		var etype := str(ev.get("type", ""))
		if played.has(etype):
			continue
		if _clips.has(etype):
			play(etype)
			played[etype] = true

	if played.is_empty() and pr.has("messages"):
		for raw in pr["messages"]:
			var low := str(raw).to_lower()
			if ">>> goal!" in low and not played.has("goal"):
				play("goal")
				played["goal"] = true
			elif "cannon fires" in low and not played.has("cannon_fire"):
				play("cannon_fire")
				played["cannon_fire"] = true
			elif ("penalty box" in low or "ejected" in low) and not played.has("penalty"):
				play("penalty")
				played["penalty"] = true


func _build_clips() -> void:
	_clips["cannon_fire"] = _make_sweep_with_noise(155.0, 42.0, 0.36, 0.55, 0.38)
	_clips["goal"] = _make_chord([523.25, 659.25, 783.99, 1046.50], 0.65, 0.65)
	_clips["shot_attempt"] = _make_sweep_with_noise(420.0, 660.0, 0.14, 0.42, 0.04)
	_clips["shot_miss"] = _make_sweep_with_noise(340.0, 175.0, 0.24, 0.42, 0.08)
	_clips["penalty"] = _make_whistle(2450.0, 0.34, 0.52)
	_clips["crash"] = _make_sweep_with_noise(210.0, 52.0, 0.42, 0.50, 0.55)
	_clips["brawl"] = _make_sweep_with_noise(140.0, 65.0, 0.16, 0.45, 0.30)
	_clips["swoop"] = _make_sweep_with_noise(580.0, 150.0, 0.20, 0.48, 0.18)
	_clips["assault"] = _make_sweep_with_noise(170.0, 75.0, 0.20, 0.50, 0.28)
	_clips["ball_fielded"] = _make_chord([587.33, 880.0], 0.14, 0.42)
	_clips["ball_activated"] = _make_chord([440.0, 659.25, 880.0], 0.28, 0.50)
	_clips["ball_stolen"] = _make_sweep_with_noise(330.0, 740.0, 0.20, 0.48, 0.05)
	_clips["game_over"] = _make_chord([392.0, 493.88, 587.33, 783.99], 0.80, 0.60)


func _to_wav(samples: PackedFloat32Array) -> AudioStreamWAV:
	var n := samples.size()
	var pcm := PackedByteArray()
	pcm.resize(n * 4)
	for i in range(n):
		var s := clampf(samples[i], -1.0, 1.0)
		var iv := int(s * 32767.0)
		pcm.encode_s16(i * 4, iv)
		pcm.encode_s16(i * 4 + 2, iv)
	var wav := AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = SAMPLE_RATE
	wav.stereo = true
	wav.data = pcm
	return wav


func _make_sweep_with_noise(
	f0: float, f1: float, duration: float, amp: float, noise_mix: float
) -> AudioStreamWAV:
	var n := maxi(1, int(SAMPLE_RATE * duration))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var phase := 0.0
	var rng := RandomNumberGenerator.new()
	rng.seed = int(f0 * 100.0 + f1 * 10.0)
	for i in range(n):
		var t := float(i) / float(n)
		var env := pow(1.0 - t, 1.55)
		var freq := lerpf(f0, f1, t)
		phase += TAU * freq / float(SAMPLE_RATE)
		var tone := sin(phase)
		var nz := rng.randf_range(-1.0, 1.0)
		buf[i] = ((1.0 - noise_mix) * tone + noise_mix * nz) * amp * env
	return _to_wav(buf)


func _make_chord(freqs: Array, duration: float, amp: float) -> AudioStreamWAV:
	var n := maxi(1, int(SAMPLE_RATE * duration))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var k := maxf(1.0, float(freqs.size()))
	for i in range(n):
		var t := float(i) / float(n)
		var attack := minf(1.0, float(i) / (0.015 * float(SAMPLE_RATE)))
		var decay := pow(1.0 - t * 0.82, 1.25)
		var sec := float(i) / float(SAMPLE_RATE)
		var sum_v := 0.0
		for f in freqs:
			var hz := float(f)
			sum_v += sin(TAU * hz * sec) + 0.25 * sin(TAU * hz * 2.0 * sec)
		buf[i] = (sum_v / k) * amp * attack * decay
	return _to_wav(buf)


func _make_whistle(base_hz: float, duration: float, amp: float) -> AudioStreamWAV:
	var n := maxi(1, int(SAMPLE_RATE * duration))
	var buf := PackedFloat32Array()
	buf.resize(n)
	var phase := 0.0
	for i in range(n):
		var t := float(i) / float(n)
		var sec := float(i) / float(SAMPLE_RATE)
		var env := 1.0
		if t < 0.08:
			env = t / 0.08
		elif t > 0.82:
			env = (1.0 - t) / 0.18
		var trill := base_hz + 115.0 * sin(TAU * 26.0 * sec)
		phase += TAU * trill / float(SAMPLE_RATE)
		buf[i] = sin(phase) * amp * env
	return _to_wav(buf)
