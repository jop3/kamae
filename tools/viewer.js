// The 3D view of a technique in the gallery (tools/gallery.py inlines this file).
//
// The figures are glTF models at rest (tools/export_viewer.gd, tools/slim_glb.py) and the motion
// is every frame the film shows (base64 in <slug>.motion.json), read after Kamae's solve: per figure its skeleton's transform and
// every bone's rotation in its parent. Nothing is solved here; between two frames the bones are
// slerped, so a technique can be played as slowly as anyone likes and still move smoothly.
//
// A capture (tools/mocap, docs/video-capture.md) is the same with more to it: the people's own
// proportions (`figures`), and the camera that filmed them (`camera`), so it can be seen from where
// the clip was taken, with the clip in the corner or laid over the figures.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const SPEEDS = [1, 0.5, 0.25, 0.1];
const loader = new GLTFLoader();
const figureCache = new Map();   // file -> Promise<{scene, bones: Map}>
let ui = null;                   // the one stage and control bar, moved into whichever technique is open
let current = null;              // {media, slug, meta, data, figures: [{root, bones, stride offset}]}
let state = { t: 0, playing: false, speed: 1, follow: true, film: false, mirror: false };
let last = performance.now();
let running = false;

function el(tag, attrs = {}, children = []) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'text') n.textContent = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of children) n.append(c);
  return n;
}

