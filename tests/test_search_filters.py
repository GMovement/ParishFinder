from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models import Parish, ScheduleEntry


def _fixture_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, future=True)
    with session_factory() as db:
        db.add_all(
            [
                Parish(
                    external_id="test:mass-only",
                    name="Mass Only Parish",
                    diocese="Test Diocese",
                    latitude=43.04,
                    longitude=-87.90,
                    entries=[
                        ScheduleEntry(
                            kind="mass",
                            day_index=0,
                            day_label="Monday",
                            start_minutes=600,
                            fingerprint="mass-monday",
                        )
                    ],
                ),
                Parish(
                    external_id="test:confession",
                    name="Confession Parish",
                    diocese="Test Diocese",
                    latitude=43.04,
                    longitude=-87.90,
                    entries=[
                        ScheduleEntry(
                            kind="confession",
                            day_index=0,
                            day_label="Monday",
                            start_minutes=960,
                            fingerprint="confession-monday",
                        )
                    ],
                ),
            ]
        )
        db.commit()

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    return override_get_db


def test_filters_remove_parishes_with_no_matching_times():
    app.dependency_overrides[get_db] = _fixture_db()
    try:
        client = TestClient(app)
        response = client.get(
            "/api/search",
            params={"lat": 43.04, "lon": -87.90, "radius": 10, "kinds": "confession"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert [item["name"] for item in payload["results"]] == ["Confession Parish"]
    finally:
        app.dependency_overrides.clear()


def test_time_filter_removes_nonmatching_parishes():
    app.dependency_overrides[get_db] = _fixture_db()
    try:
        client = TestClient(app)
        response = client.get(
            "/api/search",
            params={
                "lat": 43.04,
                "lon": -87.90,
                "radius": 10,
                "after": "15:00",
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert [item["name"] for item in payload["results"]] == ["Confession Parish"]
    finally:
        app.dependency_overrides.clear()
