from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_places_offline_gazetteer():
    response = client.get("/api/places", params={"q": "Wauwatosa"})
    assert response.status_code == 200
    assert any("Wauwatosa" in item["label"] for item in response.json())


def test_search_ok_and_validation():
    response = client.get("/api/search", params={"lat": 43.04, "lon": -87.90, "radius": 5})
    assert response.status_code == 200
    assert response.json()["total"] >= 0

    bad = client.get("/api/search", params={"after": "25:99"})
    assert bad.status_code == 400

    bad_kind = client.get("/api/search", params={"kinds": "something"})
    assert bad_kind.status_code == 400
