## GameBridge — Autoloaded singleton that communicates with the Python engine (v0.5+).
##
## Primary transport: non-blocking stdio JSON-lines via OS.execute_with_pipe()
## (zero temp files, instant response, automatic Python exit on stdin EOF).
## Automatic fallback: atomic file IPC with request IDs & parent-PID watchdog.
extends Node

# ── signals ──────────────────────────────────────────────────────────
signal state_updated(snapshot: Dictionary)
signal phase_result_received(result: Dictionary)
signal pending_decision_received(decision: Dictionary)
signal game_over(winner: String)
signal bridge_error(message: String)
signal engine_ready
signal engine_status(message: String)

# ── configuration ────────────────────────────────────────────────────
var python_path: String = "python"
var repo_root: String = ""

# ── runtime state ────────────────────────────────────────────────────
var state: Dictionary = {}
var is_ready: bool = false
var _pid: int = -1
var _stdio: FileAccess = null
var _stderr: FileAccess = null
var _use_stdio: bool = true
var _rx_buffer: String = ""
var _preflight_thread: Thread = null
var _script_path: String = ""

# Request serialisation: single in-flight request + FIFO queue
var _next_req_id: int = 0
var _in_flight_req_id: int = 0
var _in_flight_since_ms: int = 0
var _command_queue: Array[Dictionary] = []
const REQUEST_TIMEOUT_MS: int = 12_000

# Fallback file-IPC paths (only used if execute_with_pipe fails)
var _pipe_path_in: String = ""
var _pipe_path_out: String = ""
var _error_log_path: String = ""


func _ready() -> void:
	repo_root = ProjectSettings.globalize_path("res://").get_base_dir()
	if repo_root.ends_with("/godot") or repo_root.ends_with("\\godot"):
		repo_root = repo_root.get_base_dir()

	for arg in OS.get_cmdline_args():
		if arg.begins_with("--python="):
			python_path = arg.substr(9)
			break

	_start_bridge()


func _start_bridge() -> void:
	_script_path = repo_root.path_join("roozerball").path_join("godot_bridge.py")
	if not FileAccess.file_exists(_script_path):
		var msg := (
			"Python bridge script not found:\n  %s\n\n" % _script_path
			+ "Resolved repo root: %s\n" % repo_root
		)
		bridge_error.emit(msg)
		push_error("GameBridge: " + msg)
		return

	engine_status.emit("Discovering Python interpreter…")
	_pid = -1
	_preflight_thread = Thread.new()
	_preflight_thread.start(_run_preflight)


func _run_preflight() -> void:
	var is_windows: bool = OS.get_name() == "Windows"
	var candidates: PackedStringArray = PackedStringArray()

	# 1. Explicit --python= CLI override
	if python_path != "python":
		candidates.append(python_path)

	# 2. Repo-local virtual environments (.venv / venv) — highest priority!
	for venv_dir in [".venv", "venv"]:
		var local_py := (
			repo_root.path_join(venv_dir + "/Scripts/python.exe")
			if is_windows
			else repo_root.path_join(venv_dir + "/bin/python3")
		)
		if FileAccess.file_exists(local_py) and not candidates.has(local_py):
			candidates.append(local_py)

	# 3. Active VIRTUAL_ENV / CONDA_PREFIX before bare PATH names
	var venv := OS.get_environment("VIRTUAL_ENV")
	if venv != "":
		var vpy := venv.path_join("Scripts/python.exe" if is_windows else "bin/python3")
		if not candidates.has(vpy):
			candidates.append(vpy)

	var conda_prefix := OS.get_environment("CONDA_PREFIX")
	if conda_prefix != "":
		var cpy := conda_prefix.path_join("python.exe" if is_windows else "bin/python3")
		if not candidates.has(cpy):
			candidates.append(cpy)

	# 4. Conda 'roozerball' environment (including ~/.conda/envs/roozerball on Windows)
	var home := OS.get_environment("USERPROFILE" if is_windows else "HOME")
	if home != "":
		for base in [".conda", "miniconda3", "miniconda", "anaconda3", "anaconda", "mambaforge", "miniforge3"]:
			var env_py := home.path_join(
				base + ("/envs/roozerball/python.exe" if is_windows else "/envs/roozerball/bin/python3")
			)
			if FileAccess.file_exists(env_py) and not candidates.has(env_py):
				candidates.append(env_py)

	# 5. Standard launchers / PATH names (py first on Windows!)
	if is_windows:
		candidates.append("py")
	candidates.append("python3")
	candidates.append("python")

	var resolved_exe := ""
	for py in candidates:
		if py.is_absolute_path() and not FileAccess.file_exists(py):
			continue
		var out: Array = []
		var code := OS.execute(
			py,
			["-c", "import sys; print(sys.executable)"],
			out,
			false
		)
		if code == 0 and out.size() > 0:
			var exe_line := _strip_output(str(out[0])).split("\n")[0].strip_edges()
			resolved_exe = exe_line if exe_line != "" else py
			call_deferred("_emit_engine_status", "Found Python: %s" % resolved_exe)
			break

	if resolved_exe == "":
		call_deferred(
			"_on_preflight_done",
			{
				"success": false,
				"error": "Cannot find Python 3 — install Python or create .venv in repo root.\nTried:\n  • " + "\n  • ".join(candidates),
			}
		)
		return

	var import_snippet := (
		"import sys; sys.path.insert(0, %s); from roozerball.godot_bridge import GodotBridge; print('OK')"
		% _python_repr(repo_root)
	)
	var import_output: Array = []
	var import_code := OS.execute(resolved_exe, ["-c", import_snippet], import_output, true)
	if import_code != 0:
		var detail := "\n".join(import_output).strip_edges() if import_output.size() > 0 else "(no output)"
		call_deferred(
			"_on_preflight_done",
			{
				"success": false,
				"error": "Python failed to import roozerball engine:\n" + detail,
			}
		)
		return

	call_deferred("_on_preflight_done", {"success": true, "python_path": resolved_exe})


