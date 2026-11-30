import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_data_dir(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="agyzh_test_") as d:
        monkeypatch.setenv("AGYZH_DATA_DIR", str(Path(d) / "data"))
        yield
