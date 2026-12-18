/* Tests for the projects, sessions, blocks and RTK tabs: loading and rendering. */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {
  FakeElement, loadFrontend, answer, elementChildren, childTexts,
} = require('./frontend-harness');

const run = (frontend, code) => vm.runInContext(code, frontend.context);
const stateOf = (frontend) => run(frontend, 'state');
const tick = () => new Promise(setImmediate);
const chartById = (frontend, id) => frontend.charts.filter(
  (chart) => chart.canvas === frontend.element(id) && !chart.destroyed)[0];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function sortHeader(key, first) {
  const th = new FakeElement('th');
  th.dataset.sort = key;
  if (first) th.dataset.sortFirst = first;
  return th;
}

// A click whose target sits inside the given header cell (or outside any).
const clickOn = (th) => ({ target: { closest: () => th } });

function projectsPayload() {
  return {
    coverage: { complete: false, noteCode: 'ui.coverage.partial', noteParams: {} },
    kpis: {
      projectCount: 2, topProject: 'big', topProjectCost: 9, topProjectShare: 0.9,
      totalCost: 10, totalTokens: 1000,
    },
    table: [
      { project: '/r/small', projectLabel: 'small', cost: 1, share: 0.1, tokens: 100, days: 1, costPerMillion: 10 },
      {
        project: '/r/big', projectLabel: 'big', cost: 9, share: 0.9, tokens: 900, days: 2, costPerMillion: 10,
        children: [
          { project: '/r/big', isMain: true, cost: 5, share: 0.5, tokens: 500, days: 2, costPerMillion: 10 },
          { project: '/r/big-wt', worktreeLabel: 'wt', cost: 3, share: 0.3, tokens: 300, days: 1, costPerMillion: 10 },
          { project: '/r/big', isRest: true, count: 2, cost: 1, share: 0.1, tokens: 100, days: 1, costPerMillion: 10 },
        ],
      },
    ],
    stacked: {
      labels: ['2026-09-01'],
      datasets: [
        { label: 'big', cost: [9], tokens: [900] },
        { isOther: true, cost: [1], tokens: [100] },
      ],
    },
  };
}

function sessionsPayload(overrides = {}) {
  return {
    coverage: { complete: true },
    kpis: {
      sessionCount: 2, medianCost: 1.5, maxCost: 2, maxSessionProject: 'app',
      medianDurationMinutes: 75,
    },
    histogram: { bounds: [1, 5], counts: [1, 1, 0], cost: [0.5, 2, 0] },
    rows: [
      {
        sessionId: 's1', first: '2026-09-01T10:00:00Z', durationMinutes: 45,
        project: '/a/app', projectLabel: 'app', modelsUsed: ['opus', 'gpt-5'],
        cost: 2, tokens: 12345,
      },
      {
        sessionId: 's2', first: null, durationMinutes: null, project: '/b/lib',
        projectLabel: 'lib', modelsUsed: [], cost: 0.5, tokens: 10,
      },
    ],
    projects: [
      { project: '/a/app', projectLabel: 'app', sessions: 1 },
      { project: '/b/lib', projectLabel: 'lib', sessions: 1 },
    ],
    page: { number: 1, size: 50, total: 2, pages: 2 },
    sort: { key: 'cost', dir: 'desc' },
    project: '',
    ...overrides,
  };
}

function blocksPayload(active) {
  return {
    coverage: { complete: true },
    kpis: {
      blockCount: 3, gapCount: 1, maxCost: 7, maxBlockStart: '2026-09-01T08:00:00Z',
      meanCost: 3, activeShare: 0.25,
    },
    active,
    timeline: {
      points: [
        { start: '2026-09-01T08:00:00Z', cost: 7, tokens: 700, burnRate: 1.2, isActive: false },
        { start: '2026-09-01T13:00:00Z', cost: 2, tokens: 200, burnRate: null, isActive: true },
      ],
    },
  };
}

