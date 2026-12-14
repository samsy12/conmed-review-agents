"""One small paid test of the model API before a run: does the key work, and does a tool loop make the round trip?

    python -m conmed.check_api

It asks the model to look up one drug with a tool and to report what it found. That uses everything the study needs
from the provider: the model calls a tool, gets the result back in the next request, and answers through a final
tool. Cost: a fraction of a cent. Exit code 0 means go ahead; 2 means fix what the message says first.
"""

from __future__ import annotations

from datetime import date

from .llm import FatalLLMError, LLMError
from .run import EXIT_STOPPED, Halt, llm_factory, model_name
from .runtime import final_tool, run_agent
from .tools import Toolbox
from .utils import load_dotenv

SYSTEM = ("You are testing a tool. Call drug_facts for the ingredient the user names. When you have the result, call "
          "submit by itself with the ingredient and the classes the tool returned.")
SUBMIT = final_tool("submit", "Report what the lookup returned.", {
    "ingredient": {"type": "string"}, "classes": {"type": "array", "items": {"type": "string"}}}, ["ingredient", "classes"])
IF_REFUSED = ("If the message is about credit: the key belongs to an API organization whose balance is empty. Look at "
              "the Billing page of the organization that owns this key. If it is about the key or the model: check "
              "LLM_API_KEY and LLM_MODEL.")


def check() -> str:
    """Run the test and return one line describing what happened. Raises Halt when the API cannot be used."""
    model = model_name(False)
    llm = llm_factory(model, False, [])()
    toolbox = Toolbox(("drug_facts",), date.today().isoformat(), owner="api check")
    try:
        run = run_agent(llm, SYSTEM, "The ingredient is warfarin.", toolbox, SUBMIT, max_steps=4)
    except FatalLLMError as exc:
        raise Halt(f"\nAPI check STOPPED: the model API refused the request, and trying again cannot fix that.\n  {exc}\n\n"
                   f"{IF_REFUSED}", EXIT_STOPPED) from None
    except LLMError as exc:
        raise Halt(f"\nAPI check STOPPED: the request did not go through.\n  {exc}\n\nIf this is a rate limit or an "
                   "overloaded server, wait a few minutes and run this again. Otherwise the message says what the "
                   "provider did not accept; send it to whoever maintains this code.", EXIT_STOPPED) from None
    tokens = run.usage.get("total_tokens", 0)
    summary = (f"{model} answered in {run.seconds:.0f} s: {run.calls} model calls, {run.lookups} lookup"
               f"{'' if run.lookups == 1 else 's'}, {tokens:,} tokens")
    read = any("anticoagulant" in str(c).lower() for c in run.args.get("classes") or [])
    if run.lookups and read:
        return f"API check passed. {summary}. The model called the tool, got the result back and reported it."
    if run.lookups:
        return (f"API check passed, with a note. {summary}. The tool loop works, but the answer did not repeat what the "
                f"tool returned: {run.args}")
    return (f"API check passed, with a note. {summary}. The model answered without calling the lookup tool, so the "
            "round trip of a tool result was not exercised. The six-case test will show whether that matters.")


def main() -> None:
    load_dotenv()
    try:
        print(check())
    except Halt as halt:
        import sys

        print(halt.code, file=sys.stderr, flush=True)
        raise SystemExit(halt.exit_code) from None


if __name__ == "__main__":
    main()
