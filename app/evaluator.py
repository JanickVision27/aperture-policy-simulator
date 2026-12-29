from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple

from app.models import PackageMetadata, AuthenticationError
from app.config_loader import ConfigLoader

DEFAULT_EVALUATION_DATE = "2026-04-15"


class PolicyEvaluator:
    def __init__(self, config_loader: Optional[ConfigLoader] = None):
        self.config_loader = config_loader or ConfigLoader()

    def calculate_package_age_days(
        self, release_date_str: str, eval_date_str: str = DEFAULT_EVALUATION_DATE
    ) -> int:
        release_date = datetime.strptime(release_date_str, "%Y-%m-%d").date()
        eval_date = datetime.strptime(eval_date_str, "%Y-%m-%d").date()
        return (eval_date - release_date).days

    def _validate_secret_key(self, company_id: str, secret_key: Optional[str]) -> Dict[str, Any]:
        """Validate the division secret key against the company YAML config.

        Raises AuthenticationError (mapped to HTTP 401) when the key is missing,
        empty, or does not match the configured value.
        """
        company_policy = self.config_loader.load_company_policy(company_id)
        configured_key = company_policy.get("secret_key")

        if not secret_key:
            raise AuthenticationError(
                f"Authentication failed for '{company_id}': a division secret key is required."
            )
        if not configured_key:
            raise AuthenticationError(
                f"Authentication failed for '{company_id}': no secret key is configured for this division."
            )
        if secret_key != configured_key:
            raise AuthenticationError(
                f"Authentication failed for '{company_id}': the supplied secret key is invalid."
            )
        return company_policy

    def _compute_violations(
        self, package: PackageMetadata, company_policy: Dict[str, Any], eval_date_str: str
    ) -> Tuple[List[str], Dict[str, Any], bool]:
        """Compute all policy violations for a package under a company policy.

        Returns a tuple of (violations, rule_details, mandatory_failed). This is
        shared by `evaluate` (mode-resolved) and `classify_package` (heuristic).
        """
        mandatory_rules = self.config_loader.load_mandatory_rules()

        violations: List[str] = []
        rule_details: Dict[str, Any] = {}

        # 1. Package entitlement for the requested division
        allowed_packages = company_policy.get("allowed_packages", [])
        if allowed_packages and package.id not in allowed_packages:
            violations.append(
                f"Package entitlement violation: '{package.id}' is not in the allowed package "
                f"list for this division. Allowed: {allowed_packages}"
            )

        # 2. Mandatory baseline rules (blocking corrupt/unlicensed packages)
        for field in mandatory_rules.get("required_fields", []):
            val = getattr(package, field, None)
            if val is None or str(val).strip() == "":
                violations.append(f"Mandatory metadata field '{field}' is missing or empty.")

        if package.license in mandatory_rules.get("disallowed_licenses", []):
            violations.append(f"License '{package.license}' is globally disallowed.")

        mandatory_failed = any(
            "Mandatory" in v or "globally disallowed" in v for v in violations
        )

        # 3. Company-specific rules (only when mandatory baseline is clean)
        if not mandatory_failed:
            allowed_types = company_policy.get("allowed_release_types")
            if allowed_types and package.release_type not in allowed_types:
                violations.append(
                    f"Release type '{package.release_type}' is not allowed. Allowed: {allowed_types}"
                )

            allowed_licenses = company_policy.get("allowed_licenses")
            if allowed_licenses and package.license not in allowed_licenses:
                violations.append(
                    f"License '{package.license}' is not allowed. Allowed: {allowed_licenses}"
                )

            allowed_publishers = company_policy.get("allowed_publishers")
            if allowed_publishers and package.publisher not in allowed_publishers:
                violations.append(
                    f"Publisher '{package.publisher}' is not in the approved list."
                )

            # 4. 7-Day maturity cooling rule
            min_age = company_policy.get("min_age_days")
            if min_age is not None:
                age_days = self.calculate_package_age_days(package.release_date, eval_date_str)
                rule_details["package_age_days"] = age_days
                rule_details["min_required_age_days"] = min_age
                if age_days < min_age:
                    violations.append(
                        f"Immature package violation: package age ({age_days} days) is less than "
                        f"required minimum ({min_age} days)."
                    )

        return violations, rule_details, mandatory_failed

    # ------------------------------------------------------------------
    # Enrichment: pipeline telemetry, pros/cons, risk & impact assessment
    # ------------------------------------------------------------------
    def _decision_resolution_status(self, decision: str, has_violations: bool) -> str:
        if decision == "REJECTED":
            return "REJECTED"
        if has_violations:
            return "ACCEPTED_WITH_WARNING"
        return "ACCEPTED"

    def _decision_resolution_detail(self, decision: str, mode: str, has_violations: bool) -> str:
        if decision == "REJECTED":
            return "Violations detected and division is in block enforcement mode; artifact blocked."
        if has_violations:
            return "Violations detected but division is in dry_run observation mode; artifact released with warnings."
        return "All mandatory and division policies satisfied; artifact released."

    def _build_pros_cons(
        self,
        package: PackageMetadata,
        company_policy: Dict[str, Any],
        violations: List[str],
        mandatory_failed: bool,
        age_days: int,
        min_age: Optional[int],
    ) -> Tuple[List[str], List[str]]:
        pros: List[str] = []
        cons: List[str] = []

        # Mandatory baseline
        if not mandatory_failed:
            pros.append("Complete mandatory metadata schema (all required fields present)")
        else:
            for v in violations:
                if "Mandatory" in v or "globally disallowed" in v:
                    cons.append(v)

        # Entitlement
        allowed_packages = company_policy.get("allowed_packages", [])
        if allowed_packages:
            if package.id in allowed_packages:
                pros.append("Package is entitled for this division's curated catalog")
            else:
                cons.append("Package is not entitled for this division's curated catalog")

        # Publisher whitelist
        allowed_publishers = company_policy.get("allowed_publishers")
        if allowed_publishers is not None:
            if package.publisher in allowed_publishers:
                pros.append(f"Verified publisher '{package.publisher}'")
            else:
                cons.append(f"Untrusted publisher '{package.publisher}' not on approved list")

        # License whitelist
        allowed_licenses = company_policy.get("allowed_licenses")
        if allowed_licenses is not None:
            if package.license in allowed_licenses:
                pros.append(f"Permitted commercial license '{package.license}'")
            else:
                cons.append(f"Disallowed license '{package.license}' for this division")

        # Release type stability
        allowed_types = company_policy.get("allowed_release_types")
        if allowed_types is not None:
            if package.release_type in allowed_types:
                if package.release_type == "stable":
                    pros.append("Stable production release type")
                else:
                    pros.append(f"Permitted release type '{package.release_type}'")
            else:
                cons.append(f"Unstable release type '{package.release_type}' for this division")

        # 7-day maturity cooling rule
        if min_age is not None:
            if age_days >= min_age:
                pros.append(f"Package meets {min_age}-day maturity cooling period")
            else:
                cons.append(
                    f"Immature package: Released only {age_days} days ago (< {min_age} days cooling threshold)"
                )
                cons.append("High exposure to unvetted zero-day dependency confusion")

        return pros, cons

    def _risk_level(self, violations: List[str], mandatory_failed: bool) -> str:
        if mandatory_failed:
            return "Critical"
        has_policy_breach = any(
            "License" in v or "Publisher" in v or "Release type" in v for v in violations
        )
        if has_policy_breach:
            return "High"
        if any("Immature" in v for v in violations):
            return "Medium"
        return "Medium"

    def _build_risk_assessment(
        self,
        decision: str,
        mode: str,
        violations: List[str],
        mandatory_failed: bool,
        age_days: int,
        min_age: Optional[int],
    ) -> Dict[str, str]:
        if not violations:
            operational_impact = "Builds proceed normally; artifact ingested without restriction."
            risk = "Low"
            action = "Proceed with ingestion; no remediation required."
        elif mode == "dry_run":
            operational_impact = "Builds proceed under dry-run observation; enforcement is not yet active."
            risk = self._risk_level(violations, mandatory_failed)
            action = "Allowed for 30-day grace period. Action: Team has 28 days to update before active block cutover."
        else:
            operational_impact = "Builds are blocked; the package cannot be ingested under block enforcement."
            risk = self._risk_level(violations, mandatory_failed)
            action = "Ingestion blocked. Select an established version >= 7 days old and re-submit."

        return {
            "operational_impact": operational_impact,
            "security_risk_level": risk,
            "recommended_action": action,
        }

    def _build_enrichment(
        self,
        package: PackageMetadata,
        company_policy: Dict[str, Any],
        violations: List[str],
        mandatory_failed: bool,
        mode: str,
        decision: str,
        http_status: int,
        eval_date_str: str,
    ) -> Dict[str, Any]:
        age_days = self.calculate_package_age_days(package.release_date, eval_date_str)
        min_age = company_policy.get("min_age_days")
        has_violations = len(violations) > 0

        pipeline_steps = [
            {
                "step": "gateway_ingest",
                "label": "Upstream Gate",
                "status": "PASSED",
                "detail": "Artifact fetched from simulated upstream registry",
            },
            {
                "step": "authentication",
                "label": "API Key Auth",
                "status": "PASSED",
                "detail": "Division secret API key validated",
            },
            {
                "step": "mandatory_baseline",
                "label": "Mandatory Baseline",
                "status": "PASSED" if not mandatory_failed else "FAILED",
                "detail": "Global enterprise metadata completeness & unlicensed check",
            },
            {
                "step": "curation_policy",
                "label": "Curation 7-Day Rule",
                "status": "PASSED" if not has_violations else "VIOLATION",
                "detail": "7-day maturity rule, license category & release stability evaluation",
            },
            {
                "step": "decision_resolution",
                "label": "Mode Resolution",
                "status": self._decision_resolution_status(decision, has_violations),
                "detail": self._decision_resolution_detail(decision, mode, has_violations),
            },
            {
                "step": "artifact_delivery",
                "label": "Artifact Delivery",
                "status": "DELIVERED" if http_status == 200 else "BLOCKED",
                "detail": "Simulated .tar.gz payload streamed or blocked at gate",
            },
        ]

        security_pros, security_cons = self._build_pros_cons(
            package, company_policy, violations, mandatory_failed, age_days, min_age
        )
        risk_assessment = self._build_risk_assessment(
            decision, mode, violations, mandatory_failed, age_days, min_age
        )

        return {
            "pipeline_steps": pipeline_steps,
            "security_pros": security_pros,
            "security_cons": security_cons,
            "risk_and_impact_assessment": risk_assessment,
        }

    def classify_package(
        self,
        package: PackageMetadata,
        company_policy: Dict[str, Any],
        eval_date_str: str = DEFAULT_EVALUATION_DATE,
    ) -> Tuple[str, str]:
        """Return a (tag, status) heuristic for a package under a company policy.

        `tag` is a human-readable maturity label; `status` is 'pass' when the
        package has no violations and 'warn_or_block' otherwise.
        """
        violations, _rule_details, _mandatory_failed = self._compute_violations(
            package, company_policy, eval_date_str
        )
        status = "warn_or_block" if violations else "pass"

        age_days = self.calculate_package_age_days(package.release_date, eval_date_str)
        min_age = company_policy.get("min_age_days")

        if min_age is not None:
            if age_days < min_age:
                tag = f"Immature Package ({age_days}d old)"
            elif age_days == min_age:
                tag = f"{min_age}-Day Boundary ({age_days}d old)"
            else:
                tag = f"Mature & Stable ({age_days}d)"
        else:
            if age_days < 7:
                tag = f"Immature Package ({age_days}d old)"
            else:
                tag = f"Mature & Stable ({age_days}d)"

        return tag, status

    def evaluate(
        self,
        package: PackageMetadata,
        company_id: str,
        eval_date_str: str = DEFAULT_EVALUATION_DATE,
        secret_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        # 1. Validate the division secret key (401 if invalid/missing)
        company_policy = self._validate_secret_key(company_id, secret_key)

        # 2. Compute violations across mandatory baseline + company rules + maturity
        violations, rule_details, mandatory_failed = self._compute_violations(
            package, company_policy, eval_date_str
        )

        company_mode = company_policy.get("mode", "block")

        # 3. Resolve decision / mode / status
        if mandatory_failed:
            mode = "block"
            decision = "REJECTED"
            http_status = 403
            rejection_reasons = violations
            audit_warnings = []
            rule_details = {"mandatory_check": "FAILED"}
        elif not violations:
            mode = company_mode
            decision = "ACCEPTED"
            http_status = 200
            rejection_reasons = []
            audit_warnings = []
        elif company_mode == "dry_run":
            mode = "dry_run"
            decision = "ACCEPTED"
            http_status = 200
            rejection_reasons = []
            audit_warnings = violations
        else:
            mode = "block"
            decision = "REJECTED"
            http_status = 403
            rejection_reasons = violations
            audit_warnings = []

        result = {
            "company_id": company_id,
            "package_id": package.id,
            "package_name": package.name,
            "version": package.version,
            "mode": mode,
            "decision": decision,
            "http_status": http_status,
            "rejection_reasons": rejection_reasons,
            "audit_warnings": audit_warnings,
            "rule_details": rule_details,
        }

        # 4. Attach enriched telemetry (pipeline, pros/cons, risk assessment)
        result.update(
            self._build_enrichment(
                package,
                company_policy,
                violations,
                mandatory_failed,
                mode,
                decision,
                http_status,
                eval_date_str,
            )
        )
        return result
