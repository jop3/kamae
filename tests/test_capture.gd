extends SceneTree
## A capture (tools/mocap) in the tool: what is on screen is what the file says, bone for bone,
## and moments of it become poses and a sequence that say the same. The capture is made up here:
## two people of other proportions than the mannequin, turning, bending past the joints' limits.

const FPS := 10.0
const FRAMES := 11

var failed := 0
var names: Array = []
var parents: Array = []
var figures: Array = []
var hips: Array = []      ## per frame per figure: [ground, hips above it]
var local: Array = []     ## per frame per figure: [Quaternion per bone]


func check(ok: bool, what: String) -> void:
	print(("PASS " if ok else "FAIL ") + what)
	if not ok:
		failed += 1


func make(sk: Skeleton3D, path: String) -> void:
	for i in sk.get_bone_count():
		names.append(sk.get_bone_name(i))
		parents.append(sk.get_bone_parent(i))
	for c in 2:
		var offsets := {}
		for i in range(1, names.size()):
			var o := sk.get_bone_rest(i).origin * (1.0 + 0.1 * sin(i * 1.7 + c))
			offsets[names[i]] = [o.x, o.y, o.z]
		figures.append({"scale": 0.94 + 0.1 * c, "hakama": c == 0, "offsets": offsets})
	var data := PackedFloat32Array([FPS, FRAMES, 2, names.size()])
	for f in FRAMES:
		hips.append([]); local.append([])
		for c in 2:
			var u := f / float(FRAMES - 1)
			var ground := Vector3(c - 0.5, 0, u)
			var up := Vector3(0.0, 0.9 - 0.3 * u, 0.0)
			hips[f].append([ground, up])
			data.append_array([ground.x, ground.y, ground.z, 0, 0, 0, 1])
			var qs := []
			for i in names.size():
				var q := sk.get_bone_rest(i).basis.get_rotation_quaternion()
				if i == 0:
					q = Quaternion(Vector3.UP, 2.5 * u + c * PI) * Quaternion(Vector3.RIGHT, 1.2 * u) * q
				elif names[i].ends_with("LowerLeg"):
					q = q * Quaternion(Vector3.RIGHT, -2.9 * u)     # further than a knee goes
				else:
					q = q * Quaternion(Vector3(sin(i), cos(i), 0.3).normalized(), 0.35 * u)
				qs.append(q)
				data.append_array([q.x, q.y, q.z, q.w])
			local[f].append(qs)
			data.append_array([up.x, up.y, up.z])
	var cam := Basis.looking_at(Vector3(0, -0.2, -1)).get_rotation_quaternion()
	var rots := []
	var focal := []
	for f in FRAMES:
		rots.append([cam.x, cam.y, cam.z, cam.w]); focal.append(800.0)
	var sword := PackedFloat32Array()
	for f in FRAMES:
		var q := Quaternion(Vector3.RIGHT, 0.1 * f)
		sword.append_array([0.1 * f, 1.0, 0.3, q.x, q.y, q.z, q.w])
	var file := FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify({"format": 1, "kind": "capture", "name": "Zz made up", "source": "made up",
		"clip": {"file": "", "start": 0, "size": [640, 480]}, "fps": FPS, "frames": FRAMES, "duration": 1.0,
		"characters": ["tori", "uke1"], "figures": figures, "bones": names, "moving": ["Hips"],
		"phases": [{"pose": "Start", "t": 0.0}, {"pose": "Middle", "t": 0.5}],
		"camera": {"position": [0, 1.6, 5], "rotation": rots, "focal": focal},
		"weapons": [{"id": "bokken1", "type": "bokken", "length": 1.02, "holder": "tori", "data": Marshalls.raw_to_base64(sword.to_byte_array())}],
		"data": Marshalls.raw_to_base64(data.to_byte_array())}))
	file.close()


## Where frame `f` puts every bone of figure `c`, by plain forward kinematics.
func expected(f: int, c: int) -> Array:
	var s: float = figures[c]["scale"]
	var out := []
	for i in names.size():
		var b := Basis(local[f][c][i])
		if i == 0:
			out.append(Transform3D(b, hips[f][c][0] + hips[f][c][1] * s))
		else:
			var o: Array = figures[c]["offsets"][names[i]]
			out.append(out[parents[i]] * Transform3D(b, Vector3(o[0], o[1], o[2]) * s))
	return out


## The furthest any joint is from where frame `f` puts it, metres and degrees.
func off(scene: PosingScene, f: int) -> Array:
	var far := 0.0
	var turned := 0.0
	for c in 2:
		var rig := scene.get_character(["tori", "uke1"][c])
		var want := expected(f, c)
		for i in names.size():
			var got := rig.bone_world_transform(names[i])
			far = maxf(far, got.origin.distance_to(want[i].origin))
			turned = maxf(turned, rad_to_deg(got.basis.get_rotation_quaternion().angle_to(want[i].basis.get_rotation_quaternion())))
	return [far, turned]


func frames(n := 3) -> void:
	for i in n:
		await process_frame


