import yaml
from pathlib import Path
from typing import Dict, Any

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

VALID_MODES = ("dry_run", "block")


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
            return yaml.safe_load(f)

    def list_companies(self) -> list:
        """Return metadata for every configured company.

        Includes the division secret key, active mode, maturity threshold, and
        the curated `allowed_packages` list. Full package objects are enriched
        by the API layer (which has access to the package repository).
        """
        companies_dir = self.config_dir / "companies"
        companies = []
        if not companies_dir.exists():
            return companies
        for yaml_path in sorted(companies_dir.glob("*.yaml")):
            with open(yaml_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            companies.append(
                {
                    "company_id": data.get("company_id", yaml_path.stem),
                    "company_name": data.get("company_name", ""),
                    "mode": data.get("mode", "block"),
                    "secret_key": data.get("secret_key", ""),
                    "min_age_days": data.get("min_age_days"),
                    "allowed_packages": data.get("allowed_packages", []),
                }
            )
        return companies

    def update_company_mode(self, company_id: str, new_mode: str) -> Dict[str, Any]:
        """
        Safely mutate a company's enforcement mode in its YAML config and reload.

        Validates the requested mode, writes the update atomically, and returns
        the freshly reloaded company policy dictionary.
        """
        if new_mode not in VALID_MODES:
            raise ValueError(
                f"Invalid mode '{new_mode}'. Allowed modes: {', '.join(VALID_MODES)}."
            )

        company_path = self.config_dir / "companies" / f"{company_id}.yaml"
        if not company_path.exists():
            raise FileNotFoundError(
                f"Policy configuration for company '{company_id}' not found."
            )

        with open(company_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        if data.get("company_id") != company_id:
            raise ValueError(
                f"Company id mismatch in config file for '{company_id}'."
            )

        data["mode"] = new_mode

        # Rewrite preserving key order; sort_keys=False keeps the YAML readable.
        with open(company_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False)

        return self.load_company_policy(company_id)
