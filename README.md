# 🛡️ Project Aperture – Local Policy Automation Simulator

> **Enterprise Policy-as-Code Software Supply Chain Security Gate**
> A JFrog Curation-inspired local simulator with a 4-tab enterprise portal, phased rollout governance, Artifactory remote repository access mapping, animated 5-stage curation pipeline, and real-time manager audit notifications.

---

## 1. Executive Summary & Business Problem

### The Problem
A third-party package in the enterprise software supply chain introduced a critical
security regression that propagated across multiple divisions before containment.
The incident exposed the need for a deterministic, machine-enforced policy gate:
human review was too slow and inconsistent across business units.

### The Solution
**Project Aperture** simulates an enterprise **Policy-as-Code** gateway modeled on
**JFrog Curation** at S&P Global. Every package ingestion request is:

1. **Scoped implicitly by division** — the `company_id` context authenticates the request; no secret keys are needed.
2. **Checked for entitlement** — only packages curated for that division may proceed.
3. **Evaluated** against a universal mandatory baseline (required metadata, globally disallowed licenses) and division policies (license whitelist, release-type stability, publisher allowlist, 7-day maturity cooling rule).
4. **Resolved** through the live enforcement mode:
   - `dry_run` — violations are accepted (`200`) with warnings and a manager auto-alert.
   - `block` — violations are rejected (`403`) and zero bytes are downloaded.
5. **Analyzed & packaged** — a 5-stage pipeline, security pros/cons, and operational impact
   are returned; allowed requests produce a real `.tar.gz` archive in `ingested_artifacts/`.

---

## 2. Portal Overview

Open `http://127.0.0.1:8000/dashboard` (or `/admin`) to access the tabbed enterprise portal:

| Tab | Purpose |
|---|---|
| **👮 Admin & Manager Portal** | Harsha (S&P Global CISO Lead): governance & rollout timeline cards with one-click mode toggles, Artifactory remote repository access mapping, KPI metrics, live 1.5s audit stream with quick filters and manager auto-alerts |
| **🏢 Company A Portal** | Corporate Core Services — curated catalog, animated pipeline, pros/cons & impact |
| **🏢 Company B Portal** | Digital Innovation Lab — 7-Day Maturity Cooling Window in Phase 1 dry-run |
| **🏢 Company C Portal** | Analytics & Data Division — Trusted Publisher Allowlist enforcement |

### Component Flow
| Component | Responsibility |
|---|---|
| **`app/main.py`** | FastAPI routes: dashboard (`/`, `/dashboard`, `/admin`), catalog, `/companies`, `/evaluate`, `/api/mode`, `/api/repositories`, `/download`, reports. |
| **`app/evaluator.py`** | Core policy engine: entitlement, mandatory baseline, company rules, 7-day maturity, 5-stage pipeline telemetry, pros/cons, risk & impact, notification banners. |
| **`app/config_loader.py`** | YAML config loading, rollout timeline computation, remote repository catalog, atomic mode & repository updates (`tempfile` + `os.replace`). |
| **`app/repository.py`** | Reads and serves the package catalog from `data/packages.json`. |
| **`app/reporting.py`** | JSONL audit logs with verdicts and warnings; aggregate summary. |
| **`app/models.py`** | Pydantic schemas: `PackageMetadata`, `EvaluationRequest`, `ModeUpdateRequest`, `RepositoryUpdateRequest`. |
| **`app/static/index.html`** | 4-tab enterprise portal with animated pipeline tracker and live audit polling. |
| **`config/companies/*.yaml`** | Per-company policy, rollout timeline, gateway URL, and authorized remote repositories. |

---

## 3. Quick Start Guide

### Prerequisites
- Python 3.10+
- `pip`

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open **http://127.0.0.1:8000/dashboard** (interactive API docs at `/docs`).

No division secret keys are required — requests are authenticated implicitly by `company_id`.

---

## 4. Demonstration Script (Manager / Harsha Presentation)

