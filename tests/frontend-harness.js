/* Shared test harness for frontend tests. */
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const APP_JS = path.resolve(__dirname, '..', 'static', 'app.js');

class FakeElement {
  constructor(tagName = 'div') {
    this.tagName = String(tagName).toUpperCase();
    this.listeners = {};
    this.options = [];
    this.value = '';
    this.hidden = false;
    this.dataset = {};
    this.style = {};
    this.classList = { toggle() {} };
    this.children = [];
    this.attributes = {};
    this.parent = null;
    this.ownText = '';
    this.html = '';
  }

  // Like the DOM: assigning text or markup replaces the children.
  get textContent() {
    return this.ownText + this.children.map(nodeText).join('');
  }

  set textContent(value) {
    this.children = [];
    this.ownText = String(value);
    this.html = '';
  }

  get innerHTML() { return this.html; }

  set innerHTML(value) {
    this.children = [];
    this.ownText = '';
    this.html = String(value);
  }

  focus() {}
  scrollIntoView() {}
  getContext() { return { canvas: this }; }

  add(option) { this.options.push(option); }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }

  appendChild(node) {
    if (node instanceof FakeElement) node.parent = this;
    this.children.push(node);
    return node;
  }

  prepend(node) {
    if (node instanceof FakeElement) node.parent = this;
    this.children.unshift(node);
  }

  // Supports the only selector form app.js uses on elements: '.class'.
  querySelector(selector) {
    if (!selector.startsWith('.')) return null;
    const name = selector.slice(1);
    for (const child of this.children) {
      if (!(child instanceof FakeElement)) continue;
      if (String(child.className || '').split(' ').includes(name)) return child;
      const deeper = child.querySelector(selector);
      if (deeper) return deeper;
    }
    return null;
  }

  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter((node) => node !== this);
    this.parent = null;
  }

  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null; }
}

function nodeText(node) {
  return node instanceof FakeElement ? node.textContent : String(node);
}

// The element children only, without text nodes.
function elementChildren(element) {
  return element.children.filter((node) => node instanceof FakeElement);
}

// Text of every element child, one entry per child; for table rows and lists.
function childTexts(element) {
  return elementChildren(element).map((node) => node.textContent);
}

// Records every chart app.js creates, so tests can read the configuration.
function chartRecorder() {
  const created = [];
  class FakeChart {
    constructor(context, config) {
      this.canvas = context.canvas;
      this.config = config;
      this.destroyed = false;
      created.push(this);
    }

    destroy() { this.destroyed = true; }
  }
  return { FakeChart, created };
}

// options.charts installs a recording Chart class before app.js runs, which
// switches on the chart code paths (HAS_CHARTS). options.all maps a selector
// to the list querySelectorAll returns; options.lang and options.I18N replace
// the default catalogue; options.matchMedia replaces the colour scheme query.
function loadFrontend(startHash = '', options = {}) {
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) elements.set(id, new FakeElement());
    return elements.get(id);
  };
  // One element per selector, so a tbody filled by app.js can be read back.
  const selected = new Map();
  const select = (selector) => {
    if (!selected.has(selector)) selected.set(selector, new FakeElement());
    return selected.get(selector);
  };
  const all = new Map(Object.entries(options.all || {}));
  const recorder = chartRecorder();
  const storage = new Map();
  const requests = [];
  const responses = [];
  const documentListeners = {};
  const intervals = [];
  const windowListeners = {};
  const location = { hash: startHash, pathname: '/', search: '' };
  const history = {
    pushes: [],
    replaces: [],
    pushState(_state, _title, url) { this.pushes.push(url); follow(url); },
    replaceState(_state, _title, url) { this.replaces.push(url); follow(url); },
  };
  // Mirrors the browser: a written URL becomes the new location.hash.
  function follow(url) {
    const index = String(url).indexOf('#');
    location.hash = index >= 0 ? String(url).slice(index) : '';
  }
  const strings = new Proxy({}, {
    get: (_target, key) => String(key),
    getOwnPropertyDescriptor: (_target, key) => ({
      configurable: true, enumerable: true, value: String(key),
    }),
  });
  const context = {
    console,
    location,
    history,
    Date,
    Intl,
    Map,
    Set,
    URLSearchParams,
    setInterval(callback, ms) { intervals.push({ callback, ms }); return intervals.length; },
    Option: function Option(text, value) { return { text, value }; },
    fetch(url) {
      requests.push(url);
      return new Promise((resolve) => responses.push({ url, resolve }));
    },
    getComputedStyle() { return { getPropertyValue() { return ''; } }; },
    document: {
      documentElement: {},
      getElementById: element,
      querySelector: select,
      querySelectorAll(selector) { return all.get(selector) || []; },
      createElement(tagName) { return new FakeElement(tagName); },
      createTextNode(text) { return text; },
      addEventListener(name, callback) { documentListeners[name] = callback; },
      visibilityState: 'visible',
      title: '',
    },
    window: {
      I18N: options.I18N || {
        de: { locale: 'de-DE', label: 'Deutsch', months: [], strings },
      },
      localStorage: options.localStorage || {
        getItem(key) { return storage.has(key) ? storage.get(key) : null; },
        setItem(key, value) { storage.set(key, String(value)); },
      },
      sessionStorage: { getItem() { return null; }, setItem() {} },
      matchMedia: options.matchMedia || (() => ({ addEventListener() {} })),
      location,
      history,
      addEventListener(name, callback) { windowListeners[name] = callback; },
    },
    navigator: { language: options.language || 'de-DE' },
  };
  if (options.charts) context.window.Chart = recorder.FakeChart;
  context.window.window = context.window;
  context.window.document = context.document;
  vm.createContext(context);
  const source = fs.readFileSync(APP_JS, 'utf8');
    // An absolute filename lets V8 coverage attribute the code to static/app.js.
  vm.runInContext(source, context, { filename: APP_JS });
  return {
    context, element, requests, responses, documentListeners, intervals,
    windowListeners, location, history,
    select, all, charts: recorder.created, storage,
  };
}

function metricsPayload(dateFrom) {
  return {
    filter: { from: dateFrom, to: '2026-09-14', models: [] },
    summary: { daysWithData: 0 },
    months: [],
    cumulativeByMonth: { labels: [], series: [] },
    dailySeries: {
      labels: [], cost: [], tokens: [], outputTokens: [],
      costPerMillionTokens: [], costPerMillionTokensMA7: [],
      contextReloadFactor: [],
    },
    stackedByModel: { labels: [], datasets: [] },
    models: [],
    pareto: { labels: [], cost: [], tokens: [], cumulativePercent: [] },
    timeline: [],
    topDays: [],
    projection: null,
    agentSplit: { labels: [], datasets: [], firstAgentsDate: null },
  };
}

function answer(request, payload) {
  request.resolve({ ok: true, json: async () => payload });
}

module.exports = {
  FakeElement,
  elementChildren,
  childTexts,
  loadFrontend,
  metricsPayload,
  answer,
};
