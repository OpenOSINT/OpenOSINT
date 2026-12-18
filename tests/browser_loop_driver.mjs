/**
 * Runs the page's own chat loop against a real local server; prints what the reader sees, as JSON.
 * node browser_loop_driver.mjs SERVER_URL MODEL_URL PROVIDER MESSAGE...
 */
import { register } from 'node:module';
const [server, model, provider, ...messages] = process.argv.slice(2);
globalThis.window = { OPENOSINT_CONFIG: { proxyBaseUrl: server }, location: { origin: server } };
register('./_static_resolver_loader.mjs', import.meta.url);
const { runAgentLoop, historyEntry } = await import('/static/agent-loop.js');
const realFetch = globalThis.fetch;
globalThis.fetch = (url, opts) => realFetch(String(url).replace('https://api.anthropic.com', model), opts);

const history = [], shown = [];
for (const message of messages) {
  const events = [];
  const settings = { provider, apiKey: 'sk-ant-FAKE-SECRET-123', model: 'm', baseUrl: provider === 'openai' ? `${model}/v1` : model };
  await runAgentLoop(message, [...history], settings, {}, e => events.push(e));
  shown.push(events);
  history.push({ role: 'user', content: message });
  const list = events.findLast(e => e.type === 'checks')?.content || '';
  const text = events.filter(e => e.type === 'text').map(e => e.content).join('');
  const entry = historyEntry(list, text, events.filter(e => e.type === 'tool_start'));
  if (entry) history.push({ role: 'assistant', content: entry });
}
console.log(JSON.stringify(shown));
