/* Tests for the relative periods (last 3, 6, 9 months) and the default period. */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { loadFrontend, answer } = require('./frontend-harness');

const MODELS = ['claude-opus-4-1', 'gpt-5'];
const DATA = {
  directory: '/d',
  files: [],
  months: ['2026-08', '2026-09'],
  models: MODELS,
  range: { from: '2026-08-01', to: '2026-09-14' },
  health: {
    filesAccepted: 2, filesFound: 2, daysLoaded: 10, tokenSumOk: 10,
    tokenSumFailed: 0, costSumOk: 10, costSumFailed: 0,
    fileChecks: [], issues: [], exports: [],
  },
};

const tick = () => new Promise(setImmediate);
const plain = (value) => JSON.parse(JSON.stringify(value));
const metricsRequests = (frontend) =>
  frontend.requests.filter((url) => url.startsWith('/api/metrics'));

async function boot(hash = '', extra = {}) {
  const frontend = loadFrontend(hash);
  answer(frontend.responses.find((r) => r.url === '/api/data'), { ...DATA, ...extra });
  await tick();
  await tick();
  return frontend;
}

// Local-time dates, as app.js builds them.
const day = (year, month, date) => new Date(year, month - 1, date);

test('lastMonthsRange: month start, month end and year change', () => {
  const { context } = loadFrontend();
  const range = (count, date) => plain(context.lastMonthsRange(count, date));
  assert.deepEqual(range(3, day(2026, 9, 1)), { from: '2026-07-01', to: '2026-09-01' });
  assert.deepEqual(range(6, day(2026, 9, 30)), { from: '2026-04-01', to: '2026-09-30' });
  assert.deepEqual(range(3, day(2027, 2, 15)), { from: '2026-12-01', to: '2027-02-15' });
  assert.deepEqual(range(9, day(2026, 3, 31)), { from: '2025-07-01', to: '2026-03-31' });
  assert.deepEqual(range(6, day(2026, 1, 31)), { from: '2025-08-01', to: '2026-01-31' });
});

test('selecting last6 requests the range from the first of five months back', async () => {
  const frontend = await boot();
  frontend.element('period').listeners.change({ target: { value: 'last6' } });
  const expected = vm.runInContext('lastMonthsRange(6, new Date())', frontend.context);
  assert.equal(
    metricsRequests(frontend).at(-1),
    `/api/metrics?from=${expected.from}&to=${expected.to}`);
  assert.equal(frontend.element('date-from').disabled, true);
  assert.equal(frontend.element('date-to').disabled, true);
  assert.equal(frontend.element('date-from').value, expected.from);
  assert.equal(frontend.element('date-to').value, expected.to);
});

test('period options: all, last 3/6/9, months, custom', async () => {
  const frontend = await boot();
  assert.deepEqual(
    frontend.element('period').options.map((o) => o.value),
    ['all', 'last3', 'last6', 'last9', '2026-08', '2026-09', 'custom']);
});

test('an empty hash applies the default period and writes no period', async () => {
  const frontend = await boot('', { defaultPeriod: 'last3' });
  assert.equal(vm.runInContext('state.period', frontend.context), 'last3');
  assert.equal(frontend.element('period').value, 'last3');
  assert.ok(!frontend.location.hash.includes('period'));
  const expected = vm.runInContext('lastMonthsRange(3, new Date())', frontend.context);
  assert.equal(
    metricsRequests(frontend).at(-1),
    `/api/metrics?from=${expected.from}&to=${expected.to}`);
});

test('period=all in the hash beats the default period', async () => {
  const frontend = await boot('#period=all', { defaultPeriod: 'last3' });
  assert.equal(vm.runInContext('state.period', frontend.context), 'all');
  assert.equal(frontend.location.hash, '#period=all');
});

test('last9 in the hash is accepted without a warning', async () => {
  const { context } = loadFrontend();
  const resolved = context.resolveView(context.parseViewHash('#period=last9'), DATA);
  assert.equal(resolved.view.period, 'last9');
  assert.deepEqual(plain(resolved.fallbacks), []);
});

test('last12 falls back to the default with a warning', () => {
  const { context } = loadFrontend();
  const raw = context.parseViewHash('#period=last12');
  assert.equal(raw.period, null);
  const resolved = context.resolveView(raw, { ...DATA, defaultPeriod: 'last6' });
  assert.equal(resolved.view.period, 'last6');
  assert.deepEqual(plain(resolved.fallbacks), ['period']);
});

test('an unknown month falls back to the default', () => {
  const { context } = loadFrontend();
  const resolved = context.resolveView(
    context.parseViewHash('#period=2020-01'), { ...DATA, defaultPeriod: 'last3' });
  assert.equal(resolved.view.period, 'last3');
  assert.deepEqual(plain(resolved.fallbacks), ['period']);
});

test('an unusable defaultPeriod counts as all', () => {
  const { context } = loadFrontend();
  const raw = context.parseViewHash('');
  assert.equal(context.resolveView(raw, { ...DATA, defaultPeriod: 'last12' }).view.period, 'all');
  assert.equal(context.resolveView(raw, DATA).view.period, 'all');
});

test('formatViewHash leaves out the default period only', () => {
  const { context } = loadFrontend();
  const view = (period) => ({
    tab: 'overview', period, from: '', to: '', measure: 'cost', models: [...MODELS],
  });
  const sessions = vm.runInContext('SESSIONS_DEFAULT_VIEW', context);
  assert.equal(context.formatViewHash(view('last6'), MODELS, sessions, 'last6'), '');
  assert.equal(context.formatViewHash(view('all'), MODELS, sessions, 'last6'), '#period=all');
  assert.equal(context.formatViewHash(view('last9'), MODELS), '#period=last9');
  assert.equal(context.formatViewHash(view('all'), MODELS), '');
});
