/* Tests for the page shell: full load, files table, language, status list, health refresh. */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {
  FakeElement, loadFrontend, metricsPayload, answer, elementChildren, childTexts,
} = require('./frontend-harness');

const run = (frontend, code) => vm.runInContext(code, frontend.context);
const stateOf = (frontend) => run(frontend, 'state');
const tick = () => new Promise(setImmediate);

function health(issues = []) {
  return {
    filesAccepted: 2, filesFound: 3, daysLoaded: 10, tokenSumOk: 10, tokenSumFailed: 0,
    costSumOk: 10, costSumFailed: 0, fileChecks: [{ ok: true }], issues,
    exports: [{ job: 'daily', state: 'ok', cause: null, ageHours: 1, lastSuccess: '2026-09-14T06:00:00Z' }],
  };
}

function dataPayload(models = ['opus', 'gpt-5']) {
  return {
    directory: '/data',
    app: { version: '1.2.0', release: false, commit: 'abc1234' },
    files: [
      { name: '2026-09.json', accepted: true, schemas: ['date', 'period'], days: 10, hasTotals: true,
        totals: { totalTokens: 5000, totalCost: 12.5 } },
      { name: '2026-08.json', accepted: false, schemas: [], days: 0, hasTotals: false },
    ],
    months: ['2026-08', '2026-09'],
    models,
    range: { from: '2026-08-01', to: '2026-09-14' },
    health: health(),
  };
}

async function settle() {
  for (let i = 0; i < 4; i += 1) await tick();
}

// Answers /api/data and the first /api/metrics, as the page load does.
async function boot(frontend, data = dataPayload()) {
  answer(frontend.responses.find((r) => r.url === '/api/data'), data);
  await settle();
  answer(frontend.responses.find((r) => r.url.startsWith('/api/metrics')),
    metricsPayload('2026-08-01'));
  await settle();
  return frontend;
}

function pending(frontend, prefix) {
  return frontend.responses.filter((r) => r.url.startsWith(prefix));
}

/* ---------- Full load ---------- */

test('the page load fills header, files, filters and the overview', async () => {
  const frontend = await boot(loadFrontend());
  const el = frontend.element;
  assert.equal(el('data-directory').textContent, '/data');
  assert.equal(el('app-version').textContent, 'ui.foot.version.devabc1234');
  assert.equal(elementChildren(el('app-version'))[0].tagName, 'CODE');
  assert.equal(el('reload').disabled, false);
  assert.equal(el('reload').textContent, 'ui.app.reload');
  assert.equal(el('last-load').textContent, 'ui.app.laststate');
  assert.equal(el('export-state').className, 'export-state ok');
  assert.deepEqual(el('period').options.map((o) => o.value), ['all', '2026-08', '2026-09', 'custom']);
  assert.equal(el('date-from').min, '2026-08-01');
  assert.equal(el('date-from').disabled, true);
  const labels = elementChildren(el('model-filter'));
  assert.deepEqual(labels.map((l) => l.textContent), ['opus', 'gpt-5']);
  assert.match(el('kpis').innerHTML, /ui\.overview\.kpi\.nodata/);
});

test('the files table shows status, schemas and totals', async () => {
  const frontend = await boot(loadFrontend());
  const rows = elementChildren(frontend.select('#file-table tbody'));
  assert.deepEqual(childTexts(rows[0]),
    ['2026-08.json', 'ui.files.rejected', '–', '0', '–', '–']);
  assert.equal(elementChildren(rows[0].children[1])[0].tagName, 'STRONG');
  assert.deepEqual(childTexts(rows[1]), ['2026-09.json', 'ui.files.accepted',
    'ui.files.schema.date, ui.files.schema.period', '10', '5.000', '12,50 $']);
});

test('sorting the files table by tokens puts files without totals last', async () => {
  const frontend = await boot(loadFrontend());
  const head = frontend.select('#file-table thead');
  const th = new FakeElement('th');
  th.dataset.sort = 'totalTokens';
  head.listeners.click({ target: { closest: () => th } });
  head.listeners.click({ target: { closest: () => th } });
  const rows = elementChildren(frontend.select('#file-table tbody'));
  assert.equal(stateOf(frontend).sort['file-table'].dir, 'asc');
  assert.equal(childTexts(rows[1])[0], '2026-08.json');
});

