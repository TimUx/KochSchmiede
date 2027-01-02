"""Every /api/import endpoint requires a logged-in user."""
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import imports
from app.database import Base, get_db
from app.models import User
from app.schemas import ImageSearchItem, ImportResult
from app.services.auth import create_access_token

PNG = ("page.png", b"image bytes", "image/png")
PDF = ("page.pdf", b"pdf bytes", "application/pdf")

REQUESTS = {
    ("GET", "/api/import/url"): {"params": {"url": "https://example.com/recipe"}},
    ("POST", "/api/import/file"): {"files": {"file": PDF}},
    ("POST", "/api/import/files"): {"files": [("files", PNG), ("files", PDF)]},
    ("POST", "/api/import/camera"): {"files": {"file": PNG}},
    ("GET", "/api/import/search-images"): {"params": {"query": "Kuchen"}},
}

# Everything in the import module that fetches, parses or calls an AI.
WORKERS = {
    "scrape_url_with_text": lambda *a, **k: (ImportResult(title="Website"), "text"),
    "search_food_images": lambda *a, **k: [
        ImageSearchItem(url="https://example.com/a.jpg", thumb_url="https://example.com/t.jpg")
    ],
    "extract_pdf_text_and_image": lambda *a, **k: ("PDF text", None),
    "render_pdf_first_page": lambda *a, **k: None,
    "extract_image_text": lambda *a, **k: "Image text",
    "has_vision_ai": lambda *a, **k: False,
    "parse_with_ai": lambda *a, **k: ImportResult(title="AI"),
    "parse_image_with_ai": lambda *a, **k: None,
    "load_ext_ai_entries": lambda *a, **k: [],
}


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def record(name, result):
        def worker(*args, **kwargs):
            seen.append(name)
            return result(*args, **kwargs)

        return worker

    for name, result in WORKERS.items():
        monkeypatch.setattr(imports, name, record(name, result))
    return seen


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    with session() as db:
        for name, active in (("user", True), ("disabled", False)):
            db.add(
                User(
                    id=name,
                    username=name,
                    email=f"{name}@example.com",
                    hashed_password="x",
                    is_active=active,
                    is_admin=False,
                )
            )
        db.commit()

    def override_db():
        with session() as db:
            yield db

    app = FastAPI()
    app.include_router(imports.router, prefix="/api")
    app.dependency_overrides[get_db] = override_db
    yield TestClient(app)
    engine.dispose()


def _bearer(user_id, **kwargs):
    return {"Authorization": f"Bearer {create_access_token({'sub': user_id}, **kwargs)}"}


def test_all_import_endpoints_are_covered(client):
    """A new import endpoint has to be added to REQUESTS."""
    paths = client.app.openapi()["paths"]
    assert {(m.upper(), path) for path, item in paths.items() for m in item} == set(REQUESTS)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-a-token"},
        _bearer("user", expires_delta=timedelta(minutes=-1)),
        _bearer("deleted"),
        _bearer("disabled"),
    ],
    ids=["missing", "invalid", "expired", "deleted-user", "disabled-user"],
)
@pytest.mark.parametrize("endpoint", REQUESTS, ids=lambda e: e[1])
def test_import_without_valid_login_is_rejected(client, calls, endpoint, headers):
    response = client.request(*endpoint, headers=headers, **REQUESTS[endpoint])
    assert response.status_code == 401
    assert calls == []


@pytest.mark.parametrize("endpoint", REQUESTS, ids=lambda e: e[1])
def test_regular_user_can_import(client, calls, endpoint):
    response = client.request(*endpoint, headers=_bearer("user"), **REQUESTS[endpoint])
    assert response.status_code == 200, response.text
    assert calls
    if endpoint[1].endswith("search-images"):
        assert response.json()[0]["url"] == "https://example.com/a.jpg"
    else:
        assert response.json()["title"] == "AI"
