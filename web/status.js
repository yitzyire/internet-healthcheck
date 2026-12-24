'use strict';

// Live checks and the overall status.

function checkState(row) {
  if (!row || monitorNow() - row.ts > STALE_SECONDS) return 'unknown';
  return row.ok ? 'good' : 'bad';
}

function showVerdict(tone, text) {
  $('hero').classList.remove('good', 'bad', 'unknown');
  $('hero').classList.add(tone);
  setText('verdictText', text);
  scene.tone(tone);
}

function checkRow(name, row) {
  const state = checkState(row);
  const value = { good: ms(row?.ms), bad: 'Failed', unknown: row ? 'Stale' : 'No data' }[state];
  const target = [row?.target, state !== 'good' && row && age(row.ts)].filter(Boolean).join(', ');
  const title = row ? `Last checked ${time(row.ts)}` : '';
  return el('div', { class: `check ${state}`, data: { check: name }, title },
    el('span', { class: 'mark', 'aria-hidden': 'true' }, { good: '✓', bad: '✕', unknown: '?' }[state]),
    el('span', {}, label(name)),
    el('span', { class: 'value' }, value),
    el('span', { class: 'target muted small' }, target));
}

function renderChecks(data) {
  const latest = Object.fromEntries(data.latest.map(row => [row.name, row]));
  for (const [id, side] of [['checksLeft', ['ping', 'web']], ['checksRight', ['dns']]]) {
    $(id).replaceChildren(...GROUPS.filter(g => side.includes(g.id) && members[g.id].length).map(group =>
      el('div', {}, el('h2', {}, group.title), ...members[group.id].map(name => checkRow(name, latest[name])))));
  }

  const total = PROBES.length;
  const named = state => PROBES.filter(name => checkState(latest[name]) === state).map(label);
  const failed = named('bad'), silent = named('unknown');
  const list = names => names.length <= 3 ? `: ${names.join(', ')}` : '';
  if (failed.length) {
    showVerdict('bad', `${failed.length} of ${total} checks failing${list(failed)}`);
  } else if (silent.length) {
    showVerdict('unknown', silent.length === total ? 'No recent data. The monitor may have stopped.'
        : `${silent.length} of ${total} checks not reporting${list(silent)}. A tool may be missing.`);
  } else showVerdict('good', `All ${total} checks passing`);
}

function renderStats(data) {
  const byName = Object.fromEntries(data.analytics.map(row => [row.name, row]));
  const losses = ['cloudflare-ip', 'google-ip'].map(n => byName[n]?.mean_loss).filter(v => v != null);
  const outages = data.incidents.filter(i => i.classification === 'POSSIBLE OUTAGE').length;
  setText('statIncidents', data.incidents.length >= 80 ? '80+' : String(data.incidents.length));
  setText('statIncidentsNote', outages ? `${outages} possible outage${outages > 1 ? 's' : ''}` : 'no possible outages');
  setText('statLoss', losses.length ? `${(losses.reduce((a, b) => a + b, 0) / losses.length).toFixed(2)}%` : '—');
  setText('statPing', ms(byName['cloudflare-ip']?.p50));
}
