'use strict';

const services = {
  web: ['Web director', 'Serves the programme pages'],
  metadata: ['Metadata', 'Updates platform titles and descriptions'],
  streamer: ['Streamer', 'Publishes landscape and portrait video'],
};
const actionNames = { start: 'Start', stop: 'Stop', restart: 'Restart', update: 'Update', reload: 'Reload pages', preview: 'Record preview', quality: 'Save quality' };
const serviceList = document.querySelector('#services');
const qualityForm = document.querySelector('#quality-form');
const previewForm = document.querySelector('#preview-form');
const menu = document.querySelector('#stack-actions');
const feedback = document.querySelector('#feedback');
const connection = document.querySelector('#connection');
const summary = document.querySelector('#summary');
const activity = document.querySelector('#activity');
const rows = {};
const maintenancePanel = document.querySelector('#maintenance-panel');
const releaseSelect = document.querySelector('#analysis-release');
let maintenanceJob = null;
let postingMaintenance = false;
let job = null;
let connected = false;
let posting = false;
let dirtyQuality = false;
let submittedQuality = null;
let pollGeneration = 0;
let timer;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

for (const [key, [name, description]] of Object.entries(services)) {
  const item = element('li', '', 'service');
  const identity = element('div');
  identity.append(element('h3', name), element('p', description));
  const health = element('div');
  const state = element('span', 'Checking…', 'status');
  const detail = element('span', '', 'status-detail');
  health.append(state, detail);
  rows[key] = { state, detail };
  const actions = element('div', '', 'actions');
  for (const action of ['start', 'stop', 'restart', 'update']) {
    const button = element('button', actionNames[action]);
    button.type = 'button';
    button.dataset.action = action;
    button.dataset.service = key;
    button.setAttribute('aria-label', `${actionNames[action]} ${name}`);
    actions.append(button);
  }
  item.append(identity, health, actions);
  serviceList.append(item);
}

function lockCommands() {
  const disabled = !connected || posting || job?.state === 'running';
  for (const button of document.querySelectorAll('button:not([data-maintenance])')) button.disabled = disabled;
  for (const button of maintenancePanel.querySelectorAll('button')) {
    button.disabled = !connected || maintenancePanel.hidden || postingMaintenance || maintenanceJob?.state === 'running'
      || (button.hasAttribute('data-release') && !releaseSelect.value);
  }
}

function showJob(current) {
  job = current;
  activity.dataset.state = current?.state || 'idle';
  let message = 'No commands yet.';
  if (current) {
    const target = current.service === 'all' ? 'all services' : services[current.service]?.[0];
    const label = [actionNames[current.action], target].filter(Boolean).join(' ');
    const outcome = { running: 'In progress', failed: 'Failed', succeeded: 'Complete' }[current.state];
    const detail = ['Command in progress.', 'Command completed.'].includes(current.message) ? '' : current.message;
    message = [label, outcome, detail].filter(Boolean).join(' · ');
  }
  if (activity.textContent !== message) activity.textContent = message;
  lockCommands();
}

function formQuality() {
  return {
    fps: Number(qualityForm.elements.fps.value),
    wide_kbps: Number(qualityForm.elements.wide_kbps.value),
    vertical_kbps: Number(qualityForm.elements.vertical_kbps.value),
    cbr: qualityForm.elements.cbr.checked,
  };
}

function showQuality(quality) {
  if (!quality) return;
  if (submittedQuality && Object.keys(submittedQuality).every(key => submittedQuality[key] === quality[key])) {
    submittedQuality = null;
    dirtyQuality = false;
  }
  if (dirtyQuality) return;
  for (const key of ['fps', 'wide_kbps', 'vertical_kbps']) qualityForm.elements[key].value = quality[key];
  qualityForm.elements.cbr.checked = quality.cbr;
}