function buildUI() {
  const canvas = el('canvas', { tabindex: '0', 'aria-label': '3D view of the technique: drag to turn, scroll to zoom, right-drag to move' });
  const loading = el('div', { class: 'loading', text: 'Loading the figures…' });
  const note = el('div', { class: 'note', text: 'drag: turn · scroll: zoom · right-drag: move' });
  const label = el('div', { class: 'phase-label', 'aria-live': 'polite' });
  const clip = el('video', { class: 'clip', muted: '', playsinline: '', preload: 'auto' });
  clip.muted = true;
  clip.addEventListener('seeked', () => syncClip());   // a scrub outruns the seeks: catch up with the last
  const stage = el('div', { class: 'stage' }, [canvas, clip, loading, note, label]);
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xdcdcd8);
  const hemi = new THREE.HemisphereLight(0xffffff, 0x8b947f, 1.6);
  scene.add(hemi);
  const sun = new THREE.DirectionalLight(0xffffff, 2.2);
  sun.position.set(3, 6, 4);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -4, right: 4, top: 4, bottom: -4, near: 0.5, far: 20 });
  sun.shadow.bias = -0.0005;
  scene.add(sun, sun.target);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(16, 16),
    new THREE.MeshStandardMaterial({ color: 0xd7eac4, roughness: 0.95 }));
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  scene.add(floor);
  const world = new THREE.Group();   // the figures; turned inside out for the mirror image
  scene.add(world);
  const grid = new THREE.GridHelper(16, 16, 0x9db497, 0xa9bfa3);
  grid.position.y = 0.002;
  scene.add(grid);
  const camera = new THREE.PerspectiveCamera(35, 16 / 9, 0.05, 100);
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.minDistance = 0.4;
  controls.maxDistance = 14;
  controls.maxPolarAngle = Math.PI * 0.495;

  const btn = (label, title, fn) => el('button', { type: 'button', title, 'aria-label': title, text: label, onclick: fn });
  const play = btn('▶', 'Play / pause (space)', () => togglePlay());
  const back = btn('◀︎|', 'One frame back (←)', () => step(-1));
  const fwd = btn('|▶︎', 'One frame on (→)', () => step(1));
  const prevPhase = btn('⏮', 'Previous phase (shift ←)', () => jumpPhase(-1));
  const nextPhase = btn('⏭', 'Next phase (shift →)', () => jumpPhase(1));
  const speed = el('select', { 'aria-label': 'Speed', title: 'Speed (− / +)', onchange: e => { state.speed = parseFloat(e.target.value); } },
    SPEEDS.map(s => el('option', { value: String(s), text: s === 1 ? '1×' : (s === 0.5 ? '½×' : (s === 0.25 ? '¼×' : '⅒×')) })));
  const scrub = el('input', { type: 'range', min: '0', max: '1', step: 'any', value: '0', 'aria-label': 'Time',
    oninput: e => { state.playing = false; setTime(parseFloat(e.target.value)); } });
  const time = el('span', { class: 'time', text: '0.00 s' });
  const views = el('span', { class: 'group' }, [
    btn('Side', 'Side view', () => frameView('side')),
    btn('Other side', 'Side view from the other side', () => frameView('other')),
    btn('End-on', 'Along the line between them', () => frameView('end')),
    btn('Above', 'From above', () => frameView('top')),
    btn('Hands', 'Close up on the hands nearest each other, from where you look now (H)', () => frameView('hands')),
  ]);
  const film = btn("Clip's camera", 'From where the clip was filmed (C)', () => setFilm(!state.film));
  const beside = btn('Clip', 'The clip in the corner, over the figures from its own camera, or away (V)', () => nextClip());
  const forClip = el('span', { class: 'group' }, [film, beside]);
  const mirror = btn('Mirror', 'The other side: left for right (M)', () => {
    state.mirror = !state.mirror;
    mirror.classList.toggle('on', state.mirror);
    world.scale.x = state.mirror ? -1 : 1;
    if (state.film) setFilm(false); else frameView('side');
  });
  const who = el('span', { class: 'group' });   // one button per figure: show or hide
  const follow = btn('Follow', 'Keep the figures in the middle as they move (F)', () => { state.follow = !state.follow; follow.classList.toggle('on', state.follow); });
  follow.classList.add('on');
  const full = btn('⤢', 'Full screen', () => { (stage.requestFullscreen || stage.webkitRequestFullscreen || (() => {})).call(stage); });
  const bar = el('div', { class: 'vbar' }, [prevPhase, back, play, fwd, nextPhase, speed, scrub, time, views, forClip, follow, mirror, who, full]);

  canvas.addEventListener('keydown', e => {
    if (e.key === ' ') { togglePlay(); e.preventDefault(); }
    else if (e.key === 'ArrowLeft') { e.shiftKey ? jumpPhase(-1) : step(-1); e.preventDefault(); }
    else if (e.key === 'ArrowRight') { e.shiftKey ? jumpPhase(1) : step(1); e.preventDefault(); }
    else if (e.key === '-' || e.key === '+' || e.key === '=') {
      const i = SPEEDS.indexOf(state.speed) + (e.key === '-' ? 1 : -1);
      state.speed = SPEEDS[Math.max(0, Math.min(SPEEDS.length - 1, i))];
      speed.value = String(state.speed);
    } else if (e.key === 'f' || e.key === 'F') follow.click();
    else if (e.key === 'h' || e.key === 'H') frameView('hands');
    else if (e.key === 'm' || e.key === 'M') mirror.click();
    else if ((e.key === 'c' || e.key === 'C') && current?.meta.camera) film.click();
    else if ((e.key === 'v' || e.key === 'V') && current?.clip) beside.click();
  });
  // Taking hold of the view leaves the clip's camera, from where it stands.
  controls.addEventListener('start', () => { if (state.film) setFilm(false, true); });
  canvas.addEventListener('wheel', () => { if (state.film) setFilm(false, true); }, { passive: true, capture: true });
  new ResizeObserver(() => {
    const w = stage.clientWidth, h = stage.clientHeight;
    if (w && h) { renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); placeClip(); }
  }).observe(stage);
  return { stage, bar, canvas, renderer, scene, world, camera, controls, play, scrub, time, loading, speed, label, clip, film, beside, forClip, who };
}

function loadFigure(file) {
  if (!figureCache.has(file)) {
    figureCache.set(file, loader.loadAsync('media/' + file).then(gltf => {
      const bones = new Map();
      gltf.scene.traverse(o => {
        if (o.isBone) bones.set(o.name, o);
        if (o.isMesh) {
          o.castShadow = true;
          o.receiveShadow = true;
          o.frustumCulled = false;
          const mats = Array.isArray(o.material) ? o.material : [o.material];
          for (const m of mats) m.side = THREE.DoubleSide;
        }
      });
      gltf.scene.matrixAutoUpdate = true;
      const rest = new Map([...bones].map(([n, b]) => [n, b.position.clone()]));
      return { scene: gltf.scene, bones, rest };
    }));
  }
  return figureCache.get(file);
}

