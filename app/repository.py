import json
from pathlib import Path
from typing import List, Optional
from app.models import PackageMetadata

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "packages.json"

class PackageRepository:
    def __init__(self, data_path: Path = DATA_FILE):
        self.data_path = data_path

    def get_all_packages(self) -> List[PackageMetadata]:
        if not self.data_path.exists():
            return []
        with open(self.data_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
            return [PackageMetadata(**item) for item in raw_data]

    def get_package_by_id(self, package_id: str) -> Optional[PackageMetadata]:
        packages = self.get_all_packages()
        for pkg in packages:
            if pkg.id == package_id:
                return pkg
        return None
