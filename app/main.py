import io
import json
import tarfile
from pathlib import Path
from urllib.parse import quote
from typing import List

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.repository import PackageRepository
from app.models import (
    EvaluationRequest,
    ModeUpdateRequest,
    PackageMetadata,
    RepositoryUpdateRequest,
)
from app.evaluator import PolicyEvaluator, DEFAULT_EVALUATION_DATE
from app.config_loader import ConfigLoader
from app.reporting import AuditReporter

app = FastAPI(
    title="Aperture Policy Simulator",
    description="JFrog Curation-inspired Policy-as-Code Local Simulator",
    version="3.0.0",
)

repo = PackageRepository()
evaluator = PolicyEvaluator()
reporter = AuditReporter()
config_loader = ConfigLoader()

# Directories for the dashboard and generated ingested artifacts.
STATIC_DIR = Path(__file__).resolve().parent / "static"
ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "ingested_artifacts"
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

# Serve the dashboard front-end from app/static (html=True enables directory index).
app.mount("/static", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")


@app.get("/")
@app.get("/dashboard")
@app.get("/admin")
def dashboard():
    """Serve the tabbed Project Aperture enterprise portal."""
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/packages", response_model=List[PackageMetadata])
def list_packages():
    """Retrieve all packages in the mock repository catalog."""
    return repo.get_all_packages()


@app.get("/packages/{package_id}", response_model=PackageMetadata)
def get_package(package_id: str):
    """Retrieve metadata for a specific package."""
    pkg = repo.get_package_by_id(package_id)
    if not pkg:
        raise HTTPException(status_code=404, detail=f"Package '{package_id}' not found.")
    return pkg


@app.get("/remote-repositories")
def list_remote_repositories():
    """Return the canonical Artifactory upstream remote repository catalog."""
    return config_loader.get_remote_repository_catalog()


@app.get("/companies")
def list_companies():
    """Return division metadata with rollout timeline, remote repository access,
    active security mode, and full curated package objects.

    Each company object includes its division label, active mode, policy label,
    connected gateway URL, rollout timeline, assigned remote repositories with
    endpoint status pills, and a `packages` array of full package objects
    annotated with a human-readable `tag`, `status`, and `age_days`.
    """
    eval_date = DEFAULT_EVALUATION_DATE
    companies = config_loader.list_companies()
    for company in companies:
        company_policy = config_loader.load_company_policy(company["company_id"])
        company_packages = []
        for package_id in company.get("allowed_packages", []):
            pkg = repo.get_package_by_id(package_id)
            if not pkg:
                continue
            tag, status = evaluator.classify_package(pkg, company_policy, eval_date)
            age_days = evaluator.calculate_package_age_days(pkg.release_date, eval_date)
            company_packages.append(
                {
                    "id": pkg.id,
                    "name": pkg.name,
                    "version": pkg.version,
                    "coordinates": f"{pkg.name}@{pkg.version}",
                    "release_date": pkg.release_date,
                    "release_type": pkg.release_type,
                    "license": pkg.license,
                    "publisher": pkg.publisher,
                    "repository_url": pkg.repository_url,
                    "age_days": age_days,
                    "tag": tag,
                    "status": status,
                }
            )
        company["packages"] = company_packages
    return companies


def _run_evaluation(company_id: str, package_id: str, evaluation_date: str) -> dict:
    """Resolve a package and run a policy evaluation under the division context."""
    pkg = repo.get_package_by_id(package_id)
    if not pkg:
        raise HTTPException(
            status_code=404,
            detail=f"Package '{package_id}' does not exist in the repository catalog.",
        )
    try:
        return evaluator.evaluate(pkg, company_id, evaluation_date or DEFAULT_EVALUATION_DATE)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/evaluate")
def evaluate_package(req: EvaluationRequest, response: Response):
    """Evaluate a package request against mandatory baselines and company policies.

    Returns HTTP 200 for ACCEPTED (including dry_run warnings) or HTTP 403 for
    REJECTED. Division identity is implicit via `company_id`; no secret key.
    """
    result = _run_evaluation(req.company_id, req.package_id, req.evaluation_date)
    reporter.log_evaluation(result)
    response.status_code = result.get("http_status", 200)
    return result


@app.post("/api/mode")
def update_mode(req: ModeUpdateRequest):
    """Dynamically toggle ANY company's enforcement mode between dry_run and block.

    Updates the company's YAML file atomically and returns the refreshed,
    fully-enriched company list so the dashboard can re-render all badges,
    timelines, and package catalogs in a single response.
    """
    try:
        updated_policy = config_loader.update_company_mode(req.company_id, req.mode)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "company_id": req.company_id,
        "mode": updated_policy.get("mode"),
        "message": f"Company '{req.company_id}' mode updated to '{req.mode}'.",
        "companies": list_companies(),
    }


