# 🛡️ Project Aperture – Local Policy Automation Simulator

> **Enterprise Policy-as-Code Software Supply Chain Security Gate**
> A JFrog Curation-inspired local simulator that intercepts third-party package ingestion requests, evaluates metadata against non-negotiable enterprise baselines and division-specific policies, enforces authentication and policy modes (`dry_run` vs `block`), executes real lightweight artifact packaging, and presents an executive split-screen web dashboard for live demonstrations.

---

## 1. Executive Summary & Business Problem

### The Problem
In April, a third-party package in the enterprise software supply chain introduced a
critical security regression that propagated across multiple divisions before it could
be contained. The incident exposed a gap: packages were being ingested into the
ecosystem **without a deterministic, machine-enforced policy gate**. Human review was
too slow, inconsistent, and unevenly applied across business units — some divisions
allowed beta releases, others admitted unlicensed or immature packages, and untrusted
publishers slipped through unchecked.

### The Solution
**Project Aperture** simulates an enterprise **Policy-as-Code** security gateway modeled
on **JFrog Curation** at S&P Global. Every external package ingestion request is:

1. **Authenticated** — the requesting division must present a valid secret key.
2. **Checked for entitlement** — only packages curated for that division may proceed.
3. **Evaluated** against a universal mandatory baseline (required metadata fields,
   globally disallowed licenses) and division-specific policies (license whitelist,
   release-type stability, publisher whitelist, 7-day maturity cooling rule).
4. **Resolved** through an enforcement mode:
   - `dry_run` — violations are accepted but logged as warnings (observation mode).
   - `block` — violations are rejected with a `403` (enforcement mode).
5. **Packaged** — accepted requests produce a real, downloadable `.tar.gz` artifact
   archive containing simulated metadata and payload.

The result is a deterministic, auditable, and demonstrable security gate that turns
supply-chain risk mitigation into a repeatable, automated policy.

---

## 2. Architecture Diagram & Component Flow

```
┌──────────────────────────────────────────────────────────────────────────┐
│                         PROJECT APERTURE GATEWAY                         │
│                                                                          │
│   ┌─────────────────┐    HTTP    ┌────────────────────────────────────┐ │
│   │  Dashboard UI   │──────────▶ │         FastAPI Application       │ │
│   │ (app/static)    │           │            app/main.py              │ │
│   │  Split-screen   │           │                                     │ │
│   │  Vanilla JS     │           │  ┌──────────────────────────────┐  │ │
│   └─────────────────┘           │  │     PolicyEvaluator          │  │ │
│                                 │  │   (app/evaluator.py)         │  │ │
│   ┌─────────────────┐   POST    │  │ 1. Validate secret_key (401) │  │ │
│   │  Dev Portal     │──────────▶│  │ 2. Check package entitlement │  │ │
│   │  Evaluate /     │  /evaluate│  │ 3. Mandatory baseline rules  │  │ │
│   │  Download       │  /download│  │ 4. Company rules             │  │ │
│   └─────────────────┘           │  │ 5. 7-day maturity rule       │  │ │
│                                 │  │ 6. Resolve mode (200/403)    │  │ │
│   ┌─────────────────┐   POST    │  └───────────┬──────────────────┘  │ │
│   │  Admin Console  │──────────▶│              ▼                       │ │
│   │  Mode toggle    │  /api/mode│  ┌──────────────────────────────┐  │ │
│   └─────────────────┘           │  │      ConfigLoader            │  │ │
│                                 │  │   (app/config_loader.py)     │  │ │
│                                 │  │   config/mandatory.yaml      │  │ │
│                                 │  │   config/companies/*.yaml    │  │ │
│                                 │  └──────────────────────────────┘  │ │
│                                 │              │                      │ │
│                                 │              ▼                      │ │
│                                 │  ┌──────────────────────────────┐  │ │
│                                 │  │     PackageRepository        │  │ │
│                                 │  │   (app/repository.py)        │  │ │
│                                 │  │   data/packages.json         │  │ │
│                                 │  └──────────────────────────────┘  │ │
│                                 │              │                      │ │
│                                 │              ▼                      │ │
│                                 │  ┌──────────────────────────────┐  │ │
│                                 │  │      AuditReporter           │  │ │
│                                 │  │   (app/reporting.py)         │  │ │
│                                 │  │   reports/audit.log          │  │ │
│                                 │  └──────────────────────────────┘  │ │
│                                 │                                     │ │
│                                 │   accepted → ingested_artifacts/    │ │
│                                 │             {name}-{version}.tar.gz│ │
│                                 └────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────┘
```