func _emit_engine_status(msg: String) -> void:
	engine_status.emit(msg)


func _on_preflight_done(result: Dictionary) -> void:
	if _preflight_thread:
		_preflight_thread.wait_to_finish()
		_preflight_thread = null

	if not result.get("success", false):
		var msg: String = result.get("error", "Unknown pre-flight error")
		bridge_error.emit(msg)
		push_error("GameBridge: " + msg)
		return

	python_path = result["python_path"]
	_launch_stdio_process()


func _launch_stdio_process() -> void:
	var args := PackedStringArray(["-u", _script_path, "--stdio"])
	var pipe_info := OS.execute_with_pipe(python_path, args, false)
	if pipe_info.is_empty() or not pipe_info.has("stdio"):
		_launch_file_fallback()
		return

	_use_stdio = true
	_stdio = pipe_info["stdio"]
	_stderr = pipe_info.get("stderr", null)
	_pid = int(pipe_info.get("pid", -1))
	engine_status.emit("Connected via stdio pipe (PID %d)…" % _pid)


func _launch_file_fallback() -> void:
	_use_stdio = false
	var tmp := OS.get_user_data_dir()
	var suffix := str(OS.get_process_id())
	_pipe_path_in = tmp.path_join("roozerball_cmd_%s.json" % suffix)
	_pipe_path_out = tmp.path_join("roozerball_state_%s.json" % suffix)
	_error_log_path = tmp.path_join("roozerball_error_%s.log" % suffix)

	var args := PackedStringArray([
		_script_path,
		"--cmd-file", _pipe_path_in,
		"--state-file", _pipe_path_out,
		"--error-file", _error_log_path,
		"--parent-pid", suffix,
	])
	_pid = OS.create_process(python_path, args)
	if _pid <= 0:
		bridge_error.emit("Failed to launch Python bridge process.")


func _process(_delta: float) -> void:
	if _use_stdio:
		_poll_stdio()
	else:
		_poll_file_fallback()

	if _in_flight_req_id > 0:
		if Time.get_ticks_msec() - _in_flight_since_ms > REQUEST_TIMEOUT_MS:
			var timed_out_id := _in_flight_req_id
			_in_flight_req_id = 0
			bridge_error.emit("Timeout waiting for engine response (req #%d)" % timed_out_id)
			_pump_queue()


func _poll_stdio() -> void:
	if _stdio == null:
		return
	# Read available non-blocking chunks from stdout pipe (check get_length() first on Windows!)
	for _chunk_idx in range(16):
		var avail := _stdio.get_length()
		if avail <= 0:
			break
		var bytes := _stdio.get_buffer(mini(avail, 65536))
		if bytes.size() == 0:
			break
		if bytes.has(0):
			var clean := PackedByteArray()
			for b in bytes:
				if b != 0:
					clean.append(b)
			bytes = clean
		if bytes.size() > 0:
			_rx_buffer += bytes.get_string_from_utf8()

	while true:
		var nl := _rx_buffer.find("\n")
		if nl < 0:
			break
		var line := _rx_buffer.substr(0, nl).strip_edges()
		_rx_buffer = _rx_buffer.substr(nl + 1)
		if line != "":
			_handle_incoming_json(line)


func _poll_file_fallback() -> void:
	if _pipe_path_out == "" or not FileAccess.file_exists(_pipe_path_out):
		return
	var content := FileAccess.get_file_as_string(_pipe_path_out)
	if content == "":
		return
	var json := JSON.new()
	if json.parse(content) != OK or typeof(json.data) != TYPE_DICTIONARY:
		return
	var parsed: Dictionary = json.data
	if parsed.has("_bridge_starting"):
		return
	if int(parsed.get("_seq", -1)) != int(state.get("_seq", -2)):
		_apply_state_payload(parsed)


