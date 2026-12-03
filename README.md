# TideProof

Mangrove restoration verification, spatial dispute detection, and audit-intelligence platform built with FastAPI, React/TypeScript, Leaflet, SQLite, and real Sentinel-2 L2A COG processing.

---

## How the Application Works

```text
GeoJSON Claim Polygon (UI / Seeded SQLite DB)
   │
   ├─► Spatial Engine (spatial.py)
   │     ├─ Shapely pairwise polygon intersections ─► DISPUTED if overlap > 0 ha
   │     └─ Global Mangrove Watch (GMW) 2020 intersection (% pre-existing cover)
   │
   ├─► Satellite Pipeline (satellite_observations.py)
   │     ├─ Queries Element84 EarthSearch STAC (sentinel-2-l2a COGs, 2019–present)
   │     ├─ Clips B03/B04/B08/B11/SCL to local WGS84 UTM 10m polygon grid
   │     ├─ Applies STAC scale + earthsearch:boa_offset_applied check & SCL cloud mask
   │     └─ Computes mean NDVI, MNDWI, clear pixel counts + unplanted mudflat controls
   │
   ├─► Sufficiency & Counterfactual DiD (sufficiency.py, counterfactual.py)
   │     ├─ 0–100 Evidence Sufficiency (plot size, age + post-obs count, clear ratio, density)
   │     ├─ NearestNeighbors matching against mudflat controls (CTRL-MUD-01..05)
   │     └─ Validates DiD assumptions (pre ≥ 3, post ≥ 3, baseline match, parallel pre-trend)
   │
   └─► 4-Verdict Decision Engine & Ledger (verdict.py, ledger.py)
         ├─ Verdicts: DISPUTED | NOT YET VERIFIABLE | CONTRADICTED | CONSISTENT
         ├─ Indicative carbon shown only for CONSISTENT (withheld otherwise)
         └─ Human reviewer decisions & evidence signed into SHA-256 SQLite audit_ledger
```

### Core Components

- **Web Platform (`backend/`, `frontend/`):**
  - **Intelligence Map:** Leaflet + OpenStreetMap corridor view (with offline coastal GeoJSON fallback), verdict filtering, GMW 2020 overlay, and overlap highlighting.
  - **Claim Verification:** Plot metadata, real Sentinel-2 NDVI/MNDWI trajectory vs. matched coastal controls, 4-factor sufficiency breakdown, Shapely overlap details (`ha` & `%`), 3-source intake reconciliation, photo uploads, human decisions, and PDF export.
  - **Community Portal / Inspection Planner / Audit Trail / Admin Console:** Role-scoped views (`community_lead`, `field_auditor`, `carbon_buyer`, `admin`) with JWT auth and SHA-256 hash-chain verification.
  - **Validation:** 160-case synthetic adversarial confusion-matrix and tamper-detection suite (`backend/services/validation.py`).
- **Standalone AI/ML Engine (`tideproof_ai_engine/`):** Isolated FastAPI service (`port 8021`) serving PyTorch U-Net, Random Forest, HistGradientBoosting, and Ensemble mangrove segmentation trained on Sentinel-2 L2A, Sentinel-1 RTC SAR, and ESA WorldCover 2021 (`class 95`), plus IPCC carbon estimation support.

---

## Repository Structure

```text
tideproof-main/
├── start_tideproof.py          # One-command dev launcher (backend + frontend)
├── start_tideproof.bat         # Windows launcher wrapper
├── Dockerfile / Procfile / render.yaml
├── backend/
│   ├── main.py                 # FastAPI app, CORS, security headers, cache warmup
│   ├── database.py             # SQLite schema & connection/migration helpers
│   ├── tideproof.db            # SQLite DB (24 seeded Pichavaram demo claims + user claims)
│   ├── requirements.txt
│   ├── .env.example
│   ├── cache/
│   │   └── real_satellite_observations.json  # Cached per-polygon Sentinel-2 L2A band stats
│   ├── models/schemas.py       # Pydantic request/filter schemas
│   ├── routers/                # admin, audit, auth, claims, layers, ledger, validation
│   ├── services/               # evaluator, satellite_observations, spatial, sufficiency,
│   │                           # counterfactual, verdict, audit, auth, disturbance, ledger,
│   │                           # reconciliation, uploads, validation
│   └── tests/                  # Pytest unit/integration/RBAC/security tests
├── data_pipeline/
│   ├── seed_data.py            # Populates demo claims, GMW baseline, ledger, and demo users
│   ├── raster_utils.py         # Rasterio/GeoPandas NDVI, MNDWI, and clipping utilities
│   └── requirements.txt
├── frontend/
│   ├── package.json            # React 19, Vite 6, Tailwind v4, Leaflet, Recharts, jsPDF
│   ├── vite.config.ts
│   ├── .env.example
│   ├── public/pichavaram_offline_basemap.geojson
│   └── src/
│       ├── App.tsx             # Navigation shell, auth state, selectedClaimId routing
│       ├── api/client.ts       # Typed REST client with JWT bearer auth
│       ├── types/tideproof.ts  # Shared TypeScript interfaces
│       ├── components/         # ClaimInspectorDrawer, LoginModal, PlantationPolygonMap,
│       │                       # PortalLandingPage, VerdictPill
│       ├── pages/              # IntelligenceMapPage, ClaimVerificationPage, AuditTrailPage,
│       │                       # ValidationPage, AuditIntelligencePage, CommunityPortalPage,
│       │                       # AdminPanelPage
│       └── utils/exportDossierPdf.ts
├── docs/                       # API_CONTRACT.md, DESIGN_SYSTEM.md, GIT_WORKFLOW.md
└── tideproof_ai_engine/        # Isolated ML segmentation & carbon API module (see its README)
```

