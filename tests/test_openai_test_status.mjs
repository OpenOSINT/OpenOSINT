/**
 * Regression tests for #118: Settings > Test must say a Base URL was refused (HTTP 403),
 * not that the endpoint is unreachable. Runs the page's own script from index.html.
 * Run: node tests/test_openai_test_status.mjs
 */
import { readFileSync } from 'node:fs';
import { register } from 'node:module';
register('./_static_resolver_loader.mjs', import.meta.url);

let passed = 0, failed = 0;
function assert(cond, label) {
  if (cond) { console.log(`  ✓ ${label}`); passed++; }
  else      { console.error(`  ✗ ${label}`); failed++; }
}

const store = { getItem: () => null, setItem() {}, removeItem() {} };
const started = [];
Object.assign(globalThis, {
  window: { OPENOSINT_CONFIG: {}, location: { origin: 'http://localhost' } },
  document: { addEventListener: (name, run) => { if (name === 'alpine:init') started.push(run); }, getElementById: () => null },
  localStorage: store, sessionStorage: store,
});
const components = {};
globalThis.Alpine = { data: (name, make) => { components[name] = make; } };
const html = readFileSync(new URL('../openosint/web/index.html', import.meta.url), 'utf8');
(0, eval)(html.match(/<script>\n([\s\S]*?)<\/script>/)[1]);
started.forEach(run => run());

const reply = (status, body, json = true) => ({
  status, ok: status >= 200 && status < 300,
  json: async () => { if (!json) throw new SyntaxError('Unexpected token'); return body; },
});

async function test(response, address = 'http://user:pa%2Fss@host/v1') {
  globalThis.fetch = async () => { if (response instanceof Error) throw response; return response; };
  const page = components.openosint();
  page.settings.openaiBaseUrl = address;
  page.settings.openaiApiKey = '';
  await page.testOpenai();
  return { text: page.openaiTestResult, ok: page.openaiTestOk };
}

console.log('testOpenai() and the HTTP status of /api/openai/test');
// The server answers every refusal of a typed address with this same 403 body (FastAPI HTTPException).
let r = await test(reply(403, { detail: 'client-supplied backend rejected' }));
assert(/refus/i.test(r.text) && !/unreachable/i.test(r.text) && r.ok === false, `403 refusal is reported as refused, not unreachable (got "${r.text}")`);

r = await test(reply(403, { status: 'error', message: 'Cross-site request rejected.' }));
assert(r.text === 'Cross-site request rejected.', `403 with its own message shows that message (got "${r.text}")`);

r = await test(reply(403, null, false));
assert(/refus/i.test(r.text) && r.ok === false, `403 with a body that is not JSON is still reported as refused (got "${r.text}")`);

// A raw /, # or ? before the @ is refused with HTTP 200 and the reason in "message".
const reason = 'OPENAI_BASE_URL (or --openai-base-url) was not used: it has a /, # or ? before an @.';
r = await test(reply(200, { status: 'ok', reachable: false, auth_ok: false, status_code: null, message: reason }));
assert(r.text === reason, 'HTTP 200 refusal keeps the server\'s reason');

r = await test(reply(200, { status: 'ok', reachable: false, auth_ok: false, status_code: null }), 'http://127.0.0.1:9/v1');
assert(r.text === 'Unreachable — check Base URL / that the endpoint is running' && r.ok === false, 'an endpoint that is down is still "Unreachable"');

r = await test(reply(200, { status: 'ok', reachable: true, auth_ok: true, status_code: 200 }));
assert(r.text === 'Connected' && r.ok === true, 'a working endpoint is still "Connected"');

r = await test(reply(200, { status: 'ok', reachable: true, auth_ok: false, status_code: 401 }));
assert(r.text === 'Endpoint reachable but key rejected (HTTP 401). Check API key.' && r.ok === false, 'a rejected key is still reported as a key problem');

r = await test(new TypeError('fetch failed'));
assert(r.text === 'fetch failed' && r.ok === false, 'a network error still shows the error message');

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
