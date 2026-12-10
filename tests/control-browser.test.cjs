const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright');

// Exercise the production HTTP handler, assets, command validation and job queue.
// Substitute only the Mac probes and the executable that would publish or stop video.
const fixture = `
import threading
import time
from chess_control_web import Control, ControlHandler, ThreadingHTTPServer, now
quality = {'fps': 30, 'wide_kbps': 6000, 'vertical_kbps': 6000, 'cbr': False}
services = {'web': {'state': 'running', 'ready': True},
            'metadata': {'state': 'stopped', 'pid': None},
            'streamer': {'state': 'running', 'pid': 7312}}
def sample():
    return {'quality': dict(quality), 'services': services, 'checkedAt': now(),
        'captureTelemetry': {'version': 1, 'layouts': {'wide': {'pipeWritingMs': 160, 'counts':
        {'videoFrames': 900, 'audioBlocks': 1500, 'audioClockSkippedBlocks': 0, 'videoEncodeFailures': 0, 'audioEncodeFailures': 0}}}},
        'analysis': {
        'state':'recording','route':'alternate','engine':'searching','currentDepth':23,'recordedThrough':'1874','releasedSample':{'depth':31,'unit':'cp','whiteValue':42}}}
def run(args):
    if args[:2] == ['analysis', 'maintenance']:
        time.sleep(3.5)
    if args[0] == 'quality':
        quality.update(fps=int(args[2]), wide_kbps=int(args[4]), vertical_kbps=int(args[6]), cbr='--cbr' in args)
    if args == ['preview', '--seconds', '13']:
        raise RuntimeError('Preview could not be recorded.')
    return 'Command completed.'
control = Control(sample, run)
control.has_maintenance = True
control.approved_releases = ["native-worker-v1"]
server = ThreadingHTTPServer(('127.0.0.1', 0), ControlHandler)
server.control = control
threading.Thread(target=control.poll, daemon=True).start()
print(server.server_port, flush=True)
server.serve_forever()
`;

