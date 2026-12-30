import os
import tempfile
from pathlib import Path
from typing import Dict, Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

VALID_MODES = ("dry_run", "block")

# Canonical Artifactory upstream remote repositories available for division mapping.
REMOTE_REPOSITORIES = [
    {
        "id": "remote-npm-central",
        "name": "remote-npm-central",
        "ecosystem": "Node.js ecosystem",
        "type": "remote",
        "endpoint": "https://artifactory.spglobal.local/artifactory/remote-npm-central",
    },
    {
        "id": "remote-pypi-org",
        "name": "remote-pypi-org",
        "ecosystem": "Python ecosystem",
        "type": "remote",
        "endpoint": "https://artifactory.spglobal.local/artifactory/remote-pypi-org",
    },
    {
        "id": "remote-maven-central",
        "name": "remote-maven-central",
        "ecosystem": "Java artifacts",
        "type": "remote",
        "endpoint": "https://artifactory.spglobal.local/artifactory/remote-maven-central",
    },
    {
        "id": "corporate-virtual-repo",
        "name": "corporate-virtual-repo",
        "ecosystem": "Consolidated S&P Global gateway",
        "type": "virtual",
        "endpoint": "https://artifactory.spglobal.local/artifactory/corporate-virtual-repo",
    },
]

VALID_REPOSITORY_IDS = tuple(repo["id"] for repo in REMOTE_REPOSITORIES)


class ConfigLoader:
    def __init__(self, config_dir: Path = CONFIG_DIR):
        self.config_dir = config_dir

    def load_mandatory_rules(self) -> Dict[str, Any]:
        mandatory_path = self.config_dir / "mandatory.yaml"
        if not mandatory_path.exists():
            raise FileNotFoundError("Mandatory policy configuration 'mandatory.yaml' is missing.")
        with open(mandatory_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)

    def load_company_policy(self, company_id: str) -> Dict[str, Any]:
        company_path = self.config_dir / "companies" / f"{company_id}.yaml"
        if not company_path.exists():
            raise FileNotFoundError(f"Policy configuration for company '{company_id}' not found.")
        with open(company_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def get_remote_repository_catalog(self) -> list:
        """Return the canonical upstream remote repository definitions."""
        return [dict(repo) for repo in REMOTE_REPOSITORIES]

    def build_timeline(self, policy: Dict[str, Any]) -> Dict[str, Any]:
        """Compute rollout phase and countdown details from the live mode."""
        rollout = policy.get("rollout") or {}
        dry_run_day = int(rollout.get("dry_run_day", 12))
        total_days = int(rollout.get("total_days", 30))
        days_remaining = max(total_days - dry_run_day, 0)
        cutover_target = rollout.get("cutover_target", "Next Weekend")

        if policy.get("mode") == "dry_run":
            phase = "Phase 1"
            headline = f"Phase 1: Day {dry_run_day} of {total_days} in Dry-Run Observation"
            cutover = f"Target Change Request (CR) Cutover: {cutover_target}"
            countdown = f"⏳ {days_remaining} Days Remaining"
            status = "Observation"
        else:
            phase = "Phase 3"
            headline = "Phase 3: Production Enforced (Block Mode)"
            cutover = "Status: Fully Compliant"
            countdown = "✅ Fully Compliant"
            status = "Enforced"

        return {
            "phase": phase,
            "headline": headline,
            "cutover": cutover,
            "days_remaining": days_remaining if policy.get("mode") == "dry_run" else 0,
            "countdown": countdown,
            "dry_run_day": dry_run_day,
            "total_days": total_days,
            "cutover_target": cutover_target,
            "status": status,
        }

    def list_companies(self) -> list:
        """Return metadata for every configured company.

        Includes the active enforcement mode, rollout timeline, assigned
        Artifactory remote repositories, gateway endpoint, maturity threshold,
        and the curated `allowed_packages` list. No secret keys are exposed.
        Full package objects are enriched by the API layer.
        """
        companies_dir = self.config_dir / "companies"
        companies = []
        if not companies_dir.exists():
            return companies
        for yaml_path in sorted(companies_dir.glob("*.yaml")):
            with open(yaml_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            company_id = data.get("company_id", yaml_path.stem)
            assigned = list(data.get("remote_repositories") or [])
            companies.append(
                {
                    "company_id": company_id,
                    "company_name": data.get("company_name", ""),
                    "division_label": data.get("division_label", company_id),
                    "mode": data.get("mode", "block"),
                    "policy_label": data.get("policy_label", ""),
                    "gateway_url": data.get("gateway_url", ""),
                    "min_age_days": data.get("min_age_days"),
                    "allowed_packages": data.get("allowed_packages", []),
                    "remote_repositories": assigned,
                    "remote_repository_details": [
                        {
                            **repo,
                            "assigned": repo["id"] in assigned,
                        }
                        for repo in REMOTE_REPOSITORIES
                    ],
                    "timeline": self.build_timeline(data),
                }
            )
        return companies

    def _write_company_policy(self, company_path: Path, data: Dict[str, Any]) -> None:
        """Atomically rewrite a company YAML file (temp file + os.replace)."""
        fd, tmp_path = tempfile.mkstemp(dir=str(company_path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, company_path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def _update_company_fields(self, company_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        company_path = self.config_dir / "companies" / f"{company_id}.yaml"
        if not company_path.exists():
            raise FileNotFoundError(
                f"Policy configuration for company '{company_id}' not found."
            )

        with open(company_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        if data.get("company_id") != company_id:
            raise ValueError(f"Company id mismatch in config file for '{company_id}'.")

        data.update(updates)
        self._write_company_policy(company_path, data)
        return self.load_company_policy(company_id)

    def update_company_mode(self, company_id: str, new_mode: str) -> Dict[str, Any]:
        """Safely mutate a company's enforcement mode in its YAML config."""
        if new_mode not in VALID_MODES:
            raise ValueError(
                f"Invalid mode '{new_mode}'. Allowed modes: {', '.join(VALID_MODES)}."
            )
        return self._update_company_fields(company_id, {"mode": new_mode})

    def update_company_repositories(
        self, company_id: str, repositories: list
    ) -> Dict[str, Any]:
        """Atomically assign the upstream remote repositories for a division."""
        if not isinstance(repositories, list):
            raise ValueError("'repositories' must be a list of repository ids.")
        invalid = [r for r in repositories if r not in VALID_REPOSITORY_IDS]
        if invalid:
            raise ValueError(
                f"Unknown remote repository ids: {', '.join(map(str, invalid))}. "
                f"Allowed: {', '.join(VALID_REPOSITORY_IDS)}."
            )
        # Preserve canonical ordering and remove duplicates.
        ordered = [r for r in VALID_REPOSITORY_IDS if r in repositories]
        return self._update_company_fields(company_id, {"remote_repositories": ordered})
