"""Shared test setup.

Offline tests import app modules directly. Live tests (`-m live`) start the app
against the database configured in citydb_gateway/.env.
"""

import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = PROJECT_DIR.parent
sys.path.insert(0, str(PROJECT_DIR))


@pytest.fixture(scope="session")
def live_client():
    from fastapi.testclient import TestClient

    from main import app

    with TestClient(app) as client:
        yield client
