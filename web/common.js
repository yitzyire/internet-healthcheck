'use strict';

// Settings and helpers shared by the other scripts.

const PROBES = __PROBE_NAMES__;
const LABELS = {
  'gateway': 'Router', 'cloudflare-ip': 'Cloudflare', 'google-ip': 'Google',
  'cloudflare-dns': 'Cloudflare DNS', 'google-dns': 'Google DNS',
  'https-cloudflare': 'Cloudflare HTTPS', 'https-google': 'Google HTTPS',
  'tcp-cloudflare': 'Cloudflare TCP',
};
const GROUPS = [
  { id: 'ping', title: 'Ping' },
  { id: 'dns', title: 'DNS' },
  { id: 'web', title: 'Web' },
];
const TONES = {
  'POSSIBLE OUTAGE': 'bad', 'DNS DISRUPTION': 'bad', 'DEGRADED': 'warn', 'ISOLATED': 'waiting',
};
const STALE_SECONDS = 25;

// Reads or stores a preference; browsers can block storage, which must not break the page.
const saved = (key, value) => {
  try {
    return value === undefined ? localStorage.getItem(key) : localStorage.setItem(key, value);
  } catch {
    return null;
  }
};
const monitorNow = () => Date.now() / 1000 + clockOffset;
const $ = id => document.getElementById(id);
const selected = new Set(PROBES);
let hours = 1;
let step = 5;
let newest = 0;
let lastCycle = 0;
let clockOffset = 0; // Seconds the monitor's clock is ahead of this browser's.
let series = new Map();
let hover = null; // { group, ts }

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key === 'data') Object.assign(node.dataset, value);
    else if (key === 'style') node.style.cssText = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

function label(name) {
  const isp = name.match(/^isp-dns(6?)(-tcp)?-(\d+)$/);
  if (isp) return `ISP DNS ${isp[3]}${isp[1] ? ' IPv6' : ''}${isp[2] ? ' TCP' : ''}`;
  return LABELS[name] || name;
}

function groupOf(name) {
  if (name.includes('dns')) return 'dns';
  return /^(https|tcp)-/.test(name) ? 'web' : 'ping';
}

const members = Object.fromEntries(GROUPS.map(g => [g.id, PROBES.filter(n => groupOf(n) === g.id)]));

// Colour belongs to the probe, so hiding others never repaints it. Past eight, lines are dashed.
function look(name) {
  const index = members[groupOf(name)].indexOf(name);
  return { variable: `--series-${index % 8 + 1}`, dashed: index >= 8 };
}

const time = ts => new Date(ts * 1000).toLocaleString();
const clock = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
const ms = value => value === null || value === undefined ? '—' : `${Number(value).toFixed(1)} ms`;

function age(ts) {
  const seconds = Math.max(0, Math.floor(monitorNow() - ts));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  return `${Math.floor(seconds / 3600)}h ago`;
}

function setText(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}