function rtkPayload(coverage) {
  return {
    coverage,
    kpis: {
      savedTokens: 5000, savingsRate: 0.5, commands: 10, savedTokensPerCommand: 500,
      totalTimeMs: 1500, avgTimeMsPerCommand: 150,
    },
    months: [
      { month: '2026-08', commands: 4, inputTokens: 4000, savedTokens: 2000, savingsRate: 0.5 },
      { month: '2026-09', commands: 6, inputTokens: 6000, savedTokens: 3000, savingsRate: null },
    ],
    daily: { labels: ['2026-09-01'], savedTokens: [10], savingsRate: [0.5, null] },
  };
}

/* ---------- Projects ---------- */

test('projects tab shows KPIs, a coverage note and repo rows', () => {
  const frontend = loadFrontend();
  stateOf(frontend).projects = projectsPayload();
  run(frontend, 'renderProjects()');
  const panel = frontend.element('tab-projects');
  assert.equal(panel.children[0].className, 'coverage-note');
  assert.equal(panel.children[0].textContent, 'ui.coverage.partial');
  const kpis = elementChildren(frontend.element('projects-kpis'));
  assert.deepEqual(childTexts(kpis[1]), ['ui.projects.kpi.top', 'big', '9,00 $']);
  assert.equal(childTexts(kpis[2])[1], '90,0 %');
  const rows = elementChildren(frontend.select('#projects-table tbody'));
  assert.equal(rows.length, 2);
  assert.deepEqual(childTexts(rows[0]), ['\u25B8 big', '9,00 $', '90,0 %', '900', '2', '10,00 $']);
  assert.equal(rows[0].children[0].title, '/r/big');
  assert.equal(childTexts(rows[1])[0], 'small', 'a repo without worktrees has no toggle');
});

test('a second render replaces the coverage note instead of stacking it', () => {
  const frontend = loadFrontend();
  stateOf(frontend).projects = projectsPayload();
  run(frontend, 'renderProjects()');
  run(frontend, 'renderProjects()');
  assert.equal(frontend.element('tab-projects').children.length, 1);
  stateOf(frontend).projects.coverage = { complete: true };
  run(frontend, 'renderProjects()');
  assert.equal(frontend.element('tab-projects').children.length, 0);
});

test('the expand toggle shows worktree rows and keeps the state', () => {
  const frontend = loadFrontend();
  stateOf(frontend).projects = projectsPayload();
  run(frontend, 'renderProjects()');
  const toggle = () => elementChildren(
    elementChildren(frontend.select('#projects-table tbody'))[0].children[0])[0];
  assert.equal(toggle().getAttribute('aria-expanded'), 'false');
  toggle().listeners.click();
  let rows = elementChildren(frontend.select('#projects-table tbody'));
  assert.equal(rows.length, 5);
  assert.deepEqual(rows.slice(1, 4).map((row) => childTexts(row)[0]),
    ['ui.projects.main', 'wt', 'ui.projects.rest']);
  assert.equal(rows[1].className, 'subrow');
  assert.equal(toggle().getAttribute('aria-expanded'), 'true');
  assert.equal(toggle().getAttribute('aria-label'), 'ui.projects.collapse');
  toggle().listeners.click();
  rows = elementChildren(frontend.select('#projects-table tbody'));
  assert.equal(rows.length, 2);
});

test('a header click re-sorts the projects table and marks the column', () => {
  const costTh = sortHeader('cost');
  const nameTh = sortHeader('projectLabel', 'asc');
  const frontend = loadFrontend('', {
    all: { '#projects-table thead th[data-sort]': [costTh, nameTh] },
  });
  stateOf(frontend).projects = projectsPayload();
  run(frontend, 'renderProjects()');
  assert.equal(costTh.getAttribute('aria-sort'), 'descending');
  assert.equal(nameTh.getAttribute('aria-sort'), 'none');
  const head = frontend.select('#projects-table thead');
  head.listeners.click(clickOn(nameTh));
  assert.equal(nameTh.getAttribute('aria-sort'), 'ascending');
  assert.equal(costTh.getAttribute('aria-sort'), 'none');
  const rows = elementChildren(frontend.select('#projects-table tbody'));
  assert.equal(childTexts(rows[0])[0], '\u25B8 big');
  head.listeners.click(clickOn(nameTh));
  assert.equal(nameTh.getAttribute('aria-sort'), 'descending');
  assert.equal(childTexts(elementChildren(frontend.select('#projects-table tbody'))[0])[0], 'small');
  head.listeners.click(clickOn(null));
  assert.equal(nameTh.getAttribute('aria-sort'), 'descending', 'a click beside the headers is ignored');
});

