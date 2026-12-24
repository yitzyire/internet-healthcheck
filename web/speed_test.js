'use strict';

// The speed test: rows beside the scene, then the panel with its history.

const speedometer = (() => {
  const readings = { speedDown: { shown: 0, wanted: null }, speedUp: { shown: 0, wanted: null } };
  let frame = 0;
  function draw() {
    frame = 0;
    let moving = false;
    for (const [id, reading] of Object.entries(readings)) {
      if (reading.wanted === null) { reading.shown = 0; setText(id, '—'); continue; }
      const gap = reading.wanted - reading.shown;
      if (scene.paused || Math.abs(gap) < 0.05) reading.shown = reading.wanted;
      else { reading.shown += gap * 0.09; moving = true; }
      setText(id, `${reading.shown.toFixed(reading.shown < 99.95 ? 1 : 0)} Mbps`);
    }
    if (moving) frame = requestAnimationFrame(draw);
  }
  function setText(id, text) {
    const node = $(id).lastElementChild;
    if (node.textContent !== text) node.textContent = text;
  }
  return (down, up) => {
    readings.speedDown.wanted = down ?? null;
    readings.speedUp.wanted = up ?? null;
    if (!frame) frame = requestAnimationFrame(draw);
  };
})();

const BUTTON_TEXT = {
  connecting: 'Connecting…',
  ping: 'Measuring ping…',
  download: 'Downloading…',
  upload: 'Uploading…',
};
let downloaded = null; // The last download speed seen during the current test.
window.addEventListener('speed-test', ({ detail: test }) => {
  const phase = test.running ? test.phase || 'connecting' : null;
  $('speedDown').classList.toggle('live', phase === 'download');
  $('speedUp').classList.toggle('live', phase === 'upload');
  $('speedGo').textContent = BUTTON_TEXT[phase] || test.button;
  $('speedGo').disabled = test.disabled;
  setText('speedNote', phase ? 'Other checks may slow down' : test.note);
  if (phase === 'download') downloaded = test.live_mbps;
  else if (phase !== 'upload') downloaded = null;
  if (phase) speedometer(downloaded, phase === 'upload' ? test.live_mbps : null);
  else speedometer(test.latest?.download_mbps, test.latest?.upload_mbps);
  scene.flow(phase, test.live_mbps);
});
$('speedGo').addEventListener('click', () => $('isp-run').click());

/* ---- Panel ---- */

const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
const SPEED_PHASES = {
  connecting: 'Connecting to test server…',
  ping: 'Measuring ping…',
  download: 'Testing download…',
  upload: 'Testing upload…',
};
const SPEED_SERIES = [
  { field: 'download_mbps', name: 'Download', colour: 'var(--series-1)' },
  { field: 'upload_mbps', name: 'Upload', colour: 'var(--series-2)' },
];