func _handle_incoming_json(line: String) -> void:
	var json := JSON.new()
	if json.parse(line) != OK or typeof(json.data) != TYPE_DICTIONARY:
		return
	_apply_state_payload(json.data)


func _apply_state_payload(new_state: Dictionary) -> void:
	var was_ready := is_ready
	state = new_state
	is_ready = true
	_in_flight_req_id = 0

	if not was_ready:
		engine_ready.emit()

	if new_state.has("_error") and str(new_state["_error"]) != "":
		bridge_error.emit(str(new_state["_error"]))

	state_updated.emit(state)

	var pending = state.get("pending_decision", null)
	if pending != null and typeof(pending) == TYPE_DICTIONARY:
		pending_decision_received.emit(pending)

	if state.get("game_over", false):
		var winner_str := str(state.get("winner", "Draw"))
		game_over.emit(winner_str)

	if state.has("phase_result") and typeof(state["phase_result"]) == TYPE_DICTIONARY:
		phase_result_received.emit(state["phase_result"])

	_pump_queue()


# ── public API ───────────────────────────────────────────────────────

func advance_phase() -> void:
	_enqueue({"action": "advance_phase"})


func play_turn() -> void:
	_enqueue({"action": "play_turn"})


func submit_decision(choice: Dictionary) -> void:
	_enqueue({"action": "submit_decision", "choice": choice})


func request_moves(figure_name: String) -> void:
	_enqueue({"action": "get_moves", "figure": figure_name})


func undo() -> void:
	_enqueue({"action": "undo"})


func redo() -> void:
	_enqueue({"action": "redo"})


func save_game(path: String = "") -> void:
	_enqueue({"action": "save_game", "path": path})


func load_game(path: String = "") -> void:
	_enqueue({"action": "load_game", "path": path})


func export_log() -> void:
	_enqueue({"action": "export_log"})


func toggle_dirty_play() -> void:
	_enqueue({"action": "toggle_dirty_play"})


func manual_substitute(on_field_name: String, bench_name: String = "") -> void:
	_enqueue({"action": "manual_substitute", "on_field": on_field_name, "bench": bench_name})


func new_game(
	home_name: String = "Wombats",
	visitor_name: String = "Dropbears",
	mode: String = "cvc",
	visitor_ai: String = "normal:balanced"
) -> void:
	_command_queue.clear()
	_enqueue({
		"action": "new_game",
		"home": home_name,
		"visitor": visitor_name,
		"mode": mode,
		"visitor_ai": visitor_ai,
	})


func request_board_state() -> void:
	_enqueue({"action": "board_state"})


# ── serialised send queue ────────────────────────────────────────────

func _enqueue(cmd: Dictionary) -> void:
	_command_queue.append(cmd)
	_pump_queue()


func _pump_queue() -> void:
	if not is_ready or _in_flight_req_id > 0 or _command_queue.is_empty():
		return
	var cmd: Dictionary = _command_queue.pop_front()
	_next_req_id += 1
	cmd["_req_id"] = _next_req_id
	_in_flight_req_id = _next_req_id
	_in_flight_since_ms = Time.get_ticks_msec()

	var payload := JSON.stringify(cmd)
	if _use_stdio and _stdio != null:
		_stdio.store_string(payload + "\n")
		_stdio.flush()
	else:
		var tmp := _pipe_path_in + ".tmp"
		var f := FileAccess.open(tmp, FileAccess.WRITE)
		if f == null:
			_in_flight_req_id = 0
			bridge_error.emit("Cannot write command file")
			return
		f.store_string(payload)
		f.close()
		DirAccess.rename_absolute(tmp, _pipe_path_in)


func _notification(what: int) -> void:
	if what == NOTIFICATION_WM_CLOSE_REQUEST or what == NOTIFICATION_PREDELETE:
		_cleanup()


func _cleanup() -> void:
	if _preflight_thread and _preflight_thread.is_started():
		_preflight_thread.wait_to_finish()
	_preflight_thread = null
	if _stdio != null:
		_stdio.store_string("__quit__\n")
		_stdio.flush()
		_stdio = null
	_stderr = null
	if _pid > 0 and OS.is_process_running(_pid):
		OS.kill(_pid)
	_pid = -1
	for path in [_pipe_path_in, _pipe_path_out, _error_log_path]:
		if path != "" and FileAccess.file_exists(path):
			DirAccess.remove_absolute(path)


static func _strip_output(s: String) -> String:
	return s.replace(char(0), "").strip_edges()


static func _python_repr(s: String) -> String:
	var out := s
	out = out.replace("\\", "\\\\")
	out = out.replace("'", "\\'")
	out = out.replace("\n", "\\n")
	out = out.replace("\r", "\\r")
	out = out.replace("\t", "\\t")
	out = out.replace(char(0), "\\0")
	return "'" + out + "'"
