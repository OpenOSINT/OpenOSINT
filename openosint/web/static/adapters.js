/**
 * Provider adapter layer — normalized interface over Anthropic, OpenAI-compat, and Ollama.
 *
 * Each adapter exposes:
 *   chat(messages, tools, signal?)
 *     → Promise<{ text: string|null, toolCalls: [{id, name, input}], stopReason: string }>
 *     The text of an answer that the provider cut off ends with CUT_OFF.
 *
 *   appendToolResult(messages, call, content)
 *     → new messages array (immutable — never mutates original)
 *
 * Tool definitions passed to chat() always use the Anthropic input_schema shape
 * ({name, description, input_schema}). Adapters internally convert to their own format.
 */

// ---------------------------------------------------------------------------
// Anthropic adapter
// ---------------------------------------------------------------------------

// Why a provider refused, in our own words: its reply can repeat the request or the key, so it is never shown.
// Keep in step with openosint/model_errors.py.
const _BY_STATUS = {
  400: 'the provider refused the request',
  401: 'the provider refused the API key',
  403: 'the provider refused access',
  404: 'the model or the address was not found',
  408: 'the request timed out',
  413: 'the request is too large for the model',
  429: "the provider's rate limit or quota was reached",
};
const _KNOWN = [
  ['does not support tools', 'this model cannot use tools; choose another one'],
  ['credit balance', 'the provider says that the credit balance is too low'],
  ['context length', 'the conversation is too long for this model'],
  ['prompt is too long', 'the conversation is too long for this model'],
];
async function _statusReason(resp) {
  let body = '';
  try { body = JSON.stringify(await resp.json()).toLowerCase(); } catch { /* the status is enough */ }
  const known = _KNOWN.find(([theirs]) => body.includes(theirs))?.[1];
  const other = resp.status >= 500 ? 'the provider had an internal error' : 'the provider gave an unexpected reply';
  return `${known || _BY_STATUS[resp.status] || other} (HTTP ${resp.status})`;
}

// Keep in step with openosint/model_errors.py.
const CUT_OFF = '⚠ This answer was cut off by the AI provider.';
const _CUT_OFF_REASONS = ['max_tokens', 'length', 'model_context_window_exceeded'];
const _marked = (text, toolCalls, reason) =>
  !toolCalls.length && _CUT_OFF_REASONS.includes(reason) ? `${text || ''}\n\n${CUT_OFF}`.trim() : text;

async function _json(resp) {
  try { return await resp.json(); } catch { throw new Error('the provider gave an unexpected reply'); }
}

class AnthropicAdapter {
  constructor({ apiKey, model }) {
    this.apiKey = apiKey;
    this.model = model || 'claude-sonnet-4-6';
  }

  async chat(messages, tools, signal) {
    const body = {
      model: this.model,
      max_tokens: 4096,
      system: _SYSTEM_PROMPT,
      tools,
      messages,
    };

    let resp;
    try {
      resp = await fetch('https://api.anthropic.com/v1/messages', {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          'x-api-key': this.apiKey,
          'anthropic-version': '2023-06-01',
          'anthropic-dangerous-direct-browser-access': 'true',
        },
        body: JSON.stringify(body),
        signal,
      });
    } catch (err) {
      if (err.name === 'AbortError') throw err;
      throw new Error('the Anthropic API could not be reached');
    }

    if (!resp.ok) {
      throw new Error(await _statusReason(resp));
    }

    const data = await _json(resp);
    const text = (data.content || []).filter(b => b.type === 'text').map(b => b.text).join('') || null;
    const toolCalls = (data.content || [])
      .filter(b => b.type === 'tool_use')
      .map(b => ({ id: b.id, name: b.name, input: b.input || {}, _rawContent: data.content }));

    return { text: _marked(text, toolCalls, data.stop_reason), toolCalls, stopReason: data.stop_reason || 'end_turn', _rawContent: data.content };
  }

  appendToolResult(messages, call, content) {
    const assistantContent = call._rawContent || [{ type: 'tool_use', id: call.id, name: call.name, input: call.input }];
    return [
      ...messages,
      { role: 'assistant', content: assistantContent },
      { role: 'user', content: [{ type: 'tool_result', tool_use_id: call.id, content }] },
    ];
  }
}

// ---------------------------------------------------------------------------
// OpenAI-compatible adapter (OpenRouter, vLLM, LiteLLM, llama.cpp, etc.)
// ---------------------------------------------------------------------------

class OpenAIAdapter {
  constructor({ apiKey, baseUrl, model }) {
    this.apiKey = apiKey || '';
    this.baseUrl = (baseUrl || '').replace(/\/$/, '');
    this.model = model || 'gpt-4o-mini';
  }

  _toOpenAITools(tools) {
    return tools.map(t => ({
      type: 'function',
      function: { name: t.name, description: t.description, parameters: t.input_schema },
    }));
  }

