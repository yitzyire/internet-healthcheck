'use strict';

// The opening scene: a ray-traced black hole that reacts to the live checks and speed test.

const VERTEX = 'attribute vec2 p; void main() { gl_Position = vec4(p, 0., 1.); }';
const FRAGMENT = `
precision highp float;
uniform vec2 uRes, uLook;
uniform vec3 uTint, uDeep;
uniform float uPhase, uReveal, uPulse, uScale;

float hash(vec3 p) {
  p = fract(p * .3183099 + .1); p *= 17.;
  return fract(p.x * p.y * p.z * (p.x + p.y + p.z));
}
float noise(vec3 p) {
  vec3 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
  return mix(
    mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x),
        mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
    mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x),
        mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z);
}
float gas(float a, float r, float seed) {
  vec3 q = vec3(cos(a) * 1.7, sin(a) * 1.7, r * 2.3 + seed);
  return noise(q) * .5 + noise(q * 2.3) * .3 + noise(q * 5.1) * .2;
}
// The glowing disc. Inner gas orbits faster, so two staggered copies are blended to stop it winding up.
vec4 disc(vec3 p, vec3 dir) {
  float r = length(p.xz);
  if (r < 2.5 || r > 11.5) return vec4(0.);
  float a = atan(p.z, p.x), speed = 2.6 / pow(r, 1.5), period = 14.;
  float t1 = fract(uPhase / period), t2 = fract(uPhase / period + .5);
  float g = mix(gas(a - speed * t1 * period, r, 0.), gas(a - speed * t2 * period, r, 9.), abs(2. * t1 - 1.));
  float body = smoothstep(2.5, 3.3, r) * (1. - smoothstep(4.5, 11.5, r));
  float density = body * (.12 + pow(g, 2.4) * 4.2);
  density *= smoothstep(0., 1.2, mix(2.3, 13., uReveal) - r);
  float towards = dot(normalize(vec3(-p.z, 0., p.x)), -dir);
  float heat = smoothstep(8.5, 2.7, r);
  vec3 colour = mix(uDeep, uTint, smoothstep(0., .6, heat));
  colour = mix(colour, vec3(1.), pow(heat, 3.) * .75);
  float ripple = exp(-pow((r - uPulse) * 1.3, 2.)) * 3.2;
  return vec4(colour * density * (pow(1. + .5 * towards, 3.) + ripple) * 1.7, clamp(density, 0., 1.));
}
float stars(vec3 d) {
  vec3 q = d * 140.; float h = hash(floor(q));
  return step(.9965, h) * smoothstep(.45, 0., length(fract(q) - .5)) * (h - .9965) * 420.;
}
void main() {
  vec2 uv = (gl_FragCoord.xy - .5 * uRes) / uRes.y;
  uv.y -= .05; uv /= uScale;
  uv = mat2(.991, .131, -.131, .991) * uv;
  float e = .15 + uLook.y, z = uLook.x;
  vec3 p = 15. * vec3(cos(e) * sin(z), sin(e), -cos(e) * cos(z));
  vec3 fwd = normalize(-p), side = normalize(cross(vec3(0,1,0), fwd)), up = cross(fwd, side);
  vec3 v = normalize(uv.x * side + uv.y * up + .74 * fwd);
  vec3 h = cross(p, v); float h2 = dot(h, h);
  vec3 colour = vec3(0.); float cover = 0., haze = 0.; bool caught = false;
  for (int i = 0; i < 120; i++) {
    float r = length(p);
    if (r < 1.02) { caught = true; break; }
    if (r > 16. && dot(p, v) > 0.) break;
    float dt = clamp(r * .085, .06, .7);
    v += -1.5 * h2 * p / pow(r, 5.) * dt;   // Light bends around the hole.
    vec3 n = p + v * dt;
    if (p.y * n.y < 0.) {
      vec4 c = disc(mix(p, n, p.y / (p.y - n.y)), normalize(v));
      colour += (1. - cover) * c.rgb; cover += (1. - cover) * c.a;
      if (cover > .985) break;
    }
    haze += dt * exp(-abs(n.y) * 1.7) * smoothstep(12., 3., r) * smoothstep(1.6, 3., r);
    p = n;
  }
  if (!caught) {
    vec3 d = normalize(v);
    float cloud = pow(noise(d * 3.) * .6 + noise(d * 7.) * .4, 3.);
    colour += (1. - cover) * (vec3(stars(d)) + uDeep * cloud * .16);
  }
  colour += mix(uDeep, uTint, .5) * haze * .035 * uReveal;
  colour = 1. - exp(-colour * 1.35);
  colour += (hash(vec3(gl_FragCoord.xy, uPhase)) - .5) / 128.;  // Hides colour banding.
  gl_FragColor = vec4(colour, 1.);
}`;

