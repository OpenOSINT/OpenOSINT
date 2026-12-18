/**
 * Browser loop: the code-written checks list comes before the model's text, and OPENOSINT_PROVIDER is obeyed.
 * Run: node tests/test_agent_loop_checks.mjs
 */
globalThis.window = globalThis.window || {};
import { register } from 'node:module';
register('./_static_resolver_loader.mjs', import.meta.url);
const { runAgentLoop } = await import('/static/agent-loop.js');

let failed = 0;
const assert = (cond, label) => { console.log(`  ${cond ? '✓' : '✗'} ${label}`); if (!cond) failed++; };
const CATALOG = [{ name: 'search_ip', description: 'ip', tool_type: 'A', enabled: true, required_keys: [] }];

async function run({ provider = null, checksOk = true, replies }) {
  const anthropic = [], checks = [], events = [];
  globalThis.fetch = async (url, opts) => {
    const u = String(url);
    if (u.includes('/api/tools')) return { ok: true, json: async () => CATALOG };
    if (u.includes('/api/policy')) return { ok: true, json: async () => ({ max_tool_calls: 5, provider }) };
    if (u.includes('/api/run/')) return { ok: true, json: async () => ({ status: 'ok', output: 'found x', elapsed: 0 }) };
    if (u.includes('/api/checks')) {
      const body = JSON.parse(opts.body); checks.push(body);
      return { ok: checksOk, status: checksOk ? 200 : 500,
               json: async () => ({ has_text: body.has_text || !!body.text,
                                     checks: body.state === 'running' ? 'PROGRESS' : body.calls.length ? `LIST ${body.calls.length}` : 'NONE', text: body.text ? `filtered ${body.text}` : '' }) };
    }
    if (u.includes('api.anthropic.com')) {
      anthropic.push(u);
      return { ok: true, json: async () => replies[anthropic.length - 1] };
    }
    throw new Error(`Unstubbed fetch: ${u}`);
  };
  await runAgentLoop('go', [], { provider: 'anthropic', apiKey: 'k', model: 'm' }, {}, e => events.push(e));
  return { anthropic, checks, events, kinds: events.map(e => e.type) };
}
const tool = { stop_reason: 'tool_use', content: [{ type: 'tool_use', id: 't', name: 'search_ip', input: { input: '192.0.2.1' } }] };
const text = { stop_reason: 'end_turn', content: [{ type: 'text', text: 'hello' }] };

let r = await run({ replies: [tool, text] });
const list = r.events.findIndex(e => e.content === 'LIST 1');
assert(list > r.kinds.indexOf('tool_result') && list < r.kinds.indexOf('text'),
  'the list follows the tool and precedes the text');
assert(r.checks.at(-1).calls[0].output === 'found x' && r.checks.at(-1).calls[0].tool === 'search_ip', 'the list is built from the real calls');
assert(r.events.find(e => e.type === 'text').content === 'filtered hello', 'the text shown is the filtered one');

r = await run({ replies: [text] });
assert(r.kinds.indexOf('checks') === 0, 'no tool: the list event still comes first');

assert(r.events.filter(e => e.type === 'checks').map(e => e.content).join() === 'NONE', 'no tool: said once, when the turn ends');

const both = { stop_reason: 'tool_use', content: [{ type: 'text', text: 'let me look' }, ...tool.content] };
r = await run({ replies: [both, text] });
const boxes = r.events.filter(e => e.type === 'checks').map(e => e.content);
assert(!boxes.includes('NONE') && boxes[0] === 'PROGRESS' && boxes.at(-1) === 'LIST 1', 'text before a tool: in progress, then the list');
const at = r.kinds.indexOf('tool_start');
assert(r.events.slice(0, at).findLast(e => e.type === 'checks').content === 'PROGRESS', 'in progress while the tool runs');

r = await run({ replies: [both] });  // the second request to the model fails
assert(r.events.filter(e => e.type === 'checks').at(-1).content === 'LIST 1' && r.kinds.at(-1) === 'error', 'an error does not leave it in progress');

r = await run({ replies: [text], checksOk: false });
assert(!r.kinds.includes('text') && r.kinds.includes('error'), 'without the list the text is not shown');

r = await run({ provider: 'ollama', replies: [text] });
assert(r.anthropic.length === 0 && r.events.some(e => e.type === 'error' && e.message.includes('OPENOSINT_PROVIDER')),
  'OPENOSINT_PROVIDER=ollama: nothing goes to Anthropic');
if (failed) process.exit(1);