func _initialize() -> void:
	await process_frame
	var world := Node3D.new(); root.add_child(world)
	var scene := PosingScene.new(); world.add_child(scene); scene.setup_default()
	var director := GripDirector.new(); world.add_child(director); director.setup(scene, null)
	var camera := OrbitCamera.new(); world.add_child(camera)
	var player := CapturePlayer.new(); world.add_child(player); player.setup(scene, director, null, camera)
	await frames()
	var out := "res://tests/out/capture_test"
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(out))
	for dir in [out, out.path_join("sequences")]:   # what the last run wrote
		if DirAccess.dir_exists_absolute(ProjectSettings.globalize_path(dir)):
			for f in DirAccess.get_files_at(dir):
				DirAccess.remove_absolute(ProjectSettings.globalize_path(dir.path_join(f)))
	make(scene.characters[0].skeleton, out.path_join("made_up.json"))
	var c := Capture.load(out.path_join("made_up.json"))
	check(c != null and c.frames == FRAMES, "the capture loads")
	scene.add_character("uke2", "Uke 2", "Uke")
	scene.get_character("tori").set_limb_mode("RightArm", Limb.Mode.IK)   # left over from posing
	scene.get_character("tori").fingers.set_curl("Right", "Index", 0.8)
	player.open(c)
	await frames()
	check(scene.characters.size() == 2 and scene.get_character("tori").hakama_visible and not scene.get_character("uke1").hakama_visible, "its figures and no others, dressed")
	for f in [0, 5, FRAMES - 1]:
		player.seek(f / FPS)
		await frames()
		var e := off(scene, f)
		check(e[0] < 0.001 and e[1] < 0.2, "frame %d is shown as captured (%.2f mm, %.2f degrees off at most)" % [f, e[0] * 1000.0, e[1]])
	player.seek(0.55)
	await frames()
	var mid := scene.get_character("tori").bone_world_transform("Hips").origin
	var a: Vector3 = expected(5, 0)[0].origin
	var b: Vector3 = expected(6, 0)[0].origin
	check(mid.distance_to((a + b) * 0.5) < 0.001, "between two frames it is between them")
	var sword := scene.get_weapon("bokken1")
	check(sword != null and sword.global_position.distance_to(Vector3(0.55, 1.0, 0.3)) < 0.001
		and sword.global_transform.basis.get_rotation_quaternion().angle_to(Quaternion(Vector3.RIGHT, 0.55)) < 0.001, "so is the sword")
	player.film_view = true
	player.seek(0.0)
	check(camera.global_position.distance_to(Vector3(0, 1.6, 5)) < 0.001, "the clip's camera is where the clip was filmed from")
	check(absf(camera.fov - rad_to_deg(2.0 * atan(240.0 / 800.0))) < 0.01, "with its lens")

	var m := c.moments()
	check(m["labels"] == ["Start", "Middle", "End"], "the phases and the end are its moments (%s)" % str(m["labels"]))
	var made: Dictionary = await c.to_sequence(scene, director, c.name, m["times"], m["labels"], out, out.path_join("sequences"))
	check(not made.has("error") and made["poses"].size() == 3 and absf(made["sequence"].step_start(2) - 1.0) < 1e-3, "they become three poses in time with the clip")
	if made.has("error"):
		quit(1)
		return
	var again: Dictionary = await c.to_sequence(scene, director, c.name, m["times"], m["labels"], out, out.path_join("sequences"))
	check(again.get("exists", []).size() == 4, "doing it again asks before replacing the four files")
	PoseFile.apply(PoseFile.load("res://poses/katatedori_ikkyo_grepp.json"), scene, director)
	await frames()
	var rig := scene.get_character("tori")
	check(rig.proportions.is_empty() and rig.joint_limits.enabled and rig.skeleton.get_bone_pose_position(5).distance_to(rig.skeleton.get_bone_rest(5).origin) < 1e-5, "another pose has the mannequin's own build again")
	PoseFile.apply(PoseFile.load(made["poses"][1]), scene, director)
	await frames(4)
	var e2 := off(scene, 5)
	check(e2[0] < 0.002 and e2[1] < 0.5, "a saved moment is the capture's (%.2f mm, %.2f degrees off)" % [e2[0] * 1000.0, e2[1]])
	sword = scene.get_weapon("bokken1")
	check(sword != null and sword.global_position.distance_to(Vector3(0.5, 1.0, 0.3)) < 0.001, "with its sword")
	rig = scene.get_character("tori")
	var worst := 0.0
	for key in rig.limbs:
		var limb: Limb = rig.limbs[key]
		var before := rig.bone_world_transform(limb.middle_bone).origin
		rig.set_limb_mode(key, Limb.Mode.IK)
		await frames(5)
		worst = maxf(worst, rig.bone_world_transform(limb.middle_bone).origin.distance_to(before))
	check(worst < 0.01, "switching a limb to IK leaves elbows and knees where they were (%.1f mm)" % (worst * 1000.0))
	print("RESULT %s" % ("ok" if failed == 0 else "%d failed" % failed))
	quit(1 if failed else 0)
