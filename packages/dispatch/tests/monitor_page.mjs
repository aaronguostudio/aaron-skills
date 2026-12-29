// Drives the SERVED monitor page in Chromium. Called by test_monitor_page.py:
//   node monitor_page.mjs BASE_URL STAGED_RUN_DIR RUNS_DIR/NEW_NAME
// Prints a JSON list of {name, ok, detail}. Exit 3 means Playwright or its Chromium is not installed.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const [base, staged, target] = process.argv.slice(2);
const capture = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../demo/capture/package.json');
const HOSTILE = '</script><script>window.__xss=1</script>';
// The first drawing of a page may be slow on a busy machine. After it, a step that does nothing must fail
// soon enough that a page with several broken parts names them all inside the caller's 300 seconds.
const FIRST = 60000, STEP = 15000;
let limit = FIRST;
let chromium;
try { ({ chromium } = createRequire(capture)('playwright')); } catch (e) { console.error(`playwright not found next to ${capture}`); process.exit(3); }
let browser;
try { browser = await chromium.launch(); } catch (e) {
  if (/Executable doesn't exist|playwright install/i.test(e.message)) { console.error('chromium is not installed for playwright'); process.exit(3); }
  throw e;
}

const results = [];
const step = async (name, fn) => {
  try { await fn(); results.push({ name, ok: true, detail: '' }); } catch (e) { results.push({ name, ok: false, detail: String(e.message).split('\n').slice(0, 4).join(' | ') }); }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function open(clock) {
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  page.errors = [];
  page.on('pageerror', (e) => page.errors.push('page error: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') page.errors.push('console: ' + m.text()); });
  page.on('response', (r) => { if (r.status() >= 400) page.errors.push(`${r.status()} ${r.url()}`); });
  if (clock) await page.clock.install();
  page.setDefaultTimeout(STEP);
  await page.goto(base, { timeout: FIRST });
  return page;
}
// Waits for a condition on the page. A page that already threw will not heal, so it gets only a few seconds.
async function until(page, read, want, tick = async () => {}) {
  const start = Date.now();
  let got;
  while (Date.now() - start < (page.errors.length ? 5000 : limit)) {
    try { got = await read(); } catch (e) { got = 'unreadable: ' + String(e.message).split('\n')[0]; }
    if (JSON.stringify(got) === JSON.stringify(want)) return;
    await tick();
    await sleep(100);
  }
  assert.deepEqual(got, want, page.errors.length ? page.errors.join(' | ') : 'timed out');
}
const stat = (page, label) => () => page.locator(`xpath=//aside[not(@aria-label)]//span[normalize-space()="${label}"]/preceding-sibling::span[1]`).innerText({ timeout: 1000 });
const text = (page, selector) => () => page.locator(selector).first().innerText({ timeout: 1000 });
const body = (page) => page.evaluate(() => document.body.innerText);

const page = await open(false);
await step('page: a hostile run title runs nothing', async () => assert.equal(await page.evaluate(() => window.__xss), undefined));
let drawn = true;
await step('page: the first view draws', async () => {
  try { await until(page, stat(page, 'runs'), '8'); } catch (e) { drawn = false; throw e; }
});

if (!drawn) {
  for (const name of ['live', 'flow', 'history', 'insights', 'panel', 'refresh', 'errors']) results.push({ name: `page: ${name} (not run)`, ok: false, detail: 'the page did not draw' });
} else {
  limit = STEP;
  await step('live: a hostile run title is shown as text', () => until(page, () => page.getByText(HOSTILE, { exact: true }).count(), 1));
  await step('live: runs, passed share and median minutes per run', async () => {
    await until(page, async () => [await stat(page, 'runs')(), await stat(page, 'passed')(), await stat(page, 'min each')()], ['8', '60%', '30']);
  });

  const noHoles = async (view) => assert.doesNotMatch(await body(page), /\{\{|\}\}/, `${view} shows an unresolved hole`);
  const view = async (name, expected) => {
    await page.getByRole('button', { name, exact: true }).click();
    await until(page, () => page.getByRole('button', { name, exact: true }).getAttribute('aria-pressed'), 'true');
    await expected();
    await noHoles(name);
  };
  await step('flow: sentence names the passed-first-time share', () => view('Flow', () =>
    until(page, text(page, 'p:has-text("handed out")'), 'You handed out 8 runs. 60% passed first time.')));
  await step('history: headline counts passed of judged', () => view('History', () =>
    until(page, text(page, 'p:has(span:text-is("3 of 5 passed."))'), 'Two agents.\n3 of 5 passed.')));
  await step('insights: waiting share, right way up', () => view('Insights', async () => {
    await until(page, text(page, 'section p'), 'Finished work waits for review. Waiting was 24% of the time from hand-off to verdict.');
    const rows = await page.locator('section div:has(> span:text-is("waiting for review")), section div:has(> span:text-is("agents working"))').allInnerTexts();
    assert.match(rows[0], /waiting for review\s*24%/);
    assert.match(rows[1], /agents working\s*76%/);
  }));
  await step('live: the view comes back', () => view('Live', () => until(page, stat(page, 'runs'), '8')));
  await step('plans: an empty workspace has no decision count', async () => {
    const button = page.getByRole('button', { name: 'Plans', exact: true });
    assert.equal(await button.count(), 1);
    await button.click();
    await until(page, () => page.getByText('No active plans', { exact: true }).count(), 1);
    await page.getByRole('button', { name: 'Close plans' }).click();
  });
  await step('panel: opening a run shows its title', async () => {
    await page.locator('aside:not([aria-label]) li button', { hasText: HOSTILE }).click();
    await until(page, text(page, 'aside[aria-label="Run detail"] h2'), HOSTILE);
    assert.equal(await page.evaluate(() => window.__xss), undefined);
  });
  await step('page: no page error, console error or failed request', async () => assert.deepEqual(page.errors, []));

  limit = FIRST;
  const clocked = await open(true);
  await step('refresh: a record added on disk appears within 20 seconds of page time', async () => {
    await until(clocked, stat(clocked, 'runs'), '8');
    // A decision, a waiting child, and a separate run. Only the decision should light up.
    const folder = path.join(path.dirname(target), '..', 'plans');
    fs.mkdirSync(folder);
    const metaPath = path.join(staged, 'meta.json');
    const run = JSON.parse(fs.readFileSync(metaPath, 'utf8'));
    fs.writeFileSync(metaPath, JSON.stringify({ ...run, step: 'album/scan' }));
    fs.writeFileSync(path.join(folder, 'album.json'), JSON.stringify({
      cover: { title: 'Cover', after: [], question: 'Which cover?', suggestion: 'The moon', impact: 'Print run' },
      print: { title: 'Send proof', after: ['cover'] },
      scan: { title: 'Scan pages', after: [], run: run.id }
    }));
    fs.renameSync(staged, target);
    await clocked.clock.runFor(21000);
    // The redraw waits for animation frames, which the page clock only gives when it moves.
    await until(clocked, stat(clocked, 'runs'), '9', () => clocked.clock.runFor(100));
    const need = clocked.getByRole('button', { name: /Needs You.*1/ });
    assert.equal(await need.count(), 1);
    await clocked.clock.resume();
    await need.click();
    const sheet = clocked.locator('aside[aria-label="Plans"]');
    await sheet.waitFor();
    const visible = await sheet.innerText();
    for (const label of ['Which cover?', 'The moon', 'Print run', 'Send proof', 'waiting']) {
      assert.ok(visible.toLowerCase().includes(label.toLowerCase()), label);
    }
    await sheet.getByRole('button', { name: 'Open run' }).click();
    await until(clocked, text(clocked, 'aside[aria-label="Run detail"] h2'), 'Omega task');
    assert.equal(await sheet.count(), 0);
    assert.deepEqual(clocked.errors, []);
  });
}

await browser.close();
console.log(JSON.stringify(results));
