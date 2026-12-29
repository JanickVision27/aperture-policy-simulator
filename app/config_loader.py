import yaml
from pathlib import Path
from typing import Dict, Any

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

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
