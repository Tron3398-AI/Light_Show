// Light Show Control — polls /api/status and drives the pipeline UI.

const $ = (id) => document.getElementById(id);
const ACCESS_TOKEN = new URLSearchParams(location.search).get('token');

function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (ACCESS_TOKEN) headers.set('X-Light-Show-Token', ACCESS_TOKEN);
  return fetch(url, { ...options, headers });
}

const PHASE_STEPS = { searching: 1, choosing: 1, downloading: 2, designing: 3, ready: 4, playing: 4, done: 4 };
const PROMPT_STORAGE_KEY = 'light-show-prompt-addition';

function promptAddition() {
  return $('prompt-addition').value.trim();
}

function updatePromptCount() {
  $('prompt-count').textContent = `${$('prompt-addition').value.length} / 4000`;
}

try {
  $('prompt-addition').value = localStorage.getItem(PROMPT_STORAGE_KEY) || '';
} catch (error) {
  // Private browsing can disable storage; the editor still works for this page.
}
updatePromptCount();
$('prompt-addition').addEventListener('input', () => {
  updatePromptCount();
  try {
    localStorage.setItem(PROMPT_STORAGE_KEY, $('prompt-addition').value);
  } catch (error) {
    // Keep the in-memory value even when local storage is unavailable.
  }
});

async function post(url, body) {
  const resp = await apiFetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}));
    alert(data.error || `Request failed (${resp.status})`);
    return null;
  }
  return resp.json().catch(() => ({ ok: true }));
}

$('create-btn').addEventListener('click', () => {
  const query = $('query').value.trim();
  if (!query) { alert('Type a song name first!'); return; }
  post('/api/create', { query, prompt_addition: promptAddition() });
});
$('query').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') $('create-btn').click();
});
$('retry-design-btn').addEventListener('click', () => {
  post('/api/design', { prompt_addition: promptAddition() });
});
$('use-existing-btn').addEventListener('click', () => post('/api/use_existing'));
$('start-btn').addEventListener('click', async () => {
  const confirmed = confirm(
    'Arm the REAL moving-head fixtures? Verify the stage is clear and be ready to press Stop.'
  );
  if (!confirmed) return;
  const armed = await post('/api/arm', { phrase: 'ARM REAL LIGHTS' });
  if (armed) await post('/api/start_show');
});
$('stop-btn').addEventListener('click', () => post('/api/stop_show'));
$('save-calibration-btn').addEventListener('click', async () => {
  const measured = $('latency-ms').value.trim();
  const trim = $('trim-ms').value.trim() || '0';
  if (!measured) {
    alert('Enter the measured speaker or AirPlay latency in milliseconds.');
    return;
  }
  const resp = await apiFetch('/api/audio_calibration', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      measured_latency_ms: Number(measured),
      manual_trim_ms: Number(trim),
    }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    alert(data.error || 'Could not save calibration');
    return;
  }
  $('calibration-result').textContent = `Saved: ${Math.round(data.effective_latency_seconds * 1000)} ms`;
  $('calibration-result').classList.remove('hidden');
  renderAudioRoute(data);
});
$('test-calibration-btn').addEventListener('click', async () => {
  const latency = $('latency-ms').value.trim();
  if (!latency) {
    alert('Enter a candidate latency first. AirPlay commonly needs a much larger value than local speakers.');
    return;
  }
  const confirmed = confirm(
    'This will use the REAL fixtures for a nine-second click/flash test. Continue?'
  );
  if (!confirmed) return;
  const armed = await post('/api/arm', { phrase: 'ARM REAL LIGHTS' });
  if (armed) await post('/api/test_calibration', { latency_ms: Number(latency) });
});

function renderCandidates(candidates, phase) {
  const wrap = $('candidates-wrap');
  const list = $('candidates');
  const show = phase === 'choosing' && candidates && candidates.length;
  wrap.classList.toggle('hidden', !show);
  if (!show) { list.innerHTML = ''; list.dataset.sig = ''; return; }

  // Only rebuild when the set of videos changed (avoids nuking clicks mid-poll).
  const sig = candidates.map((c) => c.id).join(',');
  if (list.dataset.sig === sig) return;
  list.dataset.sig = sig;

  list.innerHTML = '';
  for (const c of candidates) {
    const row = document.createElement('div');
    row.className = 'candidate';
    row.innerHTML = `
      <img src="${c.thumbnail}" alt="">
      <div class="candidate-info">
        <div class="candidate-title"></div>
        <div class="candidate-channel"></div>
      </div>
      <div class="candidate-dur"></div>
      <button class="candidate-pick">Pick</button>`;
    row.querySelector('.candidate-title').textContent = c.title;
    row.querySelector('.candidate-channel').textContent = c.channel;
    row.querySelector('.candidate-dur').textContent = c.duration || '?:??';
    row.querySelector('.candidate-pick').addEventListener('click', () => {
      list.dataset.sig = '';
      post('/api/pick', { id: c.id, prompt_addition: promptAddition() });
    });
    list.appendChild(row);
  }
}

function renderExisting(info, busy) {
  const box = $('existing-show');
  const none = $('no-existing');
  if (info && info.song) {
    box.classList.remove('hidden');
    none.classList.add('hidden');
    const bits = [];
    bits.push(info.song);
    if (info.keyframes) bits.push(`${info.keyframes} keyframes`);
    if (info.duration) bits.push(`${Math.round(info.duration)}s`);
    if (info.quality_score !== null && info.quality_score !== undefined) {
      bits.push(`quality ${info.quality_score}/100`);
    }
    $('existing-detail').textContent = bits.join(' \u00b7 ');
    const btn = $('use-existing-btn');
    btn.disabled = busy || !info.song_present;
    btn.textContent = info.song_present
      ? 'Load existing show'
      : 'Audio file missing';
  } else {
    box.classList.add('hidden');
    none.classList.remove('hidden');
  }
}