test('projects chart follows the measure', () => {
  const frontend = loadFrontend('', { charts: true });
  stateOf(frontend).projects = projectsPayload();
  run(frontend, 'renderProjects()');
  let chart = chartById(frontend, 'chart-projects');
  assert.deepEqual(chart.config.data.datasets.map((s) => s.label), ['big', 'ui.projects.other']);
  assert.deepEqual([...chart.config.data.datasets[0].data], [9]);
  assert.equal(chart.config.options.plugins.tooltip.callbacks
    .label({ dataset: { label: 'big' }, parsed: { y: 9 } }), 'big: 9,00 $');
  assert.equal(chart.config.options.plugins.tooltip.callbacks
    .label({ dataset: { label: 'big' }, parsed: { y: null } }), null);
  stateOf(frontend).measure = 'tokens';
  run(frontend, 'renderProjects()');
  chart = chartById(frontend, 'chart-projects');
  assert.deepEqual([...chart.config.data.datasets[0].data], [900]);
  assert.equal(chart.config.options.scales.y.title.text, 'ui.measure.tokens');
});

test('switching to the projects tab requests and renders the projects', async () => {
  const frontend = loadFrontend();
  run(frontend, "setTab('projects')");
  assert.equal(frontend.element('tab-projects').hidden, false);
  assert.equal(frontend.element('tab-overview').hidden, true);
  const request = frontend.responses.find((r) => r.url.startsWith('/api/projects'));
  assert.ok(request);
  answer(request, projectsPayload());
  await tick();
  assert.equal(elementChildren(frontend.select('#projects-table tbody')).length, 2);
});

test('blocks and rtk tabs render their answers after loading', async () => {
  const frontend = loadFrontend();
  frontend.context.window.I18N.de.months = MONTHS;
  run(frontend, "setTab('blocks')");
  answer(frontend.responses.find((r) => r.url.startsWith('/api/blocks')), blocksPayload(null));
  await tick();
  assert.equal(elementChildren(frontend.element('blocks-kpis')).length, 4);
  run(frontend, "setTab('rtk')");
  answer(frontend.responses.find((r) => r.url.startsWith('/api/rtk')), rtkPayload(null));
  await tick();
  assert.equal(elementChildren(frontend.select('#rtk-month-table tbody')).length, 2);
});

test('a failing tab request shows the fatal error', async () => {
  const frontend = loadFrontend();
  run(frontend, "setTab('blocks')");
  const request = frontend.responses.find((r) => r.url.startsWith('/api/blocks'));
  request.resolve({ ok: false, status: 503, json: async () => ({ code: 'http.unavailable', params: {} }) });
  await tick();
  await tick();
  assert.equal(frontend.element('status-line').textContent, 'ui.error.prefixhttp.unavailable');
  assert.equal(frontend.element('status').className, 'status error');
});

test('an answer that is not JSON reports ui.error.not_json', async () => {
  const frontend = loadFrontend();
  run(frontend, "setTab('rtk')");
  const request = frontend.responses.find((r) => r.url.startsWith('/api/rtk'));
  request.resolve({ ok: false, status: 502, json: async () => { throw new Error('html'); } });
  await tick();
  await tick();
  assert.equal(frontend.element('status-line').textContent, 'ui.error.prefixui.error.not_json');
});

test('an unknown tab name is ignored', () => {
  const frontend = loadFrontend();
  run(frontend, "setTab('nope')");
  assert.equal(stateOf(frontend).tab, 'overview');
});

/* ---------- Sessions ---------- */

