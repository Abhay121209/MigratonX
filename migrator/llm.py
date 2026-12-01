"""LLM providers behind one interface (`complete(system, prompt) -> str`).

Three wire formats cover almost every hosted or local model:
  * OpenAI-compatible /chat/completions: OpenAI, Groq, OpenRouter, Mistral, DeepSeek,
    Together, Cerebras, LM Studio, vLLM, any custom endpoint
  * Anthropic /v1/messages: Claude
  * Gemini generateContent: Google AI Studio
plus Ollama's native API for local models.

Configure with environment variables (only the ones you use):
  <NAME>_API_KEY   key for a hosted provider, e.g. GROQ_API_KEY, OPENAI_API_KEY
  <NAME>_MODEL     override the default model, e.g. GROQ_MODEL=llama-3.1-8b-instant
  LLM_BASE_URL, LLM_API_KEY, LLM_MODEL   any other OpenAI-compatible endpoint ("custom")
  OLLAMA_HOST, OLLAMA_MODEL               local Ollama (default qwen2.5-coder:7b)
  LLM_ORDER        fallback order for --provider auto, e.g. "groq,gemini,ollama"
  <NAME>_PROMPT_TOKENS   prompt size limit for that provider, e.g. OLLAMA_PROMPT_TOKENS=2000

Token handling: every call records the input/output token counts the provider reports
(`last_usage`), estimated from text length when it reports none. Each provider has a prompt
budget (`prompt_tokens`); `complete_fitted` builds the prompt to fit whichever model answers,
so a fallback from a large hosted model to a small local one shrinks the prompt instead of failing.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol

USER_AGENT = "api-migration-agent/0.1"
TRANSIENT = (429, 500, 502, 503, 504)

try:  # trust the OS certificate store (needed behind campus/corporate HTTPS proxies)
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass


class LLMError(RuntimeError):
    pass


class TransientLLMError(LLMError):
    """Overloaded, rate limited or timed out: worth retrying or switching model."""


class LLMProvider(Protocol):
    name: str
    last_used: str
    last_usage: dict
    prompt_tokens: int

    def complete(self, system: str, prompt: str) -> str: ...


DEFAULT_PROMPT_TOKENS = 8000


def estimate_tokens(text: str) -> int:
    """Rough count for budgeting: ~3.5 characters per token for code-heavy text (errs high)."""
    return (len(text) * 2 + 6) // 7


def _usage(inp, out, system: str, prompt: str, response: str) -> dict:
    """Provider-reported counts, or estimates (flagged) when the provider reports none."""
    return {"input": inp if inp is not None else estimate_tokens(system + prompt),
            "output": out if out is not None else estimate_tokens(response),
            "estimated": inp is None or out is None}


def complete_fitted(provider, system: str, make_prompt) -> tuple[str, str]:
    """make_prompt(budget_tokens) -> prompt. Builds the prompt for the model that answers.
    Returns (response, prompt actually sent)."""
    if isinstance(provider, FallbackProvider):
        return provider.complete_fitted(system, make_prompt)
    prompt = make_prompt(provider.prompt_tokens)
    return provider.complete(system, prompt), prompt


# ---------------------------------------------------------------- HTTP

def _request(url: str, headers: dict, payload: dict | None = None, timeout: int = 60,
             retries: int = 3, backoff: float = 4.0) -> dict:
    """GET (payload None) or POST JSON. Retries 429/5xx/timeouts with growing waits."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"User-Agent": USER_AGENT, **headers}
    if body is not None:
        hdrs["Content-Type"] = "application/json"
    last: LLMError | None = None
    for attempt in range(retries):
        if attempt:
            time.sleep(backoff * attempt)
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs,
                                         method="POST" if body is not None else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = f"HTTP {e.code} from {url.split('?')[0]}: {e.read().decode(errors='replace')[:300]}"
            if e.code not in TRANSIENT:
                raise LLMError(msg)
            last = TransientLLMError(msg)
        except (TimeoutError, ConnectionResetError) as e:
            last = TransientLLMError(f"{type(e).__name__}: {e}")
        except urllib.error.URLError as e:
            if not isinstance(e.reason, TimeoutError):
                raise LLMError(f"cannot reach {url.split('?')[0]}: {e.reason}")  # e.g. refused
            last = TransientLLMError(f"timeout: {e.reason}")
        except (OSError, json.JSONDecodeError) as e:
            raise LLMError(f"{type(e).__name__}: {e}")
    raise last