function renderLibrary(entries, busy) {
  const library = $('show-library');
  const signature = JSON.stringify((entries || []).map((entry) => entry.id));
  if (library.dataset.sig === signature && library.dataset.busy === String(busy)) return;
  library.dataset.sig = signature;
  library.dataset.busy = String(busy);
  library.innerHTML = '';
  if (!entries || !entries.length) {
    const empty = document.createElement('div');
    empty.className = 'existing-none';
    empty.textContent = 'No archived versions yet.';
    library.appendChild(empty);
    return;
  }
  for (const entry of entries) {
    const row = document.createElement('div');
    row.className = 'library-entry';
    const info = document.createElement('div');
    info.className = 'existing-info';
    const title = document.createElement('div');
    title.className = 'existing-title';
    title.textContent = entry.title;
    const detail = document.createElement('div');
    detail.className = 'existing-detail';
    detail.textContent =
      `${entry.song} · ${entry.keyframes} cues · ${Math.round(entry.duration)}s` +
      (entry.quality_score !== null && entry.quality_score !== undefined
        ? ` · quality ${entry.quality_score}/100`
        : '');
    const button = document.createElement('button');
    button.textContent = 'Activate';
    button.disabled = busy;
    button.addEventListener('click', () => post('/api/library/activate', { id: entry.id }));
    info.append(title, detail);
    row.append(info, button);
    library.appendChild(row);
  }
}

function renderSteps(phase) {
  const reached = PHASE_STEPS[phase] ?? 0;
  const items = [
    ['step-search', 1],
    ['step-download', 2],
    ['step-design', 3],
  ];
  for (const [id, n] of items) {
    const el = $(id);
    el.className = '';
    if (phase === 'error') { if (reached >= n) el.className = 'done'; continue; }
    if (reached > n) el.className = 'done';
    else if (reached === n) el.className = 'active';
  }
}

function render(s) {
  $('designer').textContent = s.designer;
  // phase pill
  const pill = $('phase-pill');
  pill.textContent = s.phase;
  pill.className = `pill ${s.phase}`;

  renderSteps(s.phase);

  renderCandidates(s.candidates, s.phase);

  // video card
  if (s.video) {
    $('video-card').classList.remove('hidden');
    $('video-thumb').src = s.video.thumbnail;
    $('video-title').textContent = s.video.title;
    $('video-channel').textContent = s.video.channel;
    $('song-file').textContent = s.song_file ? `file: ${s.song_file}` : '';
  }

  // error + retry
  $('error-box').classList.toggle('hidden', !s.error);
  $('error-box').textContent = s.error || '';
  $('retry-design-btn').classList.toggle('hidden', !(s.phase === 'error' && s.song_file));

  // show controls
  const busy = ['searching', 'downloading', 'designing', 'playing', 'calibrating', 'loading', 'stopping'].includes(s.phase);
  $('create-btn').disabled = busy;
  renderExisting(s.existing_show, busy);
  renderLibrary(s.show_library, busy);
  $('ready-msg').classList.toggle('hidden', s.phase !== 'ready' && s.phase !== 'done');
  $('ready-msg').textContent = s.phase === 'done'
    ? 'Show finished! Press Start Show to run it again.'
    : 'Show is designed and ready.';
  $('start-btn').classList.toggle('hidden', !(s.phase === 'ready' || s.phase === 'done'));
  $('stop-btn').classList.toggle('hidden', !['playing', 'calibrating'].includes(s.phase));
  $('test-calibration-btn').disabled = busy;
  $('save-calibration-btn').disabled = busy;

  // log (auto-scroll if already near the bottom)
  const log = $('log');
  const stick = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.textContent = (s.log || []).join('\n');
  if (stick) log.scrollTop = log.scrollHeight;
}

async function poll() {
  try {
    const resp = await apiFetch('/api/status');
    if (resp.ok) render(await resp.json());
  } catch (e) { /* server restarting — keep polling */ }
  setTimeout(poll, 750);
}

let currentRouteId = null;

function renderAudioRoute(route) {
  const routeChanged = currentRouteId !== route.device_id;
  currentRouteId = route.device_id;
  const latency = Math.round(route.effective_latency_seconds * 1000);
  const calibration = route.calibrated ? 'calibrated' : 'not calibrated';
  $('audio-route').textContent =
    `${route.name} · ${route.kind} · ${latency} ms · ${calibration}`;
  $('audio-route').className = `route-status ${route.calibrated ? 'ready' : ''}`;
  if (route.measured_latency_seconds !== null && (routeChanged || document.activeElement !== $('latency-ms'))) {
    $('latency-ms').value = Math.round(route.measured_latency_seconds * 1000);
  } else if (routeChanged) {
    $('latency-ms').value = Math.round(route.reported_latency_seconds * 1000);
  }
  if (routeChanged || document.activeElement !== $('trim-ms')) {
    $('trim-ms').value = Math.round(route.manual_trim_seconds * 1000);
  }
}

async function loadAudioRoute() {
  try {
    const response = await apiFetch('/api/audio_route');
    if (response.ok) renderAudioRoute(await response.json());
  } catch (error) {
    $('audio-route').textContent = 'Audio output could not be detected';
  }
}

loadAudioRoute();
setInterval(loadAudioRoute, 5000);
poll();