function showMaintenance(state) {
  maintenancePanel.hidden = !state;
  if (!state) return;
  maintenanceJob = state.job;
  const approved = state.approved || [];
  if (JSON.stringify(approved) !== JSON.stringify(Array.from(releaseSelect.options, option => option.value))) {
    const selected = releaseSelect.value;
    releaseSelect.replaceChildren(...approved.map(id => new Option(id, id)));
    if (approved.includes(selected)) releaseSelect.value = selected;
  }
  const job = state.job;
  const label = {start: 'Start analysis', pause: 'Pause computation', resume: 'Resume computation',
    restart: 'Restart analysis', stop: 'Stop analysis', reconcile: 'Check for orphan engine',
    rollback: 'Roll back release', stage: 'Stage release', apply: 'Apply release'};
  const outcome = {running: 'In progress', succeeded: 'Complete', failed: 'Failed'};
  document.querySelector('#maintenance-activity').textContent = job
    ? [label[job.operation], outcome[job.state], job.state === 'failed' && job.message].filter(Boolean).join(' · ')
    : 'No maintenance commands yet.';
}

function showTelemetry(data) {
  const section = document.querySelector('#capture-telemetry');
  section.hidden = !data || data.version !== 1;
  if (section.hidden) return;
  for (const [layout, label] of [['wide', 'Wide'], ['vertical', 'Portrait']]) {
    const target = document.querySelector('#telemetry-' + layout);
    const sample = data.layouts?.[layout];
    if (!sample) {
      target.textContent = label + ' · No current sample';
      continue;
    }
    const metrics = sample.counts;
    target.textContent = [label, metrics.videoFrames + ' encoded frames',
      sample.pipeWritingMs + ' ms current pipe write',
      Number.isInteger(sample.outputClockLagMs) && sample.outputClockLagMs + ' ms output clock lag',
      metrics.audioBlocks + ' audio blocks', metrics.audioClockSkippedBlocks + ' skipped blocks',
      (metrics.videoEncodeFailures + metrics.audioEncodeFailures) + ' encode failures'].filter(Boolean).join(' · ');
  }
}

function showStatus(data) {
  connected = true;
  connection.dataset.state = 'online';
  if (connection.textContent !== 'Polling active') connection.textContent = 'Polling active';
  let running = 0;
  for (const [key, row] of Object.entries(rows)) {
    const info = data.services[key];
    if (info.state === 'running') running++;
    row.state.dataset.state = info.state === 'running' && info.ready === false ? 'degraded' : info.state;
    row.state.textContent = { running: 'Running', stopped: 'Stopped', unknown: 'Unknown' }[info.state] || 'Unknown';
    const details = [];
    if (typeof info.ready === 'boolean') details.push(info.ready ? 'API ready' : 'API unreachable');
    if (info.pid) details.push(`PID ${info.pid}`);
    if (info.detail) details.push(info.detail);
    row.detail.textContent = details.join(' · ');
  }
  const time = data.checkedAt ? new Date(data.checkedAt).toLocaleTimeString() : '';
  summary.textContent = time ? `${running} of 3 services running · Checked ${time}` : 'Waiting for the first service check…';
  const analysis = data.analysis;
  const panel = document.querySelector('#analysis-panel');
  panel.hidden = !analysis || ['unsupported', 'unconfigured'].includes(analysis.state);
  if (!panel.hidden) {
    const label = { recording: 'Connected', 'awaiting-authority': 'Waiting for a verified game', disabled: 'Disabled',
      blocked: 'Needs attention', backoff: 'Reconnecting', connecting: 'Connecting', unavailable: 'Director unavailable' }[analysis.state];
    const queue = analysis.queue, queueLine = document.querySelector('#analysis-queue');
    queueLine.hidden = !queue;
    queueLine.textContent = queue ? [queue.demands + ' local demands', queue.pending + ' pending',
      Number.isInteger(queue.oldestWaitMs) && (queue.oldestWaitMs / 1000).toFixed(1) + ' s oldest wait',
      Number.isInteger(queue.cachedDepth) && 'cached depth ' + queue.cachedDepth,
      Number.isInteger(queue.currentDepth) && 'current depth ' + queue.currentDepth].filter(Boolean).join(' · ') : '';
    const sample = analysis.releasedSample;
    const released = sample && (sample.unit === 'mate' ? 'mate ' + sample.whiteValue :
      (sample.whiteValue > 0 ? '+' : '') + (sample.whiteValue / 100).toFixed(2));
    const cached = document.querySelector('#analysis-released');
    cached.hidden = !sample;
    cached.textContent = sample ? 'Released board · cached White ' + released + ' · depth ' + sample.depth : '';
    document.querySelector('#analysis-health').textContent = [label, analysis.route && analysis.route + ' route', analysis.engine,
      Number.isInteger(analysis.currentDepth) && 'depth ' + analysis.currentDepth,
      analysis.recordedThrough && 'last stored event ' + analysis.recordedThrough].filter(Boolean).join(' · ');
  }
  showMaintenance(data.maintenance);
  showTelemetry(data.captureTelemetry);
  showQuality(data.quality);
  showJob(data.job);
}

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(path, { ...options, cache: 'no-store', signal: controller.signal });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `Server returned ${response.status}`);
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

