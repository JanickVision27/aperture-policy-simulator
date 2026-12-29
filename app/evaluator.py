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

        # 3. If the mandatory baseline fails, reject immediately (even in dry_run)
        if mandatory_failed:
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
                "rule_details": {"mandatory_check": "FAILED"},
            }

        # 4. Resolve execution mode: dry_run vs block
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
                "rule_details": rule_details,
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
                "rule_details": rule_details,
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
                "rule_details": rule_details,
            }
