/**
 * Runs the /graph page's own script with a stub page and a stub server that wants the setup token.
 * node tests/test_graph_token.mjs
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const web = new URL('../openosint/web/', import.meta.url);
const html = readFileSync(new URL('graph.html', web), 'utf8');
const script = readFileSync(new URL('static/graph-store.js', web), 'utf8');
const TOKEN = 'tok';
const settle = () => new Promise((done) => setTimeout(done, 5));

async function openPage({ search = '', serverToken = TOKEN, restricted = false } = {}) {
  const elements = {};
  const element = (id) => {
    assert(html.includes(`id="${id}"`), `graph.html has no #${id}`);
    const classes = new Set();
    const listeners = {};
    return {
      value: '', textContent: '', innerHTML: '', style: { display: id === 'token-row' ? 'none' : '' },
      classList: {
        add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c),
        toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
      },
      addEventListener: (name, run) => { listeners[name] = run; },
      fire: async (name, event = {}) => { listeners[name](event); await settle(); },
      querySelector: () => element(id),
    };
  };
  const $ = (id) => (elements[id] ||= element(id));
  const requests = [];
  const fetch = async (url, options = {}) => {
    const sent = (options.headers || {})['X-Setup-Token'];
    requests.push({ url, sent });
    if (restricted) return Response.json({ message: 'not available here' }, { status: 403 });
    if (serverToken && sent !== serverToken) {
      return Response.json({ message: 'needs the setup token', needs_setup_token: true }, { status: 403 });
    }
    if (url.includes('candidates')) return Response.json({ candidates: [] });
    return Response.json({ nodes: [], edges: [], same_as: [], meta: { empty: true, rendered_count: 0, depth: 2 } });
  };
  const cy = { on() {}, destroy() {}, nodes: () => [], edges: () => [] };
  const page = {
    window: { cytoscape: () => cy }, fetch,
    document: { getElementById: $, addEventListener() {}, documentElement: {} },
    getComputedStyle: () => ({ getPropertyValue: () => '' }),
    location: { search, href: 'http://127.0.0.1/graph' + search, toString() { return this.href; } },
    history: { replaceState() {} },
  };
  new Function(...Object.keys(page), script)(...Object.values(page));
  await settle();
  return { $, requests, asksForToken: () => $('token-row').style.display !== 'none' };
}

// No token on the server: nothing changes for the user.
let page = await openPage({ serverToken: null });
assert(!page.asksForToken());
assert($shown(page));
assert(page.requests.every((r) => r.sent === undefined));

// A restricted instance would refuse the token too, so the page does not ask for it.
page = await openPage({ restricted: true });
assert(!page.asksForToken());

// Token on the server: the page asks, and does not claim that the graph is empty.
page = await openPage({ search: '?entity_id=person-a' });
assert(page.asksForToken());
assert(!$shown(page));
assert.equal(page.$('status').textContent, 'needs the setup token');

// A wrong token costs one attempt, not one per request of the page.
page.requests.length = 0;
page.$('token').value = 'wrong';
await page.$('token').fire('keydown', { key: 'Enter' });
assert.equal(page.requests.length, 1);
assert.equal(page.$('status').textContent, 'needs the setup token');

// The right one loads what was refused, with the token on every request.
page.requests.length = 0;
page.$('token').value = ` ${TOKEN} `;
await page.$('token').fire('keydown', { key: 'Enter' });
assert.deepEqual(page.requests.map((r) => r.url.split('?')[0]), ['/api/graph/review/candidates', '/api/graph/subgraph']);
assert(page.requests.every((r) => r.sent === TOKEN));
assert.match(page.$('status').textContent, /0 nodes/);

// The Load button works as well as Enter.
page = await openPage();
page.$('token').value = TOKEN;
await page.$('load').fire('click');
assert.equal(page.$('status').textContent, 'enter an entity id');
assert($shown(page));

// A review panel that was refused loads again; one that shows a pair keeps its place.
for (const [pairOnScreen, reads] of [[false, 2], [true, 1]]) {
  page = await openPage();
  page.$('review').classList.add('open');
  page.$('rv-foot').classList.toggle('show', pairOnScreen);
  page.requests.length = 0;
  page.$('token').value = TOKEN;
  await page.$('load').fire('click');
  assert.equal(page.requests.length, reads);
}

// Every request to the graph API goes through the helper that sends the token.
assert.equal(script.match(/\bfetch\(/g).length, 1);

function $shown(p) { return p.$('empty').classList.contains('show'); }
console.log('ok');