function startSpeedPanel() {
  const root = $('isp-speed');
  const get = id => root.querySelector('#isp-' + id);
  const button = get('run'), status = get('status'), graph = get('graph'), range = get('range');
  let results = [];
  let pending = false;
  let wasRunning = false;
  let loadedFor; // The test whose results are loaded.
  let timer;

  const missing = value => value === null || value === undefined || !Number.isFinite(Number(value));
  const number = (value, digits, unit = '') => missing(value) ? '—' : Number(value).toFixed(digits) + unit;
  const when = value => new Date(value).getTime();
  const dateText = value => Number.isNaN(when(value)) ? '—' : new Date(value).toLocaleString();

  function setStatus(text, isError) {
    if (status.textContent !== text) status.textContent = text;
    status.classList.toggle('sp-error', !!isError);
  }

  function add(tag, attributes, text) {
    const node = document.createElementNS(SVG_NAMESPACE, tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    if (text !== undefined) node.textContent = text;
    graph.append(node);
    return node;
  }

  function renderTable() {
    const body = get('rows');
    body.replaceChildren();
    if (!results.length) {
      const cell = body.insertRow().insertCell();
      cell.colSpan = 7;
      cell.textContent = 'No speed tests yet';
    }
    for (const r of results.slice(0, 20)) {
      const row = body.insertRow();
      const server = [r.server_name, r.server_location].filter(Boolean).join(', ') || '—';
      for (const text of [
        dateText(r.timestamp), number(r.download_mbps, 1, ' Mbps'), number(r.upload_mbps, 1, ' Mbps'),
        number(r.ping_ms, 1, ' ms'), number(r.jitter_ms, 1, ' ms'), number(r.loss_pct, 1, '%'), server,
      ]) row.insertCell().textContent = text;
    }
  }

  function renderGraph() {
    const width = Math.round(graph.clientWidth) || 940, height = 240;
    const left = 48, right = width - 10, top = 12, bottom = height - 26;
    graph.setAttribute('viewBox', `0 0 ${width} ${height}`);
    graph.replaceChildren();

    const days = Number(range.value), oldest = days ? Date.now() - days * 86400000 : 0;
    const points = results.filter(r => when(r.timestamp) >= oldest).reverse();
    const speeds = points.flatMap(r => SPEED_SERIES.map(s => Number(r[s.field]) || 0));
    const max = Math.ceil(Math.max(1000, ...speeds) / 250) * 250;
    const y = speed => bottom - speed / max * (bottom - top);

    for (let speed = 0; speed <= max; speed += 250) {
      add('line', { x1: left, y1: y(speed), x2: right, y2: y(speed), style: 'stroke:var(--line)' });
      add('text', {
        x: left - 8, y: y(speed) + 4, 'text-anchor': 'end', 'font-size': 12, style: 'fill:var(--muted)',
      }, speed);
    }
    add('line', {
      x1: left, y1: y(1000), x2: right, y2: y(1000),
      'stroke-dasharray': '6 5', style: 'stroke:var(--axis);stroke-width:1.5',
    });
    if (!points.length) {
      add('text', {
        x: (left + right) / 2, y: height / 2, 'text-anchor': 'middle', 'font-size': 13, style: 'fill:var(--muted)',
      }, 'No speed tests in this period');
      return;
    }

    const first = when(points[0].timestamp), last = when(points[points.length - 1].timestamp);
    const x = t => first === last ? (left + right) / 2 : left + 6 + (t - first) / (last - first) * (right - left - 12);
    for (const { field, name, colour } of SPEED_SERIES) {
      const at = points.map(r => [x(when(r.timestamp)), y(Number(r[field]) || 0)]);
      if (at.length > 1) {
        add('polyline', {
          points: at.join(' '), fill: 'none', 'stroke-linejoin': 'round', style: `stroke:${colour};stroke-width:2`,
        });
      }
      at.forEach(([cx, cy], i) => {
        const dot = add('circle', { cx, cy, r: 4.5, style: `fill:${colour};stroke:var(--surface);stroke-width:2` });
        const tip = document.createElementNS(SVG_NAMESPACE, 'title');
        tip.textContent = `${dateText(points[i].timestamp)}: ${name} ${number(points[i][field], 1, ' Mbps')}`;
        dot.append(tip);
      });
    }
    const label = { y: height - 6, 'font-size': 12, style: 'fill:var(--muted)' };
    const day = t => new Date(t).toLocaleDateString([], { day: 'numeric', month: 'short' });
    add('text', { ...label, x: left }, day(first));
    if (first !== last) add('text', { ...label, x: right, 'text-anchor': 'end' }, day(last));
  }

  function render() {
    const latest = results[0] || {};
    get('down').textContent = number(latest.download_mbps, 1);
    get('up').textContent = number(latest.upload_mbps, 1);
    get('ping').textContent = number(latest.ping_ms, 1);
    renderTable();
    renderGraph();
  }

  function renderLive(state) {
    const fill = get('live-fill');
    if (state.running) {
      const phase = state.phase || 'connecting';
      const measuring = phase === 'download' || phase === 'upload';
      get('live').hidden = false;
      get('live-phase').textContent = SPEED_PHASES[phase] || 'Testing…';
      get('live-rate').textContent = measuring ? number(state.live_mbps, 1, ' Mbps') : '—';
      fill.style.background = phase === 'upload' ? SPEED_SERIES[1].colour : SPEED_SERIES[0].colour;
      fill.style.width = missing(state.progress) ? '100%' : `${Math.max(0, Math.min(1, state.progress)) * 100}%`;
      fill.style.animation = missing(state.progress) ? 'isp-pulse 1.4s ease-in-out infinite' : 'none';
      const seconds = state.started ? Math.max(0, Math.floor(state.now - when(state.started) / 1000)) : 0;
      get('live-time').textContent = `${seconds}s`;
      get('live-help').textContent = missing(state.ping_live_ms) ? '' : `Ping ${number(state.ping_live_ms, 1, ' ms')}`;
    } else if (wasRunning) {
      get('live').hidden = true;
    }
    wasRunning = !!state.running;
  }

  function describe(state, wait) {
    if (state.running) return 'The monitor is running a speed test. Other checks may slow down until it finishes.';
    if (state.error) return `The last test failed: ${state.error}`;
    if (wait) return `Test saved. You can run another in ${wait} seconds.`;
    return results.length ? `Last tested ${dateText(results[0].timestamp)}` : 'No speed tests yet';
  }

  async function load(url) {
    const response = await fetch(url, { cache: 'no-store', credentials: 'same-origin' });
    if (!response.ok) throw Error(`HTTP ${response.status}`);
    return response.json();
  }

  async function refresh() {
    try {
      let data = await load('/speed/api/live');
      const changed = !data.status.running && data.status.started !== loadedFor;
      if (changed) {
        data = await load('/speed/api');
        results = data.results;
        loadedFor = data.status.started;
      }
      const state = data.status;
      renderLive(state);
      const wait = Math.max(0, Number(state.cooldown_remaining) || 0);
      button.disabled = pending || !!state.running || wait > 0;
      button.textContent = state.running ? 'Testing…' : wait ? `Wait ${wait}s` : 'Run speed test';
      setStatus(describe(state, wait), !state.running && state.error);
      if (changed || !graph.childNodes.length) render();
      // The opening scene shows the same test.
      window.dispatchEvent(new CustomEvent('speed-test', {
        detail: {
          ...state,
          latest: results[0],
          button: button.textContent,
          disabled: button.disabled,
          note: status.textContent,
        },
      }));
    } catch (error) {
      setStatus(`Could not load speed tests: ${error.message}`, true);
    } finally {
      clearTimeout(timer);
      timer = setTimeout(refresh, wasRunning ? 500 : 3000);
    }
  }

  button.addEventListener('click', async () => {
    if (pending) return;
    pending = true;
    button.disabled = true;
    let failure = null;
    try {
      const response = await fetch('/speed/api/run', {
        method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      if (!response.ok) throw Error((await response.json()).error || `HTTP ${response.status}`);
    } catch (error) {
      failure = error;
    }
    pending = false;
    await refresh();
    if (failure) setStatus(`Could not start the test: ${failure.message}`, true);
  });
  range.addEventListener('change', renderGraph);
  window.addEventListener('resize', renderGraph);
  refresh();
}

startSpeedPanel();
