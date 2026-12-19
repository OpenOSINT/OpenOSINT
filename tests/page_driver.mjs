/**
 * Runs the script of openosint/web/index.html itself, with a minimal Alpine, against a real local server.
 * Prints the page's messages after each question, as JSON.
 * node page_driver.mjs SERVER_URL MODEL_URL MODE PROVIDER QUESTION...   MODE: "browser" (key in the page) or "server"
 * MODE "settings": each QUESTION is a Base URL typed in Settings. Prints what Test, Save and a message then show.
 */
import { readFileSync } from 'node:fs';
import { register } from 'node:module';
const [server, model, mode, provider, ...questions] = process.argv.slice(2);
register('./_static_resolver_loader.mjs', import.meta.url);

const store = { getItem: () => null, setItem() {}, removeItem() {} };
const started = [];
Object.assign(globalThis, {
  window: { OPENOSINT_CONFIG: { proxyBaseUrl: server }, location: { origin: server } },
  document: { addEventListener: (name, run) => { if (name === 'alpine:init') started.push(run); }, getElementById: () => null },
  localStorage: store, sessionStorage: store,
});
const components = {};
globalThis.Alpine = { data: (name, make) => { components[name] = make; } };
const realFetch = globalThis.fetch;
globalThis.fetch = (url, options) => {
  const full = String(url).startsWith('/') ? server + url : String(url).replace('https://api.anthropic.com', model);
  return realFetch(full, options);
};
const html = readFileSync(new URL('../openosint/web/index.html', import.meta.url), 'utf8');
(0, eval)(html.match(/<script>\n([\s\S]*?)<\/script>/)[1]);
started.forEach(run => run());
const { runAgentLoop, historyEntry } = await import('/static/agent-loop.js');
Object.assign(window, { _runAgentLoop: runAgentLoop, _historyEntry: historyEntry });

const page = components.openosint();
page.$nextTick = async run => run?.();
page.agentLoopReady = true;
if (mode === 'browser') {
  page.ollamaTestOk = true;
  page.byok = { provider, apiKey: 'sk-ant-FAKE-SECRET-123', model: 'm', baseUrl: provider === 'openai' ? `${model}/v1` : model };
}
const answering = async () => {
  for (let i = 0; i < 300; i++) {
    try { if ((await realFetch(`${server}/api/policy`)).ok) return; } catch { /* it is starting again */ }
    await new Promise(done => setTimeout(done, 100));
  }
  throw new Error('the server did not start');
};
const shown = [];
if (mode === 'settings') {
  const { describeSetupResult, setupHeaders } = await import('/static/setup-client.js');
  Object.assign(window, { _setupClient: { describeSetupResult, setupHeaders } });
  await page.fetchHealth();
  for (const address of questions) {
    page.settings.openaiBaseUrl = address;
    await page.testOpenai();
    const test = page.openaiTestResult;
    await page.saveOpenai();
    const save = page.openaiTestResult;
    await page._postSetup({ OPENAI_BASE_URL: address }, '');
    page.settings.chatModel = 'openai';  // the health check may have set the server's own
    page.input = 'x';
    await page.sendMessage();
    shown.push({ test, save, form: page.setupMsg, chat: page.messages.at(-1).parts });
  }
  console.log(JSON.stringify(shown));
  process.exit(0);
}
for (const question of questions) {
  await answering();
  await page.fetchHealth();  // as init() does: the page learns which model server is set
  page.input = question;
  await page.sendMessage();
  shown.push(structuredClone(page.messages.at(-1).parts));
}
console.log(JSON.stringify(shown));
process.exit(0);
