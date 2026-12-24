'use strict';

// Loads the data and connects the controls. Must be the last script.

function unreachable(error) {
  $('status').textContent = `Connection problem: ${error.message}`;
  showVerdict('unknown', 'Can’t reach the monitor. The details below may be out of date.');
}

async function getJSON(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw Error(`HTTP ${response.status}`);
  const data = await response.json();
  clockOffset = data.now - Date.now() / 1000;
  return data;
}

// The latest result of each check, every cycle.
async function refreshLive() {
  try {
    const data = await getJSON('/api/live');
    renderChecks(data);
    $('status').textContent = `Updated ${new Date().toLocaleTimeString()}`;
    const cycle = Math.max(0, ...data.latest.map(row => row.ts));
    if (cycle > lastCycle) scene.pulse(data.latest.filter(row => row.ts === cycle));
    lastCycle = cycle;
  } catch (error) {
    unreachable(error);
  }
}

// Charts and tables, which are heavier.
async function refresh() {
  const wanted = hours;
  try {
    const data = await getJSON(`/api/data?hours=${wanted}`);
    if (wanted !== hours) return; // The range changed while this was loading.
    // One broken panel must not blank the others.
    for (const render of [renderStats, renderCharts, renderIncidents, renderAnalytics, renderFailures]) {
      try { render(data); } catch (error) { console.error(error); }
    }
    $('historyStatus').textContent = '';
  } catch (error) {
    if (wanted === hours) $('historyStatus').textContent = `Could not load history: ${error.message}`;
  }
}

buildCharts();
const now = new Date();
$('eventTime').value = new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 19);

function labelMotion() { $('motion').textContent = scene.paused ? 'Play motion' : 'Pause motion'; }
$('motion').addEventListener('click', () => {
  scene.pause(!scene.paused);
  saved('motion', scene.paused ? 'off' : 'on');
  labelMotion();
});
labelMotion();
$('range').addEventListener('click', event => {
  const button = event.target.closest('[data-hours]');
  if (!button) return;
  hours = Number(button.dataset.hours);
  for (const other of $('range').children) other.setAttribute('aria-pressed', String(other === button));
  $('historyStatus').textContent = 'Loading…';
  refresh();
});
$('charts').addEventListener('click', event => {
  const name = event.target.closest('[data-probe]')?.dataset.probe;
  if (!name) return;
  if (!selected.delete(name)) selected.add(name);
  updateSelection();
});
$('showAllProbes').addEventListener('click', () => { PROBES.forEach(n => selected.add(n)); updateSelection(); });
$('hideAllProbes').addEventListener('click', () => { selected.clear(); updateSelection(); });
for (const id of ['incidents', 'failures']) {
  $(id).addEventListener('click', event => {
    const button = event.target.closest('button[data-ts]');
    if (button) prepareReport({ ...button.dataset });
  });
}
$('investigate').addEventListener('click', () => {
  const when = new Date($('eventTime').value).getTime();
  if (Number.isNaN(when)) { $('eventTime').focus(); return; }
  const [before, after] = $('window').value.split(',');
  prepareReport({ ts: Math.floor(when / 1000), before, after });
});
$('copyReport').addEventListener('click', copyReport);
window.addEventListener('resize', draw);
refreshLive();
refresh();
setInterval(refreshLive, 5000);
setInterval(refresh, 30000);
