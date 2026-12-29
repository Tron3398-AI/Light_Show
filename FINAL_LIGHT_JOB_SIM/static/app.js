import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

// ---------------------------------------------------------------- config ---
// Defaults match channel_map.json; overwritten by /api/config on load so the
// DMX chart can be edited in one place (channel_map.json).
let config = {
  channel_count: 13,
  channels: {
    pan: 0, pan_fine: 1, tilt: 2, tilt_fine: 3, speed: 4,
    dimmer: 5, strobe: 6, red: 7, green: 8, blue: 9, white: 10,
    function: 11, reset: 12,
  },
  pan_range_deg: 540,
  tilt_range_deg: 270,
};

const TRUSS_Y = 4.0; // unused for floor fixtures, kept for reference
const BEAM_LEN = 10.0;
const BEAM_RADIUS = 1.0;
const FLOOR_SPACING = 2.5;

// ----------------------------------------------------------------- scene ---
const viewport = document.getElementById('viewport');
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x101321);
scene.fog = new THREE.Fog(0x101321, 18, 50);

const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 100);
camera.position.set(0, 3.2, 9);

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
viewport.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 2, 0);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.52;

scene.add(new THREE.AmbientLight(0x8a8fa0, 1.4));
const hemi = new THREE.HemisphereLight(0x99aacc, 0x555a66, 1.0);
scene.add(hemi);

// Stage floor
const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(30, 20),
  new THREE.MeshStandardMaterial({ color: 0x232435, roughness: 0.85 }),
);
floor.rotation.x = -Math.PI / 2;
scene.add(floor);
const grid = new THREE.GridHelper(30, 30, 0x47405c, 0x353451);
grid.position.y = 0.002;
scene.add(grid);

// Back wall
const wall = new THREE.Mesh(
  new THREE.PlaneGeometry(30, 10),
  new THREE.MeshStandardMaterial({ color: 0x3d4049, roughness: 1 }),
);
wall.position.set(0, 5, -6);
scene.add(wall);

// ------------------------------------------------------- fixture building ---
const fixtures = new Map(); // name -> fixture object

