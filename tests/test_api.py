import json
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from app.main import app, ARTIFACTS_DIR
from app.config_loader import ConfigLoader, VALID_REPOSITORY_IDS

client = TestClient(app)

EXPECTED_PIPELINE_LABELS = [
    "Upstream Gate",
    "Mandatory Baseline",
    "7-Day Curation Rule",
    "Mode Disposition",
    "Local Delivery",
]

DEFAULT_REPOS = {
    "company_a": ["remote-npm-central", "remote-maven-central", "corporate-virtual-repo"],
    "company_b": ["remote-npm-central", "remote-pypi-org", "corporate-virtual-repo"],
    "company_c": ["remote-pypi-org", "remote-maven-central", "corporate-virtual-repo"],
}


@pytest.fixture(autouse=True)
def reset_company_state():
    """Ensure deterministic enforcement modes and repository mappings per test."""
    loader = ConfigLoader()
    loader.update_company_mode("company_a", "block")
    loader.update_company_mode("company_b", "dry_run")
    loader.update_company_mode("company_c", "block")
    for company_id, repos in DEFAULT_REPOS.items():
        loader.update_company_repositories(company_id, repos)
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


def test_admin_route_and_four_tabs():
    response = client.get("/admin")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    for marker in (
        'data-tab="admin"', 'data-tab="company_a"',
        'data-tab="company_b"', 'data-tab="company_c"',
        "Admin &amp; Manager Portal", "Company A Portal",
        "Company B Portal", "Company C Portal",
    ):
        assert marker in response.text
    assert "secret_key" not in response.text.lower()
    assert "SEC-KEY-COMPANY" not in response.text
    assert "<input" not in response.text.lower()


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
    assert len(companies[0]["packages"]) == 3


def test_api_companies_enriched_timeline_repos_and_packages():
    companies = {c["company_id"]: c for c in client.get("/companies").json()}

    for company in companies.values():
        assert "secret_key" not in company
        assert company["policy_label"]
        assert company["gateway_url"].startswith("https://artifactory.spglobal.local/")
        assert "timeline" in company
        assert company["timeline"]["headline"]
        assert company["timeline"]["cutover"]
        assert company["timeline"]["countdown"]
        assert len(company["remote_repository_details"]) == 4
        assert all("endpoint" in r and "assigned" in r for r in company["remote_repository_details"])
        assert all("age_days" in p and "coordinates" in p for p in company["packages"])

    assert companies["company_b"]["mode"] == "dry_run"
    assert companies["company_b"]["timeline"]["headline"] == "Phase 1: Day 12 of 30 in Dry-Run Observation"
    assert companies["company_b"]["timeline"]["cutover"] == "Target Change Request (CR) Cutover: Next Weekend"
    assert companies["company_b"]["timeline"]["days_remaining"] == 18
    assert companies["company_b"]["timeline"]["countdown"] == "⏳ 18 Days Remaining"

    assert companies["company_a"]["mode"] == "block"
    assert companies["company_a"]["timeline"]["headline"] == "Phase 3: Production Enforced (Block Mode)"
    assert companies["company_a"]["timeline"]["countdown"] == "✅ Fully Compliant"
    assert companies["company_c"]["timeline"]["headline"] == "Phase 3: Production Enforced (Block Mode)"


def test_api_remote_repository_catalog():
    response = client.get("/remote-repositories")
    assert response.status_code == 200
    repos = response.json()
    assert [r["id"] for r in repos] == list(VALID_REPOSITORY_IDS)
    assert all(r["endpoint"].startswith("https://artifactory.spglobal.local/") for r in repos)


# ---------------------------------------------------------------------------
# POST /evaluate
# ---------------------------------------------------------------------------
def test_evaluate_returns_200_accepted():
    payload = {"company_id": "company_a", "package_id": "pkg-001"}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["decision"] == "ACCEPTED"
    assert data["http_status"] == 200
    assert data["notification"]["kind"] == "approved"
    assert [s["label"] for s in data["pipeline_steps"]] == EXPECTED_PIPELINE_LABELS


def test_evaluate_returns_200_with_warnings():
    payload = {"company_id": "company_b", "package_id": "pkg-003"}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["decision"] == "ACCEPTED"
    assert data["mode"] == "dry_run"
    assert len(data["audit_warnings"]) > 0
    assert data["notification"]["kind"] == "warning"
    assert "INGESTION PERMITTED UNDER DRY-RUN" in data["notification"]["title"]
    assert [s["status"] for s in data["pipeline_steps"]] == [
        "PASSED", "PASSED", "WARNING", "WARNING", "DELIVERED"
    ]
    assert isinstance(data["security_pros"], list) and data["security_pros"]
    assert isinstance(data["security_cons"], list) and data["security_cons"]
    assert "security_risk_level" in data["risk_and_impact"]
    assert "operational_impact" in data["risk_and_impact"]


def test_evaluate_returns_403_rejected():
    payload = {"company_id": "company_a", "package_id": "pkg-004"}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 403
    data = response.json()
    assert data["decision"] == "REJECTED"
    assert data["mode"] == "block"
    assert len(data["rejection_reasons"]) > 0
    assert data["notification"]["kind"] == "blocked"
    assert data["pipeline_steps"][-1]["status"] == "BLOCKED"


def test_evaluate_unknown_package_and_company():
    assert client.post("/evaluate", json={"company_id": "company_a", "package_id": "pkg-nope"}).status_code == 404
    assert client.post("/evaluate", json={"company_id": "company_z", "package_id": "pkg-001"}).status_code == 404