test('a failing data request shows the fatal error and re-enables the button', async () => {
  const frontend = loadFrontend();
  frontend.responses[0].resolve({ ok: false, status: 500, json: async () => ({}) });
  await settle();
  assert.equal(frontend.element('status-line').textContent, 'ui.error.prefixui.error.http');
  assert.equal(frontend.element('reload').disabled, false);
});

test('a reload while loading is ignored', () => {
  const frontend = loadFrontend();
  frontend.element('reload').listeners.click();
  assert.equal(pending(frontend, '/api/data').length, 1);
});

test('reload adopts new models, drops vanished ones and reloads the active tab', async () => {
  const frontend = await boot(loadFrontend('#tab=blocks'));
  stateOf(frontend).selectedModels.delete('gpt-5');
  frontend.element('reload').listeners.click();
  assert.equal(pending(frontend, '/api/data?reload=1').length, 1);
  answer(pending(frontend, '/api/data?reload=1')[0], dataPayload(['opus', 'haiku']));
  await settle();
  const metrics = pending(frontend, '/api/metrics');
  assert.ok(metrics.at(-1).url.includes('reload=1'));
  answer(metrics.at(-1), metricsPayload('2026-08-01'));
  await settle();
  assert.deepEqual([...stateOf(frontend).selectedModels].sort(), ['haiku', 'opus']);
  assert.ok(frontend.requests.some((u) => u.startsWith('/api/blocks?reload=1')));
});

test('a failing metrics refresh shows the error but still renders the tab', async () => {
  const frontend = await boot(loadFrontend());
  frontend.element('models-codex').listeners.click();
  assert.deepEqual([...stateOf(frontend).selectedModels], ['gpt-5']);
  assert.equal(frontend.location.hash, '#models=gpt-5');
  pending(frontend, '/api/metrics').at(-1)
    .resolve({ ok: false, status: 400, json: async () => ({ code: 'http.param_invalid', params: {} }) });
  await settle();
  assert.equal(frontend.element('status-line').textContent, 'ui.error.prefixhttp.param_invalid');
});

test('only the newest metrics answer is drawn', async () => {
  const frontend = await boot(loadFrontend());
  frontend.element('models-none').listeners.click();
  frontend.element('models-all').listeners.click();
  const [older, newer] = pending(frontend, '/api/metrics').slice(-2);
  const fresh = metricsPayload('2026-08-01');
  fresh.marker = 'new';
  answer(newer, fresh);
  await settle();
  older.resolve({ ok: false, status: 500, json: async () => ({}) });
  await settle();
  assert.equal(stateOf(frontend).metrics.marker, 'new');
  assert.notEqual(frontend.element('status').className, 'status error');
});

test('models-claude selects every model without the gpt- prefix', async () => {
  const frontend = await boot(loadFrontend());
  frontend.element('models-claude').listeners.click();
  assert.deepEqual([...stateOf(frontend).selectedModels], ['opus']);
});

test('a model checkbox toggles the model and asks for new metrics', async () => {
  const frontend = await boot(loadFrontend());
  const input = elementChildren(elementChildren(frontend.element('model-filter'))[1])[0];
  assert.equal(input.checked, true);
  input.checked = false;
  input.listeners.change();
  assert.deepEqual([...stateOf(frontend).selectedModels], ['opus']);
  assert.match(pending(frontend, '/api/metrics').at(-1).url, /models=opus/);
  input.checked = true;
  input.listeners.change();
  assert.deepEqual([...stateOf(frontend).selectedModels].sort(), ['gpt-5', 'opus']);
});

test('a tab button switches the tab and pushes the hash', async () => {
  const button = new FakeElement('button');
  button.dataset.tab = 'rtk';
  const frontend = await boot(loadFrontend('', { all: { '.tab': [button] } }));
  button.listeners.click();
  assert.equal(stateOf(frontend).tab, 'rtk');
  assert.equal(frontend.location.hash, '#tab=rtk');
  assert.equal(frontend.element('tab-rtk').hidden, false);
});

