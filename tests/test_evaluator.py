import pytest

from app.repository import PackageRepository
from app.evaluator import PolicyEvaluator
from app.models import PackageMetadata, AuthenticationError
from app.config_loader import ConfigLoader

KEY_A = "SEC-KEY-COMPANY-A"
KEY_B = "SEC-KEY-COMPANY-B"
KEY_C = "SEC-KEY-COMPANY-C"


def make_pkg(**overrides):
    """Build a synthetic PackageMetadata with sensible defaults for rule tests."""
    base = dict(
        id="pkg-001",
        name="enterprise-auth-core",
        version="2.4.0",
        release_date="2026-03-15",
        release_type="stable",
        license="Apache-2.0",
        publisher="trusted-infra-org",
        repository_url="https://fictional-repo.local/packages/enterprise-auth-core",
    )
    base.update(overrides)
    return PackageMetadata(**base)


# ---------------------------------------------------------------------------
# Secret key validation
# ---------------------------------------------------------------------------
def test_valid_secret_key_accepted():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-001")
    result = evaluator.evaluate(pkg, "company_a", secret_key=KEY_A)
    assert result["decision"] == "ACCEPTED"
    assert result["http_status"] == 200


def test_invalid_secret_key_raises_401():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-001")
    with pytest.raises(AuthenticationError):
        evaluator.evaluate(pkg, "company_a", secret_key="WRONG-KEY")


def test_missing_secret_key_raises_401():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-001")
    with pytest.raises(AuthenticationError):
        evaluator.evaluate(pkg, "company_a", secret_key=None)


# ---------------------------------------------------------------------------
# Package entitlement checking
# ---------------------------------------------------------------------------
def test_package_entitlement_violation_rejected():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    # pkg-003 is NOT in company_a's allowed_packages list.
    pkg = repo.get_package_by_id("pkg-003")
    result = evaluator.evaluate(pkg, "company_a", secret_key=KEY_A)
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert any("entitlement" in r.lower() for r in result["rejection_reasons"])


# ---------------------------------------------------------------------------
# Mandatory baseline enforcement
# ---------------------------------------------------------------------------
def test_mandatory_disallowed_license_blocked_even_in_dry_run():
    evaluator = PolicyEvaluator()
    bad_pkg = make_pkg(license="UNLICENSED")
    result = evaluator.evaluate(bad_pkg, "company_b", secret_key=KEY_B)
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert result["rule_details"]["mandatory_check"] == "FAILED"


def test_mandatory_missing_field_blocked():
    evaluator = PolicyEvaluator()
    bad_pkg = make_pkg(name="")
    result = evaluator.evaluate(bad_pkg, "company_b", secret_key=KEY_B)
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert any("Mandatory metadata field" in r for r in result["rejection_reasons"])


# ---------------------------------------------------------------------------
# 7-day maturity boundary testing
# ---------------------------------------------------------------------------
def test_maturity_two_days_old_violation():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-003")  # released 2026-04-13, age 2 @ 2026-04-15
    result = evaluator.evaluate(pkg, "company_b", secret_key=KEY_B)
    assert result["decision"] == "ACCEPTED"  # dry_run
    assert result["http_status"] == 200
    assert len(result["audit_warnings"]) > 0
    assert result["rule_details"]["package_age_days"] == 2


def test_maturity_exactly_seven_days_passes():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-005")  # released 2026-04-08, age 7 @ 2026-04-15
    result = evaluator.evaluate(pkg, "company_b", secret_key=KEY_B)
    assert result["decision"] == "ACCEPTED"
    assert result["http_status"] == 200
    assert len(result["audit_warnings"]) == 0
    assert result["rule_details"]["package_age_days"] == 7


def test_maturity_fifteen_days_passes():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-005")  # released 2026-04-08
    # eval 2026-04-23 -> age 15
    result = evaluator.evaluate(pkg, "company_b", eval_date_str="2026-04-23", secret_key=KEY_B)
    assert result["decision"] == "ACCEPTED"
    assert result["http_status"] == 200
    assert len(result["audit_warnings"]) == 0
    assert result["rule_details"]["package_age_days"] == 15