test('sessions tab renders KPIs, rows, project options and pager', () => {
  const frontend = loadFrontend();
  stateOf(frontend).sessions = sessionsPayload();
  run(frontend, 'renderSessions()');
  const kpis = elementChildren(frontend.element('sessions-kpis'));
  assert.deepEqual(childTexts(kpis[2]), ['ui.sessions.kpi.top', '2,00 $', 'app']);
  assert.equal(childTexts(kpis[3])[1], 'ui.duration.hours');
  const rows = elementChildren(frontend.select('#sessions-table tbody'));
  assert.equal(rows.length, 2);
  const first = elementChildren(rows[0]);
  assert.equal(first[0].title, 's1');
  assert.equal(first[1].textContent, 'ui.duration.minutes');
  assert.equal(first[1].className, 'num');
  assert.equal(first[2].title, '/a/app');
  assert.equal(first[3].textContent, 'opus, gpt-5');
  assert.equal(first[5].textContent, '12.345');
  assert.deepEqual(childTexts(rows[1]).slice(0, 2), ['–', '–']);
  const select = frontend.element('session-project');
  assert.deepEqual(elementChildren(select).map((o) => o.value), ['', '/a/app', '/b/lib']);
  assert.equal(frontend.element('sessions-prev').disabled, true);
  assert.equal(frontend.element('sessions-next').disabled, false);
  assert.equal(frontend.element('sessions-pager-status').textContent, 'ui.sessions.pager.status');
});

test('an empty sessions page shows the empty row', () => {
  const frontend = loadFrontend();
  stateOf(frontend).sessions = sessionsPayload({
    rows: [], page: { number: 1, size: 50, total: 0, pages: 1 },
  });
  run(frontend, 'renderSessions()');
  const rows = elementChildren(frontend.select('#sessions-table tbody'));
  assert.equal(rows.length, 1);
  assert.equal(rows[0].children[0].colSpan, 6);
  assert.equal(rows[0].textContent, 'ui.sessions.empty');
  assert.equal(frontend.element('sessions-next').disabled, true);
});

test('sessions pager, project select and sort request the new view', async () => {
  const frontend = loadFrontend();
  stateOf(frontend).data = { models: [] };
  const sessionsUrls = () => frontend.requests.filter((u) => u.startsWith('/api/sessions'));

  frontend.element('sessions-next').listeners.click();
  assert.equal(sessionsUrls().at(-1), '/api/sessions?page=2');
  assert.equal(frontend.location.hash, '#page=2');

  frontend.element('sessions-prev').listeners.click();
  assert.equal(sessionsUrls().at(-1), '/api/sessions');

  frontend.element('session-project').listeners.change({ target: { value: '/a/app' } });
  assert.equal(sessionsUrls().at(-1), '/api/sessions?project=%2Fa%2Fapp');

  const th = sortHeader('start', 'asc');
  const head = frontend.select('#sessions-table thead');
  head.listeners.click(clickOn(th));
  assert.equal(sessionsUrls().at(-1), '/api/sessions?project=%2Fa%2Fapp&sort=start&dir=asc');
  head.listeners.click(clickOn(th));
  assert.equal(sessionsUrls().at(-1), '/api/sessions?project=%2Fa%2Fapp&sort=start');
  const count = sessionsUrls().length;
  head.listeners.click(clickOn(null));
  assert.equal(sessionsUrls().length, count);
});

test('a clamped page number from the server corrects the view and the hash', async () => {
  const frontend = loadFrontend();
  stateOf(frontend).data = { models: [] };
  stateOf(frontend).sessionsView = { project: '', sort: 'cost', dir: 'desc', page: 9 };
  const pending = run(frontend, 'loadSessions(false)');
  const request = frontend.responses.find((r) => r.url.startsWith('/api/sessions'));
  answer(request, sessionsPayload({ page: { number: 2, size: 50, total: 60, pages: 2 } }));
  await pending;
  assert.equal(stateOf(frontend).sessionsView.page, 2);
  assert.equal(frontend.location.hash, '#page=2');
  assert.equal(frontend.element('sessions-next').disabled, true);
});

