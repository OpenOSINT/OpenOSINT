/**
 * Browser-side OSINT agent loop.
 *
 * runAgentLoop(message, history, adapterSettings, toolKeys, onEvent, signal?)
 *
 * adapterSettings: { provider, apiKey, baseUrl, model }
 * toolKeys:        { [ENV_VAR_NAME]: "value", ... }  — tool API keys from sessionStorage
 * onEvent:         function({ type, ... }) — same shape as the server SSE events:
 *   { type: 'checks',         content, if_lost }   — list written by code; replaces the one before it.
 *                                                    if_lost: the list to show when nothing more arrives
 *   { type: 'text',           content }
 *   { type: 'tool_start',     tool, input }
 *   { type: 'tool_result',    tool, output, elapsed, isError, isDemo }
 *   { type: 'tool_demo_badge',tool }
 *   { type: 'key_required',   tool, missing_keys, how_to_get, links }
 *   { type: 'max_rounds' }
 *   { type: 'max_tool_calls', limit, message }   — per-request tool-call cap reached
 *   { type: 'error',          message }
 *   { type: 'done' }
 * signal:          optional AbortSignal for cancellation
 */

import { createAdapter } from '/static/adapters.js';
import { splitGeojsonFence } from '/static/geo-extractor.js';

const DEFAULT_MAX_TOOL_CALLS = 15;
const TOOL_TIMEOUT_MS = 120_000;

// ---------------------------------------------------------------------------
// Tool catalog cache (fetched once per page load)
// ---------------------------------------------------------------------------

// Fetched per request, not cached: which tools are enabled depends on the
// passive/active setting, which the user can flip between messages.
async function _fetchToolCatalog() {
  const base = (window.OPENOSINT_CONFIG?.proxyBaseUrl || '').replace(/\/$/, '');
  const resp = await fetch(`${base}/api/tools`);
  if (!resp.ok) throw new Error(`Failed to fetch tool catalog: HTTP ${resp.status}`);
  return resp.json();
}

// Throws when the server does not answer: without its settings we cannot know that this provider is allowed.
async function _fetchPolicy() {
  const base = (window.OPENOSINT_CONFIG?.proxyBaseUrl || '').replace(/\/$/, '');
  const resp = await fetch(`${base}/api/policy`);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const { max_tool_calls: n, provider } = await resp.json();
  return { maxToolCalls: Number.isInteger(n) && n >= 1 ? n : DEFAULT_MAX_TOOL_CALLS, provider };
}

