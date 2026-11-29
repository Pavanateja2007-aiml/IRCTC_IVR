from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_load_root():
    for _ in range(10):
        assert client.get("/").status_code == 200


def test_load_voice():
    for _ in range(5):
        assert client.post("/voice").status_code == 200
