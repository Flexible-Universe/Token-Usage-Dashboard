/*
 * Token-Usage-Dashboard - lokales Dashboard fuer Claude-Code-Nutzungsdaten
 * Copyright (C) 2026 Rolf Warnecke
 *
 * Dieses Programm ist freie Software: Sie koennen es unter den Bedingungen der
 * GNU Affero General Public License, Version 3, weitergeben und/oder aendern.
 * Es wird ohne jede Gewaehrleistung bereitgestellt; Einzelheiten in der Datei
 * LICENSE oder unter <https://www.gnu.org/licenses/>.
 */
/* Token-Usage-Dashboard: Frontend. Spricht ausschliesslich ueber /api/... */
'use strict';

const HAS_CHARTS = window.Chart !== undefined;

// The formatters follow the active language and are therefore rebuilt on
// every language change instead of being fixed at load time.
let nf0, nf1, nf2, nf3, nf4, lf;

function buildFormatters(locale) {
  nf0 = new Intl.NumberFormat(locale, { maximumFractionDigits: 0 });
  nf1 = new Intl.NumberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  nf2 = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  nf3 = new Intl.NumberFormat(locale, { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  nf4 = new Intl.NumberFormat(locale, { minimumFractionDigits: 4, maximumFractionDigits: 4 });
  lf = new Intl.ListFormat(locale, { style: 'long', type: 'conjunction' });
}

const PALETTE = [
  '#2f6f4f', '#c1663b', '#3f6ea8', '#8a4f7d', '#b3902f',
  '#4f9b8f', '#a4453f', '#6b6f8c', '#7d9440', '#9c5f2a',
  '#526d8a', '#8f6f9f'
];

// The rest bucket has no model name, so colorFor() has nothing to key on.
// A fixed grey also keeps it visually apart from the named models.
const OTHER_COLOR = '#8b8b8b';

// Declared before state, which starts from it; the sessions helpers share it.
const SESSIONS_DEFAULT_VIEW = { project: '', sort: 'cost', dir: 'desc', page: 1 };

const state = {
  data: null,
  metrics: null,
  selectedModels: new Set(),
  modelColors: new Map(),
  period: 'all',
  from: '',
  to: '',
  measure: 'cost',
  lang: 'de',
  locale: 'de-DE',
  loading: false,
  tab: 'overview',
  projects: null,
  // Repo keys whose worktree rows are shown; survives redraws, filters and reloads.
  projectsExpanded: new Set(),
  sessions: null,
  // Server-side view of the sessions table; sorting and paging happen in
  // the backend, so the state is sent with every request.
  sessionsView: { ...SESSIONS_DEFAULT_VIEW },
  blocks: null,
  rtk: null,
  // Defaults equal the order the backend delivers, so nothing changes
  // until the first click.
  sort: {
    'model-table': { key: 'cost', dir: 'desc' },
    'month-table': { key: 'month', dir: 'asc' },
    'topdays-table': { key: 'totalCost', dir: 'desc' },
    'file-table': { key: 'name', dir: 'asc' },
    'projects-table': { key: 'cost', dir: 'desc' },
    'rtk-month-table': { key: 'month', dir: 'asc' }
  }
};

const charts = {};
let metricsRequestId = 0;

/* ---------- Formatierung ---------- */
function euroLessDollar(value, digits) {
  if (value === null || value === undefined || Number.isNaN(value)) return '–';
  let fmt = nf2;
  if (digits === 0) fmt = nf0;
  else if (digits === 3) fmt = nf3;
  return fmt.format(value) + ' $';
}
function num(value, digits) {
  if (value === null || value === undefined || Number.isNaN(value)) return '–';
  let fmt = nf0;
  if (digits === 2) fmt = nf2;
  else if (digits === 1) fmt = nf1;
  return fmt.format(value);
}
function pct(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return '–';
  return nf1.format(value) + ' %';
}
function catalog() {
  return window.I18N[state.lang];
}

// t: looks up a message and fills its placeholders. The placeholder, not
// the call site, says how a value is formatted - params carry raw numbers
// and ISO dates, and only the catalogue knows what the sentence means.
//
// A missing key is shown as <key> and warned about. There is deliberately
// no fallback to German: a missing English text has to be noticeable.
function t(key, params) {
  const strings = catalog().strings;
  if (!Object.hasOwn(strings, key)) {
    console.warn('i18n: unknown key ' + key);
    return '⟨' + key + '⟩';
  }
  const values = params || {};
  return strings[key].replace(/\{(\w+)(?::([a-z0-9]+))?\}/g,
    (match, name, spec) => {
      if (!Object.hasOwn(values, name)) {
        console.warn('i18n: missing parameter ' + name + ' for ' + key);
        return match;
      }
      return formatParam(values[name], spec, match, key);
    });
}

function formatParam(value, spec, match, key) {
  if (spec === undefined) return String(value);
  if (spec === 'int') return nf0.format(value);
  if (spec === 'cost') return nf2.format(value) + ' $';
  if (spec === 'cost4') return nf4.format(value) + ' $';
  if (spec === 'date') return formatDate(value);
  if (spec === 'moment') return formatMoment(value);
  if (spec === 'list') return lf.format(value.map(String));
  console.warn('i18n: unknown format "' + spec + '" in ' + key);
  return match;
}

// formatDate deliberately builds the moment without a trailing 'Z': a bare
// '2026-09-01' would otherwise be read as UTC and roll back to the previous
// day in western time zones.
function formatDate(iso) {
  if (!iso) return '–';
  return new Date(iso + 'T00:00:00').toLocaleDateString(state.locale,
    { day: '2-digit', month: '2-digit', year: 'numeric' });
}
function formatMonth(month) {
  const [y, m] = month.split('-');
  return catalog().months[Number(m) - 1] + ' ' + y;
}
function measureLabel() {
  return state.measure === 'cost' ? t('ui.measure.cost') : t('ui.measure.tokens');
}
function measureValue(value) {
  if (value === null || value === undefined) return '–';
  return state.measure === 'cost' ? euroLessDollar(value, 2) : num(value, 0);
}

// Sums the values shown in the tooltip; hidden datasets are absent from the items.
function stackTotal(values) {
  let sum = null;
  for (const value of values) {
    if (typeof value === 'number') sum = (sum === null ? 0 : sum) + value;
  }
  return sum;
}
// Chart.js shows no footer for an empty string.
function stackFooter(items) {
  const sum = stackTotal(items.map((item) => item.parsed.y));
  return sum === null ? '' : t('ui.chart.total', { value: measureValue(sum) });
}

/* ---------- Farben ---------- */
function colorFor(model) {
  if (!state.modelColors.has(model)) {
    state.modelColors.set(model, PALETTE[state.modelColors.size % PALETTE.length]);
  }
  return state.modelColors.get(model);
}
function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/* ---------- API ---------- */
// apiQuery: baut die Parameter fuer /api/metrics und fuer die drei
// Reiter-Endpunkte. Alle vier nehmen dieselben Parameter, deshalb nur ein
// Helfer. Rueckgabe schliesst das Fragezeichen ein oder ist leer.
function apiQuery(reload, extra) {
  const params = new URLSearchParams();
  if (reload) params.set('reload', '1');
  Object.entries(extra || {}).forEach(([name, value]) => params.set(name, value));
  const range = activeRange();
  if (range.from) params.set('from', range.from);
  if (range.to) params.set('to', range.to);
  const all = state.data ? state.data.models : [];
  if (state.selectedModels.size && state.selectedModels.size !== all.length) {
    params.set('models', [...state.selectedModels].join(','));
  }
  const query = params.toString();
  return query ? '?' + query : '';
}

// Relative periods: "last N months" counts the current month as the first.
const RELATIVE_PERIODS = new Set(['last3', 'last6', 'last9']);

function relativeMonths(period) {
  return RELATIVE_PERIODS.has(period) ? Number(period.slice(4)) : 0;
}

// Local ISO date. today is passed in so tests need no faked Date.
function lastMonthsRange(count, today) {
  const pad = (value) => String(value).padStart(2, '0');
  // Day 1 on purpose: constructing with the current day 31 would overflow
  // into the next month when the target month is shorter.
  const start = new Date(today.getFullYear(), today.getMonth() - (count - 1), 1);
  return {
    from: `${start.getFullYear()}-${pad(start.getMonth() + 1)}-01`,
    to: `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`
  };
}

function activeRange() {
  if (state.period === 'all') return { from: '', to: '' };
  if (state.period === 'custom') return { from: state.from, to: state.to };
  // Resolved on every call, not from state.from/to: a page left open past
  // midnight must move its upper bound along.
  const months = relativeMonths(state.period);
  if (months) return lastMonthsRange(months, new Date());
  return monthRange(state.period);
}

function monthRange(period) {
  // Echter Monatsletzter. Ein hart gesetzter 31. waere fuer die reine
  // Zeichenkettenfilterung harmlos, aber insights.coverage schlaegt daraus
  // einen Hinweistext und behauptete fuer April dann etwas Falsches.
  const [year, month] = period.split('-').map(Number);
  const last = new Date(year, month, 0).getDate();
  return {
    from: `${period}-01`,
    to: `${period}-${String(last).padStart(2, '0')}`
  };
}

// The span shown for "all months" and offered as the start of a custom
// range: from the first exported day, so it marks when tracking began.
// Before the first export there is no such day, and today is the only
// start that claims nothing. Local date on purpose: the inputs show the
// user's calendar day.
function defaultRange(data = state.data) {
  const now = new Date();
  const today = [now.getFullYear(), now.getMonth() + 1, now.getDate()]
    .map((part) => String(part).padStart(2, '0')).join('-');
  const first = data?.range?.from;
  return { from: first && first < today ? first : today, to: today };
}

async function getJSON(url) {
  const response = await fetch(url, { headers: { Accept: 'application/json' } });
  const payload = await response.json()
    .catch(() => ({ code: 'ui.error.not_json', params: {} }));
  if (!response.ok) {
    const error = new Error(t(payload.code || 'ui.error.http',
      payload.params || { status: response.status }));
    throw error;
  }
  return payload;
}

async function loadAll(reload) {
  if (state.loading) return;
  state.loading = true;
  healthGeneration += 1;
  const button = document.getElementById('reload');
  button.disabled = true;
  button.textContent = t('ui.app.loading');
  try {
    const data = await getJSON('/api/data' + (reload ? '?reload=1' : ''));
    const isFirst = state.data === null;
    const known = new Set(state.data ? state.data.models : []);
    state.data = data;
    data.models.forEach(colorFor);
    if (isFirst) {
      // Models from the hash replace the "all" preselection.
      applyViewFromHash();
    } else {
      // Neu hinzugekommene Modelle werden automatisch mitgewaehlt.
      data.models.filter((m) => !known.has(m)).forEach((m) => state.selectedModels.add(m));
      [...state.selectedModels].filter((m) => !data.models.includes(m))
        .forEach((m) => state.selectedModels.delete(m));
    }
    renderDirectory(data);
    renderVersion(data);
    renderStatus(data);
    renderExportState(data.health);
    renderFiles(data);
    buildPeriodOptions(data);
    buildModelFilter(data);
    await loadMetrics(reload);
    // Ohne das bleibt der sichtbare Reiter nach "Daten neu laden" stehen,
    // waehrend Statusbereich und Uebersicht sich aktualisieren.
    renderTab(reload);
    // buildPeriodOptions may have replaced a vanished month silently.
    syncHash('replace');
    document.getElementById('last-load').textContent =
      t('ui.app.laststate', { time: new Date().toLocaleTimeString(state.locale) });
  } catch (error) {
    showFatal(error.message);
  } finally {
    state.loading = false;
    button.disabled = false;
    button.textContent = t('ui.app.reload');
  }
}

async function loadMetrics(reload) {
  const requestId = ++metricsRequestId;
  let result;
  try {
    result = await getJSON('/api/metrics' + apiQuery(reload));
  } catch (error) {
    if (requestId !== metricsRequestId) return;
    throw error;
  }
  if (requestId !== metricsRequestId) return;
  state.metrics = result;
  renderMetrics();
}

async function refreshMetrics() {
  try {
    await loadMetrics(false);
  } catch (error) {
    showFatal(error.message);
  }
  renderTab();
}

/* ---------- Reiter ---------- */
const TABS = ['overview', 'projects', 'sessions', 'blocks', 'rtk'];

const MEASURES = ['cost', 'tokens'];
const MONTH_PATTERN = /^\d{4}-(0[1-9]|1[0-2])$/;
// Mirrors insights.SESSION_SORT_FIELDS; the backend rejects anything else.
const SESSION_SORT_KEYS = new Set(['start', 'duration', 'project', 'cost', 'tokens']);
const SESSION_SORT_DIRS = new Set(['asc', 'desc']);

function isIsoDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [year, month, day] = value.split('-').map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1
    && date.getUTCDate() === day;
}

function safeDecode(text) {
  try {
    return decodeURIComponent(text);
  } catch (error) {
    return null;
  }
}

// Syntax-only reading of the hash. A value that is not well formed becomes
// the default (or '' for dates), so resolveView sees only usable shapes;
// the keys that had to be replaced are listed in invalid.
// models is null when the key is absent ("all") and [] for "models=" ("none").
// Undecodable or empty model entries stay in the list as unusable names, so a
// non-empty list is never mistaken for "none".
function splitHash(hash) {
  const values = {};
  String(hash || '').replace(/^#/, '').split('&').forEach((pair) => {
    const index = pair.indexOf('=');
    if (index <= 0) return;
    values[pair.slice(0, index)] = pair.slice(index + 1);
  });
  return values;
}

