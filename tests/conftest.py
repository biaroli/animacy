from __future__ import annotations

import logging

import pytest

from tests.fakes.fake_openai import FakeOpenAI


@pytest.fixture
def fake_llm():
    with FakeOpenAI() as fake:
        yield fake


@pytest.fixture
def second_llm():
    with FakeOpenAI() as fake:
        yield fake


@pytest.fixture
def animacy_logs(caplog):
    """Capture records of the 'animacy' logger (which stops propagating once setup_logging ran)."""
    logger = logging.getLogger("animacy")
    old = logger.propagate
    logger.propagate = True
    caplog.set_level(logging.DEBUG, logger="animacy")
    yield caplog
    logger.propagate = old