// The list of checks and the filtered text, both made by the server's code.
async function _fetchChecks(request) {
  const base = (window.OPENOSINT_CONFIG?.proxyBaseUrl || '').replace(/\/$/, '');
  const resp = await fetch(`${base}/api/checks`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(request),
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

// The answer without the list code wrote: a model that sees earlier lists imitates them. An answer without
// model text has no label line, so its list is recognised by its own lines.
const _withoutList = text => {
  const at = text.indexOf('*The text below was written by an AI model');
  if (at >= 0) return text.slice(at).replace(/^[^\n]*\n*/, '');
  return text
    .replace(/^## Checks\n\*[^\n]*\n\n(?:- \*\*[^\n]*(?:\n|$))+(?:\n\*Earlier checks[^\n]*)?\s*/, '')
    .replace(/^\*\*(?:No (?:new )?checks were run|The connection broke before the list)[^\n]*\s*/, '');
};

/**
 * What the conversation keeps of an answer: its list of checks, so that a later message still knows which
 * checks ran, then the text or, when the model wrote none, the tools it used. '' when there is nothing to keep.
 */
export function historyEntry(list, text, tools) {
  const used = tools.map(t => `[Used ${t.tool} on "${t.input}"]`).join(' ');
  return list || text.trim() || used ? `${list}${text.trim() || used}` : '';
}

// ---------------------------------------------------------------------------
// Type-B demo stubs — obviously fake, static, clearly labeled
// ---------------------------------------------------------------------------

const _TYPE_B_DEMO = {
  search_email: `[DEMO DATA — install holehe: pip install holehe==1.61]
[+] spotify.com    — demo@example.com registered (sample)
[+] twitter.com    — demo@example.com registered (sample)
[-] replit.com     — not registered (sample)
[not checked] all other services: not supported (SAMPLE OUTPUT — not a real result)`,

  search_username: `[DEMO DATA — install sherlock: pip install sherlock-project]
[+] GitHub         https://github.com/demouser (sample)
[+] Reddit         https://reddit.com/u/demouser (sample)
[-] Instagram      not found (sample)
[*] Sherlock scan complete — 2 of 3 platforms (SAMPLE OUTPUT — not a real result)`,

  search_domain: `[DEMO DATA — install sublist3r: pip install sublist3r]
[+] www.example.com     (sample subdomain)
[+] mail.example.com    (sample subdomain)
[+] api.example.com     (sample subdomain)
[*] Sublist3r found 3 subdomains (SAMPLE OUTPUT — not a real result)`,

  search_phone: `[DEMO DATA — install phoneinfoga: github.com/sundowndev/phoneinfoga/releases]
[+] Number:    +14155550100 (sample)
[+] Country:   US
[+] Carrier:   Sample Carrier LLC (sample)
[+] Line type: mobile (sample)
[*] PhoneInfoga scan complete (SAMPLE OUTPUT — not a real result)`,
};

function _getDemoOutput(toolName) {
  return (
    _TYPE_B_DEMO[toolName] ||
    `[DEMO DATA — this tool requires a local binary]\n` +
    `[*] See README for install instructions (SAMPLE OUTPUT — not a real result)`
  );
}

// ---------------------------------------------------------------------------
// Build tool definitions in Anthropic input_schema shape (adapters convert internally)
// ---------------------------------------------------------------------------

function _buildToolDefs(catalog) {
  // Only tools the current mode enables are offered to the model.
  return catalog.filter(t => t.enabled !== false).map(t => ({
    name: t.name,
    description: t.description,
    input_schema: t.parameters || {
      type: 'object',
      properties: { input: { type: 'string', description: t.input_label || 'Target' } },
      required: ['input'],
    },
  }));
}

// ---------------------------------------------------------------------------
// Key filtering — send only the required keys for each tool, never the LLM key
// ---------------------------------------------------------------------------

function _keysForTool(tool, allToolKeys) {
  const required = tool.required_keys || [];
  if (!required.length) return {};
  const out = {};
  for (const k of required) {
    if (allToolKeys[k]) out[k] = allToolKeys[k];
  }
  return out;
}

// ---------------------------------------------------------------------------
// Type-A proxy call with per-tool AbortController
// ---------------------------------------------------------------------------

// The status of a check is the server's word, never read from the text here. No valid status: no answer.
const _NOT_CHECKED = 'not_checked';
const _outcome = data => (['found', 'not_found'].includes(data?.outcome) ? data.outcome : _NOT_CHECKED);

async function _callTypeA(tool, inputValue, toolKeys, outerSignal, searchType) {
  const base = (window.OPENOSINT_CONFIG?.proxyBaseUrl || '').replace(/\/$/, '');
  const apiKeys = _keysForTool(tool, toolKeys);

  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), TOOL_TIMEOUT_MS);
  if (outerSignal) {
    outerSignal.addEventListener('abort', () => ac.abort(), { once: true });
  }

  const t0 = performance.now();
  let resp;
  try {
    resp = await fetch(`${base}/api/run/${tool.name}`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ input: inputValue, timeout: 120, api_keys: apiKeys, search_type: searchType }),
      signal: ac.signal,
    });
  } catch (err) {
    clearTimeout(timer);
    if (err.name === 'AbortError') return { output: 'Tool call timed out or was cancelled.', outcome: _NOT_CHECKED };
    return { output: `Network error calling ${tool.name}: ${err.message}`, outcome: _NOT_CHECKED };
  } finally {
    clearTimeout(timer);
  }

  const elapsed = ((performance.now() - t0) / 1000).toFixed(2);

  let data;
  try { data = await resp.json(); } catch {
    return { output: `Malformed response from proxy (HTTP ${resp.status})`, outcome: _NOT_CHECKED, elapsed };
  }

  if (data?.key_required) {
    return { keyRequired: true, missingKeys: data.missing_keys || [], howToGet: data.how_to_get || {}, links: data.links || [], elapsed };
  }

  const outcome = _outcome(data);
  const output = data?.output || data?.error || (outcome === _NOT_CHECKED ? 'The tool returned no answer.' : '');
  return { output, outcome, elapsed: data?.elapsed ?? elapsed };
}

// ---------------------------------------------------------------------------
// Main exported function
// ---------------------------------------------------------------------------

