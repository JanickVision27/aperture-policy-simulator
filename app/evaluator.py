from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple

from app.models import PackageMetadata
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
        # Generated repository-browser packages are entitled through their
        # assigned repository. The original curated allowlist remains unchanged
        # for the seven legacy packages and their existing results.
        if allowed_packages and package.id not in allowed_packages and not getattr(package, "sample", False):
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
    # Enrichment: 5-stage pipeline telemetry, pros/cons, risk & impact
    # ------------------------------------------------------------------
    def _days_remaining(self, company_policy: Dict[str, Any]) -> int:
        rollout = company_policy.get("rollout") or {}
        return max(int(rollout.get("total_days", 30)) - int(rollout.get("dry_run_day", 12)), 0)

    def _build_pipeline(
        self,
        package: PackageMetadata,
        violations: List[str],
        mandatory_failed: bool,
        mode: str,
        decision: str,
        http_status: int,
    ) -> List[Dict[str, str]]:
        """Return the 5-stage CI/CD & Curation pipeline telemetry."""
        has_violations = len(violations) > 0
        warning_mode = has_violations and mode == "dry_run"

        if mandatory_failed:
            curation_status = "SKIPPED"
            curation_detail = "Halted after mandatory baseline failure"
        elif not has_violations:
            curation_status = "PASSED"
            curation_detail = "All division curation and maturity rules satisfied"
        elif warning_mode:
            curation_status = "WARNING"
            curation_detail = "Violations observed under dry-run; logged for manager review"
        else:
            curation_status = "VIOLATION"
            curation_detail = "Division curation or maturity rule breached"

        if decision == "REJECTED":
            disposition_status = "BLOCKED"
            disposition_detail = (
                "Mandatory baseline enforcement triggered 403 Forbidden"
                if mandatory_failed
                else f"Block enforcement active: {len(violations)} violation(s) rejected"
            )
        elif warning_mode:
            disposition_status = "WARNING"
            disposition_detail = (
                "Dry-run observation mode: violations accepted with manager auto-alert"
            )
        else:
            disposition_status = "PASSED"
            disposition_detail = "Enterprise baselines and division policies satisfied"

        return [
            {
                "step": "upstream_gate",
                "label": "Upstream Gate",
                "status": "PASSED",
                "detail": (
                    f"Resolved {package.name}@{package.version} from the authorized "
                    "configured upstream repository"
                ),
            },
            {
                "step": "mandatory_baseline",
                "label": "Mandatory Baseline",
                "status": "FAILED" if mandatory_failed else "PASSED",
                "detail": (
                    "Global enterprise metadata completeness & disallowed-license check failed"
                    if mandatory_failed
                    else "Global enterprise metadata completeness & disallowed-license check passed"
                ),
            },
            {
                "step": "curation_policy",
                "label": "7-Day Curation Rule",
                "status": curation_status,
                "detail": curation_detail,
            },
            {
                "step": "mode_disposition",
                "label": "Mode Disposition",
                "status": disposition_status,
                "detail": disposition_detail,
            },
            {
                "step": "local_delivery",
                "label": "Local Delivery",
                "status": "DELIVERED" if http_status == 200 else "BLOCKED",
                "detail": (
                    "Simulated .tar.gz payload cleared for local artifact delivery"
                    if http_status == 200
                    else "Artifact download aborted; zero bytes delivered"
                ),
            },
        ]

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
            if getattr(package, "sample", False):
                pros.append("Package is entitled through its assigned repository")
            elif package.id in allowed_packages:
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
                pros.append(f"Approved commercial license '{package.license}'")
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
                    f"Immature package cooling violation: Released only {age_days} days ago "
                    f"(< {min_age} days required)"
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
        violations: List[str],
        mandatory_failed: bool,
        mode: str,
        company_policy: Dict[str, Any],
    ) -> Dict[str, str]:
        min_age = company_policy.get("min_age_days")
        days_remaining = self._days_remaining(company_policy)

        if not violations:
            operational_impact = "Builds proceed normally; artifact ingested without restriction."
            risk = "Low"
            action = "Proceed with ingestion; no remediation required."
        elif mode == "dry_run":
            operational_impact = "Builds proceed under dry-run observation; enforcement is not yet active."
            risk = self._risk_level(violations, mandatory_failed)
            action = (
                f"Permitted during the observation window. Remediate within {days_remaining} days "
                "before the weekend CR cutover to BLOCK mode."
            )
        else:
            operational_impact = "Builds are blocked; the package cannot be ingested under block enforcement."
            risk = self._risk_level(violations, mandatory_failed)
            target = (
                f"Select an established version >= {min_age} days old"
                if min_age is not None
                else "Select a compliant package version"
            )
            action = (
                f"Ingestion blocked (zero bytes downloaded). {target} or contact "
                "S&P Global Platform Security to request an exemption."
            )

        return {
            "operational_impact": operational_impact,
            "security_risk_level": risk,
            "recommended_action": action,
        }

    def _build_notification(
        self,
        package: PackageMetadata,
        company_policy: Dict[str, Any],
        violations: List[str],
        rule_details: Dict[str, Any],
        mode: str,
        http_status: int,
    ) -> Dict[str, Any]:
        """Build the exact post-evaluation feedback banner payload."""
        age_days = rule_details.get("package_age_days")
        min_age = company_policy.get("min_age_days")
        days_remaining = self._days_remaining(company_policy)
        immature_violation = any("Immature package violation" in v for v in violations)

        if http_status == 200 and violations:
            if immature_violation and age_days is not None and min_age is not None:
                title = (
                    f"⚠️ INGESTION PERMITTED UNDER DRY-RUN: Package is only {age_days} days old "
                    f"(< {min_age} days required). S&P Global Curation policy will switch to "
                    f"BLOCK in {days_remaining} days. An automated audit alert has been logged "
                    "for your platform manager."
                )
            else:
                title = (
                    "⚠️ INGESTION PERMITTED UNDER DRY-RUN: Policy violations were detected "
                    f"({'; '.join(violations)}). S&P Global Curation policy will switch to "
                    f"BLOCK in {days_remaining} days. An automated audit alert has been logged "
                    "for your platform manager."
                )
            return {
                "kind": "warning",
                "icon": "⚠️",
                "title": title,
                "detail": f"Division mode: {mode} · Artifact download permitted.",
                "manager_alerted": True,
            }

        if http_status == 403:
            if immature_violation and age_days is not None and min_age is not None:
                title = (
                    "🛑 INGESTION BLOCKED (403 Forbidden): Immature package cooling policy "
                    f"violation (Age: {age_days} days < {min_age} days required). Artifact "
                    "download aborted. Contact S&P Global Platform Security to request an "
                    f"exemption or select a package >= {min_age} days old."
                )
            else:
                title = (
                    "🛑 INGESTION BLOCKED (403 Forbidden): "
                    + " ".join(violations)
                    + " Artifact download aborted. Contact S&P Global Platform Security to "
                    "request an exemption."
                )
            return {
                "kind": "blocked",
                "icon": "🛑",
                "title": title,
                "detail": "Zero bytes downloaded.",
                "manager_alerted": False,
            }

        return {
            "kind": "approved",
            "icon": "✅",
            "title": "✅ INGESTION APPROVED (200 OK): Artifact satisfies all enterprise baselines and division policies.",
            "detail": f"{package.name}@{package.version} cleared all curation gates for {company_policy.get('division_label', company_policy.get('company_id', ''))}.",
            "manager_alerted": False,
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
        rule_details: Dict[str, Any],
    ) -> Dict[str, Any]:
        age_days = self.calculate_package_age_days(package.release_date, eval_date_str)
        min_age = company_policy.get("min_age_days")

        pipeline_steps = self._build_pipeline(
            package, violations, mandatory_failed, mode, decision, http_status
        )
        # Clickable stage details expose both the rule and the actual package
        # value without changing the established status/label schema.
        pipeline_rules = [
            "Repository assignment and package entitlement",
            "Required metadata and globally disallowed licenses",
            "Release type, license, publisher, and maturity rules",
            "Dry Run permits warnings; Block rejects violations",
            "Deliver an artifact only after a successful policy check",
        ]
        actual_values = [
            f"{getattr(package, 'repository_id', None) or 'legacy catalog'} · {package.name}@{package.version}",
            f"License: {package.license}; required metadata checked",
            (
                f"Age: {age_days} days; threshold: {min_age if min_age is not None else 7} days; "
                f"release: {package.release_type}; license: {package.license}; publisher: {package.publisher}"
            ),
            f"Mode: {mode}; decision: {decision}",
            f"HTTP {http_status}; {'artifact delivered' if http_status == 200 else 'zero bytes downloaded'}",
        ]
        for step, rule, actual_value in zip(pipeline_steps, pipeline_rules, actual_values):
            step["rule"] = rule
            step["actual_value"] = actual_value
        security_pros, security_cons = self._build_pros_cons(
            package, company_policy, violations, mandatory_failed, age_days, min_age
        )
        risk_assessment = self._build_risk_assessment(
            violations, mandatory_failed, mode, company_policy
        )
        notification = self._build_notification(
            package, company_policy, violations, rule_details, mode, http_status
        )

        return {
            "pipeline_steps": pipeline_steps,
            "security_pros": security_pros,
            "security_cons": security_cons,
            "risk_and_impact": risk_assessment,
            "risk_and_impact_assessment": risk_assessment,
            "notification": notification,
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
    ) -> Dict[str, Any]:
        """Evaluate a package under the company's implicit division context."""
        company_policy = self.config_loader.load_company_policy(company_id)

        violations, rule_details, mandatory_failed = self._compute_violations(
            package, company_policy, eval_date_str
        )

        company_mode = company_policy.get("mode", "block")
        age_days = self.calculate_package_age_days(package.release_date, eval_date_str)
        min_age = company_policy.get("min_age_days")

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
            "package_age_days": age_days,
            "minimum_age_days": min_age if min_age is not None else 7,
        }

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
                rule_details,
            )
        )
        return result
