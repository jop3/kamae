class_name CapturePlayer
extends Node
## Plays a Capture on the scene, at any speed, a frame at a time, or scrubbed.

signal time_changed(time: float)

var scene: PosingScene
var director: GripDirector
var controller: PoseController
var camera: Node                ## OrbitCamera; follows the filming camera while `film_view` is on
var capture: Capture
var time := 0.0
var speed := 1.0
var playing := false
var film_view := false


func setup(posing_scene: PosingScene, grip_director: GripDirector, pose_controller: PoseController = null, orbit_camera: Node = null) -> void:
	scene = posing_scene
	director = grip_director
	controller = pose_controller
	camera = orbit_camera


func open(c: Capture) -> void:
	playing = false
	capture = c
	if c:
		c.stage(scene, director, controller)
		seek(0.0)


## Restages if the scene has been given to something else since (a pose, a sequence).
func play() -> void:
	if capture == null:
		return
	if not on_stage():
		capture.stage(scene, director, controller)
	if time >= capture.duration() - 1e-4:
		time = 0.0
	playing = true


func seek(t: float) -> void:
	if capture == null:
		return
	if not on_stage():
		capture.stage(scene, director, controller)
	time = clampf(t, 0.0, capture.duration())
	capture.apply(scene, time)
	if film_view and camera:
		camera.apply_state(capture.camera_state(scene, time))
	time_changed.emit(time)


func step(n: int) -> void:
	if capture:
		playing = false
		seek((roundi(time * capture.fps) + n) / capture.fps)


## Whether the scene shows this capture, as filmed.
func on_stage() -> bool:
	if scene.characters.size() != capture.characters.size():
		return false
	if capture.weapons.any(func(w: Dictionary) -> bool: return scene.get_weapon(w["id"]) == null):
		return false
	for id in capture.characters:
		var rig := scene.get_character(id)
		if rig == null or not rig.as_captured or rig.limbs.values().any(func(l: Limb) -> bool: return l.mode == Limb.Mode.IK):
			return false
	return true


func _process(delta: float) -> void:
	if not playing or capture == null:
		return
	seek(time + delta * speed)
	if time >= capture.duration() - 1e-6:
		playing = false
