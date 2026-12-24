'use strict';

// Response-time charts.

const swatch = document.body.appendChild(el('i', { hidden: '' }));
function colour(variable) {
  swatch.style.color = `var(${variable})`;
  return getComputedStyle(swatch).color;
}

function key(name) {
  const { variable, dashed } = look(name);
  return el('i', { class: dashed ? 'key dashed' : 'key', style: `border-color:var(${variable})` });
}

function buildCharts() {
  $('charts').replaceChildren(...GROUPS.filter(g => members[g.id].length).map(group => {
    const canvas = el('canvas', {
      id: `plot-${group.id}`, tabindex: '0', role: 'img',
      'aria-label': `${group.title} response times. Use the left and right arrow keys to read values.`,
    });
    const show = ts => { hover = ts === null ? null : { group: group.id, ts }; requestAnimationFrame(draw); };
    canvas.addEventListener('pointermove', event => {
      const { left, width } = canvas.getBoundingClientRect();
      show(nearest(group.id, axis(width).time(event.clientX - left)));
    });
    canvas.addEventListener('pointerleave', () => show(null));
    canvas.addEventListener('blur', () => show(null));
    canvas.addEventListener('keydown', event => {
      const move = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!move) return;
      event.preventDefault();
      const times = timesIn(group.id);
      const at = hover ? times.indexOf(hover.ts) : times.length;
      if (times.length) show(times[Math.max(0, Math.min(times.length - 1, at + move))]);
    });
    return el('div', { class: 'chart' },
      el('h3', {}, group.title), canvas,
      el('div', { class: 'legend', role: 'group', 'aria-label': `${group.title} checks to show` },
        ...members[group.id].map(name =>
          el('button', { type: 'button', data: { probe: name }, 'aria-pressed': 'true' }, key(name), label(name)))),
      el('div', { class: 'tip', id: `tip-${group.id}`, hidden: '' }));
  }));
}

const PLOT = { left: 44, right: 10, top: 8, bottom: 22, height: 170 };

const rangeEnd = () => Math.max(monitorNow(), newest);

function axis(width) {
  const to = rangeEnd(), from = to - hours * 3600, span = width - PLOT.left - PLOT.right;
  return {
    from, to,
    x: ts => PLOT.left + (ts - from) / (to - from) * span,
    time: x => from + (x - PLOT.left) / span * (to - from),
  };
}

const shown = group => members[group].filter(name => selected.has(name));

function timesIn(group) {
  const from = rangeEnd() - hours * 3600;
  const all = new Set(shown(group).flatMap(name => (series.get(name) || []).map(p => p.ts)));
  return [...all].filter(ts => ts >= from).sort((a, b) => a - b);
}

function nearest(group, wanted) {
  let best = null;
  for (const ts of timesIn(group)) if (best === null || Math.abs(ts - wanted) < Math.abs(best - wanted)) best = ts;
  return best;
}

function niceStep(max) {
  const rough = max / 4, power = 10 ** Math.floor(Math.log10(rough));
  return [1, 2, 5, 10].map(n => n * power).find(n => n >= rough);
}

function drawChart(group) {
  const canvas = $(`plot-${group}`), width = canvas.getBoundingClientRect().width;
  const ratio = window.devicePixelRatio || 1, { height } = PLOT;
  canvas.width = Math.max(1, Math.round(width * ratio));
  canvas.height = Math.round(height * ratio);
  const c = canvas.getContext('2d');
  c.scale(ratio, ratio);
  c.font = '12px system-ui';

  const { x, from } = axis(width);
  const lines = shown(group).map(name => [name, (series.get(name) || []).filter(p => p.ts >= from)]);
  const top = Math.max(5, ...lines.flatMap(([, points]) => points.filter(p => p.ok && p.ms !== null).map(p => p.ms)));
  const tick = niceStep(top), max = Math.ceil(top / tick) * tick, base = height - PLOT.bottom;
  const y = value => base - value / max * (base - PLOT.top);

  const [grid, line, ink, bad] = ['--line', '--axis', '--muted', '--bad'].map(colour);
  c.lineWidth = 1;
  for (let value = 0; value <= max + tick / 2; value += tick) {
    c.strokeStyle = value ? grid : line;
    c.beginPath(); c.moveTo(PLOT.left, y(value)); c.lineTo(width - PLOT.right, y(value)); c.stroke();
    c.fillStyle = ink; c.textAlign = 'right';
    c.fillText(String(Number(value.toPrecision(3))), PLOT.left - 8, y(value) + 4);
  }
  c.textAlign = 'left'; c.fillText(clock(from), PLOT.left, height - 4);
  c.textAlign = 'center'; c.fillText(clock(from + hours * 1800), (PLOT.left + width - PLOT.right) / 2, height - 4);
  c.textAlign = 'right'; c.fillText('Now', width - PLOT.right, height - 4);

  if (!lines.length) {
    c.textAlign = 'center';
    c.fillText('All lines are hidden. Choose a check below to show it.', width / 2, height / 2);
  }

  c.lineCap = c.lineJoin = 'round';
  for (const [name, points] of lines) {
    const { variable, dashed } = look(name);
    c.strokeStyle = colour(variable); c.lineWidth = 1.75;
    c.setLineDash(dashed ? [5, 4] : []);
    c.beginPath();
    let previous = null;
    for (const point of points) {
      if (!point.ok || point.ms === null) { previous = null; continue; }
      const px = x(point.ts), py = y(point.ms);
      if (previous === null || point.ts - previous > Math.max(20, step * 2.5)) {
        c.moveTo(px, py); c.lineTo(px + 0.1, py); // A lone reading still shows as a dot.
      } else c.lineTo(px, py);
      previous = point.ts;
    }
    c.stroke();
  }
  c.setLineDash([]);
  c.fillStyle = bad;
  const failures = new Set(lines.flatMap(([, points]) => points.filter(p => !p.ok).map(p => p.ts)));
  for (const ts of failures) c.fillRect(x(ts) - 1, base - 7, 2, 7);

  const tip = $(`tip-${group}`);
  if (hover && hover.ts >= from) {
    c.strokeStyle = ink; c.lineWidth = 1;
    c.beginPath(); c.moveTo(x(hover.ts), PLOT.top); c.lineTo(x(hover.ts), base); c.stroke();
  }
  tip.hidden = !(hover && hover.group === group && hover.ts >= from && lines.length);
  if (tip.hidden) return;
  tip.replaceChildren(el('div', { class: 'muted' }, time(hover.ts)), ...lines.map(([name, points]) => {
    const point = points.find(p => p.ts === hover.ts);
    return el('div', {}, key(name), label(name), el('b', {}, !point ? '—' : point.ok ? ms(point.ms) : 'Failed'));
  }));
  tip.style.left = '0'; // Measure at full width, not squeezed against the edge.
  const px = x(hover.ts), room = tip.offsetWidth + 14;
  tip.style.left = `${Math.max(0, px + room > width ? px - room : px + 14)}px`;
}

function draw() {
  for (const group of GROUPS) if (members[group.id].length) drawChart(group.id);
}

function updateSelection() {
  for (const button of document.querySelectorAll('[data-probe]')) {
    button.setAttribute('aria-pressed', String(selected.has(button.dataset.probe)));
  }
  draw();
}

function renderCharts(data) {
  step = data.step;
  series = new Map(PROBES.map(name => [name, []]));
  newest = 0;
  for (const point of data.history) {
    series.get(point.name)?.push(point);
    newest = Math.max(newest, point.ts);
  }
  draw();
}
