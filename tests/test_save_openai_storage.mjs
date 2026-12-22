import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

function loadPage(fetchImpl) {
  const stored = new Map();
  const store = {
    getItem: (k) => (stored.has(k) ? stored.get(k) : null),
    setItem: (k, v) => stored.set(k, String(v)),
    removeItem: (k) => stored.delete(k),
  };
  const started = [];
  const components = {};
  Object.assign(globalThis, {
    window: {
      OPENOSINT_CONFIG: { proxyBaseUrl: '' },
      location: { origin: 'http://localhost' },
      _setupClient: { setupHeaders: () => ({ 'Content-Type': 'application/json' }) },
    },
    document: {
      addEventListener: (name, run) => { if (name === 'alpine:init') started.push(run); },
      getElementById: () => null,
    },
    localStorage: store,
    sessionStorage: store,
    Alpine: { data: (name, make) => { components[name] = make; } },
    fetch: fetchImpl,
  });

  const html = readFileSync(new URL('../openosint/web/index.html', import.meta.url), 'utf8');
  (0, eval)(html.match(/<script>\n([\s\S]*?)<\/script>/)[1]);
  started.forEach((run) => run());
  const page = components.openosint();
  page.fetchHealth = async () => {};
  return { page, stored };
}

test('saveOpenai does not store a refused Base URL in localStorage (#119)', async () => {
  const { page, stored } = loadPage(async () => ({
    ok: true,
    json: async () => ({ rejected: ['OPENAI_BASE_URL'], message: 'Refused address' }),
  }));

  page.settings.openaiBaseUrl = 'http://user:secret@169.254.169.254/v1';
  await page.saveOpenai();

  assert.equal(page.openaiTestOk, false);
  assert.equal(page.openaiTestResult, 'Refused address');
  assert.equal(stored.size, 0, 'refused URL must not be written to localStorage');
});

test('saveOpenai persists settings to localStorage after server accepts (#119)', async () => {
  const { page, stored } = loadPage(async () => ({
    ok: true,
    json: async () => ({ saved: ['OPENAI_BASE_URL'] }),
  }));

  page.settings.openaiBaseUrl = 'https://api.example.com/v1';
  await page.saveOpenai();

  assert.equal(page.openaiTestOk, true);
  assert.equal(page.openaiTestResult, 'Saved');
  assert.equal(page.settings.chatModel, 'openai');
  assert.ok(stored.size > 0, 'accepted settings should be persisted to localStorage');
});