### Minute 1 — Establish the Baseline
1. On the **👮 Admin** tab, review the 3 governance cards: A & C in *Phase 3: Production Enforced (Block Mode)*, B in *Phase 1: Day 12 of 30 in Dry-Run Observation · ⏳ 18 Days Remaining*.
2. Switch to the **🏢 Company B** tab and select `enterprise-auth-core` (31 days old).
3. Click **📥 Ingest & Download Artifact**: all 5 pipeline stages turn green, the ✅ approval banner appears, pros/cons render, and a real `.tar.gz` downloads.

### Minute 2 — Dry-Run Safety Net
1. Select `rapid-json-engine` (2 days old) and click **🔍 Run Policy Check**.
2. Stages 3 & 4 turn yellow; the exact dry-run warning banner states the 7-day rule and 18-day cutover; an automated manager alert appears in the Admin audit stream.

### Minute 3 — Live Cutover Toggle
1. On **👮 Admin**, toggle Company B from `🟡 Dry Run` to `🛑 Block` with one click.
2. Return to **🏢 Company B** — the header pill and mode reflect block mode immediately.
3. Click **📥 Ingest & Download Artifact** on `rapid-json-engine`: red pipeline stages, 🛑 `403 Forbidden` banner, **zero bytes downloaded**.

### Minute 4 — Other Division Rules & Repository Mapping
1. **🏢 Company A**: `legacy-db-connector` (GPL-3.0) and `telemetry-agent` (beta) are blocked by license / release-type policy.
2. **🏢 Company C**: `unverified-scraper` is blocked by the trusted publisher allowlist.
3. **👮 Admin**: assign/revoke `remote-npm-central`, `remote-pypi-org`, `remote-maven-central`, or `corporate-virtual-repo` per division with instant status pills.

---

## 5. Automated Testing & CI/CD

```bash
pytest -v
```
Covers catalog discovery, implicit division context, entitlement, mandatory baseline,
7-day maturity boundary tests, license/release-type/publisher rules, mode resolution,
timeline & remote repository endpoints, 5-stage pipeline telemetry, notifications,
`.tar.gz` downloads, and audit reports. GitHub Actions CI runs `pytest -v` on pushes/PRs to `main`.

---

## 6. API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` , `/dashboard` , `/admin` | Serve the 4-tab enterprise portal. |
| `GET` | `/packages` , `/packages/{id}` | Package catalog and single lookup. |
| `GET` | `/companies` | Division list with mode, rollout timeline, remote repository access, gateway, and curated packages. |
| `GET` | `/remote-repositories` | Canonical Artifactory remote repository catalog. |
| `POST` | `/evaluate` | Run policy evaluation → `200` / `403` with `pipeline_steps`, `security_pros`, `security_cons`, `risk_and_impact`, `notification`. |
| `POST` | `/api/mode` | Atomically toggle a division between `dry_run` and `block`. |
| `POST` | `/api/repositories` | Atomically assign authorized upstream remote repositories. |
| `POST` | `/download` | Evaluate + stream real `.tar.gz` on `200` (telemetry in `X-Aperture-Evaluation` header); structured `403` JSON on block. |
| `GET` | `/reports/summary` | Aggregate metrics (`total`, `accepted`, `warnings`, `rejected`). |
| `GET` | `/reports/audit?limit=N` | Recent audit logs with timestamp, company, package, verdict, and warnings. |

### Example: Evaluate (no secret key)
```bash
curl -X POST http://127.0.0.1:8000/evaluate \
  -H "Content-Type: application/json" \
  -d '{"company_id":"company_b","package_id":"pkg-003"}'
```

### Example: Download Artifact
```bash
curl -X POST http://127.0.0.1:8000/download \
  -H "Content-Type: application/json" \
  -d '{"company_id":"company_a","package_id":"pkg-001"}' \
  -O enterprise-auth-core-2.4.0.tar.gz
```

---

*Project Aperture is a local simulation for demonstration and testing purposes. All
packages, publishers, and organizations are fictional.*
