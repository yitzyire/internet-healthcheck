'use strict';

// Incident, statistics and failure tables.

function fillTable(id, rows, columns, empty) {
  if (!rows.length) rows = [el('tr', {}, el('td', { colspan: columns, class: 'muted' }, empty))];
  $(id).replaceChildren(...rows);
}

const cells = values => el('tr', {}, ...values.map(value => el('td', {}, value)));
const reportButton = data => el('button', { type: 'button', class: 'link', data }, 'Report');

// 'POSSIBLE OUTAGE' becomes 'Possible outage'.
const incidentLabel = text => (text[0] + text.slice(1).toLowerCase()).replace(/^Dns/, 'DNS');

function renderIncidents(data) {
  fillTable('incidents', data.incidents.map(i => cells([
    time(i.start_ts), time(i.last_ts),
    el('span', { class: `tag ${TONES[i.classification] || 'waiting'}` }, incidentLabel(i.classification)),
    String(i.cycles), i.names.map(label).join(', '),
    reportButton({ ts: i.start_ts, before: 90, after: 300 }),
  ])), 6, 'No failures in this period.');
}

function renderAnalytics(data) {
  fillTable('analytics', data.analytics.map(a => cells([
    label(a.name), `${a.success} of ${a.total}`, String(a.failures), ms(a.p50), ms(a.p95),
    a.mean_loss === null ? '—' : `${a.mean_loss.toFixed(2)}%`, a.rcodes || '—',
  ])), 7, 'No data in this period.');
}

function renderFailures(data) {
  const count = data.failures.length;
  setText('failureCount', count >= 100 ? '(latest 100)' : `(${count})`);
  fillTable('failures', data.failures.map(f => cells([
    time(f.ts), label(f.name), f.target, reportButton({ ts: f.ts, name: f.name }),
  ])), 4, 'No failures in this period.');
}