@app.post("/api/repositories")
def update_repositories(req: RepositoryUpdateRequest):
    """Assign the upstream remote repositories a division is authorized to pull from.

    Updates the company's YAML file atomically and returns the refreshed company
    list with newly computed repository status pills.
    """
    try:
        updated_policy = config_loader.update_company_repositories(
            req.company_id, req.repositories
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "company_id": req.company_id,
        "remote_repositories": updated_policy.get("remote_repositories", []),
        "message": f"Remote repository access updated for '{req.company_id}'.",
        "companies": list_companies(),
    }


@app.get("/reports/summary")
def get_summary():
    """Get aggregate statistics on accepted, warned, and rejected evaluations."""
    return reporter.get_audit_summary()


@app.get("/reports/audit")
def get_audit(limit: int = 15):
    """Return the most recent audit log entries."""
    return {"logs": reporter.get_recent_logs(limit=limit)}


@app.post("/download")
def download_package(req: EvaluationRequest):
    """Run a policy evaluation and, when allowed (HTTP 200), generate a real
    .tar.gz artifact archive in ingested_artifacts/ and return it as a download.

    On 403 (rejected) an error JSON payload is returned and no artifact is
    produced; zero bytes are delivered.
    """
    pkg = repo.get_package_by_id(req.package_id)
    if not pkg:
        raise HTTPException(
            status_code=404,
            detail=f"Package '{req.package_id}' does not exist in the repository catalog.",
        )

    result = _run_evaluation(req.company_id, req.package_id, req.evaluation_date)
    reporter.log_evaluation(result)

    if result.get("http_status") == 403:
        return JSONResponse(
            status_code=403,
            content={
                "detail": "REJECTED: Package blocked by enterprise security policy.",
                **result,
            },
        )

    # HTTP 200 (ACCEPTED or dry_run with warnings) -> build a real .tar.gz archive.
    archive_path = ARTIFACTS_DIR / f"{pkg.name}-{pkg.version}.tar.gz"
    buffer = io.BytesIO()

    metadata = {
        "package_id": pkg.id,
        "name": pkg.name,
        "version": pkg.version,
        "release_date": pkg.release_date,
        "release_type": pkg.release_type,
        "license": pkg.license,
        "publisher": pkg.publisher,
        "repository_url": pkg.repository_url,
        "company_id": req.company_id,
        "evaluation_date": req.evaluation_date or DEFAULT_EVALUATION_DATE,
        "decision": result.get("decision"),
        "mode": result.get("mode"),
        "audit_warnings": result.get("audit_warnings", []),
    }

    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        meta_bytes = json.dumps(metadata, indent=2).encode("utf-8")
        tar_info = tarfile.TarInfo("metadata.json")
        tar_info.size = len(meta_bytes)
        tar.addfile(tar_info, io.BytesIO(meta_bytes))

        payload_text = (
            f"Simulated artifact payload for {pkg.name}-{pkg.version}.\n"
            f"Generated by Project Aperture Policy Automation Gateway.\n"
            f"Decision: {result.get('decision')} (mode: {result.get('mode')})\n"
        )
        payload_bytes = payload_text.encode("utf-8")
        payload_info = tarfile.TarInfo("artifact_payload.txt")
        payload_info.size = len(payload_bytes)
        tar.addfile(payload_info, io.BytesIO(payload_bytes))

    archive_path.write_bytes(buffer.getvalue())

    # Carry the evaluation telemetry alongside the binary stream so the portal
    # can animate the pipeline and display its banner from a single request.
    telemetry = {
        key: result.get(key)
        for key in (
            "company_id", "package_id", "package_name", "version", "mode",
            "decision", "http_status", "rejection_reasons", "audit_warnings",
            "pipeline_steps", "security_pros", "security_cons",
            "risk_and_impact", "notification",
        )
    }
    encoded_telemetry = quote(json.dumps(telemetry, separators=(",", ":")), safe="")

    return FileResponse(
        path=str(archive_path),
        media_type="application/gzip",
        filename=f"{pkg.name}-{pkg.version}.tar.gz",
        headers={"X-Aperture-Evaluation": encoded_telemetry},
    )