const SCENE_TONES = {
  good: { tint: [0.36, 0.74, 1.0], deep: [0.13, 0.16, 0.85] },
  bad: { tint: [1.0, 0.2, 0.16], deep: [0.62, 0.0, 0.12] },
  unknown: { tint: [0.45, 0.52, 0.62], deep: [0.14, 0.17, 0.24] },
};

const scene = (() => {
  const hero = $('hero'), space = $('space'), beams = $('beams'), pen = beams.getContext('2d');
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const state = {
    phase: 40, reveal: 0, pulse: 99, spin: 1, wantedSpin: 1,
    tint: [...SCENE_TONES.unknown.tint], deep: [...SCENE_TONES.unknown.deep], tone: 'unknown',
    look: [0, 0], wantedLook: [0, 0], quality: 0.85, times: [], before: null, settled: false, last: 0,
    paused: still || saved('motion') === 'off', visible: true, frame: 0,
  };
  let shots = [], motes = [];
  const flow = { phase: null, mbps: 0, owed: 0, ping: 0 };

  const gl = space.getContext('webgl', { antialias: false, alpha: false, powerPreference: 'high-performance' });
  const uniforms = {};
  function setup() {
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return false;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const at = gl.getAttribLocation(program, 'p');
    gl.enableVertexAttribArray(at);
    gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    for (const name of ['uRes', 'uLook', 'uTint', 'uDeep', 'uPhase', 'uReveal', 'uPulse', 'uScale']) {
      uniforms[name] = gl.getUniformLocation(program, name);
    }
    return true;
  }
  let ready = !!gl && setup();
  hero.classList.toggle('no-gl', !ready);
  space.addEventListener('webglcontextlost', event => {
    event.preventDefault();
    ready = false;
    hero.classList.add('no-gl');
  });
  space.addEventListener('webglcontextrestored', () => {
    ready = setup();
    hero.classList.toggle('no-gl', !ready);
    wake();
  });

  // The disc is wide, so shrink it on narrow screens.
  const fit = () => 1.25 * Math.min(1, Math.max(0.42, hero.clientWidth / hero.clientHeight / 1.75));

  function resize() {
    const { clientWidth: w, clientHeight: h } = hero;
    // Rendering is capped, then stretched: the scene is soft, and it keeps weaker graphics chips smooth.
    const size = Math.min(1, 1600 / w) * state.quality;
    space.width = Math.max(1, Math.round(w * size));
    space.height = Math.max(1, Math.round(h * size));
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    beams.width = Math.round(w * ratio);
    beams.height = Math.round(h * ratio);
    pen.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  function drawSpace() {
    if (!ready) return;
    gl.viewport(0, 0, space.width, space.height);
    gl.uniform2f(uniforms.uRes, space.width, space.height);
    gl.uniform2f(uniforms.uLook, ...state.look);
    gl.uniform3f(uniforms.uTint, ...state.tint);
    gl.uniform3f(uniforms.uDeep, ...state.deep);
    gl.uniform1f(uniforms.uPhase, state.phase);
    gl.uniform1f(uniforms.uReveal, state.reveal);
    gl.uniform1f(uniforms.uPulse, state.pulse);
    gl.uniform1f(uniforms.uScale, fit());
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  const hole = () => ({
    centre: [hero.clientWidth / 2, hero.clientHeight * 0.45],
    reach: hero.clientHeight * 0.15 * fit(),
  });
  // The checks sit beside the scene on large screens, and are listed below it on small ones.
  const checksBeside = () => getComputedStyle($('checks')).position === 'absolute';

  // Loose sparks, thrown out of the hole or off a check that was hit.
  function burst(x, y, radius, count, speed, rgb) {
    for (let i = 0; i < count; i++) {
      const angle = Math.random() * Math.PI * 2, push = speed * (0.25 + Math.random() ** 2);
      motes.push({
        x: x + Math.cos(angle) * radius,
        y: y + Math.sin(angle) * radius,
        vx: Math.cos(angle) * push,
        vy: Math.sin(angle) * push * 0.75,
        age: 0,
        life: 0.5 + Math.random() * 0.9,
        width: 0.8 + Math.random() * 1.8,
        rgb,
      });
    }
  }

  // Speed-test data. The number of streaks follows the measured speed.
  // Downloads leave the hole and uploads fall in.
  function stream(dt) {
    if (flow.phase === 'connecting' || flow.phase === 'ping') {
      flow.ping += dt;
      if (flow.ping > 0.8) { flow.ping = 0; state.pulse = 2.5; }
    }
    if (flow.phase !== 'download' && flow.phase !== 'upload') return;
    flow.owed += dt * (flow.mbps > 0 ? 50 + 520 * Math.sqrt(Math.min(1, flow.mbps / 1000)) : 0);
    if (flow.owed < 1) return;
    const down = flow.phase === 'download', beside = checksBeside();
    const colours = down ? ['225,245,255', '80,185,255'] : ['255,240,220', '255,145,70'];
    const { centre, reach } = hole(), frame = hero.getBoundingClientRect();
    const box = $(down ? 'speedDown' : 'speedUp').lastElementChild.getBoundingClientRect();
    const scatter = () => Math.random() + Math.random() - 1;
    const orbit = (angle, r) => [
      centre[0] + Math.cos(angle) * reach * r,
      centre[1] + Math.sin(angle) * reach * r * 0.34,
    ];
    for (; flow.owed >= 1; flow.owed--) {
      // Join the disc's own rotation, then peel off through one shared channel.
      const angle = Math.random() * Math.PI * 2, r = 1.5 + Math.random() * 1.5;
      const end = [
        (beside ? box.right + 6 : box.left + Math.random() * box.width) - frame.left,
        box.top - frame.top + box.height * Math.random(),
      ];
      const from = orbit(angle, r), bend = orbit(angle - 1.3, r * 1.5);
      const over = beside
        ? [end[0] + (centre[0] - end[0]) * 0.5, end[1] + reach * (0.15 + scatter() * 0.35)]
        : [end[0] + (centre[0] - end[0]) * 0.2 + scatter() * reach * 0.4, hero.clientHeight * 0.72];
      motes.push({
        curve: down ? [from, bend, over, end] : [end, over, bend, from],
        age: 0,
        life: 1.1 + Math.random() * 0.7,
        rgb: colours[Math.random() < 0.25 ? 0 : 1],
        width: 0.7 + Math.random() ** 2 * 2.4,
      });
    }
  }
  const along = ([a, b, c, d], t) => {
    const u = 1 - t;
    return [0, 1].map(i => u * u * u * a[i] + 3 * u * u * t * b[i] + 3 * u * t * t * c[i] + t * t * t * d[i]);
  };

  function drawMotes(dt) {
    motes = motes.filter(mote => (mote.age += dt) < mote.life);
    if (motes.length > 1500) motes.splice(0, motes.length - 1500);
    for (const mote of motes) {
      const t = mote.age / mote.life;
      pen.lineWidth = mote.width;
      if (mote.curve) {
        // A tail that follows the curve and fades out behind the head.
        const head = t ** 1.4, tail = 0.035 + 0.02 * mote.width;
        const alpha = Math.min(1, t * 5, (1 - t) * 30);
        let to = along(mote.curve, head);
        for (let i = 0; i < 5; i++) {
          const from = along(mote.curve, Math.max(0, head - (i + 1) * tail));
          pen.strokeStyle = `rgba(${mote.rgb},${alpha * (1 - i / 5) ** 2 * 0.8})`;
          pen.beginPath(); pen.moveTo(...from); pen.lineTo(...to); pen.stroke();
          to = from;
        }
        continue;
      }
      const drag = Math.exp(-dt * 1.6);
      mote.vx *= drag; mote.vy *= drag; mote.x += mote.vx * dt; mote.y += mote.vy * dt;
      pen.strokeStyle = `rgba(${mote.rgb},${(1 - t) ** 1.5})`;
      pen.beginPath();
      pen.moveTo(mote.x - mote.vx * 0.045, mote.y - mote.vy * 0.045);
      pen.lineTo(mote.x, mote.y);
      pen.stroke();
    }
  }

  // A curve from the edge of the hole to a check's row.
  function route(name, index, count) {
    const row = document.querySelector(`[data-check="${CSS.escape(name)}"]`);
    if (!row) return null;
    const box = row.getBoundingClientRect(), frame = hero.getBoundingClientRect();
    const right = box.left - frame.left > frame.width / 2;
    const end = checksBeside()
      ? [(right ? box.left - 10 : box.right + 10) - frame.left, box.top - frame.top + box.height / 2]
      : [frame.width * (index + 0.5) / count, frame.height + 12]; // Out through the bottom.
    const { centre, reach } = hole();
    const angle = Math.atan2(end[1] - centre[1], end[0] - centre[0]);
    const start = [centre[0] + Math.cos(angle) * reach, centre[1] + Math.sin(angle) * reach];
    return { start, bend: [start[0] + (end[0] - start[0]) * 0.55, end[1]], end, row };
  }
  const point = ({ start, bend, end }, t) => [0, 1].map(i =>
    (1 - t) ** 2 * start[i] + 2 * (1 - t) * t * bend[i] + t * t * end[i]);

  function drawBeams(now, dt) {
    pen.clearRect(0, 0, hero.clientWidth, hero.clientHeight);
    shots = shots.filter(shot => now < shot.begin + shot.travel + 500);
    pen.globalCompositeOperation = 'lighter';
    pen.lineCap = 'round';
    stream(dt);
    drawMotes(dt);
    pen.lineCap = 'butt'; // Round ends would overlap and look dotted.
    for (const shot of shots) {
      const { path, begin, travel, ok } = shot;
      const t = (now - begin) / travel;
      if (t < 0) continue;
      const rgb = ok ? '150,220,255' : '255,80,80', limit = ok ? 1 : 0.62; // A failed check never arrives.
      const head = Math.min(limit, t), fade = Math.max(0, 1 - Math.max(0, t - limit) * travel / 500);
      for (let i = 0; i < 26; i++) {
        const from = Math.max(0, head - (i + 1) * 0.021), to = Math.max(0, head - i * 0.021);
        if (to <= 0) break;
        pen.strokeStyle = `rgba(${rgb},${(1 - i / 26) ** 2 * fade})`;
        pen.lineWidth = 5 * (1 - i / 30);
        pen.beginPath(); pen.moveTo(...point(path, from)); pen.lineTo(...point(path, to)); pen.stroke();
      }
      const [x, y] = point(path, head), size = ok ? 26 : 26 + Math.max(0, t - limit) * 60;
      const glow = pen.createRadialGradient(x, y, 0, x, y, size);
      glow.addColorStop(0, `rgba(${rgb},${0.9 * fade})`);
      glow.addColorStop(1, `rgba(${rgb},0)`);
      pen.fillStyle = glow;
      pen.fillRect(x - size, y - size, size * 2, size * 2);
      if (t >= limit && !shot.landed) {
        shot.landed = true;
        burst(x, y, 0, ok ? 14 : 34, ok ? 230 : 380, rgb);
        path.row.classList.add('hit');
        setTimeout(() => path.row.classList.remove('hit'), 700);
      }
    }
  }

  // Lower the resolution on a slow device, but only keep it lower if that makes it faster.
  function adapt(dt) {
    if (state.settled || !dt) return;
    state.times.push(dt);
    if (state.times.length < 30) return;
    const typical = state.times.sort((a, b) => a - b)[15];
    state.times = [];
    if (state.before && typical > state.before.typical * 0.85) {
      state.quality = state.before.quality;
      state.settled = true;
    } else if (typical > 0.04 && state.quality > 0.35) {
      state.before = { typical, quality: state.quality };
      state.quality *= 0.7;
    } else {
      state.settled = true;
      return;
    }
    resize();
  }

  function tick(now) {
    state.frame = 0;
    // About 60 frames a second is plenty, even on faster screens.
    if (!state.paused && state.last && now - state.last < 14) {
      state.frame = requestAnimationFrame(tick);
      return;
    }
    const running = state.visible && !document.hidden;
    if (!running) { state.last = 0; return; }
    const dt = state.last ? Math.min(0.1, (now - state.last) / 1000) : 0;
    adapt(dt);
    state.last = now;
    const ease = 1 - Math.exp(-dt * 2.5), wanted = SCENE_TONES[state.tone];
    for (let i = 0; i < 3; i++) {
      state.tint[i] += (wanted.tint[i] - state.tint[i]) * ease;
      state.deep[i] += (wanted.deep[i] - state.deep[i]) * ease;
    }
    for (let i = 0; i < 2; i++) state.look[i] += (state.wantedLook[i] - state.look[i]) * ease;
    state.spin += (state.wantedSpin - state.spin) * ease;
    state.phase += dt * state.spin;
    state.reveal = Math.min(1, state.reveal + dt / 2.6);
    state.pulse += dt * 7;
    drawSpace();
    drawBeams(now, dt);
    if (!state.paused) state.frame = requestAnimationFrame(tick);
  }

  function wake() {
    if (state.paused) {
      const { tint, deep } = SCENE_TONES[state.tone];
      Object.assign(state, { tint: [...tint], deep: [...deep], reveal: 1, pulse: 99, last: 0 });
      drawSpace();
      pen.clearRect(0, 0, hero.clientWidth, hero.clientHeight);
    } else if (!state.frame) state.frame = requestAnimationFrame(tick);
  }

  new IntersectionObserver(([entry]) => { state.visible = entry.isIntersecting; wake(); }).observe(hero);
  document.addEventListener('visibilitychange', wake);
  window.addEventListener('resize', () => { resize(); wake(); });
  hero.addEventListener('pointermove', event => {
    state.wantedLook = [(event.clientX / innerWidth - 0.5) * 0.5, (event.clientY / innerHeight - 0.5) * 0.16];
  });
  resize();
  wake();

  return {
    get paused() { return state.paused; },
    pause(value) { state.paused = value; shots = []; motes = []; state.last = 0; wake(); },
    tone(name) { if (state.tone !== name) { state.tone = name; wake(); } },
    // The disc spins faster as more data moves.
    flow(phase, mbps) {
      flow.phase = phase; flow.mbps = mbps || 0;
      state.wantedSpin = phase ? 2 + 4 * Math.min(1, flow.mbps / 1000) : 1;
    },
    // Slowed down so differences of a few milliseconds are visible.
    pulse(rows) {
      // Skip it unless frames are being drawn, or the sparks would pile up.
      if (state.paused || performance.now() - state.last > 1000) return;
      state.pulse = 2.5;
      const begin = performance.now() + 120, { centre, reach } = hole();
      const colour = rows.every(row => row.ok) ? '150,215,255' : '255,120,110';
      burst(...centre, reach, 150, hero.clientHeight * 1.1, colour);
      shots = rows.map(({ name, ok, ms }, i) => ({
        path: route(name, i, rows.length), ok, begin, travel: 350 + Math.min(1800, (ms || 60) * 14),
      })).filter(shot => shot.path);
    },
  };
})();