test('a colour scheme change redraws the overview charts', async () => {
  let schemeListener;
  const matchMedia = (query) => ({
    query,
    addEventListener(_name, callback) { schemeListener = callback; },
  });
  const frontend = await boot(loadFrontend('', { charts: true, matchMedia }));
  const canvas = (chart) => chart.canvas;
  const cumulative = frontend.element('chart-cumulative');
  const old = frontend.charts.find((chart) => canvas(chart) === cumulative);
  schemeListener();
  assert.equal(old.destroyed, true);
  assert.ok(frontend.charts.some((chart) => canvas(chart) === cumulative && !chart.destroyed));
});

// renderCharts leaves out renderAgents, so the agent split keeps the old
// measure until the next metrics load. Kept as todo until app.js is fixed.
test('the measure switch redraws the agent split chart', { todo: 'agents chart ignores the measure switch' }, async () => {
  const frontend = loadFrontend('', { charts: true });
  answer(frontend.responses.find((r) => r.url === '/api/data'), dataPayload());
  await settle();
  const metrics = metricsPayload('2026-08-01');
  metrics.agentSplit = {
    labels: ['2026-09-01'], datasets: [{ label: 'claude', cost: [1], tokens: [10] }],
    firstAgentsDate: null,
  };
  answer(pending(frontend, '/api/metrics')[0], metrics);
  await settle();
  frontend.element('measure').listeners.change({ target: { value: 'tokens' } });
  const agents = frontend.charts.filter(
    (chart) => chart.canvas === frontend.element('chart-agents') && !chart.destroyed);
  assert.deepEqual([...agents[0].config.data.datasets[0].data], [10]);
});

/* ---------- Translation ---------- */

function withCatalogue(strings) {
  const warnings = [];
  const frontend = loadFrontend();
  frontend.context.window.I18N.de.strings = strings;
  frontend.context.console = { ...console, warn: (message) => warnings.push(message) };
  return { frontend, warnings };
}

test('t formats every placeholder type', () => {
  const { frontend } = withCatalogue({
    k: '{n:int}|{c:cost}|{d:cost4}|{day:date}|{at:moment}|{xs:list}|{s}',
    'ui.join.and': ' and ',
  });
  const text = frontend.context.t('k', {
    n: 1234, c: 1.5, d: 0.12345, day: '2026-09-01', at: '2026-09-01T10:00:00Z',
    xs: ['a', 'b'], s: 7,
  });
  const parts = text.split('|');
  assert.deepEqual([parts[0], parts[1], parts[2], parts[3]], ['1.234', '1,50 $', '0,1235 $', '01.09.2026']);
  assert.match(parts[4], /^01\.09\.2026, \d\d:\d\d$/);
  assert.equal(parts[5], 'a und b');
  assert.equal(parts[6], '7');
});

test('t marks unknown keys, missing parameters and unknown formats', () => {
  const { frontend, warnings } = withCatalogue({ k: 'x {a} {b:weird}' });
  assert.equal(frontend.context.t('missing'), '⟨missing⟩');
  assert.equal(frontend.context.t('k', { b: 1 }), 'x {a} {b:weird}');
  assert.deepEqual(warnings, [
    'i18n: unknown key missing',
    'i18n: missing parameter a for k',
    'i18n: unknown format "weird" in k',
  ]);
});

test('a skipped week run names both reasons', () => {
  const { frontend } = withCatalogue({
    'check.weekrun.skipped': 'skipped: {reasons}',
    'check.weekrun.skipped.sessions': 'sessions {files:list}',
    'check.weekrun.skipped.blocks': 'blocks {files:list}',
    'ui.join.and': ' + ',
  });
  const issue = (sessions, blocks) => ({
    code: 'check.weekrun.skipped', params: { missingSessions: sessions, missingBlocks: blocks },
  });
  assert.equal(frontend.context.issueText(issue(['a'], ['b', 'c'])),
    'skipped: sessions a + blocks b und c');
  assert.equal(frontend.context.issueText(issue([], ['b'])), 'skipped: blocks b');
  assert.equal(frontend.context.issueText(issue(['a'], [])), 'skipped: sessions a');
});

