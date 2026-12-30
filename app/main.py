import io
import json
import os
import tarfile
from pathlib import Path
from urllib.parse import quote
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.repository import PackageRepository, LEGACY_REPOSITORY_TYPES
from app.models import (
    EvaluationRequest,
    ModeUpdateRequest,
    PackageMetadata,
    RepositoryUpdateRequest,
)
from app.evaluator import PolicyEvaluator, DEFAULT_EVALUATION_DATE
from app.config_loader import ConfigLoader, RUNTIME_COMPANY_OVERRIDES
from app.reporting import AuditReporter, RUNTIME_AUDIT_LOGS

# Resolve every runtime resource from the project root, not the process cwd.
BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "app" / "static"
ARTIFACTS_DIR = BASE_DIR / "ingested_artifacts"

app = FastAPI(
    title="Aperture Policy Simulator",
    description="Policy-as-Code artifact repository Local Simulator",
    version="3.1.0",
)

config_loader = ConfigLoader(config_dir=CONFIG_DIR)
repo = PackageRepository(
    data_path=DATA_DIR / "packages.json",
    sample_data_path=DATA_DIR / "sample_packages.json",
)
evaluator = PolicyEvaluator(config_loader=config_loader)
reporter = AuditReporter(reports_dir=BASE_DIR / "reports")

# Public aliases for the process-local serverless fallback stores.  The
# loaders/reporters use these same objects, so all app instances stay in sync.

# Serve the dashboard front-end from app/static (html=True enables directory index).
app.mount("/static", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

PIPELINE_LABELS = [
    "Upstream Gate",
    "Mandatory Baseline",
    "7-Day Curation Rule",
    "Mode Disposition",
    "Local Delivery",
]


def load_company_yaml(company_id: str) -> dict:
    """Load a company policy, preferring its in-memory serverless override."""
    try:
        return config_loader.load_company_policy(company_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


def save_company_yaml(company_id: str, data: dict) -> dict:
    """Save a policy locally when possible and always retain its runtime copy."""
    try:
        return config_loader.save_company_policy(company_id, data)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


def record_audit_entry(entry: dict) -> None:
    """Record audit telemetry without requiring a writable reports directory."""
    reporter.record_audit_entry(entry)


def _company_policy(company_id: str) -> Dict[str, Any]:
    return load_company_yaml(company_id)


def _repository_definition(repository_id: str) -> Dict[str, Any]:
    for definition in config_loader.get_remote_repository_catalog():
        if definition["id"] == repository_id:
            return definition
    raise HTTPException(status_code=404, detail=f"Repository '{repository_id}' not found.")


def _access_denied_result(
    company_id: str,
    repository_id: str,
    pkg: Optional[PackageMetadata],
    policy: Dict[str, Any],
) -> Dict[str, Any]:
    """Build a structured 403 result without evaluating or delivering an artifact."""
    reason = (
        f"Repository '{repository_id}' is not assigned to company '{company_id}'. "
        "Ask an admin to assign it before listing, checking, or downloading packages."
    )
    rules = [
        "Repository assignment and package entitlement",
        "Required metadata and globally disallowed licenses",
        "Release, license, publisher, and maturity rules",
        "Dry Run permits warnings; Block rejects violations",
        "Deliver an artifact only after a successful policy check",
    ]
    steps = []
    for index, label in enumerate(PIPELINE_LABELS):
        steps.append(
            {
                "step": ["upstream_gate", "mandatory_baseline", "curation_policy", "mode_disposition", "local_delivery"][index],
                "label": label,
                "status": "BLOCKED" if index == 0 else "SKIPPED",
                "rule": rules[index],
                "actual_value": repository_id if index == 0 else "Not evaluated",
                "detail": reason if index == 0 else "Not run because repository access was denied.",
            }
        )
    risk = {
        "operational_impact": "No artifact was delivered because repository access was denied.",
        "security_risk_level": "High",
        "recommended_action": f"Ask an admin to assign '{repository_id}' to '{company_id}'.",
    }
    return {
        "company_id": company_id,
        "package_id": pkg.id if pkg else None,
        "package_name": pkg.name if pkg else "",
        "version": pkg.version if pkg else "",
        "repository_id": repository_id,
        "mode": policy.get("mode", "block"),
        "decision": "REJECTED",
        "http_status": 403,
        "rejection_reasons": [reason],
        "audit_warnings": [],
        "rule_details": {"repository_access": "DENIED", "repository_id": repository_id},
        "pipeline_steps": steps,
        "security_pros": [],
        "security_cons": [reason],
        "risk_and_impact": risk,
        "risk_and_impact_assessment": risk,
        "notification": {
            "kind": "blocked",
            "title": f"INGESTION BLOCKED (403 Forbidden): {reason}",
            "detail": "Zero bytes downloaded.",
            "manager_alerted": False,
        },
    }


def _package_belongs_to_repository(
    pkg: PackageMetadata,
    repository_id: str,
    policy: Dict[str, Any],
) -> bool:
    if getattr(pkg, "sample", False):
        return pkg.repository_id == repository_id
    allowed = policy.get("allowed_packages", [])
    if pkg.id not in allowed:
        return False
    if repository_id == "corporate-virtual-repo":
        return True
    return LEGACY_REPOSITORY_TYPES.get(pkg.id) == repository_id


def _with_repository_context(
    pkg: PackageMetadata,
    repository_id: str,
) -> PackageMetadata:
    values = pkg.model_dump()
    values["repository_id"] = repository_id
    values["package_type"] = values.get("package_type") or {
        "remote-npm-central": "npm",
        "remote-pypi-org": "pypi",
        "remote-maven-central": "maven",
    }.get(LEGACY_REPOSITORY_TYPES.get(pkg.id, ""), "virtual")
    if repository_id == "corporate-virtual-repo" and not values.get("source_repository_id"):
        values["source_repository_id"] = LEGACY_REPOSITORY_TYPES.get(pkg.id)
    return PackageMetadata(**values)


def _repository_records(repository_id: str, company_id: Optional[str] = None) -> List[PackageMetadata]:
    """Return legacy curated records plus generated records for one repository."""
    _repository_definition(repository_id)
    records: List[PackageMetadata] = []
    if company_id:
        policy = _company_policy(company_id)
        if repository_id not in (policy.get("remote_repositories") or []):
            raise HTTPException(
                status_code=403,
                detail=f"Repository '{repository_id}' is not assigned to company '{company_id}'.",
            )
        for package_id in policy.get("allowed_packages", []):
            pkg = repo.get_package_by_id(package_id)
            if not pkg or getattr(pkg, "sample", False):
                continue
            if repository_id == "corporate-virtual-repo" or LEGACY_REPOSITORY_TYPES.get(package_id) == repository_id:
                records.append(_with_repository_context(pkg, repository_id))
    records.extend(repo.get_repository_packages(repository_id))
    return records


def _query_int(request: Request, names: List[str], default: int, minimum: int, maximum: int) -> int:
    raw = next((request.query_params.get(name) for name in names if request.query_params.get(name) is not None), None)
    try:
        value = int(raw) if raw is not None else default
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))