// "cost-desc" -> { key: 'cost', dir: 'desc', ok: true }; split at the last
// dash, so a key may contain one.
function parseSessionsSort(sortText) {
  const split = (sortText || '').lastIndexOf('-');
  const key = split > 0 ? sortText.slice(0, split) : '';
  const dir = split > 0 ? sortText.slice(split + 1) : '';
  return { key, dir, ok: SESSION_SORT_KEYS.has(key) && SESSION_SORT_DIRS.has(dir) };
}

function isValidPage(pageText) {
  // The digit cap keeps Number exact; a larger value would reach the
  // backend in exponent notation and be answered with a 400.
  return /^[1-9]\d{0,8}$/.test(pageText || '')
    && Number.isSafeInteger(Number(pageText));
}

function parseViewHash(hash) {
  const values = splitHash(hash);
  const decoded = (key) => (key in values ? safeDecode(values[key]) : null);
  const tab = decoded('tab');
  const period = decoded('period');
  const measure = decoded('measure');
  const from = decoded('from');
  const to = decoded('to');
  let models = null;
  if ('models' in values) {
    models = values.models === '' ? [] : values.models.split(',').map(safeDecode);
  }
  const project = decoded('project');
  const sort = parseSessionsSort(decoded('sort'));
  const pageText = decoded('page');
  const pageOk = isValidPage(pageText);
  const periodOk = period === 'all' || period === 'custom'
    || RELATIVE_PERIODS.has(period) || MONTH_PATTERN.test(period || '');
  const fromOk = Boolean(from && isIsoDate(from));
  const toOk = Boolean(to && isIsoDate(to));
  // Insertion order is the order of the warnings.
  const valid = {
    tab: TABS.includes(tab),
    period: periodOk,
    measure: MEASURES.includes(measure),
    from: fromOk,
    to: toOk,
    project: project !== null,
    sort: sort.ok,
    page: pageOk
  };
  const invalid = Object.keys(valid).filter((key) => key in values && !valid[key]);
  return {
    sessions: {
      project: project ?? SESSIONS_DEFAULT_VIEW.project,
      sort: sort.ok ? sort.key : SESSIONS_DEFAULT_VIEW.sort,
      dir: sort.ok ? sort.dir : SESSIONS_DEFAULT_VIEW.dir,
      page: pageOk ? Number(pageText) : SESSIONS_DEFAULT_VIEW.page
    },
    tab: valid.tab ? tab : TABS[0],
    // null lets resolveView apply the configured default.
    period: periodOk ? period : null,
    from: fromOk ? from : '',
    to: toOk ? to : '',
    measure: valid.measure ? measure : MEASURES[0],
    models,
    invalid
  };
}

// Checks a parsed hash against the loaded data. fallbacks lists what had to
// be replaced, so the caller can warn and rewrite a cleaned address.
function defaultPeriodOf(data) {
  const wanted = data?.defaultPeriod;
  return wanted === 'all' || RELATIVE_PERIODS.has(wanted) ? wanted : 'all';
}

function resolveView(raw, data) {
  const fallbacks = [...(raw.invalid || [])];
  const standard = defaultPeriodOf(data);
  let period = raw.period === null ? standard : raw.period;
  let from = '';
  let to = '';
  if (period === 'custom') {
    if (raw.from && raw.to && raw.from <= raw.to) {
      from = raw.from;
      to = raw.to;
    } else {
      period = standard;
      // One note for the range, not one more per broken date.
      fallbacks.splice(0, fallbacks.length,
        ...fallbacks.filter((key) => key !== 'from' && key !== 'to'), 'range');
    }
  } else if (period !== 'all' && !relativeMonths(period) && !data.months.includes(period)) {
    period = standard;
    fallbacks.push('period');
  }
  let models;
  if (raw.models === null) {
    models = [...data.models];
  } else {
    const wanted = [...new Set(raw.models)];
    models = wanted.filter((name) => data.models.includes(name));
    if (models.length !== wanted.length) fallbacks.push('models');
    // An unusable non-empty list would otherwise read as "none".
    if (wanted.length && !models.length) models = [...data.models];
  }
  // The sessions values travel beside the view: whether a project exists is
  // only known after /api/sessions answers (see checkSessionsView).
  return {
    view: { tab: raw.tab, period, from, to, measure: raw.measure, models },
    sessions: { ...(raw.sessions || SESSIONS_DEFAULT_VIEW) },
    fallbacks
  };
}

// Defaults are left out, so the default view has no hash at all.
function formatViewHash(view, allModels, sessionsView = SESSIONS_DEFAULT_VIEW,
  defaultPeriod = 'all') {
  const parts = [];
  if (view.tab !== TABS[0]) parts.push('tab=' + encodeURIComponent(view.tab));
  if (view.period !== defaultPeriod) parts.push('period=' + encodeURIComponent(view.period));
  if (view.period === 'custom') {
    parts.push('from=' + encodeURIComponent(view.from), 'to=' + encodeURIComponent(view.to));
  }
  if (view.measure !== MEASURES[0]) parts.push('measure=' + encodeURIComponent(view.measure));
  const selected = new Set(view.models);
  const everything = allModels.length === selected.size
    && allModels.every((name) => selected.has(name));
  // Data order, not click order: one selection must give one address.
  if (!everything) {
    parts.push('models=' + allModels.filter((name) => selected.has(name))
      .map(encodeURIComponent).join(','));
  }
  // Independent of the active tab, so leaving and re-entering Sessions
  // finds the same state.
  if (sessionsView.project !== SESSIONS_DEFAULT_VIEW.project) {
    parts.push('project=' + encodeURIComponent(sessionsView.project));
  }
  if (sessionsView.sort !== SESSIONS_DEFAULT_VIEW.sort
    || sessionsView.dir !== SESSIONS_DEFAULT_VIEW.dir) {
    parts.push('sort=' + encodeURIComponent(sessionsView.sort + '-' + sessionsView.dir));
  }
  if (sessionsView.page !== SESSIONS_DEFAULT_VIEW.page) {
    parts.push('page=' + encodeURIComponent(sessionsView.page));
  }
  return parts.length ? '#' + parts.join('&') : '';
}

// The hash last applied or written. The browser fires both popstate and
// hashchange for one fragment change; comparing against this runs it once.
let appliedHash = '';

function currentView() {
  return {
    tab: state.tab,
    period: state.period,
    from: state.period === 'custom' ? state.from : '',
    to: state.period === 'custom' ? state.to : '',
    measure: state.measure,
    models: [...state.selectedModels]
  };
}

function syncHash(mode) {
  // Before /api/data there is no model list to compare against; the
  // replace at the end of loadAll writes the hash then.
  if (!state.data) return;
  const hash = formatViewHash(currentView(), state.data.models, state.sessionsView,
    defaultPeriodOf(state.data));
  if (hash === location.hash) {
    appliedHash = hash;
    return;
  }
  const url = location.pathname + location.search + hash;
  if (mode === 'push') history.pushState(null, '', url);
  else history.replaceState(null, '', url);
  appliedHash = hash;
}

// Sets state and controls from a resolved view. The caller rebuilds the
// model filter and loads data.
function applyView(view) {
  applyTab(view.tab);
  state.measure = view.measure;
  document.getElementById('measure').value = view.measure;
  state.selectedModels = new Set(view.models);
  document.getElementById('period').value = view.period;
  if (view.period === 'custom') {
    state.period = 'custom';
    state.from = view.from;
    state.to = view.to;
    document.getElementById('date-from').value = view.from;
    document.getElementById('date-to').value = view.to;
    toggleRangeInputs();
  } else {
    applyPeriod(view.period);
  }
}

function applyViewFromHash() {
  const { view, sessions, fallbacks } = resolveView(parseViewHash(location.hash), state.data);
  applyView(view);
  state.sessionsView = sessions;
  appliedHash = location.hash;
  if (fallbacks.length) {
    console.warn('URL hash adjusted: ' + fallbacks.join(', '));
    syncHash('replace');
  }
}

// Snapshot of everything that needs new metrics when it changes.
function filterKey() {
  return JSON.stringify([state.period, state.from, state.to,
    [...state.selectedModels].sort((a, b) => a.localeCompare(b))]);
}