### Component Flow
| Component | Responsibility |
|---|---|
| **`app/main.py`** | FastAPI routes: dashboard, catalog, evaluate, mode toggle, download, reports. Mounts static files. |
| **`app/evaluator.py`** | Core policy engine: secret-key auth, entitlement, mandatory + company rules, maturity, mode resolution. |
| **`app/config_loader.py`** | Loads YAML policy configs; atomically mutates company modes. |
| **`app/repository.py`** | Reads and serves the package catalog from `data/packages.json`. |
| **`app/reporting.py`** | Appends JSONL audit logs; aggregates summary and recent-log queries. |
| **`app/models.py`** | Pydantic schemas: `PackageMetadata`, `EvaluationRequest`, `ModeUpdateRequest`. |
| **`app/static/index.html`** | Split-screen dashboard (Admin Console + Developer Portal). |
| **`data/packages.json`** | Curated fictional package catalog (7 packages, deterministic dates). |
| **`config/`** | Mandatory baseline + per-company policy YAML with secret keys. |

---

## 3. Quick Start Guide

### Prerequisites
- Python 3.10+
- `pip`

### 1. Create a Virtual Environment
```bash
cd aperture-policy-simulator
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```

### 2. Install Dependencies
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Start the Server
```bash
uvicorn app.main:app --reload
```
The server starts at **http://127.0.0.1:8000**.

### 4. Open the Dashboard
Navigate to:
```
http://127.0.0.1:8000/dashboard
```
The interactive API documentation is available at:
```
http://127.0.0.1:8000/docs
```

### Demo Division Secret Keys
| Division | Company ID | Secret Key |
|---|---|---|
| Corporate Core Services | `company_a` | `SEC-KEY-COMPANY-A` |
| Digital Innovation Lab | `company_b` | `SEC-KEY-COMPANY-B` |
| Analytics & Data Division | `company_c` | `SEC-KEY-COMPANY-C` |

---

## 4. Five-Minute Demonstration Script (Manager / Harsha Presentation)

> **Setup:** Start the server, open `http://127.0.0.1:8000/dashboard`. The split-screen
> dashboard shows the Admin & Manager Console (left) and the Division Developer Portal (right).

### Minute 1 — Establish the Baseline (Universal Pass)
1. On the **Developer Portal**, keep **Company B** selected (key auto-fills).
2. Select **`enterprise-auth-core` (pkg-001)** — badge: *Stable Mature*.
3. Click **🔍 Evaluate Metadata Only**.
4. **Green banner:** `✅ ACCEPTED (200 OK): All mandatory and division rules passed.`
5. **Audit feed** shows a green *ACCEPTED* entry. Metrics counter increments.

### Minute 2 — Show the Dry-Run Safety Net (Immature Package)
1. Select **`rapid-json-engine` (pkg-003)** — badge: *Immature (2d old)*.
2. Click **📥 Ingest & Download Artifact**.
3. **Yellow flashing banner:** `⚠️ ACCEPTED UNDER DRY-RUN: Package is only 2 days old!
   Manager Notice: You have 28 days to update before enforcement.`
4. A real **`.tar.gz`** artifact downloads to your machine (open it to verify
   `metadata.json` + `artifact_payload.txt`).
5. **Yellow** audit feed entry appears; *Dry-Run Warnings* metric increments.

### Minute 3 — Flip to Enforcement Live (The Toggle)
1. On the **Admin Console**, click **⚖️ Toggle Company B → Block**.
2. The Company B badge switches from **DRY RUN (Observation)** to **BLOCK (Enforced)**.
3. Back on the Developer Portal, re-click **📥 Ingest & Download Artifact** on the same
   immature `pkg-003`.
4. **Red banner:** `🛑 REJECTED & BLOCKED (403 Forbidden): Immature package rejected
   by enterprise security policy.` **No download occurs.**
5. **Red** audit feed entry; *Blocked Rejections* metric increments.

### Minute 4 — Show Policy Enforcement (GPL License Block)
1. Switch division to **Company A** (key auto-fills to `SEC-KEY-COMPANY-A`).
2. Select **`legacy-db-connector` (pkg-004)** — badge: *GPL-3.0 Banned*.
3. Click **🔍 Evaluate Metadata Only**.
4. **Red banner:** `🛑 REJECTED & BLOCKED (403 Forbidden)` with the GPL license reason.
5. Explain: Company A's license whitelist excludes GPL-3.0 — a hard enterprise baseline.

### Minute 5 — Authentication & Audit Trail
1. Clear/mistype the secret key and click **🔍 Evaluate Metadata Only**.
2. **Red banner:** `🔒 UNAUTHORIZED (401): Invalid division secret key.`
3. On the Admin Console, toggle Company B back to **Dry Run** and point to the live
   **Metrics counters** and **Audit Feed** demonstrating full traceability.
