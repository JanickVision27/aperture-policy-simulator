from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_api_health_check():
    response = client.get('/')
    assert response.status_code == 200
    assert response.json()['status'] == 'healthy'

def test_api_list_packages():
    response = client.get('/packages')
    assert response.status_code == 200
    assert len(response.json()) >= 5

def test_api_get_single_package():
    response = client.get('/packages/pkg-001')
    assert response.status_code == 200
    assert response.json()['id'] == 'pkg-001'

def test_api_get_package_not_found():
    response = client.get('/packages/pkg-unknown')
    assert response.status_code == 404

def test_api_evaluate_dry_run_success():
    payload = {
        'company_id': 'company_b',
        'package_id': 'pkg-003',
        'evaluation_date': '2026-04-15'
    }
    response = client.post('/evaluate', json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data['decision'] == 'ACCEPTED'
    assert data['mode'] == 'dry_run'
    assert len(data['audit_warnings']) > 0

def test_api_evaluate_block_mode_rejection():
    payload = {
        'company_id': 'company_a',
        'package_id': 'pkg-004',
        'evaluation_date': '2026-04-15'
    }
    response = client.post('/evaluate', json=payload)
    assert response.status_code == 403
    data = response.json()
    assert data['decision'] == 'REJECTED'
    assert data['mode'] == 'block'
    assert len(data['rejection_reasons']) > 0