function onHashNavigation() {
  if (!state.data) return;
  if (location.hash === appliedHash) return;
  const before = filterKey();
  const measureBefore = state.measure;
  const tabBefore = state.tab;
  const sessionsBefore = JSON.stringify(state.sessionsView);
  applyViewFromHash();
  buildModelFilter(state.data);
  const after = filterKey();
  if (before !== after) {
    void refreshMetrics();
    return;
  }
  // The measure only changes how loaded data is drawn, as in its own handler.
  if (state.measure !== measureBefore && state.metrics) renderCharts(state.metrics);
  // Sessions reload only when they are shown anew or their own values changed.
  if (state.tab === 'sessions' && tabBefore === 'sessions'
    && JSON.stringify(state.sessionsView) === sessionsBefore) {
    redrawActiveTab();
    return;
  }
  renderTab();
}

// applyTab setzt nur Zustand und Sichtbarkeit, ohne zu laden. Der Seitenaufbau
// benutzt das, damit loadAll den Reiter genau einmal laedt.
function applyTab(name) {
  state.tab = name;
  document.querySelectorAll('.tab').forEach((button) => {
    button.classList.toggle('is-active', button.dataset.tab === name);
  });
  TABS.forEach((tab) => {
    document.getElementById(`tab-${tab}`).hidden = tab !== name;
  });
}

function setTab(name) {
  if (!TABS.includes(name)) return;
  applyTab(name);
  syncHash('push');
  renderTab();
}

function coverageNote(container, coverage) {
  const existing = container.querySelector('.coverage-note');
  if (existing) existing.remove();
  if (!coverage || coverage.complete) return;
  const note = document.createElement('p');
  note.className = 'coverage-note';
  note.textContent = t(coverage.noteCode, coverage.noteParams);
  container.prepend(note);
}

// renderTab: laedt die Daten des aktiven Reiters vom Server (Wechsel des
// Reiters, Filteraenderung, "Daten neu laden") und zeichnet danach.
function renderTab(reload) {
  // Die Uebersicht laedt ueber /api/metrics und braucht hier nichts zu holen.
  // Neu gezeichnet wird sie trotzdem: gebaut wird sie auch, waehrend
  // #tab-overview versteckt ist, und ein Diagramm mit Hoehe null heilt sich so
  // beim Reiterwechsel selbst.
  if (state.tab === 'overview' && state.metrics) { renderCharts(state.metrics); }
  if (state.tab === 'projects') { loadProjects(reload).catch((e) => showFatal(e.message)); }
  if (state.tab === 'sessions') { loadSessions(reload).catch((e) => showFatal(e.message)); }
  if (state.tab === 'blocks') { loadBlocks(reload).catch((e) => showFatal(e.message)); }
  if (state.tab === 'rtk') { loadRtk(reload).catch((e) => showFatal(e.message)); }
}

// redrawActiveTab: zeichnet nur den bereits geladenen Zustand des aktiven
// Reiters neu, OHNE erneut vom Server zu laden. Fuer Aenderungen, die keine
// neuen Daten brauchen (Massstab-Umschalter, Farbschema-Wechsel).
function redrawActiveTab() {
  // The overview draws through renderCharts and would otherwise keep its old
  // axis labels after a language change. Chart.js builds labels when it
  // draws; chart.update() is not enough once the label text comes from the
  // catalogue.
  if (state.tab === 'overview' && state.metrics) { renderCharts(state.metrics); }
  if (state.tab === 'projects' && state.projects) { renderProjects(); }
  if (state.tab === 'sessions' && state.sessions) { renderSessions(); }
  if (state.tab === 'blocks' && state.blocks) { renderBlocks(); }
  if (state.tab === 'rtk' && state.rtk) { renderRtk(); }
}

/* ---------- Sorting of local tables ---------- */
// Pure: returns a new array. Missing values go last in both directions, so
// they are handled before the direction is applied. Array.prototype.sort is
// stable, which keeps equal keys in their delivered order.
function sortRows(rows, key, dir, locale) {
  const collator = new Intl.Collator(locale, { numeric: true });
  const sign = dir === 'desc' ? -1 : 1;
  const missing = (value) => value === null || value === undefined;
  return rows.slice().sort((a, b) => {
    const x = a[key];
    const y = b[key];
    if (missing(x) || missing(y)) return missing(x) - missing(y);
    if (typeof x === 'number' && typeof y === 'number') return sign * (x - y);
    if (typeof x === 'boolean' && typeof y === 'boolean') return sign * (Number(x) - Number(y));
    return sign * collator.compare(String(x), String(y));
  });
}

function agentLabel(agent) {
  if (agent === 'claude') return t('ui.agent.claude');
  if (agent === 'codex') return t('ui.agent.codex');
  return agent;
}

function projectRowLabel(kind, row) {
  if (kind === 'main') return t('ui.projects.main');
  if (kind === 'rest') return t('ui.projects.rest', { count: row.count });
  if (kind === 'worktree') return row.worktreeLabel;
  return row.projectLabel;
}

// Keeps the arrow (drawn from aria-sort in CSS) in step with state.sort;
// every local renderer calls it so arrow and row order cannot drift apart.
function applySortAria(tableId, current = state.sort[tableId]) {
  document.querySelectorAll(`#${tableId} thead th[data-sort]`).forEach((th) => {
    let sortState = 'none';
    if (th.dataset.sort === current.key) {
      sortState = current.dir === 'asc' ? 'ascending' : 'descending';
    }
    th.setAttribute('aria-sort', sortState);
  });
}

const SORT_REDRAW = {
  'model-table': () => state.metrics && renderModelTable(state.metrics),
  'month-table': () => state.metrics && renderMonthTable(state.metrics),
  'topdays-table': () => state.metrics && renderTopDays(state.metrics),
  'file-table': () => state.data && renderFiles(state.data),
  'projects-table': () => state.projects && renderProjects(),
  'rtk-month-table': () => state.rtk && renderRtk()
};

// Pure: a click on the active column flips its direction, any other column
// starts in its first direction.
function nextSort(current, key, first = 'desc') {
  if (current.key === key) {
    return { key, dir: current.dir === 'asc' ? 'desc' : 'asc' };
  }
  return { key, dir: first };
}

function onSortClick(tableId, event) {
  const th = event.target.closest('th[data-sort]');
  if (!th) return;
  // state.sort entries are mutated in place, other code holds them.
  Object.assign(state.sort[tableId],
    nextSort(state.sort[tableId], th.dataset.sort, th.dataset.sortFirst || 'desc'));
  SORT_REDRAW[tableId]();
}

/* ---------- Projekte ---------- */
// Erzeugt dieselbe Struktur wie der Helfer kpi(), also ein div.kpi mit den
// Kindern div.label, div.value und div.sub, damit das bestehende CSS greift.
// Gesetzt wird ueber textContent: Werte wie der Projektname stammen von der
// Platte des Nutzers und duerfen nicht als Markup ausgelegt werden.
function kpiCard(label, value, sub) {
  const card = document.createElement('div');
  card.className = 'kpi';
  [['label', label], ['value', value], ['sub', sub || '']].forEach(([name, text]) => {
    const part = document.createElement('div');
    part.className = name;
    part.textContent = text;
    card.appendChild(part);
  });
  return card;
}

async function loadProjects(reload) {
  state.projects = await getJSON('/api/projects' + apiQuery(reload));
  renderProjects();
}

// Pure: flat row list for the projects table. Sorting applies to repo rows
// only; the children keep the backend order and travel with their repo.
function projectTableRows(table, sort, expanded, locale) {
  const out = [];
  sortRows(table, sort.key, sort.dir, locale).forEach((row) => {
    out.push({ level: 0, kind: 'repo', row });
    if (!row.children || !expanded.has(row.project)) return;
    row.children.forEach((child) => {
      let kind = 'worktree';
      if (child.isMain) kind = 'main';
      else if (child.isRest) kind = 'rest';
      out.push({ level: 1, kind, row: child });
    });
  });
  return out;
}

function renderProjects() {
  const payload = state.projects;
  if (!payload) return;
  const panel = document.getElementById('tab-projects');
  coverageNote(panel, payload.coverage);

  const kpis = document.getElementById('projects-kpis');
  kpis.innerHTML = '';
  kpis.appendChild(kpiCard(t('ui.projects.kpi.count'), num(payload.kpis.projectCount, 0)));
  kpis.appendChild(kpiCard(t('ui.projects.kpi.top'), payload.kpis.topProject || '–',
    euroLessDollar(payload.kpis.topProjectCost, 2)));
  kpis.appendChild(kpiCard(t('ui.projects.kpi.share'),
    pct(payload.kpis.topProjectShare * 100)));
  kpis.appendChild(kpiCard(t('ui.common.kpi.totalcost'),
    euroLessDollar(payload.kpis.totalCost, 2),
    t('ui.common.sub.tokens', { tokens: payload.kpis.totalTokens })));

  const body = document.querySelector('#projects-table tbody');
  body.innerHTML = '';
  applySortAria('projects-table');
  const sort = state.sort['projects-table'];
  projectTableRows(payload.table, sort, state.projectsExpanded, state.locale).forEach((entry) => {
    const { row, kind } = entry;
    const tr = document.createElement('tr');
    if (entry.level) tr.className = 'subrow';
    const name = document.createElement('td');
    if (kind === 'repo' && row.children) {
      const open = state.projectsExpanded.has(row.project);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'expand-toggle';
      button.setAttribute('aria-expanded', String(open));
      button.setAttribute('aria-label', t(open ? 'ui.projects.collapse' : 'ui.projects.expand'));
      button.textContent = open ? '\u25BE' : '\u25B8';
      button.addEventListener('click', () => {
        if (open) state.projectsExpanded.delete(row.project);
        else state.projectsExpanded.add(row.project);
        renderProjects();
      });
      name.appendChild(button);
      name.appendChild(document.createTextNode(' '));
    }
    const label = document.createElement('span');
    label.textContent = projectRowLabel(kind, row);
    name.appendChild(label);
    name.title = row.project;
    tr.appendChild(name);
    [euroLessDollar(row.cost, 2), pct(row.share * 100), num(row.tokens, 0),
      num(row.days, 0), euroLessDollar(row.costPerMillion, 2)].forEach((text) => {
      const td = document.createElement('td');
      td.className = 'num';
      td.textContent = text;
      tr.appendChild(td);
    });
    body.appendChild(tr);
  });

  if (!HAS_CHARTS) { chartFallbacks(); return; }
  const base = chartBase();
  const key = state.measure === 'cost' ? 'cost' : 'tokens';
  mount('chart-projects', {
    type: 'bar',
    data: {
      labels: payload.stacked.labels.map(formatDate),
      datasets: payload.stacked.datasets.map((set, index) => ({
        label: set.isOther ? t('ui.projects.other') : set.label,
        data: set[key],
        backgroundColor: PALETTE[index % PALETTE.length],
        borderWidth: 0
      }))
    },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: {
          callbacks: {
            label: (c) => c.parsed.y === null ? null : `${c.dataset.label}: ${measureValue(c.parsed.y)}`,
            footer: stackFooter
          }
        }
      },
      scales: {
        ...base.scales,
        x: { ...base.scales.x, stacked: true },
        y: {
          ...base.scales.y,
          stacked: true,
          title: { display: true, text: measureLabel(), color: base.__muted }
        }
      }
    }
  });
}

