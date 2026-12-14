import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from conmed.llm import FatalLLMError, LLMError, OpenAICompatibleLLM, is_fatal, json_from_text

LLM_MODULE = "conmed.llm"


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body) if not isinstance(body, str) else body

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002 - mirrors requests
        self.sent.append({"url": url, "json": copy.deepcopy(json), "headers": headers})
        return self.responses.pop(0)


def completion(message, usage=None):
    return {"choices": [{"message": message}], "usage": usage or {"total_tokens": 42}}


def test_parses_tool_calls_and_sends_auth_header():
    session = FakeSession([FakeResponse(200, completion({
        "content": None,
        "tool_calls": [{"id": "c1", "function": {"name": "search_trials", "arguments": '{"condition": "bladder cancer"}'}}],
    }))])
    llm = OpenAICompatibleLLM("https://api.example.com/v1/", "test-model", api_key="secret", session=session)
    response = llm.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}], tool_choice="auto")
    assert response.tool_calls[0].name == "search_trials"
    assert response.tool_calls[0].arguments == {"condition": "bladder cancer"}
    assert response.usage == {"total_tokens": 42}
    sent = session.sent[0]
    assert sent["url"] == "https://api.example.com/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer secret"
    assert sent["json"]["tool_choice"] == "auto"


def test_invalid_tool_arguments_are_kept_for_feedback():
    session = FakeSession([FakeResponse(200, completion({
        "content": None, "tool_calls": [{"id": "c1", "function": {"name": "submit_answer", "arguments": "{not json"}}],
    }))])
    response = OpenAICompatibleLLM("https://x/v1", "m", session=session).chat([])
    assert "__invalid_json__" in response.tool_calls[0].arguments


def test_retries_on_rate_limit(monkeypatch):
    monkeypatch.setattr("conmed.llm.time.sleep", lambda s: None)
    session = FakeSession([FakeResponse(429, {"error": "slow down"}), FakeResponse(200, completion({"content": "ok"}))])
    response = OpenAICompatibleLLM("https://x/v1", "m", session=session).chat([])
    assert response.content == "ok"
    assert len(session.sent) == 2


def test_client_errors_raise_without_retry():
    session = FakeSession([FakeResponse(400, {"error": "bad request"})])
    with pytest.raises(LLMError, match="HTTP 400"):
        OpenAICompatibleLLM("https://x/v1", "m", api_key="secret", session=session).chat([])
    assert len(session.sent) == 1


def test_forced_tool_choice_falls_back_when_provider_rejects_it():
    session = FakeSession([
        FakeResponse(400, {"error": "tool_choice object not supported"}),
        FakeResponse(400, {"error": "required not supported"}),
        FakeResponse(200, completion({"content": "ok"})),
    ])
    forced = {"type": "function", "function": {"name": "submit_answer"}}
    OpenAICompatibleLLM("https://x/v1", "m", session=session).chat([], tools=[{"type": "function"}], tool_choice=forced)
    assert session.sent[0]["json"]["tool_choice"] == forced
    assert session.sent[1]["json"]["tool_choice"] == "required"
    assert "tool_choice" not in session.sent[2]["json"]


def test_temperature_is_dropped_when_the_model_rejects_it():
    session = FakeSession([
        FakeResponse(400, {"error": {"message": "Unsupported value: 'temperature' does not support 0 with this model."}}),
        FakeResponse(200, completion({"content": "ok"})),
        FakeResponse(200, completion({"content": "ok again"})),
    ])
    llm = OpenAICompatibleLLM("https://x/v1", "m", session=session)
    assert llm.chat([]).content == "ok"
    assert session.sent[0]["json"]["temperature"] == 0
    assert "temperature" not in session.sent[1]["json"]
    llm.chat([])
    assert "temperature" not in session.sent[2]["json"] and llm.temperature is None


def test_rejected_tool_choice_is_remembered():
    forced = {"type": "function", "function": {"name": "submit_summary"}}
    session = FakeSession([
        FakeResponse(400, {"error": "forced tool use is not supported"}),
        FakeResponse(400, {"error": "forced tool use is not supported"}),
        FakeResponse(200, completion({"content": "ok"})),
        FakeResponse(200, completion({"content": "ok again"})),
    ])
    llm = OpenAICompatibleLLM("https://x/v1", "m", session=session)
    llm.chat([], tools=[{"type": "function"}], tool_choice=forced)
    llm.chat([], tools=[{"type": "function"}], tool_choice=forced)
    assert len(session.sent) == 4  # the second call goes straight to letting the model choose
    assert "tool_choice" not in session.sent[3]["json"]


def test_output_cap_and_temperature_settings():
    session = FakeSession([FakeResponse(200, completion({"content": "ok"}))])
    OpenAICompatibleLLM("https://x/v1", "m", session=session, temperature=None, max_completion_tokens=16000).chat([])
    sent = session.sent[0]["json"]
    assert "temperature" not in sent and sent["max_completion_tokens"] == 16000


def test_settings_read_temperature_and_cap(monkeypatch):
    from conmed.config import Settings

    monkeypatch.setenv("LLM_TEMPERATURE", "default")
    monkeypatch.setenv("LLM_MAX_TOKENS", "16000")
    settings = Settings.from_env()
    assert settings.llm_temperature is None and settings.llm_max_tokens == 16000
    monkeypatch.setenv("LLM_TEMPERATURE", "")  # an empty line in .env keeps the default
    monkeypatch.delenv("LLM_MAX_TOKENS")
    settings = Settings.from_env()
    assert settings.llm_temperature == 0.0 and settings.llm_max_tokens is None


