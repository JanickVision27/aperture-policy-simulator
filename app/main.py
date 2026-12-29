from fastapi import FastAPI, HTTPException, Response, status
from pydantic import BaseModel
from typing import List, Optional
from app.repository import PackageRepository
from app.models import PackageMetadata
from app.evaluator import PolicyEvaluator
from app.reporting import AuditReporter

app = FastAPI(
    title="Aperture Policy Simulator",
    description="JFrog Curation-inspired Policy-as-Code Local Simulator",
    version="2.0.0"
)

repo = PackageRepository()
evaluator = PolicyEvaluator()
reporter = AuditReporter()

class EvaluationRequest(BaseModel):
    company_id: str
    package_id: str
    evaluation_date: Optional[str] = "2026-04-15"

@app.get("/")
def health_check():
    return {
        "status": "healthy",
        "service": "aperture-policy-simulator",
        "version": "2.0.0"
    }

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

@app.post("/evaluate")
def evaluate_package(req: EvaluationRequest, response: Response):
    """
    Evaluate a package request against mandatory baselines and company policies.
    Returns HTTP 200 for ACCEPTED (including dry_run warnings), or HTTP 403 for REJECTED.
    """
    pkg = repo.get_package_by_id(req.package_id)
    if not pkg:
        raise HTTPException(
            status_code=404, 
            detail=f"Package '{req.package_id}' does not exist in the repository catalog."
        )

    try:
        result = evaluator.evaluate(pkg, req.company_id, req.evaluation_date)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Log to local audit trail
    reporter.log_evaluation(result)

    # Set appropriate HTTP status code
    response.status_code = result.get("http_status", 200)
    return result

@app.get("/reports/summary")
def get_summary():
    """Get statistics on accepted, warned, and rejected evaluations."""
    return reporter.get_audit_summary()