/* ---------- Sessions ---------- */
function formatMoment(iso) {
  if (!iso) return '–';
  return new Date(iso).toLocaleString(state.locale,
    { day: '2-digit', month: '2-digit', year: 'numeric',
      hour: '2-digit', minute: '2-digit' });
}

function formatDuration(minutes) {
  if (minutes === null || minutes === undefined) return '–';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return hours
    ? t('ui.duration.hours', { hours, minutes: rest })
    : t('ui.duration.minutes', { minutes: rest });
}

function formatRtkDuration(ms) {
  if (ms === null || ms === undefined) return '–';
  if (ms < 1000) return `${nf0.format(ms)} ms`;
  if (ms < 60000) return `${nf1.format(ms / 1000)} s`;
  return formatDuration(Math.round(ms / 60000));
}

// The class bounds are closed on the left: a value of exactly the upper
// bound belongs to the next class up. The labels say so, and they are
// built here because only the frontend knows the language and its number
// format.
function histogramLabels(bounds) {
  return bounds.map((bound, index) => index === 0
    ? t('ui.sessions.hist.below', { max: bound })
    : t('ui.sessions.hist.between', { min: bounds[index - 1], max: bound })
  ).concat(t('ui.sessions.hist.above', { min: bounds[bounds.length - 1] }));
}

// A change of any of these invalidates the current page number; the
// measure only redraws the histogram, so it is deliberately not listed.
const SESSIONS_PAGE_RESET = new Set(['period', 'models', 'project', 'sort']);
let sessionsRequestId = 0;

// Pure: returns a new view, the input stays untouched.
function sessionsViewAfter(view, cause) {
  return { ...view, ...(SESSIONS_PAGE_RESET.has(cause) ? { page: 1 } : {}) };
}

function resetSessionsPage(cause) {
  // Anything still in flight was asked for the old page.
  sessionsRequestId += 1;
  state.sessionsView = sessionsViewAfter(state.sessionsView, cause);
}

// Defaults are left out so the common request stays a plain filter query.
function sessionsParams(view) {
  const params = {};
  Object.keys(SESSIONS_DEFAULT_VIEW).forEach((name) => {
    if (view[name] !== SESSIONS_DEFAULT_VIEW[name]) params[name] = String(view[name]);
  });
  return params;
}

// Option texts for the project select. The label alone can be ambiguous
// (two paths, one directory name), so duplicates show the key as well.
// A selected project that has no sessions in the current period or model
// selection is a valid filter without matches, so it stays selectable.
function sessionProjectOptions(projects, selected = '') {
  const seen = new Map();
  projects.forEach((p) => seen.set(p.projectLabel, (seen.get(p.projectLabel) || 0) + 1));
  const total = projects.reduce((sum, p) => sum + p.sessions, 0);
  const options = [{ value: '', text: t('ui.sessions.filter.all', { count: total }) }].concat(
    projects.map((p) => ({
      value: p.project,
      text: seen.get(p.projectLabel) > 1
        ? t('ui.sessions.filter.option_path',
          { label: p.projectLabel, project: p.project, count: p.sessions })
        : t('ui.sessions.filter.option', { label: p.projectLabel, count: p.sessions })
    })));
  if (selected !== '' && !projects.some((p) => p.project === selected)) {
    options.push({
      value: selected,
      text: t('ui.sessions.filter.option', { label: selected, count: 0 })
    });
  }
  return options;
}

async function loadSessions(reload) {
  // Only the newest request may draw, otherwise page 2 arriving after
  // page 3 would overwrite it.
  const requestId = ++sessionsRequestId;
  // The reply is checked against the view it was requested for: a reply for
  // an older view must not undo a page reset made while it was in flight.
  const requested = state.sessionsView;
  let result;
  try {
    result = await getJSON('/api/sessions'
      + apiQuery(reload, sessionsParams(requested)));
  } catch (error) {
    if (requestId !== sessionsRequestId) return;
    throw error;
  }
  if (requestId !== sessionsRequestId || state.sessionsView !== requested) return;
  const checked = checkSessionsView(requested, result);
  state.sessionsView = checked.view;
  if (checked.reported.length) {
    console.warn('URL hash adjusted: ' + checked.reported.join(', '));
    syncHash('replace');
  }
  state.sessions = result;
  renderSessions();
}

// Content check of the requested view against the answer; /api/data knows no
// projects, so resolveView cannot do it. Pure: the input stays untouched.
// An unknown project is a valid filter without matches (the API echoes it
// back), so it is kept; a clamped page number needs no new request.
function checkSessionsView(requested, response) {
  const view = { ...requested };
  const reported = [];
  if (response.page.number !== view.page) {
    view.page = response.page.number;
    reported.push('page');
  }
  return { view, reported };
}

function changeSessionsView(cause, change) {
  state.sessionsView = sessionsViewAfter({ ...state.sessionsView, ...change }, cause);
  syncHash('push');
  loadSessions(false).catch((e) => showFatal(e.message));
}

function onSessionsSortClick(event) {
  const th = event.target.closest('th[data-sort]');
  if (!th) return;
  const view = state.sessionsView;
  const next = nextSort({ key: view.sort, dir: view.dir }, th.dataset.sort,
    th.dataset.sortFirst || 'desc');
  changeSessionsView('sort', { sort: next.key, dir: next.dir });
}

function renderSessionsControls(payload) {
  const select = document.getElementById('session-project');
  select.textContent = '';
  sessionProjectOptions(payload.projects, state.sessionsView.project).forEach((entry) => {
    const option = document.createElement('option');
    option.value = entry.value;
    option.textContent = entry.text;
    select.appendChild(option);
  });
  select.value = state.sessionsView.project;
  const { number, pages, total } = payload.page;
  document.getElementById('sessions-pager-status').textContent =
    t('ui.sessions.pager.status', { page: number, pages, total });
  document.getElementById('sessions-prev').disabled = number <= 1;
  document.getElementById('sessions-next').disabled = number >= pages;
  applySortAria('sessions-table',
    { key: state.sessionsView.sort, dir: state.sessionsView.dir });
}

function renderSessions() {
  const payload = state.sessions;
  if (!payload) return;
  const panel = document.getElementById('tab-sessions');
  coverageNote(panel, payload.coverage);

  const kpis = document.getElementById('sessions-kpis');
  kpis.innerHTML = '';
  kpis.appendChild(kpiCard(t('ui.sessions.kpi.count'), num(payload.kpis.sessionCount, 0)));
  kpis.appendChild(kpiCard(t('ui.sessions.kpi.median'),
    euroLessDollar(payload.kpis.medianCost, 2)));
  kpis.appendChild(kpiCard(t('ui.sessions.kpi.top'),
    euroLessDollar(payload.kpis.maxCost, 2),
    payload.kpis.maxSessionProject || ''));
  kpis.appendChild(kpiCard(t('ui.sessions.kpi.duration'),
    formatDuration(payload.kpis.medianDurationMinutes),
    t('ui.sessions.kpi.duration.sub')));

  const body = document.querySelector('#sessions-table tbody');
  body.innerHTML = '';
  renderSessionsControls(payload);
  if (payload.page.total === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 6;
    td.textContent = t('ui.sessions.empty');
    tr.appendChild(td);
    body.appendChild(tr);
  }
  payload.rows.forEach((row) => {
    const tr = document.createElement('tr');
    appendCell(tr, formatMoment(row.first)).title = row.sessionId;
    appendCell(tr, formatDuration(row.durationMinutes), 'num');
    appendCell(tr, row.projectLabel).title = row.project;
    appendCell(tr, row.modelsUsed.join(', '));
    appendCell(tr, euroLessDollar(row.cost, 2), 'num');
    appendCell(tr, num(row.tokens, 0), 'num');
    body.appendChild(tr);
  });

  if (!HAS_CHARTS) { chartFallbacks(); return; }
  const base = chartBase();
  const useCost = state.measure === 'cost';
  mount('chart-sessions', {
    type: 'bar',
    data: {
      labels: histogramLabels(payload.histogram.bounds),
      datasets: [{
        label: useCost ? t('ui.sessions.hist.cost') : t('ui.sessions.hist.count'),
        data: useCost ? payload.histogram.cost : payload.histogram.counts,
        backgroundColor: PALETTE[0],
        borderWidth: 0
      }]
    },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: {
          callbacks: {
            label: (c) => {
              const count = payload.histogram.counts[c.dataIndex];
              const cost = payload.histogram.cost[c.dataIndex];
              return t('ui.sessions.hist.tooltip', { count, cost });
            }
          }
        }
      },
      scales: {
        ...base.scales,
        y: {
          ...base.scales.y,
          title: {
            display: true,
            text: useCost ? t('ui.sessions.hist.axis.cost') : t('ui.sessions.hist.axis.count'),
            color: base.__muted
          }
        }
      }
    }
  });
}

/* ---------- Bloecke ---------- */
async function loadBlocks(reload) {
  state.blocks = await getJSON('/api/blocks' + apiQuery(reload));
  renderBlocks();
}

function renderBlocks() {
  const payload = state.blocks;
  if (!payload) return;
  const panel = document.getElementById('tab-blocks');
  coverageNote(panel, payload.coverage);

  const kpis = document.getElementById('blocks-kpis');
  kpis.innerHTML = '';
  kpis.appendChild(kpiCard(t('ui.blocks.kpi.count'), num(payload.kpis.blockCount, 0),
    t('ui.blocks.kpi.gaps', { count: payload.kpis.gapCount })));
  kpis.appendChild(kpiCard(t('ui.blocks.kpi.top'),
    euroLessDollar(payload.kpis.maxCost, 2),
    payload.kpis.maxBlockStart ? formatMoment(payload.kpis.maxBlockStart) : ''));
  kpis.appendChild(kpiCard(t('ui.blocks.kpi.mean'),
    euroLessDollar(payload.kpis.meanCost, 2)));
  kpis.appendChild(kpiCard(t('ui.blocks.kpi.active'),
    payload.kpis.activeShare === null ? '–' : pct(payload.kpis.activeShare * 100)));

  const active = document.getElementById('blocks-active');
  if (payload.active) {
    const projection = payload.active.projectionCost === null
      ? t('ui.blocks.active.noprojection')
      : t('ui.blocks.active.projection', {
          cost: payload.active.projectionCost,
          minutes: payload.active.projectionRemainingMinutes
        });
    active.hidden = false;
    active.textContent = t('ui.blocks.active.line', {
      start: formatMoment(payload.active.start),
      cost: payload.active.cost,
      burn: payload.active.burnRate,
      projection
    });
  } else {
    active.hidden = true;
    active.textContent = '';
  }

  if (!HAS_CHARTS) { chartFallbacks(); return; }
  const base = chartBase();
  const points = payload.timeline.points;
  const useCost = state.measure === 'cost';
  mount('chart-blocks', {
    type: 'bar',
    data: {
      labels: points.map((p) => formatMoment(p.start)),
      datasets: [
        {
          label: useCost ? t('ui.blocks.chart.cost') : t('ui.blocks.chart.tokens'),
          data: points.map((p) => (useCost ? p.cost : p.tokens)),
          backgroundColor: points.map((p) => (p.isActive ? PALETTE[1] : PALETTE[0])),
          borderWidth: 0,
          yAxisID: 'y'
        },
        {
          label: t('ui.blocks.chart.burn'),
          data: points.map((p) => p.burnRate),
          type: 'line',
          borderColor: PALETTE[2],
          backgroundColor: PALETTE[2],
          borderWidth: 2,
          pointRadius: 0,
          spanGaps: false,
          yAxisID: 'y1'
        }
      ]
    },
    options: {
      ...base,
      scales: {
        ...base.scales,
        y: {
          ...base.scales.y,
          title: { display: true, text: measureLabel(), color: base.__muted }
        },
        y1: {
          position: 'right',
          ticks: { color: base.__muted, callback: (v) => nf0.format(v) + ' $' },
          grid: { drawOnChartArea: false },
          title: { display: true, text: t('ui.blocks.chart.axis.burn'), color: base.__muted }
        }
      }
    }
  });
}

