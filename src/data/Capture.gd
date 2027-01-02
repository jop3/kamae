class_name Capture
extends RefCounted
## A movement captured from a video by tools/mocap (docs/video-capture.md): every bone of every
## figure on every frame, with each person's own proportions, and the camera that filmed them.
##
## Nothing here is solved, limited or eased. A figure showing a capture has its limbs in FK, the
## joint limits and the shoulder rhythm off (CharacterRig.set_as_captured) and its bones the
## lengths of the person's (CharacterRig.set_proportions), so what is on screen is what was filmed.

const FORMAT := 1
const HEADER := 4

var name := ""
var source := ""
var clip := {}                     ## {"file", "start", "size": [w, h]}
var fps := 30.0
var frames := 0
var characters: Array = []         ## ids, "tori" first
var figures: Array = []            ## per character {"scale", "hakama", "offsets": {bone: [x, y, z]}}
var bones: Array = []
var phases: Array = []             ## [{"pose": label, "t": seconds}]
var camera := {}
var weapons: Array = []            ## [{"id", "type", "length", "holder", "at": floats}], 7 a frame: the butt xyz, then the turning xyzw
var quality := {}
var _data := PackedFloat32Array()
var _per := 0                      ## floats per figure and frame


static func load(path: String) -> Capture:
	var d = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not d is Dictionary or d.get("kind", "") != "capture" or int(d.get("format", 0)) != FORMAT:
		push_error("%s is not a capture" % path)
		return null
	var c := Capture.new()
	c.name = str(d.get("name", path.get_file().get_basename()))
	c.source = str(d.get("source", ""))
	c.clip = d.get("clip", {})
	c.fps = float(d["fps"])
	c.frames = int(d["frames"])
	c.characters = d["characters"]
	c.figures = d["figures"]
	c.bones = d["bones"]
	c.phases = d.get("phases", [])
	c.camera = d.get("camera", {})
	c.quality = d.get("quality", {})
	for w in d.get("weapons", []):
		var at := Marshalls.base64_to_raw(w["data"]).to_float32_array()
		if at.size() != c.frames * 7:
			push_error("%s: %s is cut short" % [path, w["id"]])
			return null
		c.weapons.append({"id": w["id"], "type": w["type"], "length": float(w["length"]), "holder": w["holder"], "at": at})
	c._data = Marshalls.base64_to_raw(d["data"]).to_float32_array()
	c._per = 7 + 4 * c.bones.size() + 3 * d.get("moving", []).size()
	if c.frames < 1 or d.get("moving", []) != ["Hips"] or c._data.size() != HEADER + c.frames * c.characters.size() * c._per:
		push_error("%s is cut short, or of another layout" % path)
		return null
	return c


func duration() -> float:
	return (frames - 1) / fps


## Makes the scene this capture's: its figures and no others, dressed, and with the proportions
## of the people filmed.
func stage(scene: PosingScene, director: GripDirector, controller: PoseController = null) -> void:
	var chars := []
	for i in characters.size():
		var id: String = characters[i]
		chars.append({"id": id, "name": id.capitalize() if i == 0 else "Uke", "role": "Tori" if i == 0 else "Uke",
			"gi": true, "hakama": bool(figures[i].get("hakama", i == 0)), "appearance": Palette.appearance_for_index(i),
			"captured": true, "proportions": _proportions(i)})
	PoseFile.apply({"characters": chars}, scene, director, controller)
	# Whatever the figures were doing before: limbs in IK and curled fingers are not in the capture.
	for id in characters:
		var rig := scene.get_character(id)
		for key in rig.limbs:
			rig.set_limb_mode(key, Limb.Mode.FK)
		for side in FingerCurl.SIDES:
			for finger in FingerCurl.FINGERS:
				rig.fingers.set_curl(side, finger, 0.0)
	# The hands are on them already, bone for bone: nothing holds them and they hold nothing.
	for w in weapons:
		var weapon := scene.add_weapon(w["id"], w["type"])
		weapon.apply_dict({"type": w["type"], "length": w["length"], "drive": "weapon"})


