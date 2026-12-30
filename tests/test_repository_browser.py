import json
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.config_loader import ConfigLoader
from app.evaluator import PolicyEvaluator
from app.main import app, repo
from scripts.generate_sample_catalog import generate


client = TestClient(app)

DEFAULT_REPOS = {
    "company_a": ["remote-npm-central", "remote-maven-central", "corporate-virtual-repo"],
    "company_b": ["remote-npm-central", "remote-pypi-org", "corporate-virtual-repo"],
    "company_c": ["remote-pypi-org", "remote-maven-central", "corporate-virtual-repo"],
}


def reset_state():
    loader = ConfigLoader()
    loader.update_company_mode("company_a", "block")
    loader.update_company_mode("company_b", "dry_run")
    loader.update_company_mode("company_c", "block")
    for company_id, repositories in DEFAULT_REPOS.items():
        loader.update_company_repositories(company_id, repositories)


import pytest


@pytest.fixture(autouse=True)
def restore_company_state():
    reset_state()
    yield
    reset_state()


def test_sample_catalog_is_deterministic_and_repository_scoped():
    samples = repo.get_sample_packages()
    assert generate() == json.loads(repo.sample_data_path.read_text(encoding="utf-8"))
    assert len(samples) == 600
    assert len(repo.get_all_packages()) == 7
    assert len(repo.get_all_packages(include_samples=True)) == 607

    for repository_id in ("remote-npm-central", "remote-pypi-org", "remote-maven-central"):
        records = repo.get_repository_packages(repository_id)
        assert len(records) == 150
        expected_type = repository_id.removeprefix("remote-").removesuffix("-central").replace("pypi-org", "pypi")
        assert {record.package_type for record in records} == {expected_type}

    virtual = repo.get_repository_packages("corporate-virtual-repo")
    assert len(virtual) == 150
    assert {record.package_type for record in virtual} == {"npm", "pypi", "maven"}
    assert all(record.source_package_id for record in virtual)
    assert samples == repo.get_sample_packages()


def test_repository_listing_filters_and_paginates_on_the_server():
    response = client.get(
        "/repositories/remote-npm-central/packages",
        params={
            "company_id": "company_a",
            "search": "sample-npm",
            "type": "npm",
            "page": 2,
            "page_size": 5,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 150
    assert data["page"] == 2
    assert data["page_size"] == 5
    assert len(data["items"]) == 5
    assert data["total_pages"] == 30
    assert all("sample-npm" in item["id"] and item["package_type"] == "npm" for item in data["items"])

    first = data["items"][0]
    filtered = client.get(
        "/repositories/remote-npm-central/packages",
        params={
            "company_id": "company_a",
            "license": first["license"],
            "release": first["release_type"],
            "page_size": 100,
        },
    )
    assert filtered.status_code == 200
    assert filtered.json()["items"]
    assert all(
        item["license"] == first["license"] and item["release_type"] == first["release_type"]
        for item in filtered.json()["items"]
    )

    # Expanded catalogs cannot bypass the per-company assignment boundary.
    assert client.get("/repositories/remote-npm-central/packages").status_code == 403
    assert client.get("/packages", params={"include_samples": True}).status_code == 403
    assert len(client.get("/packages").json()) == 7


def test_repository_assignment_is_independent_persistent_and_enforced():
    before = {c["company_id"]: c["remote_repositories"] for c in client.get("/companies").json()}
    response = client.post(
        "/api/repositories",
        json={"company_id": "company_a", "repositories": ["remote-pypi-org"]},
    )
    assert response.status_code == 200
    companies = {c["company_id"]: c for c in response.json()["companies"]}
    assert companies["company_a"]["remote_repositories"] == ["remote-pypi-org"]
    assert companies["company_b"]["remote_repositories"] == before["company_b"]
    assert companies["company_c"]["remote_repositories"] == before["company_c"]
    assert ConfigLoader().load_company_policy("company_a")["remote_repositories"] == ["remote-pypi-org"]

    denied_list = client.get(
        "/repositories/remote-npm-central/packages", params={"company_id": "company_a"}
    )
    assert denied_list.status_code == 403
    sample = repo.get_repository_packages("remote-npm-central")[0]
    payload = {
        "company_id": "company_a",
        "package_id": sample.id,
        "repository_id": "remote-npm-central",
    }
    denied_check = client.post("/evaluate", json=payload)
    assert denied_check.status_code == 403
    assert denied_check.json()["notification"]["kind"] == "blocked"
    denied_download = client.post("/download", json=payload)
    assert denied_download.status_code == 403
    assert "X-Aperture-Evaluation" not in denied_download.headers
    assert not denied_download.content.startswith(b"\x1f\x8b")
    # Company B still has npm access and is unaffected by A's change.
    assert client.get(
        "/repositories/remote-npm-central/packages", params={"company_id": "company_b"}
    ).status_code == 200


def test_sample_check_and_download_use_the_same_policy_result():
    evaluator = PolicyEvaluator()
    accepted = next(
        package
        for package in repo.get_repository_packages("remote-npm-central")
        if evaluator.evaluate(package, "company_a")["http_status"] == 200
    )
    payload = {
        "company_id": "company_a",
        "package_id": accepted.id,
        "repository_id": "remote-npm-central",
    }
    checked = client.post("/evaluate", json=payload)
    assert checked.status_code == 200
    assert checked.json()["decision"] == "ACCEPTED"
    assert all("rule" in step and "actual_value" in step for step in checked.json()["pipeline_steps"])
    assert not any("not entitled" in item for item in checked.json()["security_cons"])

    downloaded = client.post("/download", json=payload)
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"\x1f\x8b")
    assert downloaded.headers["X-Aperture-Evaluation"]

    blocked = next(
        package
        for package in repo.get_repository_packages("remote-npm-central")
        if evaluator.evaluate(package, "company_a")["http_status"] == 403
    )
    blocked_response = client.post(
        "/download",
        json={"company_id": "company_a", "package_id": blocked.id, "repository_id": "remote-npm-central"},
    )
    assert blocked_response.status_code == 403
    assert "X-Aperture-Evaluation" not in blocked_response.headers
    assert not blocked_response.content.startswith(b"\x1f\x8b")


def test_graphical_check_metadata_includes_age_and_stage_values():
    response = client.post(
        "/evaluate", json={"company_id": "company_b", "package_id": "pkg-003"}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["package_age_days"] == 2
    assert data["minimum_age_days"] == 7
    assert len(data["pipeline_steps"]) == 5
    for step in data["pipeline_steps"]:
        assert step["rule"]
        assert step["actual_value"]


def test_explicit_legacy_repository_context_reaches_evaluation_and_download():
    payload = {
        "company_id": "company_b",
        "package_id": "pkg-003",
        "repository_id": "remote-npm-central",
    }
    checked = client.post("/evaluate", json=payload)
    assert checked.status_code == 200
    assert checked.json()["repository_id"] == "remote-npm-central"
    assert "remote-npm-central" in checked.json()["pipeline_steps"][0]["actual_value"]

    downloaded = client.post("/download", json=payload)
    assert downloaded.status_code == 200
    telemetry = json.loads(unquote(downloaded.headers["X-Aperture-Evaluation"]))
    assert telemetry["repository_id"] == "remote-npm-central"
    assert telemetry["package_age_days"] == 2
