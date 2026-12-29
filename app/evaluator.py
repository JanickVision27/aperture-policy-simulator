from datetime import datetime
from typing import Dict, Any, List, Optional
from app.models import PackageMetadata
from app.config_loader import ConfigLoader

DEFAULT_EVALUATION_DATE = "2026-04-15"

class PolicyEvaluator:
    def __init__(self, config_loader: Optional[ConfigLoader] = None):
        self.config_loader = config_loader or ConfigLoader()

    def calculate_package_age_days(self, release_date_str: str, eval_date_str: str = DEFAULT_EVALUATION_DATE) -> int:
        release_date = datetime.strptime(release_date_str, "%Y-%m-%d").date()
        eval_date = datetime.strptime(eval_date_str, "%Y-%m-%d").date()
        return (eval_date - release_date).days

    def evaluate(self, package: PackageMetadata, company_id: str, eval_date_str: str = DEFAULT_EVALUATION_DATE) -> Dict[str, Any]:
        mandatory_rules = self.config_loader.load_mandatory_rules()
        company_policy = self.config_loader.load_company_policy(company_id)

        violations: List[str] = []
        rule_details: Dict[str, Any] = {}

        # 1. Evaluate Mandatory Baseline Rules
        for field in mandatory_rules.get("required_fields", []):
            val = getattr(package, field, None)
            if val is None or str(val).strip() == "":
                violations.append(f"Mandatory metadata field '{field}' is missing or empty.")

        if package.license in mandatory_rules.get("disallowed_licenses", []):
            violations.append(f"License '{package.license}' is globally disallowed.")

        # If mandatory rules fail, reject immediately
        if violations:
            return {
                "company_id": company_id,
                "package_id": package.id,
                "package_name": package.name,
                "version": package.version,
                "mode": "block",
                "decision": "REJECTED",
                "http_status": 403,
                "rejection_reasons": violations,
                "audit_warnings": [],
                "rule_details": {"mandatory_check": "FAILED"}
            }

        # 2. Evaluate Company Specific Rules
        allowed_types = company_policy.get("allowed_release_types")
        if allowed_types and package.release_type not in allowed_types:
            violations.append(f"Release type '{package.release_type}' is not allowed for {company_id}. Allowed: {allowed_types}")

        allowed_licenses = company_policy.get("allowed_licenses")
        if allowed_licenses and package.license not in allowed_licenses:
            violations.append(f"License '{package.license}' is not allowed for {company_id}. Allowed: {allowed_licenses}")

        allowed_publishers = company_policy.get("allowed_publishers")
        if allowed_publishers and package.publisher not in allowed_publishers:
            violations.append(f"Publisher '{package.publisher}' is not in approved list for {company_id}.")

        # 3. 7-Day Maturity Cooling Rule
        min_age = company_policy.get("min_age_days")
        if min_age is not None:
            age_days = self.calculate_package_age_days(package.release_date, eval_date_str)
            rule_details["package_age_days"] = age_days
            rule_details["min_required_age_days"] = min_age
            if age_days < min_age:
                violations.append(
                    f"Immature package violation: package age ({age_days} days) is less than required minimum ({min_age} days)."
                )

        # 4. Resolve Mode: dry_run vs block
        mode = company_policy.get("mode", "block")

        if not violations:
            return {
                "company_id": company_id,
                "package_id": package.id,
                "package_name": package.name,
                "version": package.version,
                "mode": mode,
                "decision": "ACCEPTED",
                "http_status": 200,
                "rejection_reasons": [],
                "audit_warnings": [],
                "rule_details": rule_details
            }

        if mode == "dry_run":
            return {
                "company_id": company_id,
                "package_id": package.id,
                "package_name": package.name,
                "version": package.version,
                "mode": "dry_run",
                "decision": "ACCEPTED",
                "http_status": 200,
                "rejection_reasons": [],
                "audit_warnings": violations,
                "rule_details": rule_details
            }
        else:
            return {
                "company_id": company_id,
                "package_id": package.id,
                "package_name": package.name,
                "version": package.version,
                "mode": "block",
                "decision": "REJECTED",
                "http_status": 403,
                "rejection_reasons": violations,
                "audit_warnings": [],
                "rule_details": rule_details
            }