def _messages(system: str, prompt: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": prompt}]


# ---------------------------------------------------------------- providers

class OpenAICompatibleProvider:
    """Any /chat/completions endpoint. JSON mode is requested and dropped if unsupported."""

    NOT_CHAT = ("whisper", "guard", "embed", "tts", "orpheus", "audio", "image", "vision-only",
                "moderation", "rerank", "transcribe", "speech")

    def __init__(self, label: str, base_url: str, api_key: str | None, model: str,
                 timeout: int = 60, pinned: bool = False):
        self.label, self.base, self.key, self.timeout = label, base_url.rstrip("/"), api_key, timeout
        self.model, self.pinned = model, pinned
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.json_mode = True
        self.name = self.last_used = f"{label}:{model}"
        self.last_usage, self.prompt_tokens = {}, DEFAULT_PROMPT_TOKENS

    def complete(self, system: str, prompt: str) -> str:
        try:
            return self._chat(system, prompt)
        except LLMError as e:
            if isinstance(e, TransientLLMError) or "HTTP 404" not in str(e) and "model" not in str(e).lower():
                raise
            ids = self._list_models()
            if self.pinned or not ids:
                raise LLMError(f"{e} | available models: {', '.join(ids[:15]) or 'unknown'}")
            # Default model retired or not offered: pick the best chat model this endpoint lists.
            self.model = self._pick(ids)
            self.name = self.last_used = f"{self.label}:{self.model}"
            return self._chat(system, prompt)

    def _chat(self, system: str, prompt: str) -> str:
        payload = {"model": self.model, "temperature": 0.1, "messages": _messages(system, prompt)}
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = _request(f"{self.base}/chat/completions", self.headers, payload, self.timeout)
        except LLMError as e:
            if not (self.json_mode and "HTTP 400" in str(e) and "response_format" in str(e)):
                raise
            self.json_mode = False  # endpoint has no JSON mode; the prompt already asks for JSON
            payload.pop("response_format")
            data = _request(f"{self.base}/chat/completions", self.headers, payload, self.timeout)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"unexpected response from {self.name}: {str(data)[:300]}")
        u = data.get("usage") or {}
        self.last_usage = _usage(u.get("prompt_tokens"), u.get("completion_tokens"), system, prompt, text or "")
        return text

    def _list_models(self) -> list[str]:
        try:
            return [m["id"] for m in _request(f"{self.base}/models", self.headers,
                                              timeout=20, retries=1).get("data", [])]
        except LLMError:
            return []

    @classmethod
    def _pick(cls, ids: list[str]) -> str:
        """Prefer code models, then the largest general chat model (by the '<N>b' in its name)."""
        chat = [i for i in ids if not any(w in i.lower() for w in cls.NOT_CHAT)] or ids

        def score(i: str) -> tuple:
            size = max((float(s) for s in re.findall(r"(\d+(?:\.\d+)?)b\b", i.lower())), default=0.0)
            return ("coder" in i.lower(), size)
        return max(chat, key=score)


class AnthropicProvider:
    def __init__(self, api_key: str, model: str):
        self.key, self.model = api_key, model
        self.name = self.last_used = f"anthropic:{model}"
        self.last_usage, self.prompt_tokens = {}, DEFAULT_PROMPT_TOKENS

    def complete(self, system: str, prompt: str) -> str:
        data = _request("https://api.anthropic.com/v1/messages",
                        {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                        {"model": self.model, "max_tokens": 2048, "temperature": 0.1, "system": system,
                         "messages": [{"role": "user", "content": prompt}]})
        try:
            text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError):
            raise LLMError(f"unexpected Anthropic response: {str(data)[:300]}")
        u = data.get("usage") or {}
        self.last_usage = _usage(u.get("input_tokens"), u.get("output_tokens"), system, prompt, text)
        return text


