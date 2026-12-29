import io
import json
import tarfile
from pathlib import Path
from typing import List

from fastapi import FastAPI, HTTPException, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.repository import PackageRepository
from app.models import (
    AuthenticationError,
    EvaluationRequest,
    ModeUpdateRequest,
    PackageMetadata,
)
from app.evaluator import PolicyEvaluator
from app.config_loader import ConfigLoader, VALID_MODES
from app.reporting import AuditReporter

app = FastAPI(
    title="Aperture Policy Simulator",
    description="JFrog Curation-inspired Policy-as-Code Local Simulator",
    version="2.0.0",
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


def _auth_failed_pipeline() -> list:
    """Build pipeline telemetry for an authentication failure (HTTP 401)."""
    return [
        {
            "step": "gateway_ingest",
            "label": "Upstream Gate",
            "status": "PASSED",
            "detail": "Artifact fetched from simulated upstream registry",
        },
        {
            "step": "authentication",
            "label": "API Key Auth",
            "status": "FAILED",
            "detail": "Division secret API key missing or invalid",
        },
        {
            "step": "mandatory_baseline",
            "label": "Mandatory Baseline",
            "status": "SKIPPED",
            "detail": "Evaluation halted before baseline inspection",
        },
        {
            "step": "curation_policy",
            "label": "Curation 7-Day Rule",
            "status": "SKIPPED",
            "detail": "Evaluation halted before curation inspection",
        },
        {
            "step": "decision_resolution",
            "label": "Mode Resolution",
            "status": "UNAUTHORIZED",
            "detail": "Request rejected at the authentication gate",
        },
        {
            "step": "artifact_delivery",
            "label": "Artifact Delivery",
            "status": "BLOCKED",
            "detail": "No artifact streamed; request unauthorized",
        },
    ]


@app.get("/")
@app.get("/dashboard")
def dashboard():
    """Serve the split-screen Project Aperture dashboard."""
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


@app.get("/companies")
def list_companies():
    """Return division metadata with full curated package objects.

    Each company object includes its metadata, secret key, current mode,
    maturity threshold, the curated `allowed_packages` ids, and a `packages`
    array of full package objects annotated with a human-readable `tag` and a
    `status` of either 'pass' or 'warn_or_block'.
    """
    eval_date = "2026-04-15"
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
                    "release_date": pkg.release_date,
                    "release_type": pkg.release_type,
                    "license": pkg.license,
                    "publisher": pkg.publisher,
                    "age_days": age_days,
                    "tag": tag,
                    "status": status,
                }
            )
        company["packages"] = company_packages
    return companies


@app.post("/evaluate")
def evaluate_package(req: EvaluationRequest, response: Response):
    """
    Evaluate a package request against mandatory baselines and company policies.

    Returns HTTP 200 for ACCEPTED (including dry_run warnings), HTTP 401 for an
    invalid/missing secret key, or HTTP 403 for REJECTED.
    """
    pkg = repo.get_package_by_id(req.package_id)
    if not pkg:
        raise HTTPException(
            status_code=404,
            detail=f"Package '{req.package_id}' does not exist in the repository catalog.",
        )

    try:
        result = evaluator.evaluate(
            pkg, req.company_id, req.evaluation_date or "2026-04-15", secret_key=req.secret_key
        )
    except AuthenticationError as e:
        return JSONResponse(
            status_code=401,
            content={
                "detail": str(e),
                "company_id": req.company_id,
                "package_id": req.package_id,
                "decision": "UNAUTHORIZED",
                "http_status": 401,
                "pipeline_steps": _auth_failed_pipeline(),
                "security_pros": [],
                "security_cons": ["Request rejected at the authentication gate"],
                "risk_and_impact_assessment": {
                    "operational_impact": "Builds are blocked; the request was rejected before policy evaluation.",
                    "security_risk_level": "High",
                    "recommended_action": "Provide a valid division secret key and re-submit the ingestion request.",
                },
            },
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Log to the local audit trail.
    reporter.log_evaluation(result)

    # Set the appropriate HTTP status code.
    response.status_code = result.get("http_status", 200)
    return result


@app.post("/api/mode")
def update_mode(req: ModeUpdateRequest):
    """Dynamically toggle ANY company's enforcement mode between dry_run and block.

    Updates the company's YAML file atomically and returns the refreshed,
    fully-enriched company list so the dashboard can re-render all badges and
    package catalogs in a single response.
    """
    if req.mode not in VALID_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid mode '{req.mode}'. Allowed modes: {', '.join(VALID_MODES)}.",
        )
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
    """
    Run a policy evaluation and, when the package is allowed (HTTP 200),
    generate a real .tar.gz artifact archive and return it as a download.

    On 401 (unauthorized) or 403 (rejected) an error JSON payload is returned
    and no artifact is produced.
    """
    pkg = repo.get_package_by_id(req.package_id)
    if not pkg:
        raise HTTPException(
            status_code=404,
            detail=f"Package '{req.package_id}' does not exist in the repository catalog.",
        )

    try:
        result = evaluator.evaluate(
            pkg, req.company_id, req.evaluation_date or "2026-04-15", secret_key=req.secret_key
        )
    except AuthenticationError as e:
        return JSONResponse(
            status_code=401,
            content={
                "detail": str(e),
                "company_id": req.company_id,
                "package_id": req.package_id,
                "decision": "UNAUTHORIZED",
                "http_status": 401,
                "pipeline_steps": _auth_failed_pipeline(),
                "security_pros": [],
                "security_cons": ["Request rejected at the authentication gate"],
                "risk_and_impact_assessment": {
                    "operational_impact": "Builds are blocked; the request was rejected before policy evaluation.",
                    "security_risk_level": "High",
                    "recommended_action": "Provide a valid division secret key and re-submit the ingestion request.",
                },
            },
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))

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
        "evaluation_date": req.evaluation_date or "2026-04-15",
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

    return FileResponse(
        path=str(archive_path),
        media_type="application/gzip",
        filename=f"{pkg.name}-{pkg.version}.tar.gz",
    )
