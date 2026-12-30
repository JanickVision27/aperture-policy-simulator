import json
from pathlib import Path
from typing import List, Optional

from app.models import PackageMetadata

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "packages.json"
SAMPLE_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "sample_packages.json"

# The original packages predate repository-aware requests. Their logical types
# are used only by the new repository browser; legacy evaluation requests keep
# their original behaviour when no repository context is supplied.
LEGACY_REPOSITORY_TYPES = {
    "pkg-001": "remote-npm-central",
    "pkg-002": "remote-npm-central",
    "pkg-003": "remote-npm-central",
    "pkg-004": "remote-maven-central",
    "pkg-005": "remote-pypi-org",
    "pkg-006": "remote-pypi-org",
    "pkg-007": "remote-maven-central",
}


class PackageRepository:
    def __init__(self, data_path: Path = DATA_FILE, sample_data_path: Path = SAMPLE_DATA_FILE):
        self.data_path = data_path
        self.sample_data_path = sample_data_path

    @staticmethod
    def _read(path: Path) -> List[PackageMetadata]:
        if not path.exists():
            return []
        with open(path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
        return [PackageMetadata(**item) for item in raw_data]

    def get_all_packages(self, include_samples: bool = False) -> List[PackageMetadata]:
        """Return the legacy catalog, optionally including the sample catalog.

        The default deliberately remains the original seven packages for
        backwards compatibility with the existing API and tests. New
        repository-browser clients use ``include_samples=True`` or the
        repository-specific endpoints.
        """
        packages = self._read(self.data_path)
        if include_samples:
            packages.extend(self._read(self.sample_data_path))
        return packages

    def get_catalog_packages(self) -> List[PackageMetadata]:
        """Return original packages plus all generated repository records."""
        return self.get_all_packages(include_samples=True)

    def get_sample_packages(self) -> List[PackageMetadata]:
        return self._read(self.sample_data_path)

    def get_repository_packages(self, repository_id: str) -> List[PackageMetadata]:
        return [
            package
            for package in self.get_sample_packages()
            if package.repository_id == repository_id
        ]

    def get_package_by_id(self, package_id: str) -> Optional[PackageMetadata]:
        for pkg in self.get_all_packages():
            if pkg.id == package_id:
                return pkg
        for pkg in self.get_sample_packages():
            if pkg.id == package_id:
                return pkg
        return None
