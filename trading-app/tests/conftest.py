import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from synthetic import make_ohlcv  # noqa: E402


@pytest.fixture
def ohlcv():
    return make_ohlcv()


@pytest.fixture(autouse=True)
def _terms_already_accepted(request, monkeypatch):
    """Dashboard tests skip the first-use terms page unless a test asks for it."""
    if "real_terms" in request.keywords:
        return
    import autotrader.settings as S

    monkeypatch.setattr(S, "terms_accepted", lambda base, cfg: True)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_terms: do not auto-accept the terms of use")