def test_rate_limit_waits_for_retry_after(monkeypatch):
    waits = []
    monkeypatch.setattr("conmed.llm.time.sleep", waits.append)
    limited = FakeResponse(429, {"error": "rate limited"})
    limited.headers = {"retry-after": "7"}
    session = FakeSession([limited, FakeResponse(200, completion({"content": "ok"}))])
    assert OpenAICompatibleLLM("https://x/v1", "m", session=session).chat([]).content == "ok"
    assert waits == [7.0]


def test_json_from_text_fallback():
    assert json_from_text('Here you go: {"summary": "x", "claims": []} thanks') == {"summary": "x", "claims": []}
    assert json_from_text("no json here") is None


# --- refusals no retry can fix, and the tool-choice ladder under load -------------------------------------------

TOOL = {"type": "function", "function": {"name": "f", "parameters": {"type": "object", "properties": {}}}}
FORCE = {"type": "function", "function": {"name": "f"}}
NO_CREDIT = {"error": {"code": "invalid_request_error", "message": "Your credit balance is too low to access the "
                       "Anthropic API. Please go to Plans & Billing to upgrade or purchase credits."}}


def test_no_credit_is_fatal_and_teaches_the_client_nothing():
    session = FakeSession([FakeResponse(400, NO_CREDIT)] * 4)
    llm = OpenAICompatibleLLM("https://x/v1", "m", session=session)
    for _ in range(4):  # the same refusal on every call, as in a batch run
        with pytest.raises(FatalLLMError, match="credit balance"):
            llm.chat([], tools=[TOOL], tool_choice=FORCE)
    assert len(session.sent) == 4  # one request per call: no stepping down the tool-choice ladder
    assert llm.tool_choice_level == 0 and all(sent["json"]["tool_choice"] == FORCE for sent in session.sent)


def test_bad_key_unknown_model_and_spent_quota_are_fatal(monkeypatch):
    monkeypatch.setattr(LLM_MODULE + ".time.sleep", lambda s: pytest.fail("a fatal refusal must not be retried"))
    for status, body in ((401, {"error": "invalid x-api-key"}), (404, {"error": "model: nope"}),
                         (429, {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}})):
        session = FakeSession([FakeResponse(status, body)])
        with pytest.raises(FatalLLMError):
            OpenAICompatibleLLM("https://x/v1", "m", session=session, max_retries=3).chat([])
        assert len(session.sent) == 1
    assert is_fatal(400, "Your credit balance is too low") and not is_fatal(400, "max_tokens: too large")
    assert not is_fatal(200, "credit balance")


def test_rate_limit_that_mentions_billing_is_still_retried(monkeypatch):
    monkeypatch.setattr(LLM_MODULE + ".time.sleep", lambda s: None)
    slow = {"error": {"message": "Rate limit reached. You can increase your rate limit by adding a payment method "
                                 "to your account at https://platform.openai.com/account/billing."}}
    session = FakeSession([FakeResponse(429, slow), FakeResponse(200, completion({"content": "ok"}))])
    assert OpenAICompatibleLLM("https://x/v1", "m", session=session).chat([]).content == "ok"


def test_unrelated_400_is_not_remembered_as_a_tool_choice_rejection():
    bad = FakeResponse(400, {"error": "max_completion_tokens: too large"})
    session = FakeSession([bad, bad, bad, FakeResponse(200, completion({"content": "ok"}))])
    llm = OpenAICompatibleLLM("https://x/v1", "m", session=session)
    with pytest.raises(LLMError, match="too large"):
        llm.chat([], tools=[TOOL], tool_choice=FORCE)
    assert not isinstance(llm.tool_choice_level, bool) and llm.tool_choice_level == 0  # nothing learned from it
    llm.chat([], tools=[TOOL], tool_choice=FORCE)
    assert session.sent[-1]["json"]["tool_choice"] == FORCE  # the next call starts from the top again


class RejectsNamedChoice:
    """A provider that refuses a named forced function and accepts "required"; safe to call from many threads."""

    def __init__(self):
        self.sent, self.lock = [], threading.Lock()
        self.barrier = threading.Barrier(8, timeout=5)

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002 - mirrors requests
        with self.lock:
            self.sent.append(json.get("tool_choice"))
            first_wave = len(self.sent) <= 8
        if first_wave:
            self.barrier.wait()  # all eight first requests are in flight before any is answered
        if isinstance(json.get("tool_choice"), dict):
            return FakeResponse(400, {"error": "forced tool use is not supported for this model"})
        return FakeResponse(200, completion({"content": "ok"}))


def test_tool_choice_ladder_is_safe_when_threads_share_a_client():
    # Eight parallel agents share one client, as the team's specialists do. Each meets the rejection at the same
    # moment. The shared level must end at exactly one step down, not one step per thread.
    session = RejectsNamedChoice()
    llm = OpenAICompatibleLLM("https://x/v1", "m", session=session)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: llm.chat([], tools=[TOOL], tool_choice=FORCE).content, range(8)))
    assert results == ["ok"] * 8 and llm.tool_choice_level == 1
    before = len(session.sent)
    assert llm.chat([], tools=[TOOL], tool_choice=FORCE).content == "ok"
    assert session.sent[before:] == ["required"]  # remembered: one request, straight to the rung that works