async function poll() {
  const generation = ++pollGeneration;
  try {
    const data = await request('/api/status');
    if (generation === pollGeneration) showStatus(data);
  } catch {
    if (generation !== pollGeneration) return;
    connected = false;
    connection.dataset.state = 'offline';
    document.querySelector('#analysis-health').textContent = 'Status unavailable';
    document.querySelector('#analysis-released').hidden = true;
    document.querySelector('#analysis-queue').hidden = true;
    connection.textContent = 'Reconnecting…';
    summary.textContent = 'Service status is unavailable. Retrying automatically.';
    for (const row of Object.values(rows)) {
      row.state.dataset.state = 'unknown';
      row.state.textContent = 'Unknown';
      row.detail.textContent = '';
    }
    lockCommands();
  } finally {
    if (generation === pollGeneration) timer = setTimeout(poll, 3000);
  }
}

async function submit(payload) {
  if (!connected || posting || job?.state === 'running') return;
  clearTimeout(timer);
  ++pollGeneration;
  posting = true;
  feedback.hidden = true;
  if (menu.open) {
    menu.open = false;
    menu.querySelector('summary').focus();
  }
  lockCommands();
  try {
    const data = await request('/api/actions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    showJob(data.job);
  } catch (error) {
    feedback.textContent = `Command request failed. ${error.message.replace(/[.!]+$/, '')}. Check the latest command before retrying.`;
    feedback.hidden = false;
  } finally {
    posting = false;
    void poll();
  }
}

maintenancePanel.addEventListener('click', async event => {
  const button = event.target.closest('[data-maintenance]');
  if (!button || button.disabled) return;
  postingMaintenance = true;
  lockCommands();
  const payload = {action: 'analysis-maintenance', operation: button.dataset.maintenance};
  if (button.hasAttribute('data-release')) payload.release = releaseSelect.value;
  try {
    const {job} = await request('/api/actions', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
    maintenanceJob = job;
    document.querySelector('#maintenance-activity').textContent = 'In progress';
  } catch (error) {
    document.querySelector('#maintenance-activity').textContent = error.message;
  } finally {
    postingMaintenance = false;
    lockCommands();
  }
});

document.addEventListener('click', event => {
  if (menu.open && !menu.contains(event.target)) menu.open = false;
  const button = event.target.closest('[data-action]');
  if (!button || button.disabled) return;
  const { action, service } = button.dataset;
  void submit(service ? { action, service } : { action });
});
menu.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    menu.open = false;
    menu.querySelector('summary').focus();
  }
});
qualityForm.addEventListener('input', () => {
  dirtyQuality = true;
  submittedQuality = null;
});
qualityForm.addEventListener('submit', event => {
  event.preventDefault();
  submittedQuality = formQuality();
  void submit({ action: 'quality', ...submittedQuality });
});
previewForm.addEventListener('submit', event => {
  event.preventDefault();
  void submit({ action: 'preview', seconds: Number(previewForm.elements.seconds.value) });
});
lockCommands();
void poll();
