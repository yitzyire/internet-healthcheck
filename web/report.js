'use strict';

// Diagnostic reports.

async function prepareReport({ ts, name = '', before = 90, after = 60 }) {
  $('reportPanel').hidden = false;
  $('reportText').value = '';
  $('copyStatus').textContent = 'Preparing…';
  try {
    const query = new URLSearchParams({ ts, before, after });
    if (name) query.set('name', name);
    const response = await fetch(`/api/report?${query}`, { cache: 'no-store' });
    if (response.status === 404) throw Error('no data was recorded at that time');
    if (!response.ok) throw Error(`HTTP ${response.status}`);
    $('reportText').value = await response.text();
    $('copyStatus').textContent = '';
  } catch (error) {
    $('copyStatus').textContent = `Could not create the report: ${error.message}`;
  }
  $('reportPanel').scrollIntoView({ block: 'nearest' });
}

async function copyReport() {
  const text = $('reportText');
  try {
    if (navigator.clipboard && isSecureContext) await navigator.clipboard.writeText(text.value);
    else {
      text.select();
      if (!document.execCommand('copy')) throw Error('blocked');
    }
    $('copyStatus').textContent = 'Copied';
  } catch {
    text.focus();
    text.select();
    $('copyStatus').textContent = 'Press Ctrl+C to copy the selected text';
  }
}