async function open(media) {
  if (!ui) ui = buildUI();
  if (current && current.media !== media) close();
  const slug = media.dataset.slug;
  const video = media.querySelector('video');
  video.pause();
  video.style.display = 'none';
  media.dataset.mode = '3d';
  media.querySelectorAll('.mode').forEach(b => b.classList.toggle('on', b.dataset.mode === '3d'));
  media.insertBefore(ui.stage, media.querySelector('.modes'));
  media.append(ui.bar);
  ui.loading.style.display = '';
  ui.world.clear();
  const figuresByChar = JSON.parse(media.dataset.figures);
  const meta = await fetch(`media/${slug}.motion.json`).then(r => r.json());
  const bytes = Uint8Array.from(atob(meta.data), c => c.charCodeAt(0));
  const data = new Float32Array(bytes.buffer);
  const nb = meta.bones.length, nm = meta.moving.length;
  const perChar = 7 + 4 * nb + 3 * nm;
  const figures = [];
  for (let c = 0; c < meta.characters.length; c++) {
    const fig = await loadFigure(figuresByChar[meta.characters[c]]);
    ui.world.add(fig.scene);
    // One model serves every technique and capture: each time it gets the build it has there.
    const build = meta.figures?.[c];
    fig.scene.scale.setScalar(build?.scale ?? 1);
    fig.scene.visible = true;
    for (const [name, bone] of fig.bones) {
      const o = build?.offsets?.[name];
      if (o) bone.position.fromArray(o); else bone.position.copy(fig.rest.get(name));
    }
    figures.push({ ...fig, offset: c * perChar,
      boneObjs: meta.bones.map(n => fig.bones.get(n) || null),
      movingObjs: meta.moving.map(n => fig.bones.get(n) || null) });
  }
  const weapons = (meta.weapons || []).map(w => {
    const object = weaponMesh(w);
    ui.world.add(object);
    return { object, data: new Float32Array(Uint8Array.from(atob(w.data), c => c.charCodeAt(0)).buffer) };
  });
  state.hands = null;
  current = { weapons, media, slug, meta, data, figures, stride: perChar * meta.characters.length, nb, nm,
    phases: meta.phases.map(p => p.t), clip: media.dataset.clip || '' };
  ui.forClip.style.display = meta.camera ? '' : 'none';
  ui.beside.style.display = current.clip ? '' : 'none';
  ui.clip.dataset.mode = 'off';
  if (current.clip) ui.clip.src = current.clip; else ui.clip.removeAttribute('src');
  ui.who.replaceChildren(...figures.map((f, i) => {
    const name = ['Tori', 'Uke', 'Uke 2', 'Uke 3'][i] || meta.characters[i];
    const b = el('button', { type: 'button', class: 'on', text: name, title: `Show or hide ${name}`,
      onclick: () => { f.scene.visible = !f.scene.visible; b.classList.toggle('on', f.scene.visible); } });
    return b;
  }));
  ui.loading.style.display = 'none';
  ui.scrub.max = String(meta.duration);
  state.t = 0; state.playing = false;
  setTime(0);
  frameView('side');
  if (meta.camera) setFilm(true);
  if (current.clip) nextClip('corner');
  ui.canvas.focus({ preventScroll: true });
  if (!running) { running = true; last = performance.now(); requestAnimationFrame(loop); }
}

function close() {
  if (!current) return;
  const media = current.media;
  media.dataset.mode = 'film';
  media.querySelector('video').style.display = '';
  media.querySelectorAll('.mode').forEach(b => b.classList.toggle('on', b.dataset.mode === 'film'));
  ui.stage.remove();
  ui.bar.remove();
  ui.clip.pause();
  current = null;
  running = false;
  state.playing = false;
}

// A bokken or a jo as the tool draws it (src/weapons/Weapon.gd): from the butt along y, the edge to -z.
function weaponMesh(w) {
  const bokken = w.type === 'bokken';
  const points = [...Array(13).keys()].map(i => new THREE.Vector3(0, w.length * i / 12, bokken ? 0.02 * (i / 12) ** 2 : 0));
  const shape = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(points), 24, bokken ? 0.0125 : 0.0115, 10);
  const mesh = new THREE.Mesh(shape, new THREE.MeshStandardMaterial({ color: 0xa0703a, roughness: 0.7 }));
  for (const p of [points[0], points[12]]) {
    const end = new THREE.Mesh(new THREE.SphereGeometry(bokken ? 0.0125 : 0.0115, 10, 8), mesh.material);
    end.position.copy(p);
    mesh.add(end);
  }
  mesh.castShadow = true;
  return mesh;
}

const qa = new THREE.Quaternion(), qb = new THREE.Quaternion();
const va = new THREE.Vector3(), vb = new THREE.Vector3();