export async function runAgentLoop(message, history, adapterSettings, toolKeys, onEvent, outerSignal) {
  let catalog;
  try {
    catalog = await _fetchToolCatalog();
  } catch (err) {
    onEvent({ type: 'error', message: `Cannot load tool catalog: ${err.message}` });
    return;
  }

  const toolDefs = _buildToolDefs(catalog);
  const toolMap = Object.fromEntries(catalog.map(t => [t.name, t]));

  let policy;
  try {
    policy = await _fetchPolicy();
  } catch (err) {
    onEvent({ type: 'error', message: `Cannot read the server's settings: ${err.message}. Nothing was sent.` });
    return;
  }
  if (policy.provider && policy.provider !== adapterSettings.provider) {
    onEvent({ type: 'error', message: `OPENOSINT_PROVIDER is set to ${policy.provider}, so nothing was sent to ${adapterSettings.provider}. Change the provider in Settings.` });
    return;
  }

  let adapter;
  try {
    adapter = createAdapter(adapterSettings.provider, adapterSettings);
  } catch (err) {
    onEvent({ type: 'error', message: err.message });
    return;
  }

  // Build initial message list from history + new user message.
  let messages = [];
  for (const h of history) {
    if ((h.role === 'user' || h.role === 'assistant') && h.content) {
      messages.push({ role: h.role, content: h.role === 'assistant' ? _withoutList(h.content) : h.content });
    }
  }
  messages.push({ role: 'user', content: message });

  // One budget per user message. Every round makes at least one call, so
  // rounds are bounded by the call cap too.
  const { maxToolCalls } = policy;
  const ran = [];
  let hasText = false, lostText = false;
  // Emits the list, then the text. Without the list, the text is not shown. The states are those of
  // POST /api/checks; only a finished turn (answered, stopped) can say that no checks were run.
  const report = async (state, text = '', started) => {
    try {
      const request = { calls: ran, history, text, state, has_text: hasText, lost_text: lostText, started };
      const { checks, text: shown, has_text: has, if_lost } = await _fetchChecks(request);
      hasText = has;
      lostText = lostText || (!!text.trim() && !shown);
      onEvent({ type: 'checks', content: checks, if_lost });
      if (shown) onEvent({ type: 'text', content: shown });
      return true;
    } catch (err) {
      onEvent({ type: 'error', message: `The list of checks could not be made (${err.message}), so the model's answer is not shown.` });
      return false;
    }
  };
  let toolCallsUsed = 0;
  let rounds = 0;

  while (true) {
    rounds++;
    if (rounds > maxToolCalls + 1) {
      onEvent({ type: 'max_rounds' });
      return;
    }

    let response;
    try {
      response = await adapter.chat(messages, toolDefs, outerSignal);
    } catch (err) {
      await report('stopped');
      onEvent(err.name === 'AbortError' ? { type: 'done' } : { type: 'error', message: `The AI model failed: ${err.message}` });
      return;
    }

    const isLast = !response.toolCalls?.length;
    const state = isLast ? 'answered' : ran.length ? 'waiting' : 'running';
    if ((response.text || isLast) && !(await report(state, response.text || ''))) return;

    if (!response.toolCalls?.length) {
      onEvent({ type: 'done' });
      return;
    }

    for (const call of response.toolCalls) {
      if (toolCallsUsed >= maxToolCalls) {
        await report('stopped');
        onEvent({
          type: 'max_tool_calls',
          limit: maxToolCalls,
          message: `Tool call limit reached (${maxToolCalls} calls for this request). Investigation stopped; results so far are above. Send another message to continue, or raise OPENOSINT_MAX_TOOL_CALLS to allow more.`,
        });
        return;
      }
      toolCallsUsed++;
      const tool = toolMap[call.name];
      const inputValue =
        call.input?.input ||
        Object.entries(call.input || {}).find(([k, v]) => k !== 'search_type' && typeof v === 'string')?.[1] ||
        '';

      if (!(await report('running', '', { tool: call.name, input: String(inputValue) }))) return;
      // tool_start fires immediately — triggers spinner in the UI.
      onEvent({ type: 'tool_start', tool: call.name, input: String(inputValue) });

      let resultText;
      let outcome = _NOT_CHECKED;

      if (tool && tool.enabled === false) {
        // The model asked for a tool this mode doesn't offer: say so, don't run it.
        resultText = JSON.stringify({
          status: 'disabled_in_passive_mode',
          tool: call.name,
          noise: tool.noise,
          reason: tool.unavailable_reason,
        });
        onEvent({ type: 'tool_result', tool: call.name, output: resultText, elapsed: 0, isError: true });
      } else if (!tool || tool.tool_type === 'B') {
        // Type-B: return demo stub, never call the backend.
        resultText = _getDemoOutput(call.name);
        onEvent({ type: 'tool_result', tool: call.name, output: resultText, elapsed: 0, isDemo: true });
        onEvent({ type: 'tool_demo_badge', tool: call.name });
      } else {
        // Type-A: proxy call.
        const result = await _callTypeA(tool, inputValue, toolKeys, outerSignal, call.input?.search_type && String(call.input.search_type));

        if (result.keyRequired) {
          const output = 'Error: an API key is missing';
          onEvent({ type: 'tool_result', tool: call.name, output, elapsed: result.elapsed ?? 0, isError: true });
          ran.push({ tool: call.name, input: String(inputValue), output, outcome });
          await report('stopped');
          onEvent({
            type: 'key_required',
            tool: call.name,
            missing_keys: result.missingKeys,
            how_to_get: result.howToGet,
            links: result.links,
          });
          return;
        }

        resultText = result.output || '';
        outcome = result.outcome;
        onEvent({
          type: 'tool_result',
          tool: call.name,
          output: resultText,
          elapsed: result.elapsed ?? 0,
          isError: outcome === _NOT_CHECKED,
        });
      }

      ran.push({ tool: call.name, input: String(inputValue), output: resultText, outcome });
      if (!(await report('waiting'))) return;

      // Feed the result back into the conversation (provider-specific
      // format). Strip any geojson fence first — the provider gets resent
      // this whole message list on every subsequent round; the browser
      // already got the full resultText via the tool_result event above.
      const [modelText] = splitGeojsonFence(resultText);
      messages = adapter.appendToolResult(messages, call, modelText);
    }
  }
}
