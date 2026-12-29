import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.config_loader import ConfigLoader

client = TestClient(app)

KEY_A = "SEC-KEY-COMPANY-A"
KEY_B = "SEC-KEY-COMPANY-B"
KEY_C = "SEC-KEY-COMPANY-C"


@pytest.fixture(autouse=True)
def reset_company_modes():
    """Ensure deterministic enforcement modes before every API test."""
    loader = ConfigLoader()
    loader.update_company_mode("company_a", "block")
    loader.update_company_mode("company_b", "dry_run")
    loader.update_company_mode("company_c", "block")
    yield


# ---------------------------------------------------------------------------
# Dashboard / static
# ---------------------------------------------------------------------------
def test_dashboard_root():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "PROJECT APERTURE" in response.text


def test_dashboard_route():
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


# ---------------------------------------------------------------------------
# Catalog endpoints
# ---------------------------------------------------------------------------
def test_api_list_packages():
    response = client.get("/packages")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 7
    assert data[0]["id"] == "pkg-001"


def test_api_get_single_package():
    response = client.get("/packages/pkg-001")
    assert response.status_code == 200
    assert response.json()["id"] == "pkg-001"


def test_api_get_package_not_found():
    response = client.get("/packages/pkg-unknown")
    assert response.status_code == 404


def test_api_list_companies():
    response = client.get("/companies")
    assert response.status_code == 200
    companies = response.json()
    ids = {c["company_id"] for c in companies}
    assert ids == {"company_a", "company_b", "company_c"}
    assert len(companies[0]["allowed_packages"]) == 3


# ---------------------------------------------------------------------------
# POST /evaluate
# ---------------------------------------------------------------------------
def test_evaluate_returns_200_accepted():
    payload = {"company_id": "company_a", "package_id": "pkg-001", "secret_key": KEY_A}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["decision"] == "ACCEPTED"
    assert data["http_status"] == 200


def test_evaluate_returns_200_with_warnings():
    payload = {"company_id": "company_b", "package_id": "pkg-003", "secret_key": KEY_B}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["decision"] == "ACCEPTED"
    assert data["mode"] == "dry_run"
    assert len(data["audit_warnings"]) > 0


def test_evaluate_returns_403_rejected():
    payload = {"company_id": "company_a", "package_id": "pkg-004", "secret_key": KEY_A}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 403
    data = response.json()
    assert data["decision"] == "REJECTED"
    assert data["mode"] == "block"
    assert len(data["rejection_reasons"]) > 0


def test_evaluate_returns_401_unauthorized():
    payload = {"company_id": "company_a", "package_id": "pkg-001", "secret_key": "BAD-KEY"}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 401


def test_evaluate_returns_401_missing_key():
    payload = {"company_id": "company_a", "package_id": "pkg-001"}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# POST /api/mode
# ---------------------------------------------------------------------------
def test_mode_toggle_company_b_to_block():
    response = client.post("/api/mode", json={"company_id": "company_b", "mode": "block"})
    assert response.status_code == 200
    assert response.json()["mode"] == "block"


def test_mode_toggle_company_b_back_to_dry_run():
    client.post("/api/mode", json={"company_id": "company_b", "mode": "block"})
    response = client.post("/api/mode", json={"company_id": "company_b", "mode": "dry_run"})
    assert response.status_code == 200
    assert response.json()["mode"] == "dry_run"


def test_mode_toggle_invalid_mode():
    response = client.post("/api/mode", json={"company_id": "company_b", "mode": "bogus"})
    assert response.status_code == 400


def test_mode_toggle_unknown_company():
    response = client.post("/api/mode", json={"company_id": "company_z", "mode": "block"})
    assert response.status_code == 404


def test_mode_toggle_reflects_in_evaluation():
    """After toggling company_b to block, an immature package is rejected."""
    client.post("/api/mode", json={"company_id": "company_b", "mode": "block"})
    payload = {"company_id": "company_b", "package_id": "pkg-003", "secret_key": KEY_B}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 403
    assert response.json()["decision"] == "REJECTED"


# ---------------------------------------------------------------------------
# POST /download
# ---------------------------------------------------------------------------
def test_download_returns_targz_on_accept():
    payload = {"company_id": "company_a", "package_id": "pkg-001", "secret_key": KEY_A}
    response = client.post("/download", json=payload)
    assert response.status_code == 200
    assert "application/gzip" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    assert "enterprise-auth-core-2.4.0.tar.gz" in response.headers["content-disposition"]
    # gzip magic bytes
    assert response.content[:2] == b"\x1f\x8b"


def test_download_returns_targz_on_dry_run():
    payload = {"company_id": "company_b", "package_id": "pkg-003", "secret_key": KEY_B}
    response = client.post("/download", json=payload)
    assert response.status_code == 200
    assert "application/gzip" in response.headers["content-type"]
    assert response.content[:2] == b"\x1f\x8b"


def test_download_returns_403_on_block():
    payload = {"company_id": "company_a", "package_id": "pkg-004", "secret_key": KEY_A}
    response = client.post("/download", json=payload)
    assert response.status_code == 403
    data = response.json()
    assert data["decision"] == "REJECTED"
    assert "rejection_reasons" in data


def test_download_returns_401_on_bad_key():
    payload = {"company_id": "company_a", "package_id": "pkg-001", "secret_key": "BAD"}
    response = client.post("/download", json=payload)
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def test_reports_summary():
    response = client.get("/reports/summary")
    assert response.status_code == 200
    data = response.json()
    for key in ("total_evaluations", "accepted", "accepted_with_warnings", "rejected"):
        assert key in data
        assert isinstance(data[key], int)


def test_reports_audit():
    response = client.get("/reports/audit")
    assert response.status_code == 200
    data = response.json()
    assert "logs" in data
    assert isinstance(data["logs"], list)