/* ---------- Language ---------- */

function catalogues() {
  const strings = (lang) => new Proxy({}, {
    get: (_t, key) => `${lang}:${String(key)}`,
    getOwnPropertyDescriptor: () => ({ configurable: true, enumerable: true, value: '' }),
  });
  return {
    de: { locale: 'de-DE', label: 'Deutsch', months: [], strings: strings('de') },
    en: { locale: 'en-US', label: 'English', months: [], strings: strings('en') },
  };
}

test('the browser language decides while nothing is stored', () => {
  const frontend = loadFrontend('', { I18N: catalogues(), language: 'en-GB' });
  assert.equal(stateOf(frontend).lang, 'en');
  assert.equal(frontend.context.document.documentElement.lang, 'en');
  const unknown = loadFrontend('', { I18N: catalogues(), language: 'fr-FR' });
  assert.equal(stateOf(unknown).lang, 'de');
});

test('a stored language beats the browser language', () => {
  const storage = { getItem: () => 'de', setItem() {} };
  const frontend = loadFrontend('', { I18N: catalogues(), language: 'en-US', localStorage: storage });
  assert.equal(stateOf(frontend).lang, 'de');
  const stale = { getItem: () => 'xx', setItem() {} };
  assert.equal(stateOf(loadFrontend('', { I18N: catalogues(), language: 'en-US', localStorage: stale })).lang, 'en');
});

test('blocked storage falls back to the browser language and does not throw on save', () => {
  const blocked = {
    getItem() { throw new Error('blocked'); },
    setItem() { throw new Error('blocked'); },
  };
  const frontend = loadFrontend('', { I18N: catalogues(), language: 'en-US', localStorage: blocked });
  assert.equal(stateOf(frontend).lang, 'en');
  assert.doesNotThrow(() => frontend.context.setLanguage('de'));
  assert.equal(stateOf(frontend).lang, 'de');
});

test('the language select lists every catalogue and switches the language', async () => {
  const node = new FakeElement();
  node.dataset.i18n = 'ui.x';
  const titled = new FakeElement();
  titled.dataset.i18nTitle = 'ui.t';
  const aria = new FakeElement();
  aria.dataset.i18nAria = 'ui.a';
  const frontend = loadFrontend('', {
    I18N: catalogues(),
    all: { '[data-i18n]': [node], '[data-i18n-title]': [titled], '[data-i18n-aria]': [aria] },
  });
  const select = frontend.element('lang-select');
  assert.deepEqual(select.options.map((o) => [o.value, o.text]), [['de', 'Deutsch'], ['en', 'English']]);
  assert.equal(node.textContent, 'de:ui.x');
  await boot(frontend);
  select.value = 'en';
  select.listeners.change();
  assert.equal(stateOf(frontend).locale, 'en-US');
  assert.equal(frontend.storage.get('dashboard.lang'), 'en');
  assert.equal(node.textContent, 'en:ui.x');
  assert.equal(titled.getAttribute('title'), 'en:ui.t');
  assert.equal(aria.getAttribute('aria-label'), 'en:ui.a');
  assert.equal(frontend.context.document.title, 'en:ui.app.title');
  assert.equal(frontend.element('data-directory').textContent, '/data');
  assert.equal(childTexts(elementChildren(frontend.select('#file-table tbody'))[1])[1],
    'en:ui.files.accepted');
  assert.match(frontend.element('kpis').innerHTML, /en:ui\.overview\.kpi\.nodata/);
  frontend.context.setLanguage('xx');
  assert.equal(stateOf(frontend).lang, 'en');
});

/* ---------- Status list ---------- */

test('the issue list shows level, key, text and a gap risk command', () => {
  const frontend = loadFrontend();
  frontend.context.renderStatus({
    directory: '/data',
    runtime: { python: '/usr/bin/python3', windows: false },
    health: health([
      { level: 'error', code: 'check.export.gap_risk', key: 'weekly', params: { suggestedLookback: 14 } },
      { level: 'odd', code: 'x', key: 'k', params: {} },
    ]),
  });
  const list = frontend.element('issue-list');
  assert.equal(list.hidden, false);
  const items = elementChildren(list);
  assert.equal(items[0].className, 'issue-error');
  assert.equal(items[0].textContent,
    "[ui.issue.error] weekly: check.export.gap_risk'/usr/bin/python3' '/data/bin/ccusage-export.py'"
    + " weekly --data-dir '/data' --lookback-days 14");
  assert.equal(items[1].className, 'issue-warn', 'an unknown level is shown as warn');
  assert.equal(items[1].textContent, '[ui.issue.warn] k: x');
});

