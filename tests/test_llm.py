import pytest

from migrator import llm


class FakeProvider:
    def __init__(self, name, budget, fail=False):
        self.name = self.last_used = name
        self.prompt_tokens, self.fail = budget, fail
        self.last_usage, self.seen = {}, None

    def complete(self, system, prompt):
        self.seen = prompt
        if self.fail:
            raise llm.TransientLLMError("overloaded")
        self.last_usage = {"input": 10, "output": 2, "estimated": False}
        return "ok"


def test_fallback_rebuilds_the_prompt_for_each_model():
    big, small = FakeProvider("big", 30_000, fail=True), FakeProvider("small", 3_000)
    chain = llm.FallbackProvider([big, small])
    answer, sent = llm.complete_fitted(chain, "system", lambda budget: f"prompt for {budget}")
    assert (answer, sent) == ("ok", "prompt for 3000")
    assert big.seen == "prompt for 30000"
    assert chain.last_used == "small"
    assert chain.last_usage["input"] == 10


def test_all_providers_failing_is_an_error():
    chain = llm.FallbackProvider([FakeProvider("a", 100, fail=True)])
    with pytest.raises(llm.LLMError, match="all providers failed"):
        chain.complete("system", "prompt")


def test_model_pick_prefers_coder_models_then_size():
    ids = ["whisper-large-v3", "llama-3.1-8b-instant", "llama-3.3-70b-versatile", "qwen-2.5-coder-32b"]
    assert llm.OpenAICompatibleProvider._pick(ids) == "qwen-2.5-coder-32b"
    assert llm.OpenAICompatibleProvider._pick(ids[:3]) == "llama-3.3-70b-versatile"


def test_missing_token_counts_are_estimated_and_marked():
    usage = llm._usage(None, 5, "s" * 7, "p" * 7, "r")
    assert usage == {"input": llm.estimate_tokens("s" * 14), "output": 5, "estimated": True}


def test_prompt_budget_override(monkeypatch):
    monkeypatch.setenv("OLLAMA_PROMPT_TOKENS", "1234")
    assert llm.build("ollama").prompt_tokens == 1234
    monkeypatch.setenv("OLLAMA_PROMPT_TOKENS", "lots")
    with pytest.raises(llm.LLMError, match="whole number"):
        llm.build("ollama")
