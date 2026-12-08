import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory):
    pytest.importorskip("cadquery")
    from build_fixtures import build
    return build(tmp_path_factory.mktemp("fixtures"))
