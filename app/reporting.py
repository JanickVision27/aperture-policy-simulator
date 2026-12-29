import json
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"

class AuditReporter:
    def __init__(self, reports_dir: Path = REPORTS_DIR):
        self.reports_dir = reports_dir
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.reports_dir / "audit.log"

    def log_evaluation(self, evaluation_result: Dict[str, Any]) -> None:
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            **evaluation_result
        }
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(log_entry) + "\n")

    def get_audit_summary(self) -> Dict[str, Any]:
        if not self.log_file.exists():
            return {
                "total_evaluations": 0,
                "accepted": 0,
                "accepted_with_warnings": 0,
                "rejected": 0
            }

        total = 0
        accepted = 0
        warnings = 0
        rejected = 0

        with open(self.log_file, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                record = json.loads(line.strip())
                total += 1
                decision = record.get("decision")
                audit_warnings = record.get("audit_warnings", [])

                if decision == "REJECTED":
                    rejected += 1
                elif decision == "ACCEPTED" and len(audit_warnings) > 0:
                    warnings += 1
                elif decision == "ACCEPTED":
                    accepted += 1

        return {
            "total_evaluations": total,
            "accepted": accepted,
            "accepted_with_warnings": warnings,
            "rejected": rejected
        }
