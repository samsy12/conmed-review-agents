"""The one-call API check: it passes on a working tool loop and stops with advice on a refusal."""

import pytest

from conmed import check_api, run
from conmed.llm import FatalLLMError, LLMError, LLMResponse, ToolCall


class Model:
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, tools=None, tool_choice=None):
        self.seen.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResponse(None, reply, {"total_tokens": 500})


def use(monkeypatch, model):
    monkeypatch.setenv("LLM_MODEL", "some-model")
    monkeypatch.setattr(check_api, "llm_factory", lambda name, scripted, cases: lambda: model)


def test_a_working_tool_loop_passes(monkeypatch, capsys):
    model = Model([ToolCall("1", "drug_facts", {"ingredient": "warfarin"})],
                  [ToolCall("2", "submit", {"ingredient": "warfarin", "classes": ["anticoagulant", "vitamin K antagonist (coumarin derivative)"]})])
    use(monkeypatch, model)
    check_api.main()
    out = capsys.readouterr().out
    assert out.startswith("API check passed. some-model answered") and "2 model calls, 1 lookup, 1,000 tokens" in out
    assert '"found": true' in model.seen[1][-1]["content"]          # the tool's result went back to the model


def test_an_answer_without_a_lookup_is_reported(monkeypatch):
    use(monkeypatch, Model([ToolCall("1", "submit", {"ingredient": "warfarin", "classes": ["anticoagulant"]})]))
    assert "without calling the lookup tool" in check_api.check()
    use(monkeypatch, Model([ToolCall("1", "drug_facts", {"ingredient": "warfarin"})], [ToolCall("2", "submit", {"ingredient": "warfarin", "classes": []})]))
    assert "did not repeat what the tool returned" in check_api.check()


@pytest.mark.parametrize("error,expected", [
    (FatalLLMError('model API returned HTTP 400: {"error":{"message":"Your credit balance is too low"}}'), "refused the request"),
    (LLMError("model API returned HTTP 529: overloaded"), "did not go through"),
])
def test_a_refusal_stops_with_the_providers_words_and_advice(monkeypatch, capsys, error, expected):
    use(monkeypatch, Model(error))
    with pytest.raises(SystemExit) as stopped:
        check_api.main()
    err = capsys.readouterr().err
    assert stopped.value.code == run.EXIT_STOPPED and "API check STOPPED" in err and expected in err and str(error) in err


def test_no_model_name_is_said_plainly(monkeypatch):
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with pytest.raises(SystemExit, match="Set LLM_MODEL"):
        check_api.check()