// Puts every figure where the film has it at time t, slerping between the two frames around it.
function setTime(t) {
  if (!current) return;
  const { meta, data, stride, nb, nm } = current;
  state.t = Math.max(0, Math.min(meta.duration, t));
  const f = Math.min(state.t * meta.fps, meta.frames - 1);
  const i0 = Math.floor(f), i1 = Math.min(i0 + 1, meta.frames - 1), w = f - i0;
  const base0 = 4 + i0 * stride, base1 = 4 + i1 * stride;
  for (const fig of current.figures) {
    const o0 = base0 + fig.offset, o1 = base1 + fig.offset;
    va.set(data[o0], data[o0 + 1], data[o0 + 2]);
    vb.set(data[o1], data[o1 + 1], data[o1 + 2]);
    fig.scene.position.lerpVectors(va, vb, w);
    qa.fromArray(data, o0 + 3); qb.fromArray(data, o1 + 3);
    fig.scene.quaternion.slerpQuaternions(qa, qb, w);
    for (let b = 0; b < nb; b++) {
      const bone = fig.boneObjs[b];
      if (!bone) continue;
      qa.fromArray(data, o0 + 7 + 4 * b);
      qb.fromArray(data, o1 + 7 + 4 * b);
      bone.quaternion.slerpQuaternions(qa, qb, w);
    }
    for (let m = 0; m < nm; m++) {
      const bone = fig.movingObjs[m];
      if (!bone) continue;
      const k0 = o0 + 7 + 4 * nb + 3 * m, k1 = o1 + 7 + 4 * nb + 3 * m;
      bone.position.set(data[k0] + (data[k1] - data[k0]) * w, data[k0 + 1] + (data[k1 + 1] - data[k0 + 1]) * w,
        data[k0 + 2] + (data[k1 + 2] - data[k0 + 2]) * w);
    }
  }
  for (const { object, data: at } of current.weapons) {
    va.fromArray(at, i0 * 7); vb.fromArray(at, i1 * 7);
    object.position.lerpVectors(va, vb, w);
    qa.fromArray(at, i0 * 7 + 3); qb.fromArray(at, i1 * 7 + 3);
    object.quaternion.slerpQuaternions(qa, qb, w);
  }
  if (state.film) filmCamera();
  syncClip();
  ui.scrub.value = String(state.t);
  ui.time.textContent = state.t.toFixed(2) + ' s';
  const chips = [...current.media.closest('.tech').querySelectorAll('.phase')];
  let on = 0;
  chips.forEach((b, k) => { if (state.t + 0.02 >= parseFloat(b.dataset.t)) on = k; });
  chips.forEach((b, k) => b.classList.toggle('on', k === on));
  const name = chips[on]?.querySelector('.pname')?.textContent || '';
  if (ui.label.textContent !== name) ui.label.textContent = name;
}

// The camera where and as the clip's was at this moment. Its lens is given by its height, so the
// stage shows the clip's whole height and as much to the sides as the stage is wide.
function filmCamera() {
  const { meta } = current;
  const f = Math.min(state.t * meta.fps, meta.frames - 1);
  const i0 = Math.floor(f), i1 = Math.min(i0 + 1, meta.frames - 1), w = f - i0;
  const cam = meta.camera;
  ui.camera.position.fromArray(cam.position);
  qa.fromArray(cam.rotation[i0]); qb.fromArray(cam.rotation[i1]);
  ui.camera.quaternion.slerpQuaternions(qa, qb, w);
  const focal = cam.focal[i0] + (cam.focal[i1] - cam.focal[i0]) * w;
  ui.camera.fov = THREE.MathUtils.radToDeg(2 * Math.atan(meta.clip.size[1] / 2 / focal));
  ui.camera.updateProjectionMatrix();
}

// Look from the clip's camera, or leave it: `stay` from where it is, or back to the side view.
function setFilm(on, stay = false) {
  if (!current || (on && !current.meta.camera)) return;
  state.film = on;
  if (on) state.hands = null;
  ui.film.classList.toggle('on', on);
  if (on) {
    if (state.mirror) { state.mirror = false; ui.world.scale.x = 1; ui.bar.querySelector('[title^="The other side"]').classList.remove('on'); }
    filmCamera();
    return;
  }
  if (ui.clip.dataset.mode === 'over') nextClip('corner');
  if (stay) {
    const ahead = new THREE.Vector3(0, 0, -1).applyQuaternion(ui.camera.quaternion);
    const c = centroid(new THREE.Vector3());
    ui.controls.target.copy(ui.camera.position).addScaledVector(ahead, Math.max(1, c.sub(ui.camera.position).dot(ahead)));
    followFrom.copy(centroid(new THREE.Vector3()));
  } else {
    ui.camera.fov = 35;
    ui.camera.updateProjectionMatrix();
    frameView('side');
  }
}