function makeFixture(name) {
  const group = new THREE.Group();
  group.position.y = 0; // standing on the ground
  scene.add(group);

  const metal = new THREE.MeshStandardMaterial({ color: 0x2c2f37, metalness: 0.5, roughness: 0.45 });

  // Base sitting on the floor
  const base = new THREE.Mesh(new THREE.BoxGeometry(0.34, 0.14, 0.34), metal);
  base.position.y = 0.07;
  group.add(base);

  // Yoke (pans around Y)
  const yoke = new THREE.Group();
  yoke.position.y = 0.14;
  group.add(yoke);
  for (const side of [-1, 1]) {
    const arm = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.32, 0.12), metal);
    arm.position.set(side * 0.18, 0.16, 0);
    yoke.add(arm);
  }

  // Head (tilts around X). Beam axis is local +Y (straight up at center).
  const head = new THREE.Group();
  head.position.y = 0.22;
  yoke.add(head);

  const body = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.13, 0.34, 20), metal);
  head.add(body);

  const lens = new THREE.Mesh(
    new THREE.CylinderGeometry(0.115, 0.1, 0.035, 20),
    new THREE.MeshStandardMaterial({ color: 0x111111, emissive: 0x000000, roughness: 0.3 }),
  );
  lens.position.y = 0.185;
  head.add(lens);

  const spot = new THREE.SpotLight(0xffffff, 0, 30, Math.atan(BEAM_RADIUS / BEAM_LEN) * 1.4, 0.5, 0);
  spot.position.set(0, 0.18, 0);
  head.add(spot);
  spot.target.position.set(0, 2, 0);
  head.add(spot.target);

  const beamGeo = new THREE.ConeGeometry(BEAM_RADIUS, BEAM_LEN, 24, 1, true);
  const beamMat = new THREE.MeshBasicMaterial({
    color: 0xffffff,
    transparent: true,
    opacity: 0,
    blending: THREE.AdditiveBlending,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const beam = new THREE.Mesh(beamGeo, beamMat);
  beam.rotation.x = Math.PI; // apex at the bottom, widening upward
  beam.position.y = 0.2 + BEAM_LEN / 2;
  head.add(beam);

  return {
    name, group, yoke, head, lens, spot, beam,
    channels: new Array(config.channel_count).fill(0),
    pan: 0, tilt: 0, // smoothed, in degrees (target derived from channels)
  };
}

function layoutFixtures() {
  const list = [...fixtures.values()];
  list.forEach((f, i) => {
    f.group.position.x = (i - (list.length - 1) / 2) * FLOOR_SPACING;
  });
}

// -------------------------------------------------------------- animation ---
const clock = new THREE.Clock();

function ch(f, key) {
  const idx = config.channels[key];
  return idx === undefined ? 0 : (f.channels[idx] ?? 0);
}

// The sample lives entirely in the browser. A server update always takes priority.
let previewing = false;
let lastUpdate = { state: 'idle', fixtures: [] };
const demoButton = document.getElementById('demoBtn');
demoButton.addEventListener('click', () => {
  if (lastUpdate.state === 'running') return;
  previewing = true;
  displayFixtures(['Ice', 'Orchid'].map(name => ({ name, channels: Array(13).fill(0) })));
  setStatus('preview');
});

function previewChannels(time) {
  let index = 0;
  for (const fixture of fixtures.values()) {
    const side = index++ === 0 ? 1 : -1;
    const pan = Math.round(128 + side * (42 + 9 * Math.sin(time * 0.8)));
    const tilt = Math.round(153 + 11 * Math.cos(time * 0.6));
    const rgb = side > 0 ? [0, 154, 255] : [242, 12, 178];
    fixture.channels = [pan, 0, tilt, 0, 60, 245, 0, ...rgb, 0, 0, 0];
  }
  updatePanel();
}

function animate() {
  requestAnimationFrame(animate);
  const dt = Math.min(clock.getDelta(), 0.1);
  const now = performance.now() / 1000;
  if (previewing) previewChannels(now);

  for (const f of fixtures.values()) {
    // --- pan/tilt with speed-based slew (ch speed: 0 = fast, 255 = slow)
    const pan16 = ch(f, 'pan') * 256 + ch(f, 'pan_fine');
    const tilt16 = ch(f, 'tilt') * 256 + ch(f, 'tilt_fine');
    const panTarget = (pan16 / 65535) * config.pan_range_deg;
    const tiltTarget = (tilt16 / 65535) * config.tilt_range_deg;
    const speed = ch(f, 'speed') / 255;
    const k = 1 - Math.pow(1 - THREE.MathUtils.lerp(0.55, 0.03, speed), dt * 60);
    f.pan += (panTarget - f.pan) * k;
    f.tilt += (tiltTarget - f.tilt) * k;

    f.yoke.rotation.y = THREE.MathUtils.degToRad(f.pan - config.pan_range_deg / 2);
    f.head.rotation.x = THREE.MathUtils.degToRad(f.tilt - config.tilt_range_deg / 2);

    // --- RGBW color mix
    const w = ch(f, 'white') / 255;
    const r = Math.min(1, ch(f, 'red') / 255 + w * 0.9);
    const g = Math.min(1, ch(f, 'green') / 255 + w * 0.9);
    const b = Math.min(1, ch(f, 'blue') / 255 + w * 0.9);

    // --- dimmer + strobe gate (ch strobe: 0 = open, higher = faster flash)
    const strobe = ch(f, 'strobe');
    const hz = 1 + (strobe / 255) * 14;
    const gate = strobe === 0 ? 1 : ((now * hz) % 1 < 0.5 ? 1 : 0);
    let intensity = (ch(f, 'dimmer') / 255) * gate;
    if (r + g + b === 0) intensity = 0;

    f.spot.color.setRGB(r, g, b);
    f.spot.intensity = intensity * 6;
    f.beam.material.color.setRGB(r, g, b);
    f.beam.material.opacity = intensity * 0.28; // brighter env needs a bolder beam
    f.beam.visible = intensity > 0.001;
    f.lens.material.emissive.setRGB(r * intensity, g * intensity, b * intensity);
  }

  controls.update();
  renderer.render(scene, camera);
}

function resize() {
  const w = viewport.clientWidth, h = viewport.clientHeight;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
}
window.addEventListener('resize', resize);

// -------------------------------------------------------------- UI / DOM ---
const statusEl = document.getElementById('status');
const connEl = document.getElementById('conn');
const errorEl = document.getElementById('error');
const fixturesEl = document.getElementById('fixtures');
const channelLabels = () => {
  const labels = {};
  for (const [name, idx] of Object.entries(config.channels)) labels[idx] = name;
  return labels;
};

function buildPanel() {
  fixturesEl.innerHTML = '';
  const labels = channelLabels();
  for (const f of fixtures.values()) {
    const block = document.createElement('div');
    block.className = 'fixture-block';
    const heading = document.createElement('h3');
    heading.textContent = f.name;
    const table = document.createElement('table');
    f.channels.forEach((value, index) => {
      const row = document.createElement('tr');
      const channelCell = document.createElement('td');
      channelCell.className = 'ch';
      channelCell.textContent = String(index);
      const labelCell = document.createElement('td');
      labelCell.className = 'label';
      labelCell.textContent = labels[index] ?? '';
      const valueCell = document.createElement('td');
      valueCell.className = 'val';
      valueCell.dataset.fx = f.name;
      valueCell.dataset.ch = String(index);
      valueCell.textContent = String(value);
      row.append(channelCell, labelCell, valueCell);
      table.appendChild(row);
    });
    block.append(heading, table);
    fixturesEl.appendChild(block);
  }
}

function updatePanel() {
  for (const f of fixtures.values()) {
    f.channels.forEach((v, i) => {
      const cell = fixturesEl.querySelector(`td[data-fx="${CSS.escape(f.name)}"][data-ch="${i}"]`);
      if (cell && cell.textContent !== String(v)) cell.textContent = v;
    });
  }
}

function setStatus(state, error, show) {
  statusEl.textContent = show && state === 'running' ? `${state} — ${show}` : state;
  statusEl.className = `status ${state}`;
  errorEl.textContent = error || '';
}

document.getElementById('playBtn').addEventListener('click', openShowPicker);

document.getElementById('stopBtn').addEventListener('click', async () => {
  if (previewing) {
    previewing = false;
    displayFixtures(lastUpdate.fixtures);
    setStatus(lastUpdate.state, lastUpdate.error, lastUpdate.show);
    return;
  }
  await fetch('/api/stop', { method: 'POST' });
});

// ------------------------------------------------------- show file picker ---
const modal = document.getElementById('modal');
const showList = document.getElementById('showList');
document.getElementById('modalCancel').addEventListener('click', () => modal.classList.add('hidden'));
modal.addEventListener('click', (e) => { if (e.target === modal) modal.classList.add('hidden'); });

async function openShowPicker() {
  const { shows } = await (await fetch('/api/shows')).json();
  showList.innerHTML = '';
  if (!shows.length) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.textContent = 'No show_keyframes.json file found';
    showList.appendChild(li);
  }
  for (const name of shows) {
    const li = document.createElement('li');
    li.textContent = name;
    li.addEventListener('click', () => runShow(name));
    showList.appendChild(li);
  }
  modal.classList.remove('hidden');
}

