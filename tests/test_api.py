import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import hash_password
from app.db.models import Base, CrawlRun, CrawlSource, CrawledItem, User
from app.db.session import get_db
from app.main import app


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    with TestingSessionLocal() as db:
        db.add(User(username="admin", password_hash=hash_password("secret123"), is_active=True))
        src = CrawlSource(
            name="Test Source",
            base_url="https://example.com",
            start_urls=["https://example.com"],
            engine="static",
            item_selector="div.item",
            field_selectors={"title": ["h2"]},
        )
        db.add(src)
        db.flush()
        run = CrawlRun(source_id=src.id, status="completed", items_extracted=1, items_valid=1, bytes_downloaded=2048)
        db.add(run)
        db.flush()
        db.add(
            CrawledItem(
                run_id=run.id,
                source_id=src.id,
                item_key="abc123",
                content_hash="hash123",
                title="Sample Item",
                url="https://example.com/1",
                price_amount=49.99,
                currency="USD",
                extra_data={},
            )
        )
        db.commit()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    import app.main as app_main

    original_session_local = app_main.SessionLocal
    app_main.SessionLocal = TestingSessionLocal
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    app_main.SessionLocal = original_session_local


def test_auth_items_and_exports(client: TestClient):
    # Unauthenticated access rejected
    assert client.get("/api/v1/items").status_code == 401

    # Login
    tok_resp = client.post("/api/v1/auth/token", json={"username": "admin", "password": "secret123"})
    assert tok_resp.status_code == 200
    token = tok_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Paginated items
    items_resp = client.get("/api/v1/items?min_price=10&max_price=100", headers=headers)
    assert items_resp.status_code == 200
    body = items_resp.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "Sample Item"

    # CSV export
    csv_resp = client.get("/api/v1/exports/items?format=csv", headers=headers)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "Sample Item" in csv_resp.text

    # API key auth
    key_resp = client.post("/api/v1/api-keys", json={"name": "ci"}, headers=headers)
    assert key_resp.status_code == 201
    raw_key = key_resp.json()["plaintext_key"]

    ov_resp = client.get("/api/v1/monitoring/overview", headers={"X-API-Key": raw_key})
    assert ov_resp.status_code == 200
    assert ov_resp.json()["completed_runs"] == 1