## Bone positions in their parents, in metres: the person's proportions at the person's size.
func _proportions(i: int) -> Dictionary:
	var out := {}
	var s := float(figures[i].get("scale", 1.0))
	for bone in figures[i]["offsets"]:
		if bone != "Hips":
			out[bone] = figures[i]["offsets"][bone].map(func(x: float) -> float: return x * s)
	return out


## Puts the staged figures where they are at `t` seconds, between two frames if need be.
func apply(scene: PosingScene, t: float) -> void:
	var f := clampf(t * fps, 0.0, frames - 1)
	var i0 := int(f)
	var i1 := mini(i0 + 1, frames - 1)
	var u := f - i0
	for c in characters.size():
		var rig := scene.get_character(characters[c])
		if rig == null:
			continue
		var a := HEADER + (i0 * characters.size() + c) * _per
		var b := HEADER + (i1 * characters.size() + c) * _per
		var h := 7 + 4 * bones.size()
		var s := float(figures[c].get("scale", 1.0))
		var hips := _vec(a).lerp(_vec(b), u) + s * _vec(a + h).lerp(_vec(b + h), u)
		var sk := rig.skeleton
		for i in bones.size():
			var q := _quat(a + 7 + 4 * i).slerp(_quat(b + 7 + 4 * i), u)
			if i == 0:
				# The figure as a whole faces the way its hips do, so its own frame means what it
				# means for a pose made by hand.
				var fwd := Basis(q).z
				var yaw := atan2(fwd.x, fwd.z)
				rig.rotation = Vector3(0, yaw, 0)
				q = Quaternion(Vector3.UP, -yaw) * q
				rig.position = hips - Basis(Vector3.UP, yaw) * sk.get_bone_pose_position(sk.find_bone(bones[0]))
			sk.set_bone_pose_rotation(sk.find_bone(bones[i]), q)


	for w in weapons:
		var weapon := scene.get_weapon(w["id"])
		if weapon == null:
			continue
		var at: PackedFloat32Array = w["at"]
		var a := i0 * 7
		var b := i1 * 7
		var from := Quaternion(at[a + 3], at[a + 4], at[a + 5], at[a + 6]).normalized()
		var to := Quaternion(at[b + 3], at[b + 4], at[b + 5], at[b + 6]).normalized()
		weapon.global_transform = Transform3D(Basis(from.slerp(to, u)),
			Vector3(at[a], at[a + 1], at[a + 2]).lerp(Vector3(at[b], at[b + 1], at[b + 2]), u))


func _vec(i: int) -> Vector3:
	return Vector3(_data[i], _data[i + 1], _data[i + 2])


func _quat(i: int) -> Quaternion:
	return Quaternion(_data[i], _data[i + 1], _data[i + 2], _data[i + 3]).normalized()


## The filming camera at `t`, as OrbitCamera's state: from the same place, the same way, as much of
## the mat in view. An orbit camera has no roll, so a clip filmed askew stands level here.
func camera_state(scene: PosingScene, t: float) -> Dictionary:
	if not camera.has("position"):
		return {}
	var i := clampi(roundi(t * fps), 0, frames - 1)
	var from := Vector3(camera["position"][0], camera["position"][1], camera["position"][2])
	var r: Array = camera["rotation"][i]
	var ahead := -Basis(Quaternion(r[0], r[1], r[2], r[3]).normalized()).z
	var mid := Vector3.ZERO
	for id in characters:
		mid += scene.get_character(id).position / characters.size()
	var dist := maxf(1.0, (mid - from).dot(ahead))
	var target := from + ahead * dist
	var size: Array = clip.get("size", [16, 9])
	return {"target": [target.x, target.y, target.z], "distance": dist, "yaw": atan2(-ahead.x, -ahead.z),
		"pitch": asin(clampf(-ahead.y, -1.0, 1.0)),
		"fov": rad_to_deg(2.0 * atan(0.5 * float(size[1]) / float(camera["focal"][i])))}