class GeminiProvider:
    """Google AI Studio. If the model is retired or overloaded, switches to another Flash model."""
    BASE = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, api_key: str, model: str | None):
        self.key, self.pinned = api_key, model
        self.model = model or "gemini-flash-latest"
        self.name = self.last_used = f"gemini:{self.model}"
        self.last_usage, self.prompt_tokens = {}, DEFAULT_PROMPT_TOKENS

    def _flash_models(self) -> list[str]:
        models = _request(f"{self.BASE}/models?pageSize=200", {"x-goog-api-key": self.key},
                          timeout=20, retries=1).get("models", [])
        skip = ("lite", "preview", "exp", "image", "tts", "live", "audio", "thinking")
        names = [m["name"].split("/", 1)[-1] for m in models
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        flash = [n for n in names if "flash" in n and not any(s in n for s in skip)]
        return sorted(flash, key=lambda n: [int(x) if x.isdigit() else 0 for x in re.split(r"[-.]", n)],
                      reverse=True)

    def complete(self, system: str, prompt: str) -> str:
        try:
            return self._generate(system, prompt)
        except LLMError as e:
            if self.pinned or not ("HTTP 404" in str(e) or isinstance(e, TransientLLMError)):
                raise
            errors = [f"{self.model}: {e}"]
            for candidate in [m for m in self._flash_models() if m != self.model][:2]:
                self.model = candidate
                self.name = self.last_used = f"gemini:{candidate}"
                try:
                    return self._generate(system, prompt)
                except LLMError as e2:
                    errors.append(f"{candidate}: {e2}")
            raise LLMError("; ".join(errors))

    def _generate(self, system: str, prompt: str) -> str:
        data = _request(f"{self.BASE}/models/{self.model}:generateContent", {"x-goog-api-key": self.key}, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        })
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"unexpected Gemini response: {str(data)[:300]}")
        u = data.get("usageMetadata") or {}
        out = None  # thinking tokens are billed as output too
        if "candidatesTokenCount" in u or "thoughtsTokenCount" in u:
            out = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
        self.last_usage = _usage(u.get("promptTokenCount"), out, system, prompt, text)
        return text


class OllamaProvider:
    def __init__(self, host: str, model: str):
        self.host, self.model = host.rstrip("/"), model
        self.name = self.last_used = f"ollama:{model}"
        self.last_usage, self.prompt_tokens = {}, DEFAULT_PROMPT_TOKENS

    def complete(self, system: str, prompt: str) -> str:
        # Ollama silently cuts prompts longer than its context window (often 2-4k by default),
        # so ask for a window that holds the prompt budget plus room for the answer.
        num_ctx = max(4096, self.prompt_tokens + 2048)
        try:
            data = _request(f"{self.host}/api/chat", {}, {
                "model": self.model, "stream": False, "format": "json",
                "options": {"temperature": 0.1, "num_ctx": num_ctx}, "messages": _messages(system, prompt),
            }, timeout=300)
        except LLMError as e:
            if "HTTP 404" in str(e):
                raise LLMError(f"model not downloaded; run: ollama pull {self.model}")
            raise
        try:
            text = data["message"]["content"]
        except (KeyError, TypeError):
            raise LLMError(f"unexpected Ollama response: {str(data)[:300]}")
        self.last_usage = _usage(data.get("prompt_eval_count"), data.get("eval_count"), system, prompt, text)
        return text


class FallbackProvider:
    """Try providers in order; the first that answers wins."""

    def __init__(self, providers: list):
        self.providers = providers
        self.name = " -> ".join(p.name for p in providers)
        self.last_used, self.last_usage = "", {}
        self.prompt_tokens = max(p.prompt_tokens for p in providers)

    def complete(self, system: str, prompt: str) -> str:
        return self.complete_fitted(system, lambda _budget: prompt)[0]

    def complete_fitted(self, system: str, make_prompt) -> tuple[str, str]:
        """Each provider gets the prompt rebuilt to its own budget; nothing carries over between
        models because all run state lives on disk, not in a chat history."""
        errors = []
        for p in self.providers:
            prompt = make_prompt(p.prompt_tokens)
            try:
                out = p.complete(system, prompt)
                self.last_used, self.last_usage = p.name, p.last_usage
                return out, prompt
            except LLMError as e:
                errors.append(f"{p.name}: {e}")
        raise LLMError("all providers failed: " + "; ".join(errors))


# ---------------------------------------------------------------- registry

@dataclass(frozen=True)
class Preset:
    kind: str            # "openai" | "anthropic" | "gemini" | "ollama"
    base_url: str
    default_model: str
    needs_key: bool = True
    prompt_tokens: int = DEFAULT_PROMPT_TOKENS   # prompt size limit; override with <NAME>_PROMPT_TOKENS


