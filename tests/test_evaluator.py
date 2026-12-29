from app.repository import PackageRepository
from app.evaluator import PolicyEvaluator

def test_valid_package_accepted():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id('pkg-001')
    result = evaluator.evaluate(pkg, 'company_a')
    assert result['decision'] == 'ACCEPTED'
    assert result['http_status'] == 200
    assert len(result['rejection_reasons']) == 0

def test_immature_package_age_boundary_seven_days():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id('pkg-005')
    result = evaluator.evaluate(pkg, 'company_b')
    assert result['decision'] == 'ACCEPTED'
    assert result['http_status'] == 200
    assert len(result['audit_warnings']) == 0

def test_immature_package_dry_run_warning():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id('pkg-003')
    result = evaluator.evaluate(pkg, 'company_b')
    assert result['decision'] == 'ACCEPTED'
    assert result['http_status'] == 200
    assert len(result['audit_warnings']) > 0
    assert 'Immature package violation' in result['audit_warnings'][0]

def test_unapproved_license_blocked():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id('pkg-004')
    result = evaluator.evaluate(pkg, 'company_a')
    assert result['decision'] == 'REJECTED'
    assert result['http_status'] == 403
    assert len(result['rejection_reasons']) > 0
