import os
import sys
from datetime import datetime, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from robots_lens.demo import create_demo  # noqa: E402

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


@pytest.fixture
def demo(tmp_path):
    return create_demo(str(tmp_path / "demo"))


@pytest.fixture
def write(tmp_path):
    def _write(name: str, content, mode="w"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return str(path)
    return _write
