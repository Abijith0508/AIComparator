import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import make_fixtures  # noqa: E402


@pytest.fixture(scope="session")
def fx(tmp_path_factory):
    """docx fixtures built in code and rendered to PDF once per test session."""
    if not shutil.which("soffice"):
        pytest.skip("LibreOffice (soffice) is needed to render fixtures")
    return make_fixtures.build(str(tmp_path_factory.mktemp("fx")))
