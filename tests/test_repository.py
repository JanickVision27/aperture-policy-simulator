from app.repository import PackageRepository
from app.evaluator import PolicyEvaluator


def test_repository_loads_all_packages():
    repo = PackageRepository()
    packages = repo.get_all_packages()
    assert len(packages) == 7


def test_repository_get_valid_package():
    repo = PackageRepository()
    pkg = repo.get_package_by_id("pkg-001")
    assert pkg is not None
    assert pkg.name == "enterprise-auth-core"
    assert pkg.version == "2.4.0"
    assert pkg.release_type == "stable"
    assert pkg.license == "Apache-2.0"


def test_repository_get_unknown_package():
    repo = PackageRepository()
    pkg = repo.get_package_by_id("pkg-999-does-not-exist")
    assert pkg is None


def test_repository_catalog_discovery_ids():
    repo = PackageRepository()
    ids = {p.id for p in repo.get_all_packages()}
    assert ids == {"pkg-001", "pkg-002", "pkg-003", "pkg-004", "pkg-005", "pkg-006", "pkg-007"}


def test_repository_looks_up_edge_packages():
    repo = PackageRepository()
    pkg6 = repo.get_package_by_id("pkg-006")
    assert pkg6 is not None
    assert pkg6.name == "unverified-scraper"
    assert pkg6.publisher == "random-untrusted-dev"

    pkg7 = repo.get_package_by_id("pkg-007")
    assert pkg7 is not None
    assert pkg7.name == "analytics-spark-plugin"
    assert pkg7.publisher == "cloud-tools-team"


def test_repository_rapid_json_engine_renamed():
    repo = PackageRepository()
    pkg = repo.get_package_by_id("pkg-003")
    assert pkg is not None
    assert pkg.name == "rapid-json-engine"
    assert pkg.release_date == "2026-04-13"


def test_repository_metadata_supports_division_package_cards():
    """Curated division packages expose full metadata and deterministic ages."""
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    expected = {
        "pkg-001": 31,
        "pkg-003": 2,
        "pkg-005": 7,
    }
    for pkg_id, age in expected.items():
        pkg = repo.get_package_by_id(pkg_id)
        assert pkg is not None
        assert all(
            getattr(pkg, field)
            for field in ("id", "name", "version", "release_date", "release_type", "license", "publisher", "repository_url")
        )
        assert evaluator.calculate_package_age_days(pkg.release_date, "2026-04-15") == age