  async chat(messages, tools, signal) {
    if (!this.baseUrl) throw new Error('OpenAI-compat: Base URL is required.');

    // api.openai.com blocks browser CORS preflights — surface a clear error early.
    if (/api\.openai\.com/i.test(this.baseUrl)) {
      throw new Error(
        "OpenAI's production API (api.openai.com) blocks direct browser requests via CORS. " +
        'Use OpenRouter (https://openrouter.ai/api/v1) or a local endpoint instead.'
      );
    }

    const headers = { 'content-type': 'application/json', 'x-title': 'OpenOSINT' };
    if (this.apiKey) headers['authorization'] = `Bearer ${this.apiKey}`;

    const body = {
      model: this.model,
      messages,
      tools: this._toOpenAITools(tools),
      tool_choice: 'auto',
      stream: false,
    };

    let resp;
    try {
      resp = await fetch(`${this.baseUrl}/chat/completions`, {
        method: 'POST',
        headers,
        body: JSON.stringify(body),
        signal,
      });
    } catch (err) {
      if (err.name === 'AbortError') throw err;
      throw new Error('the OpenAI-compatible endpoint could not be reached');
    }

    if (!resp.ok) {
      throw new Error(await _statusReason(resp));
    }

    const data = await _json(resp);
    const choices = data.choices || [];
    if (!choices.length) throw new Error('the endpoint returned no choices; check that the model supports tool calling');

    const msg = choices[0].message || {};
    const text = msg.content || null;
    const rawCalls = msg.tool_calls || [];
    const toolCalls = rawCalls.map(tc => {
      let input = tc.function?.arguments || {};
      if (typeof input === 'string') { try { input = JSON.parse(input); } catch { input = { input }; } }
      return { id: tc.id || String(Math.random()), name: tc.function?.name || '', input, _rawCalls: rawCalls };
    });

    return { text: _marked(text, toolCalls, choices[0].finish_reason), toolCalls, stopReason: toolCalls.length ? 'tool_use' : 'end_turn' };
  }

  appendToolResult(messages, call, content) {
    const rawCalls = call._rawCalls || [{
      id: call.id,
      type: 'function',
      function: { name: call.name, arguments: JSON.stringify(call.input) },
    }];
    const lastMsg = messages.at(-1);
    // Append to existing assistant tool_calls turn if already there, else create it.
    if (lastMsg?.role === 'assistant' && lastMsg.tool_calls?.length) {
      return [...messages, { role: 'tool', tool_call_id: call.id, content }];
    }
    return [
      ...messages,
      { role: 'assistant', content: null, tool_calls: rawCalls },
      { role: 'tool', tool_call_id: call.id, content },
    ];
  }
}

// ---------------------------------------------------------------------------
// Ollama adapter
// ---------------------------------------------------------------------------

class OllamaAdapter {
  constructor({ baseUrl, model }) {
    this.baseUrl = (baseUrl || 'http://localhost:11434').replace(/\/$/, '');
    this.model = model || 'llama3.2';
  }

  _toOllamaTools(tools) {
    return tools.map(t => ({
      type: 'function',
      function: { name: t.name, description: t.description, parameters: t.input_schema },
    }));
  }

  async chat(messages, tools, signal) {
    const body = {
      model: this.model,
      messages,
      tools: this._toOllamaTools(tools),
      stream: false,
    };

    let resp;
    try {
      resp = await fetch(`${this.baseUrl}/api/chat`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
        signal,
      });
    } catch (err) {
      if (err.name === 'AbortError') throw err;
      const isCors = err.message.includes('Failed to fetch') || err.message.includes('NetworkError');
      const hint = isCors
        ? ` Ollama may be blocking this origin — start with: OLLAMA_ORIGINS="${window.location.origin}" ollama serve`
        : '';
      throw new Error(`Ollama could not be reached.${hint}`);
    }

    if (!resp.ok) {
      throw new Error(await _statusReason(resp));
    }

    const data = await _json(resp);
    const msg = data.message || {};
    const text = msg.content || null;
    const rawCalls = msg.tool_calls || [];
    const toolCalls = rawCalls.map((tc, i) => {
      let input = tc.function?.arguments || {};
      if (typeof input === 'string') { try { input = JSON.parse(input); } catch { input = { input }; } }
      return { id: `ollama-${i}`, name: tc.function?.name || '', input };
    });

    return { text: _marked(text, toolCalls, data.done_reason), toolCalls, stopReason: toolCalls.length ? 'tool_use' : 'end_turn' };
  }

  appendToolResult(messages, call, content) {
    const lastMsg = messages.at(-1);
    if (lastMsg?.role === 'assistant') {
      return [...messages, { role: 'tool', content }];
    }
    return [
      ...messages,
      { role: 'assistant', content: '', tool_calls: [{ function: { name: call.name, arguments: call.input } }] },
      { role: 'tool', content },
    ];
  }
}

// ---------------------------------------------------------------------------
// Shared system prompt
// ---------------------------------------------------------------------------

const _SYSTEM_PROMPT =
  'You are OpenOSINT, an AI-powered OSINT investigation assistant. ' +
  'When the user asks you to investigate a target, use the available tools to gather intelligence. ' +
  'Summarize findings clearly and highlight anything suspicious or notable. ' +
  'Always clarify what tools you used and what each result means.';

// ---------------------------------------------------------------------------
// Factory
// ---------------------------------------------------------------------------

/**
 * createAdapter(provider, options) → Adapter instance
 * provider: 'anthropic' | 'openai' | 'ollama'
 */
export function createAdapter(provider, options = {}) {
  switch (provider) {
    case 'anthropic': return new AnthropicAdapter(options);
    case 'openai':    return new OpenAIAdapter(options);
    case 'ollama':    return new OllamaAdapter(options);
    default:          throw new Error(`Unknown provider: ${provider}`);
  }
}

export { AnthropicAdapter, OpenAIAdapter, OllamaAdapter };
