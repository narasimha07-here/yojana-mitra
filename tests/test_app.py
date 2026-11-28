import json

import pytest
from fastapi.testclient import TestClient

from backend.config import ROOT
from backend.main import create_app
from backend.monitoring import recent_changes, review_change, save_observation

ALL_YES = {
    "adult": True,
    "woman": True,
    "no_lpg": True,
    "poor_household": True,
    "beneficiary_route": True,
}


@pytest.fixture
def client(tmp_path):
    app = create_app(f"sqlite:///{(tmp_path / 'catalogue.sqlite3').as_posix()}")
    with TestClient(app) as test_client:
        yield test_client


def test_catalogue_serves_official_scheme(client):
    seed = ROOT / "database" / "schemes.json"
    catalogue_count = len(json.loads(seed.read_text(encoding="utf-8")))
    assert client.get("/api/health").json() == {
        "status": "ok", "database": "sqlite", "schemes": catalogue_count,
    }
    homepage = client.get("/")
    assert homepage.status_code == 200
    assert 'id="phone"' in homepage.text and 'aria-describedby="instructions"' in homepage.text
    assert 'id="call-language"' not in homepage.text
    result = client.get("/api/schemes", params={"q": "ujjwala LPG"})
    results = {item["slug"]: item for item in result.json()}
    assert results["pmuy"]["official_url"] == "https://www.myscheme.gov.in/schemes/pmuy"
    assert client.get("/api/schemes/not-present").status_code == 404
    page = client.get("/api/schemes", params={"limit": 1, "offset": 1})
    assert page.headers["X-Total-Count"] == str(catalogue_count)
    assert len(page.json()) == 1
    assert page.json()[0]["slug"] != client.get("/api/schemes", params={"limit": 1}).json()[0]["slug"]


def test_catalogue_search_filters_by_government(client):
    state = client.get("/api/schemes", params={"scope": "telangana", "q": "housing", "limit": 100}).json()
    assert "indiramma-indlu" in {item["slug"] for item in state}
    assert all(item["coverage"] == "Telangana" for item in state)
    central = client.get("/api/schemes", params={"scope": "central", "q": "insurance", "limit": 100}).json()
    assert {"pmjjby", "pmsby"} <= {item["slug"] for item in central}
    assert all(item["level"] == "Central" for item in central)


def test_listing_without_screening_stays_unverified(client):
    response = client.post("/api/eligibility/check", json={"slug": "indiramma-indlu"})
    assert response.status_code == 200
    assert response.json()["status"] == "Needs verification"
    assert response.json()["conditions"] == []


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ({}, "Needs verification"),
        ({"adult": True}, "Potentially eligible"),
        ({"adult": False}, "Not eligible"),
        (ALL_YES, "Likely eligible"),
    ],
)
def test_eligibility(client, answers, expected):
    response = client.post("/api/eligibility/check", json={"slug": "pmuy", "answers": answers})
    assert response.status_code == 200
    assert response.json()["status"] == expected
    assert len(response.json()["conditions"]) == len(ALL_YES)


def test_answers_are_strict_booleans(client):
    response = client.post(
        "/api/eligibility/check", json={"slug": "pmuy", "answers": {"adult": "yes"}}
    )
    assert response.status_code == 422


def test_voice_validation_precedes_provider_call(client):
    response = client.post("/api/voice/transcribe?language=invalid", content=b"00")
    assert response.status_code == 422


def test_only_reviewed_updates_are_public(client):
    engine = client.app.state.database
    save_observation(engine, "pmuy", {"schemeContent": {"value": "old"}}, None)
    save_observation(engine, "pmuy", {"schemeContent": {"value": "updated"}}, None)
    assert client.get("/api/updates").json() == []

    [pending] = recent_changes(engine, "pending")
    review_change(engine, pending["id"], "confirmed", "The official listing changed.")
    [published] = client.get("/api/updates").json()
    assert published["slug"] == "pmuy"
    assert published["detected_at"]
    assert published["summary"] == "The official listing changed."
    assert published["official_url"] == "https://www.myscheme.gov.in/schemes/pmuy"