async function runShow(file) {
  modal.classList.add('hidden');
  const res = await fetch('/api/play', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ file }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    errorEl.textContent = body.error || 'failed to start show';
    return;
  }
}

// -------------------------------------------------------------- WebSocket ---
function displayFixtures(rows) {
  let rebuilt = false;
  const currentNames = new Set(rows.map((fixture) => fixture.name));
  for (const [name, fixture] of fixtures.entries()) {
    if (!currentNames.has(name)) {
      scene.remove(fixture.group);
      fixtures.delete(name);
      rebuilt = true;
    }
  }
  for (const fx of rows) {
    if (!fixtures.has(fx.name)) {
      fixtures.set(fx.name, makeFixture(fx.name));
      rebuilt = true;
    }
    fixtures.get(fx.name).channels = fx.channels;
  }
  if (rebuilt) { layoutFixtures(); buildPanel(); }
  updatePanel();
}

function connect() {
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${protocol}://${location.host}/ws`);
  const ping = setInterval(() => { if (ws.readyState === 1) ws.send('ping'); }, 15000);

  ws.onopen = () => { connEl.textContent = 'connected'; connEl.className = 'conn ok'; };

  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type !== 'update') return;
    setStatus(msg.state, msg.error, msg.show);

    lastUpdate = msg;
    previewing = false;
    demoButton.disabled = msg.state === 'running';
    displayFixtures(msg.fixtures);
  };

  ws.onclose = () => {
    clearInterval(ping);
    connEl.textContent = 'disconnected — retrying…';
    connEl.className = 'conn';
    setTimeout(connect, 1000);
  };
}

// ------------------------------------------------------------------- init ---
fetch('/api/config')
  .then((r) => r.json())
  .then((c) => { config = { ...config, ...c }; buildPanel(); })
  .catch(() => {});

connect();
resize();
animate();
