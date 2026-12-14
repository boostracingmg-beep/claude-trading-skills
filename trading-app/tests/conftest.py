import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from synthetic import make_ohlcv  # noqa: E402


@pytest.fixture
def ohlcv():
    return make_ohlcv()