test('sessions histogram switches between cost and count', () => {
  const frontend = loadFrontend('', { charts: true });
  stateOf(frontend).sessions = sessionsPayload();
  run(frontend, 'renderSessions()');
  let chart = chartById(frontend, 'chart-sessions');
  assert.deepEqual([...chart.config.data.labels],
    ['ui.sessions.hist.below', 'ui.sessions.hist.between', 'ui.sessions.hist.above']);
  assert.deepEqual([...chart.config.data.datasets[0].data], [0.5, 2, 0]);
  assert.equal(chart.config.options.plugins.tooltip.callbacks.label({ dataIndex: 1 }),
    'ui.sessions.hist.tooltip');
  assert.equal(chart.config.options.scales.y.title.text, 'ui.sessions.hist.axis.cost');
  stateOf(frontend).measure = 'tokens';
  run(frontend, 'renderSessions()');
  chart = chartById(frontend, 'chart-sessions');
  assert.deepEqual([...chart.config.data.datasets[0].data], [1, 1, 0]);
  assert.equal(chart.config.options.scales.y.title.text, 'ui.sessions.hist.axis.count');
});

/* ---------- Blocks ---------- */

test('blocks tab shows KPIs and the active block with projection', () => {
  const frontend = loadFrontend();
  stateOf(frontend).blocks = blocksPayload({
    start: '2026-09-01T13:00:00Z', cost: 2, burnRate: 1, projectionCost: 4,
    projectionRemainingMinutes: 120,
  });
  run(frontend, 'renderBlocks()');
  const kpis = elementChildren(frontend.element('blocks-kpis'));
  assert.deepEqual(childTexts(kpis[0]), ['ui.blocks.kpi.count', '3', 'ui.blocks.kpi.gaps']);
  assert.equal(childTexts(kpis[1])[2].length > 0, true, 'start of the top block is shown');
  assert.equal(childTexts(kpis[3])[1], '25,0 %');
  const active = frontend.element('blocks-active');
  assert.equal(active.hidden, false);
  assert.equal(active.textContent, 'ui.blocks.active.line');
});

test('blocks tab without an active block hides the line and dashes the share', () => {
  const frontend = loadFrontend();
  const payload = blocksPayload(null);
  payload.kpis.activeShare = null;
  payload.kpis.maxBlockStart = null;
  stateOf(frontend).blocks = payload;
  frontend.element('blocks-active').textContent = 'stale';
  run(frontend, 'renderBlocks()');
  const kpis = elementChildren(frontend.element('blocks-kpis'));
  assert.equal(childTexts(kpis[1])[2], '');
  assert.equal(childTexts(kpis[3])[1], '–');
  assert.equal(frontend.element('blocks-active').hidden, true);
  assert.equal(frontend.element('blocks-active').textContent, '');
});

test('an active block without projection still renders its line', () => {
  const frontend = loadFrontend();
  frontend.context.window.I18N.de.strings = new Proxy({}, {
    get: (_t, key) => (key === 'ui.blocks.active.line' ? '{projection}' : String(key)),
    getOwnPropertyDescriptor: () => ({ configurable: true, enumerable: true, value: '' }),
  });
  stateOf(frontend).blocks = blocksPayload({
    start: '2026-09-01T13:00:00Z', cost: 2, burnRate: 1, projectionCost: null,
  });
  run(frontend, 'renderBlocks()');
  assert.equal(frontend.element('blocks-active').textContent, 'ui.blocks.active.noprojection');
});

test('blocks chart marks the active block and adds the burn rate line', () => {
  const frontend = loadFrontend('', { charts: true });
  stateOf(frontend).blocks = blocksPayload(null);
  run(frontend, 'renderBlocks()');
  let chart = chartById(frontend, 'chart-blocks');
  const [bars, line] = chart.config.data.datasets;
  assert.deepEqual([...bars.data], [7, 2]);
  assert.notEqual(bars.backgroundColor[0], bars.backgroundColor[1]);
  assert.deepEqual([...line.data], [1.2, null]);
  assert.equal(chart.config.options.scales.y1.ticks.callback(3), '3 $');
  stateOf(frontend).measure = 'tokens';
  run(frontend, 'renderBlocks()');
  chart = chartById(frontend, 'chart-blocks');
  assert.deepEqual([...chart.config.data.datasets[0].data], [700, 200]);
  assert.equal(chart.config.data.datasets[0].label, 'ui.blocks.chart.tokens');
});

