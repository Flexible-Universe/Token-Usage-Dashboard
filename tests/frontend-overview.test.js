/* Tests for the overview tab: KPIs, projection, tables and chart configs. */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {
  FakeElement, loadFrontend, metricsPayload, elementChildren, childTexts,
} = require('./frontend-harness');

const run = (frontend, code) => vm.runInContext(code, frontend.context);

function fullMetrics() {
  return {
    ...metricsPayload('2026-09-01'),
    summary: {
      daysWithData: 3, totalCost: 1234.5, firstDay: '2026-09-01', lastDay: '2026-09-03',
      totalTokens: 2000000, outputTokens: 50000, missingDays: 0, calendarDays: 3,
      medianCostPerDay: 10, meanCostPerDay: 11,
      maxCostDay: { value: 20, date: '2026-09-02', totalTokens: 900 },
      minCostDay: { value: 1.5, date: '2026-09-03' },
      costPerMillionTokens: 0.6172,
      minCostPerMillionTokens: { value: 0.1, date: '2026-09-01' },
      maxCostPerMillionTokens: { value: 0.9, date: '2026-09-02' },
      contextReloadFactor: 12.34,
    },
    months: [
      { month: '2026-09', days: 3, totalTokens: 1500000, totalCost: 1000, costPerMillionTokens: 0.5 },
      { month: '2026-08', days: 1, totalTokens: 500000, totalCost: 234.5, costPerMillionTokens: 0.4 },
    ],
    cumulativeByMonth: {
      labels: [1, 2, 3],
      series: [{ month: '2026-09', data: [1, 2, null] }],
    },
    dailySeries: {
      labels: ['2026-09-01', '2026-09-02', '2026-09-03'],
      cost: [1, 2, 3], tokens: [10, 20, 30], outputTokens: [1, 2, 3],
      costPerMillionTokens: [0.1, null, 0.3], costPerMillionTokensMA7: [0.1, 0.2, 0.3],
      contextReloadFactor: [5, null, 7],
    },
    stackedByModel: {
      labels: ['2026-09-01'],
      datasets: [
        { model: 'opus', cost: [2], tokens: [20] },
        { isOther: true, cost: [1], tokens: [10] },
      ],
    },
    models: [
      {
        model: 'opus', agent: 'claude', cost: 1000, costShare: 81, totalTokens: 1500000,
        outputTokens: 40000, costPerMillionOutputTokens: 25, costPerMillionTokens: 0.667,
        contextReloadFactor: 10, days: 3, firstDay: '2026-09-01', lastDay: '2026-09-03',
      },
      {
        model: 'gpt-5', agent: 'codex', cost: 234.5, costShare: 19, totalTokens: 500000,
        outputTokens: 10000, costPerMillionOutputTokens: null, costPerMillionTokens: 0.469,
        contextReloadFactor: null, days: 1, firstDay: '2026-08-31', lastDay: '2026-08-31',
      },
    ],
    pareto: {
      labels: ['opus', 'gpt-5'], cost: [1000, 234.5], tokens: [1500000, 500000],
      cumulativePercent: [81, 100],
    },
    timeline: [
      { model: 'opus', firstDay: '2026-09-01', lastDay: '2026-09-03', days: 3 },
    ],
    topDays: [
      {
        date: '2026-09-02', totalCost: 20, totalTokens: 900, costPerMillionTokens: 0.5,
        models: [{ model: 'opus', cost: 15, totalTokens: 600 }, { model: 'gpt-5', cost: 5, totalTokens: 300 }],
      },
      { date: '2026-09-01', totalCost: 30, totalTokens: 100, costPerMillionTokens: 0.3, models: [] },
    ],
    projection: {
      month: '2026-09', daysWithData: 3, daysInMonth: 30, actualCost: 30,
      meanCostPerDay: 10, projectedCost: 300,
    },
    agentSplit: {
      labels: ['2026-09-01'],
      datasets: [
        { label: 'claude', cost: [1], tokens: [10] },
        { label: 'codex', cost: [2], tokens: [20] },
        { label: 'other', cost: [3], tokens: [30] },
      ],
      firstAgentsDate: '2026-09-01',
    },
  };
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function withMetrics(options = {}) {
  const frontend = loadFrontend('', options);
  frontend.context.window.I18N.de.months = MONTHS;
  run(frontend, 'state').metrics = fullMetrics();
  run(frontend, 'renderMetrics()');
  return frontend;
}

const chartById = (frontend, id) => frontend.charts.filter(
  (chart) => chart.canvas === frontend.element(id) && !chart.destroyed)[0];

test('KPIs show the formatted totals', () => {
  const frontend = withMetrics();
  const html = frontend.element('kpis').innerHTML;
  assert.match(html, /1\.234,50 \$/);
  assert.match(html, /2\.000\.000/);
  assert.match(html, /0,617 \$/);
  assert.match(html, /12,3/);
  assert.match(html, /ui\.overview\.kpi\.cpm\.sub/);
});

test('KPIs without data days show the placeholder card', () => {
  const frontend = loadFrontend();
  run(frontend, 'state').metrics = metricsPayload('2026-09-01');
  run(frontend, 'renderMetrics()');
  const html = frontend.element('kpis').innerHTML;
  assert.match(html, /ui\.overview\.kpi\.nodata/);
  assert.ok(!html.includes('ui.common.kpi.totalcost'));
  assert.equal(frontend.element('projection').hidden, true);
});

test('KPIs leave the cpm range empty without a minimum', () => {
  const frontend = loadFrontend();
  const metrics = fullMetrics();
  metrics.summary.minCostPerMillionTokens = null;
  run(frontend, 'state').metrics = metrics;
  run(frontend, 'renderMetrics()');
  assert.ok(!frontend.element('kpis').innerHTML.includes('ui.overview.kpi.cpm.sub'));
});

test('projection line shows the projected cost', () => {
  const frontend = withMetrics();
  const box = frontend.element('projection');
  assert.equal(box.hidden, false);
  assert.deepEqual(childTexts(box), [
    'ui.overview.projection.lead', ' ui.overview.projection.body', ' 300,00 $',
    'ui.overview.projection.tail',
  ]);
});

test('model table renders one row per model in cost order', () => {
  const frontend = withMetrics();
  const rows = elementChildren(frontend.select('#model-table tbody'));
  assert.equal(rows.length, 2);
  const first = childTexts(rows[0]);
  assert.equal(first[0], ' opus');
  assert.equal(first[1], 'claude');
  assert.equal(first[2], '1.000,00 $');
  assert.equal(first[3], '81,0 %');
  assert.equal(first[8], '10,0');
  const second = childTexts(rows[1]);
  assert.equal(second[6], '–', 'a missing cost per output token is a dash');
  assert.equal(second[8], '–');
  const swatch = elementChildren(rows[0].children[0])[0];
  assert.equal(swatch.className, 'swatch');
  assert.ok(swatch.style.background.startsWith('#'));
});

test('month table adds a sum row only for more than one month', () => {
  const frontend = withMetrics();
  const rows = elementChildren(frontend.select('#month-table tbody'));
  assert.equal(rows.length, 3);
  assert.match(rows[0].innerHTML, /Aug 2026/, 'months ascend by default');
  assert.match(rows[1].innerHTML, /1\.000,00 \$/);
  assert.match(rows[2].innerHTML, /ui\.common\.sum/);
  assert.match(rows[2].innerHTML, /1\.234,50 \$/);

  const single = loadFrontend();
  const metrics = fullMetrics();
  metrics.months = metrics.months.slice(0, 1);
  run(single, 'state').metrics = metrics;
  run(single, 'renderMonthTable(state.metrics)');
  assert.equal(elementChildren(single.select('#month-table tbody')).length, 1);
});

test('top days list the model breakdown as tags', () => {
  const frontend = withMetrics();
  const rows = elementChildren(frontend.select('#topdays-table tbody'));
  assert.equal(rows.length, 2);
  assert.equal(childTexts(rows[0])[1], '30,00 $', 'sorted by cost, highest first');
  const breakdown = elementChildren(rows[1]).at(-1);
  assert.equal(breakdown.className, 'breakdown');
  const tags = elementChildren(breakdown);
  assert.equal(tags.length, 2);
  assert.equal(tags[0].textContent, ' opus: 15,00 $ / 600 Tokens');
  assert.equal(breakdown.textContent,
    ' opus: 15,00 $ / 600 Tokens  gpt-5: 5,00 $ / 300 Tokens');
});

test('agents note names the first day of real agent data', () => {
  const frontend = withMetrics();
  assert.equal(frontend.element('agents-note').textContent, 'ui.overview.agents.note.from');
  const derived = loadFrontend();
  run(derived, 'state').metrics = metricsPayload('2026-09-01');
  run(derived, 'renderAgentsNote(state.metrics)');
  assert.equal(derived.element('agents-note').textContent, 'ui.overview.agents.note.derived');
});

test('without Chart.js every canvas box gets the fallback text', () => {
  const boxes = [new FakeElement()];
  const frontend = loadFrontend('', { all: { '.canvas-box': boxes } });
  assert.match(boxes[0].innerHTML, /chart-fallback/);
  assert.match(boxes[0].innerHTML, /ui\.chart\.fallback/);
  run(frontend, 'state').metrics = fullMetrics();
  run(frontend, 'renderMetrics()');
  assert.equal(frontend.charts.length, 0);
});

test('with Chart.js the overview mounts all seven charts', () => {
  const frontend = withMetrics({ charts: true });
  ['chart-cumulative', 'chart-stacked', 'chart-cpm', 'chart-pareto', 'chart-timeline',
    'chart-reload', 'chart-agents'].forEach((id) => {
    assert.ok(chartById(frontend, id), id);
  });
});

test('a redraw destroys the previous chart on the same canvas', () => {
  const frontend = withMetrics({ charts: true });
  const before = chartById(frontend, 'chart-cpm');
  run(frontend, 'renderCharts(state.metrics)');
  assert.equal(before.destroyed, true);
  assert.notEqual(chartById(frontend, 'chart-cpm'), before);
});

test('cumulative chart labels days and formats dollars', () => {
  const chart = chartById(withMetrics({ charts: true }), 'chart-cumulative');
  assert.equal(chart.config.data.labels.length, 3);
  assert.equal(chart.config.data.datasets[0].label, 'Sep 2026');
  const options = chart.config.options;
  assert.equal(options.plugins.tooltip.callbacks.label({ dataset: { label: 'Sep' }, parsed: { y: 2.5 } }),
    'Sep: 2,50 $');
  assert.equal(options.scales.y.ticks.callback(1200), '1.200 $');
});

test('stacked chart uses the measure and colours the rest bucket grey', () => {
  const frontend = withMetrics({ charts: true });
  let chart = chartById(frontend, 'chart-stacked');
  const sets = chart.config.data.datasets;
  assert.deepEqual(sets.map((s) => s.label), ['opus', 'ui.models.other']);
  assert.equal(sets[1].backgroundColor, '#8b8b8b');
  assert.deepEqual([...sets[0].data], [2]);
  assert.deepEqual(chart.config.data.labels, ['01.09.2026']);
  const callbacks = chart.config.options.plugins.tooltip.callbacks;
  assert.equal(callbacks.label({ dataset: { label: 'opus' }, parsed: { y: null } }), null);
  assert.equal(callbacks.label({ dataset: { label: 'opus' }, parsed: { y: 3 } }), 'opus: 3,00 $');
  assert.equal(chart.config.options.scales.y.ticks.callback(5), '5 $');

  run(frontend, 'state').measure = 'tokens';
  run(frontend, 'renderCharts(state.metrics)');
  chart = chartById(frontend, 'chart-stacked');
  assert.deepEqual([...chart.config.data.datasets[0].data], [20]);
  assert.equal(chart.config.options.scales.y.ticks.callback(5000), '5.000');
  assert.equal(chart.config.options.plugins.tooltip.callbacks
    .label({ dataset: { label: 'opus' }, parsed: { y: 5000 } }), 'opus: 5.000');
});

test('cost per million chart formats three digits in the tooltip', () => {
  const chart = chartById(withMetrics({ charts: true }), 'chart-cpm');
  assert.equal(chart.config.data.datasets.length, 2);
  const options = chart.config.options;
  assert.equal(options.plugins.tooltip.callbacks.label({ dataset: { label: 'd' }, parsed: { y: 0.1234 } }),
    'd: 0,123 $');
  assert.equal(options.scales.y.ticks.callback(0.5), '0,50 $');
});

test('pareto chart switches values and tooltip with the measure', () => {
  const frontend = withMetrics({ charts: true });
  let chart = chartById(frontend, 'chart-pareto');
  assert.deepEqual([...chart.config.data.datasets[0].data], [1000, 234.5]);
  const callbacks = chart.config.options.plugins.tooltip.callbacks;
  assert.equal(callbacks.label({ dataset: { yAxisID: 'y1' }, parsed: { y: 81 } }),
    'ui.overview.pareto.tooltip');
  assert.equal(callbacks.label({ dataset: { yAxisID: 'y' }, parsed: { y: 10 } }),
    'ui.measure.cost: 10,00 $');
  assert.equal(chart.config.options.scales.y.ticks.callback(10), '10 $');
  assert.equal(chart.config.options.scales.y1.ticks.callback(50), '50 %');

  run(frontend, 'state').measure = 'tokens';
  run(frontend, 'renderCharts(state.metrics)');
  chart = chartById(frontend, 'chart-pareto');
  assert.deepEqual([...chart.config.data.datasets[0].data], [1500000, 500000]);
  assert.equal(chart.config.options.scales.y.ticks.callback(10), '10');
});

test('timeline chart maps days to bar ranges from the first day', () => {
  const chart = chartById(withMetrics({ charts: true }), 'chart-timeline');
  assert.deepEqual(JSON.parse(JSON.stringify(chart.config.data.datasets[0].data)), [[0, 3]]);
  const options = chart.config.options;
  assert.equal(options.scales.x.ticks.callback(1), '02.09.2026');
  assert.equal(options.plugins.tooltip.callbacks.label({ dataIndex: 0 }),
    'ui.overview.timeline.tooltip');
});

test('an empty timeline mounts an empty chart', () => {
  const frontend = loadFrontend('', { charts: true });
  run(frontend, 'state').metrics = { ...fullMetrics(), timeline: [] };
  run(frontend, 'renderTimeline(state.metrics)');
  const chart = chartById(frontend, 'chart-timeline');
  assert.equal(chart.config.data.labels.length, 0);
});

test('reload chart tooltip and ticks', () => {
  const chart = chartById(withMetrics({ charts: true }), 'chart-reload');
  const options = chart.config.options;
  assert.equal(options.plugins.tooltip.callbacks.label({ parsed: { y: 4.25 } }),
    'ui.overview.reload.axis 4,3');
  assert.equal(options.scales.y.ticks.callback(4), '4');
});

test('agents chart translates known agents and keeps unknown labels', () => {
  const frontend = withMetrics({ charts: true });
  const chart = chartById(frontend, 'chart-agents');
  assert.deepEqual(chart.config.data.datasets.map((s) => s.label),
    ['ui.agent.claude', 'ui.agent.codex', 'other']);
  const callbacks = chart.config.options.plugins.tooltip.callbacks;
  assert.equal(callbacks.label({ dataset: { label: 'x' }, parsed: { y: null } }), null);
  assert.equal(callbacks.label({ dataset: { label: 'x' }, parsed: { y: 1 } }), 'x: 1,00 $');
  run(frontend, 'state').measure = 'tokens';
  run(frontend, 'renderAgents(state.metrics)');
  assert.deepEqual([...chartById(frontend, 'chart-agents').config.data.datasets[0].data], [10]);
});

test('a missing canvas mounts nothing', () => {
  const frontend = loadFrontend('', { charts: true });
  frontend.context.document.getElementById = () => null;
  run(frontend, "mount('nowhere', { type: 'bar' })");
  assert.equal(frontend.charts.length, 0);
});
