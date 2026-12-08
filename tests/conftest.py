from pathlib import Path

import pytest

from invoice_agent.master import load_master


@pytest.fixture(scope="session")
def m():
    return load_master(Path("data"))
