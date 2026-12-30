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

    @staticmethod
    def verdict_for(evaluation_result: Dict[str, Any]) -> str:
        if evaluation_result.get("decision") == "REJECTED":
            return "403 BLOCKED"
        if evaluation_result.get("audit_warnings"):
            return "200 DRY-RUN WARNING"
        return "200 ACCEPTED"

    def log_evaluation(self, evaluation_result: Dict[str, Any]) -> None:
        warnings = evaluation_result.get("audit_warnings") or []
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "company": evaluation_result.get("company_id"),
            "package": f"{evaluation_result.get('package_name', evaluation_result.get('package_id'))}@{evaluation_result.get('version', '?')}",
            "verdict": self.verdict_for(evaluation_result),
            "warnings": warnings,
            **evaluation_result,
        }
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(log_entry) + "\n")

    def get_recent_logs(self, limit: int = 15) -> List[Dict[str, Any]]:
        """Return the most recent audit log entries (newest last)."""
        if not self.log_file.exists():
            return []

        lines = self.log_file.read_text(encoding="utf-8").splitlines()
        recent: List[Dict[str, Any]] = []
        for line in lines[-limit:] if limit > 0 else lines:
            if not line.strip():
                continue
            try:
                recent.append(json.loads(line.strip()))
            except json.JSONDecodeError:
                continue
        return recent

    def get_audit_summary(self) -> Dict[str, Any]:
        if not self.log_file.exists():
            return {
                "total": 0,
                "total_evaluations": 0,
                "accepted": 0,
                "warnings": 0,
                "accepted_with_warnings": 0,
                "rejected": 0,
            }

        total = 0
        accepted = 0
        warnings = 0
        rejected = 0

        with open(self.log_file, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line.strip())
                except json.JSONDecodeError:
                    continue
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
            "total": total,
            "total_evaluations": total,
            "accepted": accepted,
            "warnings": warnings,
            "accepted_with_warnings": warnings,
            "rejected": rejected,
        }