/* ---------- RTK ---------- */
async function loadRtk(reload) {
  state.rtk = await getJSON('/api/rtk' + apiQuery(reload));
  renderRtk();
}

function renderRtk() {
  const payload = state.rtk;
  if (!payload) return;
  const panel = document.getElementById('tab-rtk');
  coverageNote(panel, payload.coverage);

  const kpis = document.getElementById('rtk-kpis');
  kpis.innerHTML = '';
  kpis.appendChild(kpiCard(t('ui.rtk.kpi.saved'), num(payload.kpis.savedTokens, 0)));
  kpis.appendChild(kpiCard(t('ui.rtk.kpi.rate'),
    payload.kpis.savingsRate === null ? '–' : pct(payload.kpis.savingsRate * 100)));
  kpis.appendChild(kpiCard(t('ui.rtk.kpi.commands'), num(payload.kpis.commands, 0),
    t('ui.rtk.kpi.commands.sub', { perCommand: payload.kpis.savedTokensPerCommand })));
  kpis.appendChild(kpiCard(t('ui.rtk.kpi.runtime'), formatRtkDuration(payload.kpis.totalTimeMs),
    t('ui.rtk.kpi.runtime.sub', { ms: payload.kpis.avgTimeMsPerCommand })));

  const body = document.querySelector('#rtk-month-table tbody');
  body.innerHTML = '';
  applySortAria('rtk-month-table');
  const sort = state.sort['rtk-month-table'];
  sortRows(payload.months, sort.key, sort.dir, state.locale).forEach((month) => {
    const row = document.createElement('tr');
    appendCell(row, formatMonth(month.month));
    appendCell(row, num(month.commands, 0), 'num');
    appendCell(row, num(month.inputTokens, 0), 'num');
    appendCell(row, num(month.savedTokens, 0), 'num');
    appendCell(row, month.savingsRate === null ? '–' : pct(month.savingsRate * 100), 'num');
    body.appendChild(row);
  });

  document.getElementById('rtk-note-kind').textContent = t('ui.rtk.note.kind');
  document.getElementById('rtk-note-filter').textContent = t('ui.rtk.note.filter');
  const cov = payload.coverage;
  document.getElementById('rtk-note-coverage').textContent =
    (cov?.from && cov.to)
      ? t('ui.rtk.note.coverage', { from: cov.from, to: cov.to })
      : t('ui.rtk.note.nodata');

  if (!HAS_CHARTS) { chartFallbacks(); return; }
  const base = chartBase();
  const daily = payload.daily;
  mount('chart-rtk', {
    type: 'bar',
    data: {
      labels: daily.labels.map(formatDate),
      datasets: [
        {
          label: t('ui.rtk.chart.saved'),
          data: daily.savedTokens,
          backgroundColor: PALETTE[0],
          borderWidth: 0,
          yAxisID: 'y'
        },
        {
          label: t('ui.rtk.chart.rate'),
          data: daily.savingsRate.map((v) => (v === null ? null : v * 100)),
          type: 'line',
          borderColor: PALETTE[2],
          backgroundColor: PALETTE[2],
          borderWidth: 2,
          pointRadius: 0,
          spanGaps: false,
          yAxisID: 'y1'
        }
      ]
    },
    options: {
      ...base,
      scales: {
        ...base.scales,
        y: {
          ...base.scales.y,
          title: { display: true, text: t('ui.rtk.chart.saved'), color: base.__muted }
        },
        y1: {
          position: 'right', min: 0, max: 100,
          ticks: { color: base.__muted, callback: (v) => nf0.format(v) + ' %' },
          grid: { drawOnChartArea: false },
          title: { display: true, text: t('ui.rtk.chart.rate'), color: base.__muted }
        }
      }
    }
  });
}

/* ---------- Kopf und Status ---------- */
const ISSUE_LEVELS = { error: 'ui.issue.error', warn: 'ui.issue.warn', info: 'ui.issue.info' };

// issueText: one message key is composite. check.weekrun.skipped names one
// or two reasons, and the backend ships both lists, either of which may be
// empty. Building the sentence here is the only place where the frontend
// knows about a specific key; it is the exception the catalogue comments on.
function issueText(issue) {
  if (issue.code !== 'check.weekrun.skipped') {
    return t(issue.code, issue.params);
  }
  const reasons = [];
  if (issue.params.missingSessions.length) {
    reasons.push(t('check.weekrun.skipped.sessions',
      { files: issue.params.missingSessions }));
  }
  if (issue.params.missingBlocks.length) {
    reasons.push(t('check.weekrun.skipped.blocks',
      { files: issue.params.missingBlocks }));
  }
  return t('check.weekrun.skipped', { reasons: reasons.join(t('ui.join.and')) });
}

// applyStaticTexts: fills every marked place in index.html from the
// catalogue. textContent only, never innerHTML - the catalogue is trusted
// but the rule holds for the whole file and an exception here would
// invite one elsewhere.
function applyStaticTexts() {
  document.querySelectorAll('[data-i18n]').forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  document.querySelectorAll('[data-i18n-title]').forEach((node) => {
    node.setAttribute('title', t(node.dataset.i18nTitle));
  });
  document.querySelectorAll('[data-i18n-aria]').forEach((node) => {
    node.setAttribute('aria-label', t(node.dataset.i18nAria));
  });
  document.title = t('ui.app.title');
}

const LANG_STORAGE_KEY = 'dashboard.lang';

// localStorage rather than sessionStorage: the language has to survive a
// fresh visit, not only the current tab session.
// Access can throw when the browser blocks storage for the page; the
// dashboard must not stop there, so both sides fall through quietly.
function storedLang() {
  try {
    const code = window.localStorage.getItem(LANG_STORAGE_KEY);
    return window.I18N[code] ? code : null;
  } catch {
    // Blocked storage only means no remembered language (see above).
    return null;
  }
}

function rememberLang(code) {
  try {
    window.localStorage.setItem(LANG_STORAGE_KEY, code);
  } catch (error) {
    /* storage blocked - the choice simply does not survive the visit */
  }
}

// The browser language counts only while nothing is stored. Once the
// pulldown has been used, localStorage alone decides - otherwise changing
// browsers would overwrite a deliberate choice.
function initialLang() {
  const stored = storedLang();
  if (stored) return stored;
  const base = (navigator.language || '').split('-')[0];
  return window.I18N[base] ? base : 'de';
}

function buildLangSelect() {
  const select = document.getElementById('lang-select');
  select.innerHTML = '';
  Object.keys(window.I18N).forEach((code) => {
    select.add(new Option(window.I18N[code].label, code));
  });
  select.value = state.lang;
  select.addEventListener('change', () => setLanguage(select.value));
}

// setLanguage: no network access. The backend ships keys, so the data
// already loaded stays valid.
function setLanguage(code) {
  if (!window.I18N[code]) return;
  state.lang = code;
  state.locale = window.I18N[code].locale;
  rememberLang(code);
  // Without this a screen reader would read English text with German
  // pronunciation.
  document.documentElement.lang = code;
  buildFormatters(state.locale);
  applyStaticTexts();
  if (state.data) {
    buildPeriodOptions(state.data); renderStatus(state.data); renderVersion(state.data);
    renderExportState(state.data.health); renderFiles(state.data);
  }
  if (state.metrics) { renderMetrics(); }
  redrawActiveTab();
}

function renderDirectory(data) {
  document.getElementById('data-directory').textContent = data.directory;
}

// versionView: key, params and optional short hash for the footer line.
// An absent app object (older server) yields null so the line stays empty.
function versionView(app) {
  if (!app) return null;
  if (app.version === null || app.version === undefined) {
    return { key: 'ui.foot.version.unknown', params: {}, commit: null };
  }
  const params = { version: app.version };
  if (app.release) return { key: 'ui.foot.version', params, commit: null };
  if (app.commit) return { key: 'ui.foot.version.dev', params, commit: app.commit };
  return { key: 'ui.foot.version.devNoCommit', params, commit: null };
}

function renderVersion(data) {
  const line = document.getElementById('app-version');
  const view = versionView(data.app);
  line.textContent = view ? t(view.key, view.params) : '';
  if (view?.commit) {
    const code = document.createElement('code');
    code.textContent = view.commit;
    line.appendChild(code);
  }
}

function showFatal(message) {
  const box = document.getElementById('status');
  box.className = 'status error';
  document.getElementById('status-line').textContent = t('ui.error.prefix') + message;
  document.getElementById('status-details').hidden = true;
}

function summaryParams(health) {
  return {
    accepted: health.filesAccepted,
    found: health.filesFound,
    days: health.daysLoaded,
    tokenOk: health.tokenSumOk,
    tokenFailed: health.tokenSumFailed,
    costOk: health.costSumOk,
    costFailed: health.costSumFailed,
    fileOk: health.fileChecks.filter((f) => f.ok).length,
    fileCount: health.fileChecks.length
  };
}

// Pure so it can be tested without a DOM. Level "info" never colours the
// status and never opens the details, but it is counted so that a skipped
// check does not read as a passed one.
function statusView(health) {
  const hasError = health.issues.some((i) => i.level === 'error');
  const hasWarn = health.issues.some((i) => i.level === 'warn');
  const infoCount = health.issues.filter((i) => i.level === 'info').length;
  if (hasError || hasWarn) {
    return {
      level: hasError ? 'error' : 'warn',
      key: 'ui.status.summary',
      params: summaryParams(health),
      infoCount
    };
  }
  const params = { accepted: health.filesAccepted, days: health.daysLoaded };
  if (infoCount > 0) params.notes = infoCount;
  return {
    level: 'ok',
    key: infoCount > 0 ? 'ui.status.ok_short_info' : 'ui.status.ok_short',
    params,
    infoCount
  };
}

// The details are only reset when the level crosses between ok and
// warn/error; a periodic redraw or a language switch must keep the user's choice.
let statusNeedsAttention = null;

