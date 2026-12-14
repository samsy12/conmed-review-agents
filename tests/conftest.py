"""Shared fixtures. Nothing here calls a model or the network."""

import pytest

from conmed.cases import build_cases
from conmed.fakes import ScriptedConmedLLM
from conmed.knowledge import catalog
from conmed.rules import load_rules
from conmed.run import trial_inputs


@pytest.fixture(scope="session")
def rules():
    return load_rules()


@pytest.fixture(scope="session")
def cat():
    return catalog()


@pytest.fixture(scope="session")
def dev_cases(rules):
    return build_cases(rules, "dev")


@pytest.fixture(scope="session")
def test_cases(rules):
    return build_cases(rules, "test")


@pytest.fixture(scope="session")
def inputs():
    """nct id -> (header, criteria) as the agents see them."""
    return trial_inputs()


@pytest.fixture()
def scripted(dev_cases):
    return ScriptedConmedLLM(dev_cases)

