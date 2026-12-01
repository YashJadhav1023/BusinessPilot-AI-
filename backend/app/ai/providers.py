"""Provider-agnostic LLM adapters (blueprint section 14).

- OpenAICompatibleProvider: any /chat/completions API with JSON mode (OpenAI, Gemini's
  OpenAI-compatible endpoint, and others). Bounded retries on 429/5xx/network errors.
- FakeProvider: tests and demos; returns scripted JSON and records what it was sent.

Model replies are never logged; only their length is (same rule as Agentic OS ai-engine).
"""

import asyncio
import json
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog

log = structlog.get_logger(__name__)


class ProviderUnavailable(Exception):
    """The provider could not answer (network, 5xx, rate limit after retries, bad JSON).
    Tokens are kept when the provider billed them, so metering stays accurate."""

    def __init__(self, message: str, input_tokens: int = 0, output_tokens: int = 0) -> None:
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


@dataclass(frozen=True)
class LLMResult:
    data: dict[str, Any]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


class LLMProvider(Protocol):
    name: str
    model: str

    async def generate_json(self, *, system_prompt: str, user_content: str) -> LLMResult: ...


class OpenAICompatibleProvider:
    name = "openai_compatible"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float,
        max_retries: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model
        self._key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._timeout = timeout
        self._retries = max_retries
        self._transport = transport

    async def generate_json(self, *, system_prompt: str, user_content: str) -> LLMResult:
        body = {
            "model": self.model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        headers = {"Authorization": f"Bearer {self._key}"}
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
            for attempt in range(self._retries + 1):
                try:
                    response = await http.post(self._url, json=body, headers=headers)
                except httpx.HTTPError:
                    response = None
                retryable = (
                    response is None or response.status_code == 429 or (response.status_code >= 500)
                )
                if not retryable:
                    break
                if attempt < self._retries:
                    await asyncio.sleep(min(8.0, 0.5 * 2**attempt) + random.random() * 0.25)  # noqa: S311
            if response is None:
                raise ProviderUnavailable("AI provider could not be reached")
            if response.status_code >= 400:
                raise ProviderUnavailable(f"AI provider returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise ProviderUnavailable("AI provider reply was not valid JSON") from None
        usage = payload.get("usage") if isinstance(payload, dict) else None
        tokens_in = int((usage or {}).get("prompt_tokens") or 0)
        tokens_out = int((usage or {}).get("completion_tokens") or 0)
        try:
            text = payload["choices"][0]["message"]["content"]
            data = json.loads(text)
        except (ValueError, KeyError, IndexError, TypeError):
            # Billed even though unusable: keep the token counts for metering.
            raise ProviderUnavailable(
                "AI provider reply was not valid JSON", tokens_in, tokens_out
            ) from None
        if not isinstance(data, dict):
            raise ProviderUnavailable(
                "AI provider reply was not a JSON object", tokens_in, tokens_out
            )
        log.info("llm_call", model=self.model, reply_chars=len(text))
        return LLMResult(data, self.name, payload.get("model") or self.model, tokens_in, tokens_out)


@dataclass
class FakeProvider:
    """Scripted provider. `reply` maps the system prompt's task name to a JSON object."""

    reply: Callable[[str, str], dict[str, Any]] = lambda system, user: {}
    name: str = "fake"
    model: str = "fake-model"
    calls: list[tuple[str, str]] = field(default_factory=list)
    fail: bool = False

    async def generate_json(self, *, system_prompt: str, user_content: str) -> LLMResult:
        self.calls.append((system_prompt, user_content))
        if self.fail:
            raise ProviderUnavailable("fake provider failure")
        return LLMResult(self.reply(system_prompt, user_content), self.name, self.model, 100, 50)


def build_provider(settings: Any) -> LLMProvider | None:
    """None means AI is switched off; features fall back to rules or say so."""
    kind = settings.LLM_PROVIDER
    if kind == "openai_compatible" and settings.LLM_API_KEY and settings.LLM_MODEL:
        return OpenAICompatibleProvider(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
            model=settings.LLM_MODEL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_retries=settings.LLM_MAX_RETRIES,
        )
    if kind == "fake" and not settings.is_production:
        return FakeProvider()
    return None