function renderStatus(data) {
  const health = data.health;
  const box = document.getElementById('status');
  const line = document.getElementById('status-line');
  const details = document.getElementById('status-details');
  const detailLine = document.getElementById('status-detail-line');
  const list = document.getElementById('issue-list');

  const view = statusView(health);
  box.className = 'status ' + view.level;
  line.textContent = t(view.key, view.params);

  // The full summary is already the visible line for warn/error, so it is
  // repeated inside the details only in the ok state.
  const attention = view.level !== 'ok';
  detailLine.textContent = attention ? '' : t('ui.status.summary', summaryParams(health));
  detailLine.hidden = attention;
  details.hidden = false;
  if (attention !== statusNeedsAttention) details.open = attention;
  statusNeedsAttention = attention;

  list.innerHTML = '';
  const shown = health.issues.slice(0, 60);
  shown.forEach((issue) => {
    const item = document.createElement('li');
    item.className = 'issue-' + (ISSUE_LEVELS[issue.level] ? issue.level : 'warn');
    const level = t(ISSUE_LEVELS[issue.level] || 'ui.issue.warn');
    item.textContent = '[' + level + '] ' + issue.key + ': ' + issueText(issue);
    if (issue.code === 'check.export.gap_risk') {
      const command = document.createElement('code');
      command.textContent = gapRiskCommand(data.directory, issue.params.suggestedLookback,
        data.runtime);
      item.appendChild(command);
    }
    list.appendChild(item);
  });
  if (health.issues.length > shown.length) {
    const item = document.createElement('li');
    item.textContent = t('ui.status.more',
      { count: health.issues.length - shown.length });
    list.appendChild(item);
  }
  list.hidden = health.issues.length === 0;
}

const EXPORT_RANK = { error: 3, warn: 2, ok: 1, unknown: 0 };
// Pure so it can be tested without a DOM. The export script does not derive the
// data directory from its own location, so the directory must be in the command.
// runtime comes from /api/data: the interpreter the dashboard runs on and
// whether the host is Windows, where the command is written for PowerShell.
function gapRiskCommand(directory, lookbackDays, runtime) {
  const windows = Boolean(runtime?.windows);
  const python = runtime?.python || (windows ? 'py' : 'python3');
  const script = directory + (windows ? '\\bin\\' : '/bin/') + 'ccusage-export.py';
  // Single quotes keep both shells from interpreting anything inside;
  // only the quote itself needs care. PowerShell also takes the typographic
  // single quotes as quotes, so they are doubled too.
  const quote = windows
    ? (value) => "'" + value.replace(/['\u2018\u2019\u201A\u201B]/g, "$&$&") + "'"
    : (value) => "'" + value.replaceAll("'", String.raw`'\''`) + "'";
  return (windows ? '& ' : '') + quote(python) + ' ' + quote(script) +
    ' weekly --data-dir ' + quote(directory) + ' --lookback-days ' + lookbackDays;
}

// Most severe finding first; a lower index wins the header.
const EXPORT_CAUSE_ORDER = ['gap_risk', 'never_succeeded', 'last_failed',
  'success_unrecorded', 'future_timestamp', 'overdue'];
const EXPORT_JOB_ORDER = ['daily', 'weekly', 'monthly', 'rtk'];

// A negative age means a timestamp in the future; it is as unusable for
// ranking as a missing one.
function usableAge(entry) {
  return typeof entry.ageHours === 'number' && entry.ageHours >= 0;
}

// Orders two jobs of the same state: cause rank, then the greater usable
// age, then the fixed job order. No fallback for a missing cause: backend
// and frontend ship together, so a missing one is a bug to surface.
function compareExportSeverity(a, b) {
  const byCause = EXPORT_CAUSE_ORDER.indexOf(a.cause) - EXPORT_CAUSE_ORDER.indexOf(b.cause);
  if (byCause !== 0) return byCause;
  const ageA = usableAge(a) ? a.ageHours : -1;
  const ageB = usableAge(b) ? b.ageHours : -1;
  if (ageA !== ageB) return ageB - ageA;
  return EXPORT_JOB_ORDER.indexOf(a.job) - EXPORT_JOB_ORDER.indexOf(b.job);
}

// summarizeExports: worst state wins, but unknown ranks below ok so that a
// fresh install with an idle monthly job does not read "no status" while
// the other jobs run. Within that state the job with the most severe
// finding is named. Returns null when there is nothing to show.
function summarizeExports(exportList) {
  if (!Array.isArray(exportList) || exportList.length === 0) return null;
  const worst = exportList.reduce((best, entry) =>
    (EXPORT_RANK[entry.state] > EXPORT_RANK[best] ? entry.state : best),
  exportList[0].state);
  const job = exportList.filter((entry) => entry.state === worst)
    .sort(compareExportSeverity)[0];
  return { state: worst, job };
}

function relativeAge(hours) {
  const rtf = new Intl.RelativeTimeFormat(state.locale, { numeric: 'auto' });
  return hours < 48
    ? rtf.format(-Math.floor(hours), 'hour')
    : rtf.format(-Math.floor(hours / 24), 'day');
}

function renderExportState(health) {
  const button = document.getElementById('export-state');
  const summary = summarizeExports(health?.exports);
  if (!summary) { button.hidden = true; return; }
  let text;
  if (summary.state === 'ok') {
    text = t('ui.export.ok');
  } else if (summary.state === 'unknown') {
    text = t('ui.export.unknown');
  } else {
    // The "!" keeps the severity readable without the colour.
    const cause = summary.job.cause;
    const name = { job: summary.job.job };
    let body;
    if (cause === 'never_succeeded' || cause === 'last_failed') {
      body = t('ui.export.failed', name);
    } else if (cause === 'future_timestamp' || cause === 'success_unrecorded') {
      // The run worked but its success record is missing: neither "failed"
      // nor an age would be true.
      body = t('ui.export.stale_noage', name);
    } else if ((cause === 'gap_risk' || cause === 'overdue') && usableAge(summary.job)) {
      body = t('ui.export.stale', { job: name.job, age: relativeAge(summary.job.ageHours) });
    } else {
      // Unknown or missing cause (or a known one without a usable age): show
      // no age rather than an invented one, and leave a trace. Not throwing
      // keeps the header alive.
      console.error('unexpected export cause', { job: summary.job.job, cause });
      body = t('ui.export.stale_noage', name);
    }
    text = '! ' + body;
  }
  const lines = health.exports.map((entry) => t('ui.export.job_line', {
    job: entry.job,
    when: entry.lastSuccess ? formatMoment(entry.lastSuccess) : t('ui.export.never')
  }));
  button.hidden = false;
  button.className = 'export-state ' + summary.state;
  button.textContent = text;
  button.setAttribute('title', lines.join('\n'));
  button.setAttribute('aria-label', t('ui.export.aria', { summary: text, jobs: lines.join('; ') }));
}

// Refreshing only health keeps charts and metrics untouched; the backend
// re-evaluates export ages on every request, so this is cheap and current.
let healthRefreshing = false;
// Bumped by every loadAll; a health response that began before a newer
// full load would otherwise overwrite the fresher health from that load.
let healthGeneration = 0;
const HEALTH_REFRESH_MS = 15 * 60 * 1000;
async function refreshHealth() {
  if (healthRefreshing || !state.data) return;
  healthRefreshing = true;
  const generation = healthGeneration;
  try {
    const health = await getJSON('/api/health');
    if (!state.data || generation !== healthGeneration) return;
    state.data.health = health;
    renderStatus(state.data);
    renderExportState(health);
  } catch (error) {
    console.error('health refresh failed', error);
  } finally {
    healthRefreshing = false;
  }
}

function renderFiles(data) {
  const body = document.querySelector('#file-table tbody');
  body.innerHTML = '';
  applySortAria('file-table');
  const sort = state.sort['file-table'];
  // Totals are nested and absent for some files; flatten them so the sort
  // key addresses a plain field and a missing value sorts last.
  const files = data.files.map((file) => ({
    ...file,
    totalTokens: file.hasTotals ? file.totals.totalTokens : null,
    totalCost: file.hasTotals ? file.totals.totalCost : null
  }));
  sortRows(files, sort.key, sort.dir, state.locale).forEach((file) => {
    const row = document.createElement('tr');

    const nameTd = document.createElement('td');
    const code = document.createElement('code');
    code.textContent = file.name;
    nameTd.appendChild(code);
    row.appendChild(nameTd);

    const statusTd = document.createElement('td');
    if (file.accepted) {
      statusTd.textContent = t('ui.files.accepted');
    } else {
      const strong = document.createElement('strong');
      strong.textContent = t('ui.files.rejected');
      statusTd.appendChild(strong);
    }
    row.appendChild(statusTd);

    const schemaTd = document.createElement('td');
    schemaTd.textContent = file.schemas.length
      ? file.schemas.map((s) => (s === 'period'
          ? t('ui.files.schema.period') : t('ui.files.schema.date'))).join(', ')
      : '–';
    row.appendChild(schemaTd);

    [nf0.format(file.days),
      file.hasTotals ? nf0.format(file.totals.totalTokens) : '–',
      file.hasTotals ? euroLessDollar(file.totals.totalCost, 2) : '–'
    ].forEach((text) => {
      const td = document.createElement('td');
      td.className = 'num';
      td.textContent = text;
      row.appendChild(td);
    });

    body.appendChild(row);
  });
}

/* ---------- Bedienelemente ---------- */
function buildPeriodOptions(data) {
  const select = document.getElementById('period');
  const previous = state.period;
  select.innerHTML = '';
  const all = new Option(t('ui.filter.period.all'), 'all');
  select.add(all);
  RELATIVE_PERIODS.forEach((period) => {
    select.add(new Option(t('ui.filter.period.' + period), period));
  });
  data.months.forEach((month) => select.add(new Option(formatMonth(month), month)));
  select.add(new Option(t('ui.filter.period.custom'), 'custom'));
  select.value = [...select.options].some((o) => o.value === previous) ? previous : defaultPeriodOf(data);

  // The bounds must also admit the default range, otherwise the inputs
  // would show it as invalid while the data ends earlier than today.
  const fallback = defaultRange(data);
  const min = fallback.from;
  const max = data.range.to && data.range.to > fallback.to ? data.range.to : fallback.to;
  ['date-from', 'date-to'].forEach((id) => {
    const input = document.getElementById(id);
    input.min = min;
    input.max = max;
  });

  // A reload or language switch rebuilds this list; a custom range the
  // user already picked survives it.
  if (select.value === 'custom' && state.period === 'custom' && state.from) {
    toggleRangeInputs();
  } else {
    applyPeriod(select.value, data);
  }
}

// The inputs always show the span the period stands for, so state.from and
// state.to hold that span too; activeRange reads them only for "custom".
function applyPeriod(period, data = state.data) {
  state.period = period;
  const months = relativeMonths(period);
  let shown;
  if (period === 'all' || period === 'custom') shown = defaultRange(data);
  else if (months) shown = lastMonthsRange(months, new Date());
  else shown = monthRange(period);
  state.from = shown.from;
  state.to = shown.to;
  document.getElementById('date-from').value = shown.from;
  document.getElementById('date-to').value = shown.to;
  toggleRangeInputs();
}

function toggleRangeInputs() {
  const disabled = state.period !== 'custom';
  document.getElementById('date-from').disabled = disabled;
  document.getElementById('date-to').disabled = disabled;
}

function buildModelFilter(data) {
  const box = document.getElementById('model-filter');
  box.innerHTML = '';
  data.models.forEach((model) => {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = model;
    input.checked = state.selectedModels.has(model);
    input.addEventListener('change', () => {
      if (input.checked) state.selectedModels.add(model);
      else state.selectedModels.delete(model);
      resetSessionsPage('models');
      syncHash('push');
      void refreshMetrics();
    });
    const swatch = document.createElement('span');
    swatch.className = 'swatch';
    swatch.style.background = colorFor(model);
    label.append(input, swatch, document.createTextNode(model));
    box.appendChild(label);
  });
}

function setModels(filterFn) {
  state.selectedModels = new Set(state.data.models.filter(filterFn));
  buildModelFilter(state.data);
  resetSessionsPage('models');
  syncHash('push');
  void refreshMetrics();
}

/* ---------- Kennzahlen ---------- */
function renderMetrics() {
  const m = state.metrics;
  renderKpis(m);
  renderProjection(m);
  renderModelTable(m);
  renderMonthTable(m);
  renderTopDays(m);
  renderAgentsNote(m);
  renderCharts(m);
}

function kpi(label, value, sub) {
  return `<div class="kpi"><div class="label">${label}</div>
    <div class="value">${value}</div>
    <div class="sub">${sub || ''}</div></div>`;
}

function renderKpis(m) {
  const s = m.summary;
  const box = document.getElementById('kpis');
  if (!s.daysWithData) {
    box.innerHTML = '<div class="kpi"><div class="label">' + t('ui.overview.kpi.nodata') +
      '</div><div class="value">–</div><div class="sub">' +
      t('ui.overview.kpi.nodata.sub') + '</div></div>';
    return;
  }
  box.innerHTML = [
    kpi(t('ui.common.kpi.totalcost'), euroLessDollar(s.totalCost, 2),
      t('ui.overview.kpi.range', { first: s.firstDay, last: s.lastDay })),
    kpi(t('ui.overview.kpi.tokens'), num(s.totalTokens, 0),
      t('ui.overview.kpi.tokens.sub', { output: s.outputTokens })),
    kpi(t('ui.common.days_with_data'), num(s.daysWithData, 0),
      t('ui.overview.kpi.missing', { missing: s.missingDays, calendar: s.calendarDays })),
    kpi(t('ui.overview.kpi.median'), euroLessDollar(s.medianCostPerDay, 2),
      t('ui.overview.kpi.median.sub', { mean: s.meanCostPerDay })),
    kpi(t('ui.overview.kpi.maxday'), euroLessDollar(s.maxCostDay.value, 2),
      t('ui.overview.kpi.maxday.sub', { date: s.maxCostDay.date, tokens: s.maxCostDay.totalTokens })),
    kpi(t('ui.overview.kpi.minday'), euroLessDollar(s.minCostDay.value, 2), formatDate(s.minCostDay.date)),
    kpi(t('ui.common.cpm'), euroLessDollar(s.costPerMillionTokens, 3),
      s.minCostPerMillionTokens
        ? t('ui.overview.kpi.cpm.sub', {
            min: s.minCostPerMillionTokens.value, minDate: s.minCostPerMillionTokens.date,
            max: s.maxCostPerMillionTokens.value, maxDate: s.maxCostPerMillionTokens.date
          })
        : ''),
    kpi(t('ui.overview.kpi.reload'), num(s.contextReloadFactor, 1),
      t('ui.overview.kpi.reload.sub'))
  ].join('');
}

function renderProjection(m) {
  const box = document.getElementById('projection');
  const p = m.projection;
  if (!p) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = '';
  const lead = document.createElement('strong');
  lead.textContent = t('ui.overview.projection.lead');
  box.appendChild(lead);
  const rest = document.createElement('span');
  rest.textContent = ' ' + t('ui.overview.projection.body', {
    month: formatMonth(p.month),
    daysWithData: p.daysWithData,
    daysInMonth: p.daysInMonth,
    actualCost: p.actualCost,
    meanCostPerDay: p.meanCostPerDay
  });
  box.appendChild(rest);
  const value = document.createElement('strong');
  value.textContent = ' ' + euroLessDollar(p.projectedCost, 2);
  box.appendChild(value);
  const tail = document.createElement('span');
  tail.textContent = t('ui.overview.projection.tail');
  box.appendChild(tail);
}

// Row builders for the table renderers: foreign text goes in via textContent only.
function appendCell(row, text, className) {
  const cell = document.createElement('td');
  if (className) cell.className = className;
  cell.textContent = text;
  row.appendChild(cell);
  return cell;
}

function swatchElement(model) {
  const swatch = document.createElement('span');
  swatch.className = 'swatch';
  swatch.style.background = colorFor(model);
  return swatch;
}

function renderModelTable(m) {
  const body = document.querySelector('#model-table tbody');
  body.innerHTML = '';
  applySortAria('model-table');
  const sort = state.sort['model-table'];
  sortRows(m.models, sort.key, sort.dir, state.locale).forEach((entry) => {
    const row = document.createElement('tr');
    const nameCell = appendCell(row, '');
    nameCell.appendChild(swatchElement(entry.model));
    nameCell.appendChild(document.createTextNode(' ' + entry.model));
    const agentCell = appendCell(row, '');
    const agentTag = document.createElement('span');
    agentTag.className = 'tag';
    agentTag.textContent = entry.agent;
    agentCell.appendChild(agentTag);
    appendCell(row, euroLessDollar(entry.cost, 2), 'num');
    appendCell(row, pct(entry.costShare), 'num');
    appendCell(row, num(entry.totalTokens, 0), 'num');
    appendCell(row, num(entry.outputTokens, 0), 'num');
    appendCell(row, euroLessDollar(entry.costPerMillionOutputTokens, 2), 'num');
    appendCell(row, euroLessDollar(entry.costPerMillionTokens, 3), 'num');
    appendCell(row, num(entry.contextReloadFactor, 1), 'num');
    appendCell(row, num(entry.days, 0), 'num');
    appendCell(row, formatDate(entry.firstDay));
    appendCell(row, formatDate(entry.lastDay));
    body.appendChild(row);
  });
}

function renderMonthTable(m) {
  const body = document.querySelector('#month-table tbody');
  body.innerHTML = '';
  applySortAria('month-table');
  const sort = state.sort['month-table'];
  sortRows(m.months, sort.key, sort.dir, state.locale).forEach((month) => {
    const row = document.createElement('tr');
    row.innerHTML = `
      <td>${formatMonth(month.month)}</td>
      <td class="num">${num(month.days, 0)}</td>
      <td class="num">${num(month.totalTokens, 0)}</td>
      <td class="num">${euroLessDollar(month.totalCost, 2)}</td>
      <td class="num">${euroLessDollar(month.costPerMillionTokens, 3)}</td>`;
    body.appendChild(row);
  });
  if (m.months.length > 1) {
    const row = document.createElement('tr');
    row.innerHTML = `<td><strong>${t('ui.common.sum')}</strong></td>
      <td class="num"><strong>${num(m.summary.daysWithData, 0)}</strong></td>
      <td class="num"><strong>${num(m.summary.totalTokens, 0)}</strong></td>
      <td class="num"><strong>${euroLessDollar(m.summary.totalCost, 2)}</strong></td>
      <td class="num"><strong>${euroLessDollar(m.summary.costPerMillionTokens, 3)}</strong></td>`;
    body.appendChild(row);
  }
}

function renderTopDays(m) {
  const body = document.querySelector('#topdays-table tbody');
  body.innerHTML = '';
  applySortAria('topdays-table');
  const sort = state.sort['topdays-table'];
  sortRows(m.topDays, sort.key, sort.dir, state.locale).forEach((day) => {
    const row = document.createElement('tr');
    appendCell(row, formatDate(day.date));
    appendCell(row, euroLessDollar(day.totalCost, 2), 'num');
    appendCell(row, num(day.totalTokens, 0), 'num');
    appendCell(row, euroLessDollar(day.costPerMillionTokens, 3), 'num');
    const breakdown = appendCell(row, '', 'breakdown');
    day.models.forEach((entry, index) => {
      if (index > 0) breakdown.appendChild(document.createTextNode(' '));
      const tag = document.createElement('span');
      tag.className = 'tag';
      tag.appendChild(swatchElement(entry.model));
      tag.appendChild(document.createTextNode(
        ` ${entry.model}: ${euroLessDollar(entry.cost, 2)} / ${num(entry.totalTokens, 0)} Tokens`));
      breakdown.appendChild(tag);
    });
    body.appendChild(row);
  });
}

/* ---------- Diagramme ---------- */
function chartBase() {
  const ink = cssVar('--ink');
  const muted = cssVar('--muted');
  const line = cssVar('--line');
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { labels: { color: ink, boxWidth: 12, font: { size: 11 } } },
      tooltip: { callbacks: {} }
    },
    scales: {
      x: { ticks: { color: muted, maxRotation: 0, autoSkip: true, maxTicksLimit: 14 },
           grid: { color: line } },
      y: { ticks: { color: muted }, grid: { color: line } }
    },
    __ink: ink, __muted: muted, __line: line
  };
}