# ---------------------------------------------------------------------------
# POST /api/mode
# ---------------------------------------------------------------------------
def test_mode_toggle_company_b_to_block():
    response = client.post("/api/mode", json={"company_id": "company_b", "mode": "block"})
    assert response.status_code == 200
    assert response.json()["mode"] == "block"
    company_b = next(c for c in response.json()["companies"] if c["company_id"] == "company_b")
    assert company_b["timeline"]["headline"] == "Phase 3: Production Enforced (Block Mode)"


def test_mode_toggle_company_b_back_to_dry_run():
    client.post("/api/mode", json={"company_id": "company_b", "mode": "block"})
    response = client.post("/api/mode", json={"company_id": "company_b", "mode": "dry_run"})
    assert response.status_code == 200
    assert response.json()["mode"] == "dry_run"
    company_b = next(c for c in response.json()["companies"] if c["company_id"] == "company_b")
    assert "18 Days Remaining" in company_b["timeline"]["countdown"]


def test_mode_toggle_invalid_mode():
    response = client.post("/api/mode", json={"company_id": "company_b", "mode": "bogus"})
    assert response.status_code == 400


def test_mode_toggle_unknown_company():
    response = client.post("/api/mode", json={"company_id": "company_z", "mode": "block"})
    assert response.status_code == 404


def test_mode_toggle_reflects_in_evaluation():
    """After toggling company_b to block, an immature package is rejected."""
    client.post("/api/mode", json={"company_id": "company_b", "mode": "block"})
    payload = {"company_id": "company_b", "package_id": "pkg-003"}
    response = client.post("/evaluate", json=payload)
    assert response.status_code == 403
    assert response.json()["decision"] == "REJECTED"


# ---------------------------------------------------------------------------
# POST /api/repositories
# ---------------------------------------------------------------------------
def test_remote_repository_assignment_updates_yaml_and_response():
    response = client.post("/api/repositories", json={
        "company_id": "company_b",
        "repositories": ["remote-pypi-org", "corporate-virtual-repo"],
    })
    assert response.status_code == 200
    assert response.json()["remote_repositories"] == ["remote-pypi-org", "corporate-virtual-repo"]
    company_b = next(c for c in response.json()["companies"] if c["company_id"] == "company_b")
    assigned = {r["id"] for r in company_b["remote_repository_details"] if r["assigned"]}
    assert assigned == {"remote-pypi-org", "corporate-virtual-repo"}
    assert ConfigLoader().load_company_policy("company_b")["remote_repositories"] == [
        "remote-pypi-org", "corporate-virtual-repo"
    ]


def test_remote_repository_assignment_rejects_invalid_repo_and_company():
    assert client.post("/api/repositories", json={
        "company_id": "company_b", "repositories": ["remote-unknown"]
    }).status_code == 400
    assert client.post("/api/repositories", json={
        "company_id": "company_z", "repositories": ["remote-pypi-org"]
    }).status_code == 404


# ---------------------------------------------------------------------------
# POST /download
# ---------------------------------------------------------------------------
def test_download_returns_targz_on_accept():
    payload = {"company_id": "company_a", "package_id": "pkg-001"}
    response = client.post("/download", json=payload)
    assert response.status_code == 200
    assert "application/gzip" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    assert "enterprise-auth-core-2.4.0.tar.gz" in response.headers["content-disposition"]
    assert response.content[:2] == b"\x1f\x8b"
    assert (ARTIFACTS_DIR / "enterprise-auth-core-2.4.0.tar.gz").exists()
    telemetry = json.loads(unquote(response.headers["X-Aperture-Evaluation"]))
    assert telemetry["decision"] == "ACCEPTED"
    assert [s["label"] for s in telemetry["pipeline_steps"]] == EXPECTED_PIPELINE_LABELS
    assert telemetry["notification"]["kind"] == "approved"


def test_download_returns_targz_on_dry_run():
    payload = {"company_id": "company_b", "package_id": "pkg-003"}
    response = client.post("/download", json=payload)
    assert response.status_code == 200
    assert "application/gzip" in response.headers["content-type"]
    assert response.content[:2] == b"\x1f\x8b"
    telemetry = json.loads(unquote(response.headers["X-Aperture-Evaluation"]))
    assert telemetry["mode"] == "dry_run"
    assert telemetry["notification"]["kind"] == "warning"


def test_download_returns_403_on_block():
    payload = {"company_id": "company_a", "package_id": "pkg-004"}
    response = client.post("/download", json=payload)
    assert response.status_code == 403
    data = response.json()
    assert data["decision"] == "REJECTED"
    assert "rejection_reasons" in data
    assert "INGESTION BLOCKED (403 Forbidden)" in data["notification"]["title"]
    assert "X-Aperture-Evaluation" not in response.headers


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def test_reports_summary():
    response = client.get("/reports/summary")
    assert response.status_code == 200
    data = response.json()
    for key in ("total", "total_evaluations", "accepted", "warnings", "accepted_with_warnings", "rejected"):
        assert key in data
        assert isinstance(data[key], int)
    assert data["total"] == data["total_evaluations"]
    assert data["warnings"] == data["accepted_with_warnings"]


def test_reports_audit():
    client.post("/evaluate", json={"company_id": "company_b", "package_id": "pkg-003"})
    response = client.get("/reports/audit?limit=10")
    assert response.status_code == 200
    data = response.json()
    assert "logs" in data
    assert isinstance(data["logs"], list)
    assert data["logs"]
    latest = data["logs"][-1]
    for key in ("timestamp", "company", "package", "verdict", "warnings", "audit_warnings", "decision"):
        assert key in latest
    assert latest["verdict"] == "200 DRY-RUN WARNING"
    assert latest["company"] == "company_b"