## Turns moments of the capture into saved poses and a sequence of them, for making a variation of
## what was filmed. `times` in seconds; each pose is named "<name> <label>". The limbs come in FK as
## filmed, their targets and poles where the joints are, so switching one to IK moves nothing.
## Returns {"sequence", "poses": [paths]} or {"error", "exists"} when files would be replaced.
func to_sequence(scene: PosingScene, director: GripDirector, title: String, times: Array, labels: Array, poses_dir: String, sequences_dir: String, overwrite := false) -> Dictionary:
	var paths := []
	for label in labels:
		var path := PoseFile.pose_path(poses_dir, "%s %s" % [title, label])
		if path in paths:
			return {"error": "two moments are called %s" % label}
		paths.append(path)
	var seq := Sequence.new()
	seq.name = title
	seq.camera = "Side"
	var seq_path := Sequence.sequence_path(sequences_dir, title)
	var exists := (paths + [seq_path]).filter(func(p: String) -> bool: return FileAccess.file_exists(p))
	if not exists.is_empty() and not overwrite:
		return {"error": "%d files of %s exist already" % [exists.size(), title], "exists": exists}
	for d in [poses_dir, sequences_dir]:
		DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(d))
	for i in times.size():
		var pose := await pose_at(scene, director, times[i], "%s %s" % [title, labels[i]])
		var err := PoseFile.save(paths[i], pose)
		if err != OK:
			return {"error": "could not write %s" % paths[i]}
		seq.steps.append({"pose": PoseFile.slugify("%s %s" % [title, labels[i]]),
			"transition": 0.0 if i == 0 else snappedf(times[i] - times[i - 1], 0.001),
			"hold": 1.0 if i == times.size() - 1 else 0.0})
	if seq.save(seq_path) != OK:
		return {"error": "could not write %s" % seq_path}
	return {"sequence": seq, "sequence_path": seq_path, "poses": paths}


## The moment at `t` as a pose dictionary. A coroutine: the skeletons need a frame.
func pose_at(scene: PosingScene, director: GripDirector, t: float, pose_name: String) -> Dictionary:
	apply(scene, t)
	var tree := Engine.get_main_loop() as SceneTree
	for i in 2:
		await tree.process_frame
	for id in characters:
		var rig := scene.get_character(id)
		for key in rig.limbs:
			var limb: Limb = rig.limbs[key]
			if limb.mode == Limb.Mode.IK:
				continue
			limb.reset_target_to_pose()
			limb.reset_pole()
			var root := rig.bone_world_transform(limb.root_bone).origin
			var mid := rig.bone_world_transform(limb.middle_bone).origin
			var line := (limb.target.global_position - root).normalized()
			var out := (mid - root) - line * (mid - root).dot(line)
			if out.length() > 0.02:   # nearly straight, the joint has no side of its own
				limb.pole.global_position = mid + out.normalized() * 0.4
	return await PoseFile.capture_baked(scene, director, null, pose_name)


## Up to `most` moments spread evenly over the capture, named by their place, for a clip without
## phases of its own; else its phases and its end.
func moments(most := Sequence.MAX_STEPS) -> Dictionary:
	var times := []
	var labels := []
	if phases.size() > 1:
		for p in phases:
			times.append(float(p["t"]))
			labels.append(str(p["pose"]))
		if duration() - times[-1] > 0.3 and times.size() < most:
			times.append(duration())
			labels.append("End")
	else:
		var n := clampi(ceili(duration() / 0.25) + 1, 2, most)
		for i in n:
			times.append(duration() * i / (n - 1))
			labels.append("%02d" % (i + 1))
	return {"times": times.slice(0, most), "labels": labels.slice(0, most)}
