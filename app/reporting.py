import json
import os
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"

# Process-local audit mirror.  Entries are also appended to disk when the
# filesystem permits it; reads merge the two without duplicating entries.
RUNTIME_AUDIT_LOGS: List[Dict[str, Any]] = []


def _serverless_runtime() -> bool:
    return bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))


class AuditReporter:
    def __init__(self, reports_dir: Path = REPORTS_DIR):
        self.reports_dir = Path(reports_dir)
        # Do not create directories at import time: Vercel function filesystems
        # are read-only.  The directory is created lazily on a local write.
        self.log_file = self.reports_dir / "audit.log"
        if self.reports_dir.resolve() == Path(REPORTS_DIR).resolve():
            self.runtime_logs = RUNTIME_AUDIT_LOGS
        else:
            # Preserve isolation for callers using a custom report directory.
            self.runtime_logs = []

    @staticmethod
    def verdict_for(evaluation_result: Dict[str, Any]) -> str:
        if evaluation_result.get("decision") == "REJECTED":
            return "403 BLOCKED"
        if evaluation_result.get("audit_warnings"):
            return "200 DRY-RUN WARNING"
        return "200 ACCEPTED"

    @staticmethod
    def _entry_key(entry: Dict[str, Any]) -> str:
        return json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str)

    def _read_disk_entries(self) -> List[Dict[str, Any]]:
        """Read valid JSONL entries, treating unavailable disk as empty."""
        try:
            if not self.log_file.exists():
                return []
            lines = self.log_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

        entries: List[Dict[str, Any]] = []
        for line in lines:
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line.strip()))
            except json.JSONDecodeError:
                continue
        return entries

    def _all_entries(self) -> List[Dict[str, Any]]:
        """Return disk and runtime entries in chronological order.

        Successful local writes are present in both stores.  Remove one matching
        disk occurrence for each runtime entry before combining them so those
        entries are not counted twice.  Failed writes occur only in the runtime
        store and are therefore retained.
        """
        disk_entries = self._read_disk_entries()
        memory_entries = list(self.runtime_logs)
        if not memory_entries:
            return disk_entries

        unmatched_disk = list(disk_entries)
        for entry in memory_entries:
            key = self._entry_key(entry)
            for index, disk_entry in enumerate(unmatched_disk):
                if self._entry_key(disk_entry) == key:
                    unmatched_disk.pop(index)
                    break
        return unmatched_disk + memory_entries

    def record_audit_entry(self, entry: Dict[str, Any]) -> None:
        """Record an entry in memory and best-effort append it to disk."""
        stored_entry = deepcopy(entry)
        serialized = json.dumps(stored_entry)
        self.runtime_logs.append(stored_entry)
        if not _serverless_runtime():
            try:
                self.reports_dir.mkdir(parents=True, exist_ok=True)
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(serialized + "\n")
            except OSError:
                # The runtime mirror is sufficient when local persistence fails.
                pass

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
        self.record_audit_entry(log_entry)

    def get_recent_logs(self, limit: int = 15) -> List[Dict[str, Any]]:
        """Return recent audit entries with the newest entry last."""
        entries = self._all_entries()
        if limit > 0:
            entries = entries[-limit:]
        return deepcopy(entries)

    def get_audit_summary(self) -> Dict[str, Any]:
        entries = self._all_entries()
        total = len(entries)
        accepted = 0
        warnings = 0
        rejected = 0

        for record in entries:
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
