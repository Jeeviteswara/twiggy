import os
import tempfile

# Set before the app is imported. Tests use a throwaway SQLite file, unless TEST_POSTGRES=1 asks
# for the database in DATABASE_URL (they only add new users there, and delete nothing).
if not os.environ.get("TEST_POSTGRES"):
    os.environ["DATABASE_URL"] = ""
os.environ["SQLITE_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

import pytest
from starlette.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session")
def http():
    with TestClient(app) as client:
        yield client


@pytest.fixture
def login(http):
    """login(diet='veg', ...) -> call(method, path, json) as a brand-new user."""
    def make(**profile):
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", **profile}
        response = http.post("/api/eval/token", json=body)
        assert response.status_code == 200, response.text
        headers = {"Authorization": f"Bearer {response.json()['token']}"}
        return lambda method, path, json=None: http.request(method, path, json=json, headers=headers)
    return make
