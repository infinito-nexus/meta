import os
from pathlib import Path

import pytest


@pytest.fixture
def core():
    """Returns:
        the core checkout beside this one, where CI and default.env expect it.
    """
    checkout = Path(__file__).resolve().parents[3] / "infinito-nexus-core"
    if "CI" not in os.environ and not (checkout / ".git").exists():
        pytest.skip(f"no core checkout at {checkout}")
    return checkout