def test_maturity_boundary_six_days_violates():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-005")  # released 2026-04-08
    # eval 2026-04-14 -> age 6 (just below 7)
    result = evaluator.evaluate(pkg, "company_b", eval_date_str="2026-04-14", secret_key=KEY_B)
    assert result["decision"] == "ACCEPTED"
    assert len(result["audit_warnings"]) > 0
    assert result["rule_details"]["package_age_days"] == 6


# ---------------------------------------------------------------------------
# License restrictions
# ---------------------------------------------------------------------------
def test_gpl_license_rejected_for_company_a():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-004")  # GPL-3.0
    result = evaluator.evaluate(pkg, "company_a", secret_key=KEY_A)
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert any("License 'GPL-3.0' is not allowed" in r for r in result["rejection_reasons"])


# ---------------------------------------------------------------------------
# Release type filtering
# ---------------------------------------------------------------------------
def test_beta_release_rejected_for_company_a():
    evaluator = PolicyEvaluator()
    beta_pkg = make_pkg(release_type="beta")
    result = evaluator.evaluate(beta_pkg, "company_a", secret_key=KEY_A)
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert any("Release type 'beta' is not allowed" in r for r in result["rejection_reasons"])


def test_beta_release_allowed_for_company_b():
    evaluator = PolicyEvaluator()
    beta_pkg = make_pkg(release_type="beta")  # pkg-001 id is entitled to company_b
    result = evaluator.evaluate(beta_pkg, "company_b", secret_key=KEY_B)
    assert result["decision"] == "ACCEPTED"
    assert result["http_status"] == 200
    assert len(result["audit_warnings"]) == 0


# ---------------------------------------------------------------------------
# Publisher filtering
# ---------------------------------------------------------------------------
def test_untrusted_publisher_rejected_for_company_c():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-006")  # random-untrusted-dev
    result = evaluator.evaluate(pkg, "company_c", secret_key=KEY_C)
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert any("Publisher" in r for r in result["rejection_reasons"])


def test_trusted_publisher_accepted_for_company_c():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-007")  # cloud-tools-team, Apache-2.0, stable, mature
    result = evaluator.evaluate(pkg, "company_c", secret_key=KEY_C)
    assert result["decision"] == "ACCEPTED"
    assert result["http_status"] == 200


# ---------------------------------------------------------------------------
# dry_run vs block mode resolution
# ---------------------------------------------------------------------------
def test_dry_run_resolves_to_accepted_with_warnings():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-003")  # immature, company_b is dry_run
    result = evaluator.evaluate(pkg, "company_b", secret_key=KEY_B)
    assert result["mode"] == "dry_run"
    assert result["decision"] == "ACCEPTED"
    assert result["http_status"] == 200
    assert result["rejection_reasons"] == []
    assert len(result["audit_warnings"]) > 0


def test_block_mode_resolves_to_rejected():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-004")  # GPL, company_a is block
    result = evaluator.evaluate(pkg, "company_a", secret_key=KEY_A)
    assert result["mode"] == "block"
    assert result["decision"] == "REJECTED"
    assert result["http_status"] == 403
    assert len(result["rejection_reasons"]) > 0
    assert result["audit_warnings"] == []


def test_same_package_dry_run_vs_block_resolution():
    """Flip company_b between modes on the same immature package to prove resolution."""
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    loader = ConfigLoader()
    pkg = repo.get_package_by_id("pkg-003")

    try:
        loader.update_company_mode("company_b", "dry_run")
        dry = evaluator.evaluate(pkg, "company_b", secret_key=KEY_B)
        assert dry["decision"] == "ACCEPTED" and dry["http_status"] == 200
        assert len(dry["audit_warnings"]) > 0

        loader.update_company_mode("company_b", "block")
        blocked = evaluator.evaluate(pkg, "company_b", secret_key=KEY_B)
        assert blocked["decision"] == "REJECTED" and blocked["http_status"] == 403
        assert len(blocked["rejection_reasons"]) > 0
    finally:
        loader.update_company_mode("company_b", "dry_run")


def test_universal_pass_package_accepted_by_all():
    repo = PackageRepository()
    evaluator = PolicyEvaluator()
    pkg = repo.get_package_by_id("pkg-001")
    for company, key in (("company_a", KEY_A), ("company_b", KEY_B), ("company_c", KEY_C)):
        result = evaluator.evaluate(pkg, company, secret_key=key)
        assert result["decision"] == "ACCEPTED"
        assert result["http_status"] == 200