function mount(id, config) {
  if (charts[id]) { charts[id].destroy(); delete charts[id]; }
  const canvas = document.getElementById(id);
  if (!canvas) return;
  if (!HAS_CHARTS) return;
  charts[id] = new window.Chart(canvas.getContext('2d'), config);
}

function chartFallbacks() {
  document.querySelectorAll('.canvas-box').forEach((box) => {
    if (box.querySelector('.chart-fallback')) return;
    box.innerHTML = '<div class="chart-fallback">' + t('ui.chart.fallback') + '</div>';
  });
}

function renderCharts(m) {
  if (!HAS_CHARTS) { chartFallbacks(); return; }
  renderCumulative(m);
  renderStacked(m);
  renderCpm(m);
  renderPareto(m);
  renderTimeline(m);
  renderReload(m);
  // The agent split follows the measure switch like every other chart, so it
  // is drawn here and not only on a metrics load.
  renderAgents(m);
}

function renderCumulative(m) {
  const base = chartBase();
  const datasets = m.cumulativeByMonth.series.map((series, index) => ({
    label: formatMonth(series.month),
    data: series.data,
    borderColor: PALETTE[index % PALETTE.length],
    backgroundColor: PALETTE[index % PALETTE.length],
    borderWidth: 2, pointRadius: 0, tension: 0.15, spanGaps: false
  }));
  mount('chart-cumulative', {
    type: 'line',
    data: { labels: m.cumulativeByMonth.labels.map((d) => t('ui.overview.cumulative.day', { day: d })), datasets },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${euroLessDollar(c.parsed.y, 2)}` } }
      },
      scales: {
        ...base.scales,
        y: {
          ...base.scales.y,
          title: { display: true, text: t('ui.overview.cumulative.axis'), color: base.__muted },
          ticks: { color: base.__muted, callback: (v) => nf0.format(v) + ' $' }
        }
      }
    }
  });
}

function renderStacked(m) {
  const base = chartBase();
  const key = state.measure;
  const datasets = m.stackedByModel.datasets.map((set) => ({
    label: set.isOther ? t('ui.models.other') : set.model,
    data: set[key],
    backgroundColor: set.isOther ? OTHER_COLOR : colorFor(set.model),
    borderWidth: 0
  }));
  mount('chart-stacked', {
    type: 'bar',
    data: { labels: m.stackedByModel.labels.map(formatDate), datasets },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: {
          callbacks: {
            label: (c) => c.parsed.y === null ? null : `${c.dataset.label}: ${measureValue(c.parsed.y)}`,
            footer: stackFooter
          }
        }
      },
      scales: {
        x: { ...base.scales.x, stacked: true },
        y: {
          ...base.scales.y,
          stacked: true,
          title: { display: true, text: measureLabel(), color: base.__muted },
          ticks: {
            color: base.__muted,
            callback: (v) => key === 'cost' ? nf0.format(v) + ' $' : nf0.format(v)
          }
        }
      }
    }
  });
}

function renderCpm(m) {
  const base = chartBase();
  mount('chart-cpm', {
    type: 'line',
    data: {
      labels: m.dailySeries.labels.map(formatDate),
      datasets: [
        {
          label: t('ui.overview.cpm.daily'),
          data: m.dailySeries.costPerMillionTokens,
          borderColor: PALETTE[2], backgroundColor: PALETTE[2],
          borderWidth: 1.4, pointRadius: 0, spanGaps: false, tension: 0.1
        },
        {
          label: t('ui.overview.cpm.ma7'),
          data: m.dailySeries.costPerMillionTokensMA7,
          borderColor: PALETTE[1], backgroundColor: PALETTE[1],
          borderWidth: 2.4, pointRadius: 0, spanGaps: false, tension: 0.2
        }
      ]
    },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${euroLessDollar(c.parsed.y, 3)}` } }
      },
      scales: {
        ...base.scales,
        y: {
          ...base.scales.y,
          title: { display: true, text: t('ui.overview.cpm.axis'), color: base.__muted },
          ticks: { color: base.__muted, callback: (v) => nf2.format(v) + ' $' }
        }
      }
    }
  });
}