/* ---------- RTK ---------- */

test('rtk tab shows KPIs, month rows and the coverage note', () => {
  const frontend = loadFrontend();
  frontend.context.window.I18N.de.months = MONTHS;
  stateOf(frontend).rtk = rtkPayload({ complete: true, from: '2026-08-01', to: '2026-09-30' });
  run(frontend, 'renderRtk()');
  const kpis = elementChildren(frontend.element('rtk-kpis'));
  assert.equal(childTexts(kpis[0])[1], '5.000');
  assert.equal(childTexts(kpis[1])[1], '50,0 %');
  assert.equal(childTexts(kpis[3])[1], '1,5 s');
  const rows = elementChildren(frontend.select('#rtk-month-table tbody'));
  assert.deepEqual(childTexts(rows[0]), ['Aug 2026', '4', '4.000', '2.000', '50,0 %']);
  assert.equal(childTexts(rows[1])[4], '–');
  assert.equal(frontend.element('rtk-note-coverage').textContent, 'ui.rtk.note.coverage');
  assert.equal(frontend.element('rtk-note-kind').textContent, 'ui.rtk.note.kind');
});

test('rtk tab without coverage range says there is no data', () => {
  const frontend = loadFrontend();
  frontend.context.window.I18N.de.months = MONTHS;
  const payload = rtkPayload(null);
  payload.kpis.savingsRate = null;
  stateOf(frontend).rtk = payload;
  run(frontend, 'renderRtk()');
  assert.equal(frontend.element('rtk-note-coverage').textContent, 'ui.rtk.note.nodata');
  assert.equal(childTexts(elementChildren(frontend.element('rtk-kpis'))[1])[1], '–');
});

test('rtk durations pick ms, seconds or minutes', () => {
  const { context } = loadFrontend();
  assert.equal(context.formatRtkDuration(null), '–');
  assert.equal(context.formatRtkDuration(250), '250 ms');
  assert.equal(context.formatRtkDuration(12500), '12,5 s');
  assert.equal(context.formatRtkDuration(180000), 'ui.duration.minutes');
});

test('rtk chart scales the savings rate to percent', () => {
  const frontend = loadFrontend('', { charts: true });
  frontend.context.window.I18N.de.months = MONTHS;
  stateOf(frontend).rtk = rtkPayload({ complete: true });
  run(frontend, 'renderRtk()');
  const chart = chartById(frontend, 'chart-rtk');
  assert.deepEqual([...chart.config.data.datasets[1].data], [50, null]);
  assert.equal(chart.config.options.scales.y1.ticks.callback(40), '40 %');
});

test('the measure switch redraws the loaded tab without a new request', () => {
  const frontend = loadFrontend('', { charts: true });
  frontend.context.window.I18N.de.months = MONTHS;
  run(frontend, "applyTab('rtk')");
  stateOf(frontend).rtk = rtkPayload({ complete: true });
  const before = frontend.requests.length;
  frontend.element('measure').listeners.change({ target: { value: 'tokens' } });
  assert.equal(stateOf(frontend).measure, 'tokens');
  assert.equal(frontend.requests.length, before);
  assert.ok(chartById(frontend, 'chart-rtk'));
});

test('redrawActiveTab draws every loaded tab', () => {
  const frontend = loadFrontend();
  frontend.context.window.I18N.de.months = MONTHS;
  const s = stateOf(frontend);
  s.projects = projectsPayload();
  s.sessions = sessionsPayload();
  s.blocks = blocksPayload(null);
  s.rtk = rtkPayload(null);
  [['projects', 'projects-kpis'], ['sessions', 'sessions-kpis'],
    ['blocks', 'blocks-kpis'], ['rtk', 'rtk-kpis']].forEach(([tab, id]) => {
    run(frontend, `applyTab('${tab}'); redrawActiveTab()`);
    assert.equal(elementChildren(frontend.element(id)).length, 4, tab);
  });
});