// The clip in the corner, over the figures (from its own camera), or away.
function nextClip(mode) {
  if (!current?.clip) return;
  const order = ['off', 'corner', 'over'];
  ui.clip.dataset.mode = mode || order[(order.indexOf(ui.clip.dataset.mode) + 1) % 3];
  ui.beside.classList.toggle('on', ui.clip.dataset.mode !== 'off');
  if (ui.clip.dataset.mode === 'over' && !state.film) setFilm(true);
  placeClip();
  syncClip();
}

function placeClip() {
  if (!current?.clip || !ui) return;
  const [w, h] = current.meta.clip.size;
  const over = ui.clip.dataset.mode === 'over';
  const height = ui.stage.clientHeight * (over ? 1 : 0.38);
  ui.clip.style.height = height + 'px';
  ui.clip.style.width = height * w / h + 'px';
}

function syncClip() {
  if (!current?.clip || ui.clip.dataset.mode === 'off') { if (ui) ui.clip.pause(); return; }
  const v = ui.clip;
  if (state.playing) {
    if (v.playbackRate !== state.speed) v.playbackRate = state.speed;
    if (v.paused) v.play().catch(() => {});
    if (Math.abs(v.currentTime - state.t) > 0.08 && !v.seeking) v.currentTime = state.t;
  } else {
    if (!v.paused) v.pause();
    if (Math.abs(v.currentTime - state.t) > 0.01 && !v.seeking) v.currentTime = state.t;
  }
}

// The two people's hands that are nearest each other now (one person's own two, when alone): these are followed.
function nearestHands() {
  const all = current.figures.map(fig => ['LeftHand', 'RightHand'].map(n => fig.bones.get(n)).filter(Boolean));
  const [a, b] = all.length > 1 ? all : [all[0].slice(0, 1), all[0].slice(1)];
  const at = bone => bone.getWorldPosition(new THREE.Vector3());
  let best = null, near = Infinity;
  for (const x of a) for (const y of b) {
    const d = at(x).distanceTo(at(y));
    if (d < near) { near = d; best = [x, y]; }
  }
  return best;
}

function centroid(out) {
  out.set(0, 0, 0);
  if (!current) return out;
  if (state.hands) {
    const v = new THREE.Vector3();
    for (const bone of state.hands) out.addScaledVector(bone.getWorldPosition(v), 0.5);
    return out;
  }
  for (const fig of current.figures) out.add(fig.scene.position);
  out.multiplyScalar(1 / current.figures.length);
  out.x *= state.mirror ? -1 : 1;
  out.y = 0.9;
  return out;
}