function renderPareto(m) {
  const base = chartBase();
  const key = state.measure;
  const values = key === 'cost' ? m.pareto.cost : m.pareto.tokens;
  mount('chart-pareto', {
    type: 'bar',
    data: {
      labels: m.pareto.labels,
      datasets: [
        {
          type: 'bar', label: measureLabel(), data: values, yAxisID: 'y',
          backgroundColor: m.pareto.labels.map(colorFor), borderWidth: 0, order: 2
        },
        {
          type: 'line', label: t('ui.overview.pareto.cum'),
          data: m.pareto.cumulativePercent, yAxisID: 'y1',
          borderColor: base.__ink, backgroundColor: base.__ink,
          borderWidth: 2, pointRadius: 3, order: 1
        }
      ]
    },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: {
          callbacks: {
            label: (c) => c.dataset.yAxisID === 'y1'
              ? t('ui.overview.pareto.tooltip', { value: pct(c.parsed.y) })
              : `${measureLabel()}: ${measureValue(c.parsed.y)}`
          }
        }
      },
      scales: {
        x: { ticks: { color: base.__muted, maxRotation: 60, minRotation: 45, font: { size: 10 } },
             grid: { color: base.__line } },
        y: {
          position: 'left', ticks: { color: base.__muted,
            callback: (v) => key === 'cost' ? nf0.format(v) + ' $' : nf0.format(v) },
          grid: { color: base.__line }
        },
        y1: {
          position: 'right', min: 0, max: 100,
          ticks: { color: base.__muted, callback: (v) => nf0.format(v) + ' %' },
          grid: { drawOnChartArea: false }
        }
      }
    }
  });
}

function renderTimeline(m) {
  const base = chartBase();
  const entries = m.timeline;
  if (!entries.length) { mount('chart-timeline', { type: 'bar', data: { labels: [], datasets: [] } }); return; }
  const origin = new Date(m.summary.firstDay + 'T00:00:00Z').getTime();
  const dayMs = 86400000;
  const toIndex = (iso) => Math.round((new Date(iso + 'T00:00:00Z').getTime() - origin) / dayMs);
  const fromIndex = (index) => {
    const date = new Date(origin + index * dayMs);
    return formatDate(date.toISOString().slice(0, 10));
  };
  mount('chart-timeline', {
    type: 'bar',
    data: {
      labels: entries.map((e) => e.model),
      datasets: [{
        label: t('ui.overview.timeline.span'),
        data: entries.map((e) => [toIndex(e.firstDay), toIndex(e.lastDay) + 1]),
        backgroundColor: entries.map((e) => colorFor(e.model)),
        borderWidth: 0, borderSkipped: false
      }]
    },
    options: {
      ...base,
      indexAxis: 'y',
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (c) => {
              const e = entries[c.dataIndex];
              return t('ui.overview.timeline.tooltip',
                { first: e.firstDay, last: e.lastDay, days: e.days });
            }
          }
        }
      },
      scales: {
        x: {
          type: 'linear',
          ticks: { color: base.__muted, maxTicksLimit: 8, callback: (v) => fromIndex(v) },
          grid: { color: base.__line }
        },
        y: { ticks: { color: base.__muted, font: { size: 11 } }, grid: { display: false } }
      }
    }
  });
}

function renderReload(m) {
  const base = chartBase();
  mount('chart-reload', {
    type: 'line',
    data: {
      labels: m.dailySeries.labels.map(formatDate),
      datasets: [{
        label: t('ui.overview.reload.series'),
        data: m.dailySeries.contextReloadFactor,
        borderColor: PALETTE[5], backgroundColor: PALETTE[5],
        borderWidth: 1.8, pointRadius: 0, spanGaps: false, tension: 0.15
      }]
    },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: { callbacks: { label: (c) => t('ui.overview.reload.axis') + ' ' + num(c.parsed.y, 1) } }
      },
      scales: {
        ...base.scales,
        y: {
          ...base.scales.y,
          title: { display: true, text: t('ui.overview.reload.axis'), color: base.__muted },
          ticks: { color: base.__muted, callback: (v) => nf0.format(v) }
        }
      }
    }
  });
}

function renderAgentsNote(m) {
  const split = m.agentSplit;
  const note = document.getElementById('agents-note');
  if (split.firstAgentsDate) {
    note.textContent = t('ui.overview.agents.note.from', { date: split.firstAgentsDate });
  } else {
    note.textContent = t('ui.overview.agents.note.derived');
  }
}

function renderAgents(m) {
  const split = m.agentSplit;
  const base = chartBase();
  const key = state.measure === 'cost' ? 'cost' : 'tokens';
  mount('chart-agents', {
    type: 'bar',
    data: {
      labels: split.labels.map(formatDate),
      datasets: split.datasets.map((set, index) => ({
        label: agentLabel(set.label),
        data: set[key],
        backgroundColor: PALETTE[index % PALETTE.length],
        borderWidth: 0
      }))
    },
    options: {
      ...base,
      plugins: {
        ...base.plugins,
        tooltip: {
          callbacks: {
            label: (c) => c.parsed.y === null ? null : `${c.dataset.label}: ${measureValue(c.parsed.y)}`,
            footer: stackFooter
          }
        }
      },
      scales: {
        ...base.scales,
        x: { ...base.scales.x, stacked: true },
        y: {
          ...base.scales.y,
          stacked: true,
          title: { display: true, text: measureLabel(), color: base.__muted }
        }
      }
    }
  });
}

/* ---------- Ereignisse ---------- */
document.getElementById('reload').addEventListener('click', () => { void loadAll(true); });
document.getElementById('period').addEventListener('change', (event) => {
  applyPeriod(event.target.value);
  resetSessionsPage('period');
  syncHash('push');
  void refreshMetrics();
});
function refreshCustomRange() {
  const from = document.getElementById('date-from').value;
  const to = document.getElementById('date-to').value;
  if (!from || !to || from > to) return;
  state.from = from;
  state.to = to;
  resetSessionsPage('period');
  syncHash('replace');
  void refreshMetrics();
}
document.getElementById('date-from').addEventListener('input', refreshCustomRange);
document.getElementById('date-to').addEventListener('input', refreshCustomRange);
document.getElementById('measure').addEventListener('change', (event) => {
  state.measure = event.target.value;
  syncHash('push');
  if (state.metrics) renderCharts(state.metrics);
  redrawActiveTab();
});
document.getElementById('models-all').addEventListener('click', () => setModels(() => true));
document.getElementById('models-none').addEventListener('click', () => setModels(() => false));
document.getElementById('models-claude').addEventListener('click',
  () => setModels((m) => !m.startsWith('gpt-')));
document.getElementById('models-codex').addEventListener('click',
  () => setModels((m) => m.startsWith('gpt-')));
document.querySelectorAll('.tab').forEach((button) => {
  button.addEventListener('click', () => setTab(button.dataset.tab));
});

Object.keys(SORT_REDRAW).forEach((tableId) => {
  document.querySelector(`#${tableId} thead`)
    .addEventListener('click', (event) => onSortClick(tableId, event));
});

document.querySelector('#sessions-table thead')
  .addEventListener('click', onSessionsSortClick);
document.getElementById('session-project').addEventListener('change', (event) => {
  changeSessionsView('project', { project: event.target.value });
});
document.getElementById('sessions-prev').addEventListener('click', () => {
  changeSessionsView('page', { page: Math.max(1, state.sessionsView.page - 1) });
});
document.getElementById('sessions-next').addEventListener('click', () => {
  changeSessionsView('page', { page: state.sessionsView.page + 1 });
});

window.addEventListener('popstate', onHashNavigation);
window.addEventListener('hashchange', onHashNavigation);

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') void refreshHealth();
});

// A tab that stays visible would otherwise never see overdue or gap_risk.
setInterval(() => {
  if (document.visibilityState === 'visible') void refreshHealth();
}, HEALTH_REFRESH_MS);

document.getElementById('export-state').addEventListener('click', () => {
  const box = document.getElementById('status');
  const details = document.getElementById('status-details');
  // showFatal hides the details on purpose; there is nothing to open then.
  if (details.hidden) return;
  // The status can be green and collapsed while the export state is not.
  details.open = true;
  box.scrollIntoView({ block: 'start' });
  box.focus();
});

if (window.matchMedia) {
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (state.metrics) renderCharts(state.metrics);
    redrawActiveTab();
  });
}

if (!HAS_CHARTS) chartFallbacks();
state.lang = initialLang();
state.locale = window.I18N[state.lang].locale;
document.documentElement.lang = state.lang;
buildFormatters(state.locale);
applyStaticTexts();
buildLangSelect();
applyTab(parseViewHash(location.hash).tab);
// A classic script, not a module: top-level await is not available here.
void loadAll(false); // NOSONAR