test('broadcast controls in a browser', { timeout: 90000 }, async t => {
  const server = spawn('python3', ['-u', '-c', fixture], {
    cwd: path.resolve(__dirname, '..'), stdio: ['ignore', 'pipe', 'inherit'],
  });
  t.after(() => server.kill());
  const lines = createInterface({ input: server.stdout });
  const [port] = await Promise.race([
    once(lines, 'line'), once(server, 'exit').then(() => { throw new Error('HTTP fixture stopped'); }),
  ]);
  const browser = await chromium.launch({ channel: 'chromium' });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1280, height: 850 }, locale: 'en-GB' });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`http://127.0.0.1:${port}/`);
  await page.waitForFunction(() => document.querySelector('#summary').textContent.includes('2 of 3'));
  assert.match(await page.locator('#services').innerText(), /API ready/);
  assert.match(await page.locator('#services').innerText(), /PID 7312/);

  assert.match(await page.locator('#analysis-panel').innerText(), /alternate route.*searching.*depth 23.*last stored event 1874/);
  assert.match(await page.locator('#analysis-panel').innerText(), /Released board · cached White \+0\.42 · depth 31/);
  await page.locator('#capture-telemetry').waitFor();
  assert.match(await page.locator('#telemetry-wide').textContent(), /900 encoded frames.*160 ms current pipe write/);
  assert.ok(await page.getByRole('button', {name: 'Stop analysis service'}).isVisible());
  const evidence = process.env.CHESS_CONTROL_EVIDENCE;
  if (evidence) {
    await fs.mkdir(evidence, { recursive: true });
    await page.locator('#analysis-panel').screenshot({ path: path.join(evidence, 'analysis-desktop.png') });
    await page.screenshot({ path: path.join(evidence, 'control-desktop.png'), fullPage: true });
    await page.locator('#maintenance-panel').screenshot({path: path.join(evidence, 'maintenance-desktop.png')});
  }

  async function action(button, expected, outcome = 'succeeded') {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/actions')), button.click(),
    ]);
    assert.equal(response.status(), 202);
    assert.deepEqual(response.request().postDataJSON(), expected);
    const { job } = await response.json();
    await page.waitForFunction(({ action, state }) => {
      const activity = document.querySelector('#activity');
      return activity.dataset.state === state && activity.textContent.startsWith(action);
    }, { action: buttonLabel(expected.action), state: outcome });
    assert.equal(job.action, expected.action);
  }
  function buttonLabel(action) {
    return { quality: 'Save quality', preview: 'Record preview', reload: 'Reload pages' }[action] ||
      action[0].toUpperCase() + action.slice(1);
  }
  const [maint] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/api/actions')),
    page.getByRole('button', {name: 'Stage release'}).click(),
  ]);
  assert.equal(maint.status(), 202);
  assert.ok(await page.getByRole('button', {name: 'Stage release'}).isDisabled());
  await action(page.getByRole('button', {name: 'Stop Streamer', exact: true}), {action: 'stop', service: 'streamer'});
  await page.waitForFunction(() => document.querySelector('#maintenance-activity').textContent.includes('Complete'));
  for (const service of ['web', 'metadata', 'streamer', 'all']) {
    for (const command of ['start', 'stop', 'restart', 'update']) {
      if (service === 'all') await page.locator('summary').click();
      await action(page.locator(`[data-action="${command}"][data-service="${service}"]`), { action: command, service });
    }
  }
  await action(page.getByRole('button', { name: 'Reload pages' }), { action: 'reload' });
  await page.getByLabel('Frame rate').selectOption('60');
  await page.getByLabel('Landscape').fill('7100');
  await page.getByLabel('Portrait').fill('6600');
  await page.getByLabel('Constant bitrate').check();
  // A status poll must preserve operator edits before and during submission.
  await page.waitForResponse(r => r.url().endsWith('/api/status'));
  assert.equal(await page.getByLabel('Landscape').inputValue(), '7100');
  await action(page.getByRole('button', { name: 'Save quality' }), {
    action: 'quality', fps: 60, wide_kbps: 7100, vertical_kbps: 6600, cbr: true,
  });
  await page.reload();
  await page.waitForFunction(() => document.querySelector('[name="wide_kbps"]').value === '7100');
  assert.equal(await page.getByLabel('Constant bitrate').isChecked(), true);
  await page.getByLabel('Preview duration in seconds').fill('13');
  await action(page.getByRole('button', { name: 'Record preview' }), { action: 'preview', seconds: 13 }, 'failed');
  assert.match(await page.locator('#activity').innerText(), /Preview could not be recorded/);

  // Simulate a command already in progress in another tab, followed by loss and recovery of the listener.
  await page.route('**/api/status', async route => {
    const response = await route.fetch();
    const status = await response.json();
    status.job = { state: 'running', action: 'restart', service: 'web', message: 'Command in progress.' };
    await route.fulfill({ json: status });
  });
  await page.waitForSelector('#activity[data-state="running"]');
  assert.ok(await page.getByRole('button', { name: 'Start Web director', exact: true }).isDisabled());
  await page.unroute('**/api/status');
  await page.route('**/api/status', route => route.abort());
  await page.waitForSelector('#connection[data-state="offline"]');
  assert.ok(await page.getByRole('button', { name: 'Record preview' }).isDisabled());
  await page.unroute('**/api/status');
  await page.waitForSelector('#connection[data-state="online"]');
  assert.ok(await page.getByRole('button', { name: 'Record preview' }).isEnabled());
  await page.route('**/api/actions', route => route.fulfill({ status: 409, json: { error: 'Another command is in progress' } }));
  await page.getByRole('button', { name: 'Reload pages' }).click();
  await page.waitForSelector('#feedback:visible');
  assert.match(await page.locator('#feedback').innerText(), /Another command is in progress/);
  await page.unroute('**/api/actions');
  await page.getByLabel('Preview duration in seconds').fill('30');
  await action(page.getByRole('button', { name: 'Record preview' }), { action: 'preview', seconds: 30 });

  await page.setViewportSize({ width: 360, height: 800 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.locator('summary').click();
  assert.ok(await page.getByRole('button', { name: 'Update all services' }).isVisible());
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('details').getAttribute('open'), null);
  if (evidence) await page.screenshot({ path: path.join(evidence, 'control-mobile.png'), fullPage: true });
  if (evidence) await page.locator('#maintenance-panel').screenshot({path: path.join(evidence, 'maintenance-mobile.png')});
  if (evidence) await page.locator('#analysis-panel').screenshot({ path: path.join(evidence, 'analysis-mobile.png') });
  assert.deepEqual(errors, []);
});