test('more than sixty issues are cut with a count line', () => {
  const frontend = loadFrontend();
  const issues = Array.from({ length: 62 }, (_, i) => ({ level: 'warn', code: 'c', key: 'k' + i, params: {} }));
  frontend.context.renderStatus({ directory: '/d', health: health(issues) });
  const items = elementChildren(frontend.element('issue-list'));
  assert.equal(items.length, 61);
  assert.equal(items.at(-1).textContent, 'ui.status.more');
});

test('an empty issue list is hidden', () => {
  const frontend = loadFrontend();
  frontend.context.renderStatus({ directory: '/d', health: health([]) });
  assert.equal(frontend.element('issue-list').hidden, true);
});

test('the export badge reads unknown when no job has a state', () => {
  const frontend = loadFrontend();
  frontend.context.renderExportState({
    exports: [{ job: 'monthly', state: 'unknown', lastSuccess: null }],
  });
  const badge = frontend.element('export-state');
  assert.equal(badge.textContent, 'ui.export.unknown');
  assert.equal(badge.getAttribute('title'), 'ui.export.job_line');
  frontend.context.renderExportState({ exports: [] });
  assert.equal(badge.hidden, true);
});

/* ---------- Health refresh ---------- */

test('becoming visible refreshes health without touching metrics', async () => {
  const frontend = await boot(loadFrontend());
  const metricsBefore = pending(frontend, '/api/metrics').length;
  frontend.documentListeners.visibilitychange();
  frontend.documentListeners.visibilitychange();
  assert.equal(pending(frontend, '/api/health').length, 1, 'a running refresh is not repeated');
  answer(pending(frontend, '/api/health')[0],
    health([{ level: 'warn', code: 'w', key: 'k', params: {} }]));
  await settle();
  assert.equal(frontend.element('status').className, 'status warn');
  assert.equal(pending(frontend, '/api/metrics').length, metricsBefore);
});

test('the interval refreshes health only while the page is visible', async () => {
  const frontend = await boot(loadFrontend());
  const timer = frontend.intervals[0];
  assert.equal(timer.ms, 15 * 60 * 1000);
  frontend.context.document.visibilityState = 'hidden';
  timer.callback();
  frontend.documentListeners.visibilitychange();
  assert.equal(pending(frontend, '/api/health').length, 0);
  frontend.context.document.visibilityState = 'visible';
  timer.callback();
  assert.equal(pending(frontend, '/api/health').length, 1);
});

test('a health answer older than a full reload is dropped', async () => {
  const frontend = await boot(loadFrontend());
  frontend.documentListeners.visibilitychange();
  frontend.element('reload').listeners.click();
  answer(pending(frontend, '/api/health')[0],
    health([{ level: 'error', code: 'e', key: 'k', params: {} }]));
  await settle();
  assert.notEqual(frontend.element('status').className, 'status error');
});

test('a failed health refresh is logged and frees the next one', async () => {
  const frontend = await boot(loadFrontend());
  const errors = [];
  frontend.context.console = { ...console, error: (...args) => errors.push(args) };
  frontend.documentListeners.visibilitychange();
  pending(frontend, '/api/health')[0].resolve({ ok: false, status: 500, json: async () => ({}) });
  await settle();
  assert.equal(errors.length, 1);
  assert.equal(errors[0][0], 'health refresh failed');
  frontend.documentListeners.visibilitychange();
  assert.equal(pending(frontend, '/api/health').length, 2);
});

test('no health refresh before the first data load', () => {
  const frontend = loadFrontend();
  frontend.documentListeners.visibilitychange();
  assert.equal(pending(frontend, '/api/health').length, 0);
});