4. **Wrap up:** emphasize deterministic, auditable, and enforceable supply-chain gating.

---

## 5. Automated Testing & CI/CD

### Run the Test Suite
```bash
pytest -v
```
The suite covers catalog discovery, single-package lookup, secret-key validation,
entitlement checks, mandatory baseline enforcement, 7-day maturity boundary testing,
license restrictions, release-type filtering, publisher filtering, `dry_run` vs `block`
resolution, all API endpoints, mode toggling, real `.tar.gz` downloads, and reports.

### GitHub Actions CI
A CI workflow (`.github/workflows/ci.yml`) runs on every push and pull request to `main`:
- Sets up Python 3.12
- Installs dependencies from `requirements.txt`
- Executes `pytest -v`

To merge, all checks must pass green. The workflow enforces that no regressions enter
the policy engine or API contract.

---

## 6. Enterprise Rollout Lifecycle

Project Aperture mirrors a controlled enterprise policy rollout, moving from observation
to enforcement without disrupting developer productivity:

1. **30-Day Dry-Run Observation Phase**
   Divisions operate in `dry_run`. Immature, mislicensed, or untrusted packages are
   *accepted with warnings* and logged to the audit trail. This builds telemetry and
   developer familiarity without blocking delivery.

2. **Communication Cadence**
   Weekly manager summaries (via the audit feed and `/reports/summary`) surface
   warning counts per division. Division leads receive targeted notices — e.g.,
   *"You have 28 days to update before enforcement"* — for immature packages.

3. **Weekend CR (Change-Request) Cutover**
   Following the observation window, a scheduled weekend change request flips the
   relevant divisions from `dry_run` to `block`. The single-click **mode toggle** in
   the Admin Console performs this live; the cutover is logged and reversible.

4. **Enforcement & Continuous Compliance**
   Once in `block` mode, violations return `403` and artifacts are not ingested.
   The audit log provides a continuous, tamper-evident compliance record for audit
   and incident response.

---

## 7. API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` , `/dashboard` | Serve the split-screen dashboard. |
| `GET` | `/packages` | List all catalog packages. |
| `GET` | `/packages/{id}` | Single package metadata (404 if missing). |
| `GET` | `/companies` | Division metadata with curated package lists & modes. |
| `POST` | `/evaluate` | Run policy evaluation → `200` / `401` / `403`. |
| `POST` | `/api/mode` | Toggle a company between `dry_run` and `block`. |
| `POST` | `/download` | Evaluate + download a real `.tar.gz` on `200`; JSON error on `401`/`403`. |
| `GET` | `/reports/summary` | Aggregate evaluation statistics. |
| `GET` | `/reports/audit?limit=N` | Recent audit log entries. |

### Example: Evaluate
```bash
curl -X POST http://127.0.0.1:8000/evaluate \
  -H "Content-Type: application/json" \
  -d '{"company_id":"company_b","package_id":"pkg-003","secret_key":"SEC-KEY-COMPANY-B"}'
```

### Example: Download Artifact
```bash
curl -X POST http://127.0.0.1:8000/download \
  -H "Content-Type: application/json" \
  -d '{"company_id":"company_a","package_id":"pkg-001","secret_key":"SEC-KEY-COMPANY-A"}' \
  -O enterprise-auth-core-2.4.0.tar.gz
```

---

## 8. Repository Structure
```
aperture-policy-simulator/
├── app/
│   ├── __init__.py
│   ├── main.py            # FastAPI routes + static mount
│   ├── models.py          # Pydantic schemas + AuthenticationError
│   ├── evaluator.py       # Core policy engine
│   ├── config_loader.py   # YAML config loading + mode mutation
│   ├── repository.py      # Package catalog access
│   ├── reporting.py       # Audit log + summary
│   └── static/
│       └── index.html     # Split-screen dashboard
├── config/
│   ├── mandatory.yaml     # Universal baseline
│   └── companies/         # Per-company policies + secret keys
├── data/
│   └── packages.json      # Curated 7-package catalog
├── ingested_artifacts/    # Generated .tar.gz archives
├── reports/
│   └── audit.log          # JSONL audit trail
├── tests/
│   ├── test_repository.py
│   ├── test_evaluator.py
│   └── test_api.py
├── .github/workflows/ci.yml
├── requirements.txt
├── pytest.ini
└── README.md
```

---

*Project Aperture is a local simulation for demonstration and testing purposes. All
packages, publishers, and organizations are fictional.*
