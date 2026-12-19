"""Which AI provider runs an investigation. Nothing here contacts one.

Order: an explicit choice (``--provider``), then ``OPENOSINT_PROVIDER``, then the only provider that is
configured. With none, or with several and no choice, callers stop and say so: guessing could send a
target to a remote service the person did not mean to use.
"""

from __future__ import annotations

import os

from openosint.agent import OllamaAgent, OpenAICompatibleAgent, OpenOSINTAgent
from openosint.url_credentials import refusal

ENV = "OPENOSINT_PROVIDER"
ANTHROPIC, OLLAMA, OPENAI = NAMES = ("anthropic", "ollama", "openai")
_CONFIGURED_BY = {ANTHROPIC: "ANTHROPIC_API_KEY", OLLAMA: "OLLAMA_HOST", OPENAI: "OPENAI_BASE_URL"}
DEFAULT_OLLAMA_HOST = "http://localhost:11434"


class ProviderError(ValueError):
    """No usable provider; nothing was sent."""


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def from_env() -> str | None:
    """The provider named in ``OPENOSINT_PROVIDER``, or None."""
    value = _env(ENV).lower()
    if value and value not in NAMES:
        raise ProviderError(f"{ENV}={value!r} is not a provider. Use one of: {', '.join(NAMES)}.")
    return value or None


def configured_names() -> list[str]:
    """The providers that have a setting in the environment."""
    return [name for name, variable in _CONFIGURED_BY.items() if _env(variable)]


def resolve(explicit: str | None, configured: list[str] | None = None) -> str:
    """The provider to use. *configured* defaults to what the environment sets."""
    choice = explicit or from_env()
    if choice:
        return choice
    configured = configured_names() if configured is None else configured
    if len(configured) == 1:
        return configured[0]
    if configured:
        raise ProviderError(
            f"Several AI providers are configured ({', '.join(configured)}). Choose one with {ENV} "
            "or, on the command line, --provider. Nothing was sent."
        )
    raise ProviderError(
        f"No AI provider is configured. Set {ENV}=ollama for a local model, or ANTHROPIC_API_KEY, or "
        "OPENAI_BASE_URL for an OpenAI-compatible server. Nothing was sent."
    )


def _refuse(name: str, url: str) -> None:
    refused = refusal(name, url)
    if refused:
        raise ProviderError(refused)


def make_agent(
    provider: str,
    *,
    api_key: str | None = None,
    ollama_model: str | None = None,
    ollama_host: str | None = None,
    openai_base_url: str | None = None,
    openai_model: str | None = None,
    openai_api_key: str | None = None,
) -> OpenOSINTAgent | OllamaAgent | OpenAICompatibleAgent:
    """A new agent for *provider*. Raises ProviderError for Anthropic without a key, and for an address we refuse."""
    if provider == OLLAMA:
        host = ollama_host or _env("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST
        _refuse("OLLAMA_HOST", host)
        return OllamaAgent(model=ollama_model or _env("OLLAMA_MODEL") or "llama3.2", host=host)
    if provider == OPENAI:
        base_url = openai_base_url or _env("OPENAI_BASE_URL") or "http://localhost:4000/v1"
        _refuse("OPENAI_BASE_URL", base_url)
        return OpenAICompatibleAgent(
            model=openai_model or _env("OPENAI_MODEL") or "gpt-4o-mini",
            base_url=base_url,
            api_key=openai_api_key,
        )
    if not (api_key or _env("ANTHROPIC_API_KEY")):
        raise ProviderError(
            "The Anthropic provider needs ANTHROPIC_API_KEY, which is not set. "
            f"For a local model use --provider ollama or {ENV}=ollama. Nothing was sent."
        )
    return OpenOSINTAgent(api_key=api_key)