// The camera for a named view, framing where the figures go over the whole technique.
function frameView(kind) {
  if (!current) return;
  if (state.film) { state.film = false; ui.film.classList.remove('on'); if (ui.clip.dataset.mode === 'over') nextClip('corner'); }
  if (ui.camera.fov !== 35) { ui.camera.fov = 35; ui.camera.updateProjectionMatrix(); }
  state.hands = kind === 'hands' ? nearestHands() : null;
  if (state.hands) {
    const look = ui.camera.position.clone().sub(ui.controls.target).normalize();
    centroid(ui.controls.target);
    const [a, b] = state.hands.map(bone => bone.getWorldPosition(new THREE.Vector3()));
    ui.camera.position.copy(ui.controls.target).addScaledVector(look, 1.1 + 1.2 * a.distanceTo(b));
    ui.controls.update();
    followFrom.copy(ui.controls.target);
    return;
  }
  const { meta, data, stride } = current;
  const sx = state.mirror ? -1 : 1;
  const pts = [];
  for (let f = 0; f < meta.frames; f += 3)
    for (const fig of current.figures) {
      const o = 4 + f * stride + fig.offset;
      pts.push(new THREE.Vector3(sx * data[o], 0, data[o + 2]));
    }
  const box = new THREE.Box3().setFromPoints(pts);
  const mid = box.getCenter(new THREE.Vector3());
  mid.y = 0.9;
  const radius = Math.max(1.2, box.getSize(new THREE.Vector3()).length() / 2 + 1.0);
  let along;
  const o = 4;
  if (current.figures.length > 1) {
    const a = current.figures[0].offset + o, b = current.figures[1].offset + o;
    along = new THREE.Vector3(data[b] - data[a], 0, data[b + 2] - data[a + 2]);
  } else {
    const q = new THREE.Quaternion().fromArray(data, current.figures[0].offset + o + 3);
    along = new THREE.Vector3(0, 0, 1).applyQuaternion(q).setY(0);
  }
  along.x *= sx;
  if (along.lengthSq() < 1e-6) along.set(0, 0, 1);
  along.normalize();
  const side = new THREE.Vector3(along.z, 0, -along.x);
  const dist = radius / Math.tan(THREE.MathUtils.degToRad(ui.camera.fov / 2)) * 0.85;
  let dir;
  if (kind === 'side') dir = side.clone();
  else if (kind === 'other') dir = side.clone().negate();
  else if (kind === 'end') dir = along.clone().negate();
  else dir = side.clone().multiplyScalar(0.05);
  const height = kind === 'top' ? dist * 0.95 : 0.55;
  ui.controls.target.copy(mid);
  ui.camera.position.copy(mid).addScaledVector(dir.normalize(), kind === 'top' ? dist * 0.25 : dist).add(new THREE.Vector3(0, height, 0));
  ui.controls.update();
  followFrom.copy(centroid(new THREE.Vector3()));
}

const followFrom = new THREE.Vector3();
const here = new THREE.Vector3();

function togglePlay() {
  if (!current) return;
  if (!state.playing && state.t >= current.meta.duration - 1e-3) setTime(0);
  state.playing = !state.playing;
}

function step(n) {
  if (!current) return;
  state.playing = false;
  const fps = current.meta.fps;
  setTime((Math.round(state.t * fps) + n) / fps);
}

function jumpPhase(dir) {
  if (!current) return;
  state.playing = false;
  const ts = current.phases;
  let t = dir > 0 ? ts.find(x => x > state.t + 1e-3) : [...ts].reverse().find(x => x < state.t - 1e-3);
  if (t === undefined) t = dir > 0 ? current.meta.duration : 0;
  setTime(t);
}

function loop(now) {
  if (!running) return;
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  if (current && state.playing) {
    setTime(state.t + dt * state.speed);
    if (state.t >= current.meta.duration) { state.playing = false; syncClip(); }
  }
  if (current && state.follow && !state.film) {
    centroid(here);
    const d = here.clone().sub(followFrom);
    ui.controls.target.add(d);
    ui.camera.position.add(d);
    followFrom.copy(here);
  }
  if (ui) {
    ui.play.textContent = state.playing ? '❚❚' : '▶';
    if (!state.film) ui.controls.update();
    ui.renderer.render(ui.scene, ui.camera);
  }
  requestAnimationFrame(loop);
}

// For tools that look at a moment from a chosen side: degrees round from the side view and up
// from level, metres from the figures.
function orbit(yawDeg, pitchDeg, dist) {
  if (!current) return;
  frameView('side');
  state.follow = false;
  const c = centroid(new THREE.Vector3());
  const off = ui.camera.position.clone().sub(ui.controls.target).setY(0).normalize();
  off.applyAxisAngle(new THREE.Vector3(0, 1, 0), THREE.MathUtils.degToRad(yawDeg));
  const p = THREE.MathUtils.degToRad(pitchDeg);
  ui.controls.target.copy(c);
  ui.camera.position.copy(c).addScaledVector(off, Math.cos(p) * dist).add(new THREE.Vector3(0, Math.sin(p) * dist, 0));
  ui.controls.update();
}

window.kamaeViewer = { open, close, seek: t => { state.playing = false; setTime(t); }, orbit, frameView, film: setFilm, clip: nextClip };

for (const media of document.querySelectorAll('.media[data-figures]')) {
  for (const b of media.querySelectorAll('.mode')) {
    b.addEventListener('click', () => {
      if (b.dataset.mode === '3d') open(media).catch(err => {
        console.error(err);
        if (ui) ui.loading.textContent = 'The 3D view could not be loaded.';
      });
      else if (current && current.media === media) close();
    });
  }
}