# Default models are starting points; override any of them with <NAME>_MODEL.
# Prompt budgets are conservative: free tiers cap tokens per minute, and small local models
# have short context windows and get slow on long prompts.
PRESETS: dict[str, Preset] = {
    "groq":       Preset("openai", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", prompt_tokens=6000),
    "gemini":     Preset("gemini", "", "gemini-flash-latest", prompt_tokens=30000),
    "cerebras":   Preset("openai", "https://api.cerebras.ai/v1", "llama-3.3-70b", prompt_tokens=5000),
    "openrouter": Preset("openai", "https://openrouter.ai/api/v1", "openrouter/auto"),
    "mistral":    Preset("openai", "https://api.mistral.ai/v1", "codestral-latest"),
    "deepseek":   Preset("openai", "https://api.deepseek.com/v1", "deepseek-chat"),
    "together":   Preset("openai", "https://api.together.xyz/v1", "Qwen/Qwen2.5-Coder-32B-Instruct"),
    "openai":     Preset("openai", "https://api.openai.com/v1", "gpt-4o-mini"),
    "anthropic":  Preset("anthropic", "", "claude-haiku-5-5"),
    "custom":     Preset("openai", "", "", prompt_tokens=6000),
    "lmstudio":   Preset("openai", "http://localhost:1234/v1", "local-model", needs_key=False, prompt_tokens=3000),
    "ollama":     Preset("ollama", "http://localhost:11434", "qwen2.5-coder:7b", needs_key=False,
                         prompt_tokens=3000),
}
AUTO_ORDER = ["groq", "gemini", "cerebras", "openrouter", "mistral", "deepseek", "together",
              "openai", "anthropic", "custom", "ollama"]


def _env(name: str, suffix: str) -> str | None:
    return os.environ.get(f"{name.upper()}_{suffix}") or None


def build(name: str):
    """Build one provider from its preset and environment, or raise LLMError if unconfigured."""
    if name not in PRESETS:
        raise LLMError(f"unknown provider '{name}'. Known: auto, none, {', '.join(PRESETS)}")
    provider = _build(name, PRESETS[name])
    var = "LLM" if name == "custom" else name.upper()
    budget = _env(var, "PROMPT_TOKENS")
    try:
        provider.prompt_tokens = int(budget) if budget else PRESETS[name].prompt_tokens
    except ValueError:
        raise LLMError(f"{var}_PROMPT_TOKENS must be a whole number, got {budget!r}")
    return provider


def _build(name: str, p: Preset):
    key = _env("LLM" if name == "custom" else name, "API_KEY")
    model = _env("LLM" if name == "custom" else name, "MODEL") or p.default_model
    if p.needs_key and not key and name != "custom":
        raise LLMError(f"{name.upper()}_API_KEY is not set")
    if p.kind == "gemini":
        return GeminiProvider(key, _env(name, "MODEL"))
    if p.kind == "anthropic":
        return AnthropicProvider(key, model)
    if p.kind == "ollama":
        return OllamaProvider(os.environ.get("OLLAMA_HOST", p.base_url), model)
    base = os.environ.get("LLM_BASE_URL", "") if name == "custom" else p.base_url
    if name == "custom" and not (base and model):
        raise LLMError("custom provider needs LLM_BASE_URL and LLM_MODEL")
    return OpenAICompatibleProvider(name, base, key, model,
                                    timeout=300 if not p.needs_key or name == "custom" else 60,
                                    pinned=bool(_env("LLM" if name == "custom" else name, "MODEL")))


def make_provider(spec: str):
    """spec: "none", "auto", one name ("groq"), or an ordered list ("groq,gemini,ollama")."""
    spec = spec.lower().strip()
    if spec == "none":
        return None
    if spec != "auto":
        names = [s.strip() for s in spec.split(",") if s.strip()]
        providers = [build(n) for n in names]
        return providers[0] if len(providers) == 1 else FallbackProvider(providers)
    order = [s.strip() for s in os.environ.get("LLM_ORDER", "").split(",") if s.strip()] or AUTO_ORDER
    chain = []
    for name in order:
        try:
            chain.append(build(name))
        except LLMError:
            continue  # not configured: skip
    if not chain:
        raise LLMError("no LLM configured: set e.g. GROQ_API_KEY or GEMINI_API_KEY, or run Ollama")
    return FallbackProvider(chain)
