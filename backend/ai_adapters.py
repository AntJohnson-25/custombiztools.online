"""
Provider-agnostic AI layer.

One interface (`AIProvider.analyze`), multiple adapters underneath.
Every adapter is asked for structured JSON so results feed directly
into the `analysis` / `training_examples` tables without brittle
free-text parsing.
"""
import json
import httpx
from abc import ABC, abstractmethod
from typing import Optional

SYSTEM_PROMPT = (
    "You are a customer feedback analysis engine. Analyze the customer "
    "response and return ONLY a JSON object (no markdown, no prose) with "
    "exactly these fields:\n"
    '{"sentiment": "positive|neutral|negative", '
    '"sentiment_score": <float -1.0 to 1.0>, '
    '"emotion": "<single word, e.g. frustrated, delighted, confused>", '
    '"topics": ["<short topic tags>"], '
    '"confidence": <float 0.0 to 1.0>}'
)


class AIProviderError(Exception):
    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after_from(r: httpx.Response) -> Optional[float]:
    if r.status_code != 429:
        return None
    header = r.headers.get("retry-after")
    if not header:
        return None
    try:
        return float(header)
    except ValueError:
        return None


class AIProvider(ABC):
    def __init__(self, api_key: str, model: str, base_url: Optional[str] = None):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url

    @abstractmethod
    async def complete_json(
        self, system: str, user: str, schema: dict, max_tokens: int = 2048
    ) -> dict:
        """One JSON-shaped completion. `schema` is honoured natively where the
        provider supports it and described in `system` everywhere else, so every
        caller gets a dict back rather than free text to regex at."""
        raise NotImplementedError

    async def analyze(self, text: str) -> dict:
        """Returns dict with sentiment, sentiment_score, emotion, topics, confidence."""
        return await self.complete_json(SYSTEM_PROMPT, text or "", ANALYSIS_SCHEMA)

    @staticmethod
    def _parse_json_block(raw: str) -> dict:
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.lower().startswith("json"):
                raw = raw[4:]
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise AIProviderError(f"Provider returned non-JSON output: {e}")


class OpenAIAdapter(AIProvider):
    async def complete_json(
        self, system: str, user: str, schema: dict, max_tokens: int = 2048
    ) -> dict:
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            # json_object mode, not json_schema: the same call has to work against
            # the openai_compatible endpoints below, and json_schema support there
            # is patchy. The shape is carried by the system prompt instead.
            "response_format": {"type": "json_object"},
            "temperature": 0,
        }
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(url, headers=headers, json=payload)
        if r.status_code != 200:
            raise AIProviderError(f"OpenAI API error {r.status_code}: {r.text[:300]}", retry_after=_retry_after_from(r))
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        return self._parse_json_block(content)


# Anthropic's structured-outputs schema. Numeric bounds (minimum/maximum) and
# string lengths aren't supported here, so the ranges stay described in the
# system prompt and the shape is enforced by the schema.
ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative"]},
        "sentiment_score": {"type": "number"},
        "emotion": {"type": "string"},
        "topics": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
    },
    "required": ["sentiment", "sentiment_score", "emotion", "topics", "confidence"],
    "additionalProperties": False,
}


class AnthropicAdapter(AIProvider):
    async def complete_json(
        self, system: str, user: str, schema: dict, max_tokens: int = 2048
    ) -> dict:
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            # Generous, not because the answer is long — it's ~100 tokens — but
            # because newer models think before answering and max_tokens caps
            # thinking and response together. A tight cap truncates mid-thought.
            "max_tokens": max_tokens,
            "system": system,
            # Structured outputs guarantee schema-valid JSON. This replaces an
            # assistant-turn prefill, which newer Claude models reject with a 400.
            "output_config": {
                "format": {"type": "json_schema", "schema": schema}
            },
            "messages": [{"role": "user", "content": user}],
        }
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(url, headers=headers, json=payload)
        if r.status_code != 200:
            raise AIProviderError(f"Anthropic API error {r.status_code}: {r.text[:300]}", retry_after=_retry_after_from(r))
        data = r.json()
        if data.get("stop_reason") == "refusal":
            raise AIProviderError("Anthropic declined to analyze this response.")
        content = "".join(
            b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"
        )
        return self._parse_json_block(content)


class OpenAICompatibleAdapter(AIProvider):
    """
    Covers Azure OpenAI, Groq, OpenRouter, local Ollama, etc. — anything
    speaking the OpenAI chat-completions schema at a custom base_url.
    Kept in even though MVP scope is cloud-key-only: it means a fully
    local mode (pointed at Ollama) is possible later at zero extra
    engineering cost, without precluding it now.
    """
    async def complete_json(
        self, system: str, user: str, schema: dict, max_tokens: int = 2048
    ) -> dict:
        if not self.base_url:
            raise AIProviderError("OpenAICompatibleAdapter requires a base_url.")
        url = self.base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(url, headers=headers, json=payload)
        if r.status_code != 200:
            raise AIProviderError(f"Provider error {r.status_code}: {r.text[:300]}", retry_after=_retry_after_from(r))
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        return self._parse_json_block(content)


PROVIDER_REGISTRY = {
    "openai": OpenAIAdapter,
    "anthropic": AnthropicAdapter,
    "openai_compatible": OpenAICompatibleAdapter,
}


def get_provider(provider_key: str, api_key: str, model: str, base_url: Optional[str] = None) -> AIProvider:
    cls = PROVIDER_REGISTRY.get(provider_key)
    if not cls:
        raise AIProviderError(f"Unknown provider: {provider_key}")
    return cls(api_key=api_key, model=model, base_url=base_url)