def _package_dict(pkg: PackageMetadata, policy: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Add browser-friendly age, coordinates, and policy classification."""
    data = pkg.model_dump()
    data["coordinates"] = f"{pkg.name}@{pkg.version}"
    data["age_days"] = evaluator.calculate_package_age_days(
        pkg.release_date, DEFAULT_EVALUATION_DATE
    )
    if policy is not None:
        tag, status = evaluator.classify_package(pkg, policy, DEFAULT_EVALUATION_DATE)
        data["tag"] = tag
        data["status"] = status
    return data


def _repository_listing(request: Request, repository_id: str, company_id: Optional[str] = None) -> Dict[str, Any]:
    if not company_id:
        raise HTTPException(
            status_code=403,
            detail="company_id is required to enforce repository assignment.",
        )
    records = _repository_records(repository_id, company_id)
    params = request.query_params
    search = (params.get("search") or params.get("q") or "").strip().lower()
    package_type = (params.get("type") or params.get("package_type") or "").strip().lower()
    license_filter = (params.get("license") or "").strip().lower()
    release_filter = (params.get("release") or params.get("release_type") or "").strip().lower()

    def matches(pkg: PackageMetadata) -> bool:
        haystack = " ".join(
            str(value or "")
            for value in (
                pkg.id, pkg.name, pkg.version, pkg.publisher, pkg.license,
                pkg.release_type, pkg.repository_url, f"{pkg.name}@{pkg.version}",
                pkg.coordinates if hasattr(pkg, "coordinates") else "",
            )
        ).lower()
        if search and search not in haystack:
            return False
        actual_type = (pkg.package_type or "").lower()
        if package_type:
            aliases = {"python": "pypi", "node": "npm", "java": "maven"}
            if actual_type != aliases.get(package_type, package_type):
                return False
        if license_filter and pkg.license.lower() != license_filter:
            return False
        if release_filter and pkg.release_type.lower() != release_filter:
            return False
        return True

    filtered = [pkg for pkg in records if matches(pkg)]
    page = _query_int(request, ["page"], 1, 1, 1000000)
    page_size = _query_int(request, ["page_size", "per_page"], 24, 1, 100)
    total = len(filtered)
    start = (page - 1) * page_size
    policy = _company_policy(company_id) if company_id else None
    items = [_package_dict(pkg, policy) for pkg in filtered[start:start + page_size]]
    return {
        "repository": _repository_definition(repository_id),
        "company_id": company_id,
        "items": items,
        "packages": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
        "filters": {
            "search": search,
            "type": package_type,
            "license": license_filter,
            "release": release_filter,
        },
    }


# ---------------------------------------------------------------------------
# Dashboard and legacy catalog compatibility
# ---------------------------------------------------------------------------
@app.get("/")
@app.get("/dashboard")
@app.get("/admin")
def dashboard():
    """Serve the tabbed Project Aperture enterprise portal."""
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/packages", response_model=List[PackageMetadata])
def list_packages(
    request: Request,
    include_samples: bool = False,
    company_id: Optional[str] = None,
    repository_id: Optional[str] = None,
):
    """List the legacy catalog, or a repository-scoped catalog when requested.

    The no-argument response remains the original seven packages. New browser
    clients use the paginated repository endpoint below.
    """
    if repository_id:
        if not company_id:
            raise HTTPException(
                status_code=403,
                detail="company_id is required to enforce repository assignment.",
            )
        return _repository_records(repository_id, company_id)
    if company_id:
        policy = _company_policy(company_id)
        combined: List[PackageMetadata] = []
        seen = set()
        for assigned_id in policy.get("remote_repositories", []):
            for pkg in _repository_records(assigned_id, company_id):
                if pkg.id not in seen:
                    combined.append(pkg)
                    seen.add(pkg.id)
        return combined
    if include_samples:
        if not company_id:
            raise HTTPException(
                status_code=403,
                detail="company_id is required for an assignment-scoped expanded catalog.",
            )
        return repo.get_all_packages(include_samples=True)
    return repo.get_all_packages()


@app.get("/packages/{package_id}", response_model=PackageMetadata)
def get_package(
    package_id: str,
    company_id: Optional[str] = None,
    repository_id: Optional[str] = None,
):
    """Retrieve metadata, optionally enforcing repository context."""
    pkg = repo.get_package_by_id(package_id)
    if not pkg:
        raise HTTPException(status_code=404, detail=f"Package '{package_id}' not found.")
    if company_id or repository_id:
        if not company_id or not repository_id:
            raise HTTPException(status_code=400, detail="company_id and repository_id must be supplied together.")
        _repository_definition(repository_id)
        policy = _company_policy(company_id)
        if repository_id not in (policy.get("remote_repositories") or []):
            raise HTTPException(status_code=403, detail=f"Repository '{repository_id}' is not assigned to company '{company_id}'.")
        if not _package_belongs_to_repository(pkg, repository_id, policy):
            raise HTTPException(status_code=403, detail=f"Package '{package_id}' is not available in repository '{repository_id}'.")
        return _with_repository_context(pkg, repository_id) if not getattr(pkg, "sample", False) else pkg
    return pkg


@app.get("/repositories/{repository_id}/packages")
@app.get("/companies/{company_id}/repositories/{repository_id}/packages")
def repository_packages(request: Request, repository_id: str, company_id: Optional[str] = None):
    """Server-side filtered and paginated repository browser listing."""
    return _repository_listing(request, repository_id, company_id)


@app.get("/companies/{company_id}/repositories")
def company_repositories(company_id: str):
    """Return only the repositories currently assigned to one company."""
    policy = _company_policy(company_id)
    assigned = policy.get("remote_repositories") or []
    return [dict(definition, assigned=True) for definition in config_loader.get_remote_repository_catalog() if definition["id"] in assigned]


# ---------------------------------------------------------------------------
# Existing company and repository administration APIs
# ---------------------------------------------------------------------------
@app.get("/remote-repositories")
def list_remote_repositories():
    """Return the canonical upstream remote repository catalog."""
    return config_loader.get_remote_repository_catalog()


@app.get("/companies")
def list_companies():
    """Return division metadata with rollout, repository access, and legacy packages."""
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


@app.post("/api/mode")
def update_mode(req: ModeUpdateRequest):
    """Dynamically toggle a company's enforcement mode atomically."""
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
    """Atomically assign the upstream repositories a division may use."""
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


# ---------------------------------------------------------------------------
# Policy evaluation and artifact delivery
# ---------------------------------------------------------------------------
def _run_evaluation(
    company_id: str,
    package_id: str,
    evaluation_date: str,
    repository_id: Optional[str] = None,
) -> dict:
    """Resolve a package and enforce repository context before policy evaluation."""
    pkg = repo.get_package_by_id(package_id)
    if not pkg:
        raise HTTPException(
            status_code=404,
            detail=f"Package '{package_id}' does not exist in the repository catalog.",
        )
    policy = _company_policy(company_id)
    if repository_id is None and getattr(pkg, "sample", False):
        repository_id = pkg.repository_id
    if repository_id:
        _repository_definition(repository_id)
        if repository_id not in (policy.get("remote_repositories") or []):
            return _access_denied_result(company_id, repository_id, pkg, policy)
        if not _package_belongs_to_repository(pkg, repository_id, policy):
            raise HTTPException(
                status_code=403,
                detail=f"Package '{package_id}' is not available in repository '{repository_id}'.",
            )
        if not getattr(pkg, "sample", False):
            # Keep legacy no-context requests unchanged, but make an explicit
            # browser repository visible to the evaluator and its telemetry.
            pkg = _with_repository_context(pkg, repository_id)
    try:
        result = evaluator.evaluate(pkg, company_id, evaluation_date or DEFAULT_EVALUATION_DATE)
        repository_context = repository_id or getattr(pkg, "repository_id", None)
        if repository_context:
            result["repository_id"] = repository_context
        return result
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/evaluate")
def evaluate_package(req: EvaluationRequest, response: Response):
    """Evaluate without downloading, returning 200 or a structured 403."""
    result = _run_evaluation(req.company_id, req.package_id, req.evaluation_date, req.repository_id)
    reporter.log_evaluation(result)
    response.status_code = result.get("http_status", 200)
    return result


@app.get("/reports/summary")
def get_summary():
    """Get aggregate statistics on accepted, warned, and rejected evaluations."""
    return reporter.get_audit_summary()


@app.get("/reports/audit")
def get_audit(limit: int = 15):
    """Get recent audit log entries."""
    return {"logs": reporter.get_recent_logs(limit=limit)}


@app.post("/download")
def download_package(req: EvaluationRequest):
    """Run the same policy check and deliver a real archive only when allowed."""
    pkg = repo.get_package_by_id(req.package_id)
    if not pkg:
        raise HTTPException(
            status_code=404,
            detail=f"Package '{req.package_id}' does not exist in the repository catalog.",
        )

    result = _run_evaluation(req.company_id, req.package_id, req.evaluation_date, req.repository_id)
    reporter.log_evaluation(result)

    if result.get("http_status") == 403:
        return JSONResponse(
            status_code=403,
            content={
                "detail": "REJECTED: Package blocked by enterprise security policy or repository access.",
                **result,
            },
        )

    # HTTP 200 (ACCEPTED or dry_run with warnings) -> build a real .tar.gz
    # archive entirely in memory.  No temporary file is needed to stream it.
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
        "repository_id": req.repository_id or pkg.repository_id,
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

    archive_bytes = buffer.getvalue()
    if not (os.getenv("VERCEL") or os.getenv("VERCEL_ENV")):
        # Keep the local demo's artifact directory behavior for existing users.
        # On Vercel this write is skipped; elsewhere it is best-effort and can
        # never prevent the in-memory response from being delivered.
        archive_path = ARTIFACTS_DIR / f"{pkg.name}-{pkg.version}.tar.gz"
        try:
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            archive_path.write_bytes(archive_bytes)
        except OSError:
            pass

    telemetry = {
        key: result.get(key)
        for key in (
            "company_id", "package_id", "package_name", "version", "mode",
            "decision", "http_status", "rejection_reasons", "audit_warnings",
            "pipeline_steps", "security_pros", "security_cons",
            "risk_and_impact", "notification", "rule_details",
            "package_age_days", "minimum_age_days", "repository_id",
        )
    }
    encoded_telemetry = quote(json.dumps(telemetry, separators=(",", ":")), safe="")
    filename = f"{pkg.name}-{pkg.version}.tar.gz"
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Aperture-Evaluation": encoded_telemetry,
        },
    )
