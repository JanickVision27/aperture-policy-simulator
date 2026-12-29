from app.repository import PackageRepository

def test_repository_loads_all_packages():
    repo = PackageRepository()
    packages = repo.get_all_packages()
    assert len(packages) >= 5

def test_repository_get_valid_package():
    repo = PackageRepository()
    pkg = repo.get_package_by_id('pkg-001')
    assert pkg is not None
    assert pkg.name == 'enterprise-auth-core'
    assert pkg.version == '2.4.0'

def test_repository_get_unknown_package():
    repo = PackageRepository()
    pkg = repo.get_package_by_id('pkg-999-does-not-exist')
    assert pkg is None