---

## Running Locally

### Prerequisites
- **Python 3.12+** (backend + geospatial/ML stack: `fastapi`, `uvicorn`, `numpy`, `scipy`, `scikit-learn`, `shapely`, `rasterio`, `pyproj`, `requests`)
- **Node.js 20+** and `npm`

### 1. Install Dependencies
```powershell
# Python dependencies
pip install -r backend/requirements.txt
pip install -r data_pipeline/requirements.txt

# Frontend dependencies
cd frontend
npm install
cd ..
```

### 2. Start Both Servers (One Command)
```powershell
# Windows
.\start_tideproof.bat

# Or cross-platform
python start_tideproof.py
```
`start_tideproof.py` selects available ports automatically (defaulting to `8000` / `8011` for FastAPI and `5173` / `5175` for Vite) and wires `VITE_API_BASE_URL`.

### 3. Manual Startup (Two Terminals)
```powershell
# Terminal 1 — FastAPI Backend
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2 — Vite Frontend
cd frontend
npm run dev
```
Optional standalone AI/ML Engine (`tideproof_ai_engine`):
```powershell
uvicorn tideproof_ai_engine.api.app:app --host 127.0.0.1 --port 8021
```

### Demo Accounts (Development Mode Only)
Default password for seeded demo users (`data_pipeline/seed_data.py`): `tideproof123`
- `auditor` (`field_auditor`) — Verifier / Admin portal
- `shg_lead` (`community_lead`) — Community portal
- `buyer` (`carbon_buyer`) — Read-only due-diligence portal

*(Disable demo passwords in production with `TIDEPROOF_ENV=production` and `TIDEPROOF_ALLOW_DEMO_PASSWORDS=false`.)*

---

## Key API Endpoints

- `GET /health` — Backend liveness & environment status
- `POST /api/auth/login`, `POST /api/auth/register`, `GET /api/auth/me` — JWT auth & RBAC
- `GET /api/claims`, `POST /api/claims` — List role-scoped claims / register GeoJSON claim
- `GET /api/claims/{claim_id}` — Full claim dossier (triggers live Sentinel-2 fetch if uncached)
- `POST /api/claims/{claim_id}/decisions`, `.../community-evidence`, `.../evidence-uploads` — Reviewer decisions & evidence uploads
- `GET /api/layers/gmw` — Cached Global Mangrove Watch 2020 GeoJSON polygons
- `POST /api/audit/prioritize` — Ranked field inspection allocator
- `GET /api/ledger`, `POST /api/ledger/verify` — Tamper-evident SHA-256 chain inspection
- `GET /api/validation/summary`, `POST /api/validation/run` — 160-case synthetic test suite

See [docs/API_CONTRACT.md](docs/API_CONTRACT.md) for payload contracts.

---

## Testing & Verification

```powershell
# Backend tests (auth/RBAC, CORS, workflows, uploads, API)
pytest backend/tests -v

# Standalone AI/ML Engine tests
pytest tideproof_ai_engine/tests -v

# Refresh real Sentinel-2 L2A observation cache for all DB claims
python -m backend.services.satellite_observations

# Frontend type-check & production bundle
cd frontend && npm run build
```

---

## Environment & Production Notes

Configure using [backend/.env.example](backend/.env.example) and [frontend/.env.example](frontend/.env.example):
- `TIDEPROOF_ENV=production` requires `TIDEPROOF_JWT_SECRET` (`>= 32` chars) and explicit `TIDEPROOF_CORS_ORIGINS`.
- Point `TIDEPROOF_DB_PATH` and `TIDEPROOF_UPLOAD_DIR` to persistent storage (`Dockerfile`, `render.yaml`, `Procfile` included).
- Set `TIDEPROOF_SERVE_FRONTEND=true` only if serving `frontend/dist` directly from FastAPI.

---

## Scientific Scope & Limitations

- **Demo Records:** `CLM-2024-001` through `CLM-2024-024` are synthetic test polygons (`claim_provenance_type: "synthetic_demo_record"`) evaluated honestly against real Sentinel-2 imagery; they are not verified field plantations.
- **Sensor Limits:** 10 m Sentinel-2 resolution cannot reliably resolve narrow strips (`< 0.4 ha`) or juvenile saplings (`< 14 months`).
- **Carbon Accounting:** Optical reflectance cannot measure below-ground sediment organic carbon or separate natural recruitment from manual planting; indicative carbon bounds are withheld unless a plot is `CONSISTENT`.
- **Ledger Anchoring:** The SQLite SHA-256 chain is tamper-evident locally and requires external head-hash anchoring to detect full database replacement.
