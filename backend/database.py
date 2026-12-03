"""SQLite database configuration, schema initialization, and connection helpers for TideProof."""

import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.getenv("TIDEPROOF_DB_PATH", Path(__file__).resolve().parent / "tideproof.db"))

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_code TEXT UNIQUE NOT NULL,
    organization_name TEXT NOT NULL,
    community_name TEXT NOT NULL,
    site_name TEXT NOT NULL,
    region TEXT NOT NULL,
    claimed_planting_date TEXT NOT NULL,
    area_hectares REAL NOT NULL,
    geometry_geojson TEXT NOT NULL,
    gmw_pre_restoration_cover_pct REAL NOT NULL,
    cloud_cover_pct REAL NOT NULL,
    observation_count INTEGER NOT NULL,
    community_notes TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS satellite_fetch_jobs (
    claim_code TEXT PRIMARY KEY REFERENCES claims(claim_code) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_run REAL NOT NULL,
    lease_token TEXT,
    last_duration_ms INTEGER,
    completed_runs INTEGER NOT NULL DEFAULT 0,
    recovered_runs INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_satellite_fetch_due ON satellite_fetch_jobs(next_run);

CREATE TABLE IF NOT EXISTS time_series (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    plot_type TEXT NOT NULL CHECK (plot_type IN ('claim', 'control_pool')),
    control_id TEXT,
    ndvi REAL NOT NULL,
    mndwi REAL NOT NULL,
    valid_pixel_ratio REAL NOT NULL DEFAULT 0.90,
    FOREIGN KEY (claim_id) REFERENCES claims(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS gmw_baseline (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gmw_id TEXT UNIQUE NOT NULL,
    baseline_year INTEGER NOT NULL,
    area_ha REAL NOT NULL,
    geometry_geojson TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL,
    source_name TEXT NOT NULL,
    area_hectares REAL NOT NULL,
    sapling_count INTEGER NOT NULL,
    claimed_planting_date TEXT NOT NULL,
    notes TEXT NOT NULL,
    FOREIGN KEY (claim_id) REFERENCES claims(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    block_index INTEGER UNIQUE NOT NULL,
    claim_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    editor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    previous_hash TEXT NOT NULL,
    block_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE,
    display_name TEXT NOT NULL,
    organization TEXT NOT NULL,
    authorized_organizations TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL CHECK (role IN ('community_lead', 'field_auditor', 'carbon_buyer', 'admin')),
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS app_config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    description TEXT NOT NULL,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_code TEXT NOT NULL,
    requested_by_username TEXT NOT NULL,
    requested_by_display_name TEXT NOT NULL,
    requested_by_role TEXT NOT NULL,
    request_note TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'SUBMITTED', 'RESOLVED')),
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT
);

CREATE TABLE IF NOT EXISTS verification_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_code TEXT NOT NULL,
    author_username TEXT NOT NULL,
    author_display_name TEXT NOT NULL,
    author_role TEXT NOT NULL,
    entry_kind TEXT NOT NULL CHECK (entry_kind IN ('NOTE', 'DECISION')),
    official_decision TEXT CHECK (
        official_decision IN (
            'APPROVED_CONSISTENT',
            'REJECTED_CONTRADICTED',
            'NEEDS_ADDITIONAL_EVIDENCE',
            'ESCALATED_DISPUTED'
        ) OR official_decision IS NULL
    ),
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inspection_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_code TEXT NOT NULL,
    scheduled_date TEXT NOT NULL,
    assigned_inspector TEXT NOT NULL,
    priority_note TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'SCHEDULED' CHECK (status IN ('SCHEDULED', 'IN_PROGRESS', 'COMPLETED', 'CANCELLED')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    observed_survival_pct REAL,
    inspection_notes TEXT
);

CREATE TABLE IF NOT EXISTS evidence_uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_code TEXT NOT NULL,
    uploaded_by_user_id INTEGER NOT NULL,
    uploaded_by_username TEXT NOT NULL,
    uploaded_by_display_name TEXT NOT NULL,
    uploaded_by_org TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    stored_filename TEXT UNIQUE NOT NULL,
    content_type TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL,
    sha256_hash TEXT NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claim_workflow_state (
    claim_code TEXT PRIMARY KEY,
    community_photo_count INTEGER NOT NULL DEFAULT 0,
    community_survival_notes TEXT,
    community_submitted_by TEXT,
    community_submitted_at TEXT,
    reconciliation_signed_off INTEGER NOT NULL DEFAULT 0,
    reconciliation_signed_off_by TEXT,
    reconciliation_signed_off_at TEXT,
    reconciliation_signoff_note TEXT,
    last_inspection_by TEXT,
    last_inspection_at TEXT,
    last_inspection_notes TEXT,
    last_inspection_survival_pct REAL
);

CREATE INDEX IF NOT EXISTS idx_claims_code ON claims(claim_code);
CREATE INDEX IF NOT EXISTS idx_ts_claim_plot_date ON time_series(claim_id, plot_type, date);
CREATE INDEX IF NOT EXISTS idx_ts_control_id ON time_series(control_id);
CREATE INDEX IF NOT EXISTS idx_sources_claim ON source_records(claim_id);
CREATE INDEX IF NOT EXISTS idx_ledger_block ON audit_ledger(block_index);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
CREATE INDEX IF NOT EXISTS idx_evidence_req_claim ON evidence_requests(claim_code);
CREATE INDEX IF NOT EXISTS idx_verif_dec_claim ON verification_decisions(claim_code);
CREATE INDEX IF NOT EXISTS idx_insp_sched_claim ON inspection_schedules(claim_code);
CREATE INDEX IF NOT EXISTS idx_evidence_uploads_claim ON evidence_uploads(claim_code);
"""


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Return a SQLite connection with row factory and foreign keys enabled."""
    target_path = db_path or DB_PATH
    conn = sqlite3.connect(target_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def run_migrations(db_path: Path | None = None) -> None:
    """Safely migrate existing SQLite database in-place without dropping records."""
    from datetime import datetime, timezone
    import hashlib
    import secrets

    target_path = Path(db_path) if db_path else DB_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    bundled_db = Path(__file__).resolve().parent / "tideproof.db"
    if not target_path.exists() and bundled_db.exists() and target_path.resolve() != bundled_db.resolve():
        import shutil
        shutil.copy2(bundled_db, target_path)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _hash_pw(password: str) -> str:
        salt = secrets.token_hex(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return f"pbkdf2_sha256$120000${salt}${dk.hex()}"

    with get_connection(target_path) as conn:
        # Ensure all new tables exist
        conn.executescript(SCHEMA_SQL)

        # 1. Safely migrate claims table columns if missing
        claim_cols = {row["name"] for row in conn.execute("PRAGMA table_info(claims)").fetchall()}
        alter_claims = [
            ("submitted_by_user_id", "INTEGER"),
            ("submitted_by_username", "TEXT"),
            ("is_user_submitted", "INTEGER NOT NULL DEFAULT 0"),
            ("created_at", "TEXT"),
            ("species", "TEXT"),
            ("planting_method", "TEXT"),
        ]
        for col_name, col_def in alter_claims:
            if col_name not in claim_cols:
                conn.execute(f"ALTER TABLE claims ADD COLUMN {col_name} {col_def}")

        # 2. Safely migrate users table if missing admin role or new columns
        users_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        users_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        needs_user_rebuild = (
            users_sql_row is not None
            and (
                "'admin'" not in (users_sql_row["sql"] or "")
                or "email" not in users_cols
                or "is_active" not in users_cols
                or "authorized_organizations" not in users_cols
            )
        )
        if needs_user_rebuild:
            existing_users = [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY id").fetchall()]
            conn.execute("DROP TABLE IF EXISTS users_migrated")
            conn.execute(
                """
                CREATE TABLE users_migrated (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    email TEXT UNIQUE,
                    display_name TEXT NOT NULL,
                    organization TEXT NOT NULL,
                    authorized_organizations TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL CHECK (role IN ('community_lead', 'field_auditor', 'carbon_buyer', 'admin')),
                    password_hash TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            for u in existing_users:
                uname = u["username"]
                default_email = u.get("email") or f"{uname}@tideproof.local"
                auth_orgs = u.get("authorized_organizations") or u["organization"]
                if uname == "shg_lead" and "Delta Green Initiative" not in auth_orgs:
                    auth_orgs = f"{u['organization']},Delta Green Initiative"
                conn.execute(
                    """
                    INSERT INTO users_migrated (
                        id, username, email, display_name, organization,
                        authorized_organizations, role, password_hash, is_active, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["id"],
                        uname,
                        default_email,
                        u["display_name"],
                        u["organization"],
                        auth_orgs,
                        u["role"],
                        u["password_hash"],
                        int(u.get("is_active", 1)),
                        u["created_at"],
                    ),
                )
            conn.execute("DROP TABLE users")
            conn.execute("ALTER TABLE users_migrated RENAME TO users")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")

        # Ensure demo shg_lead keeps authorized access to its demo orgs without broadening other community users
        conn.execute(
            """
            UPDATE users
            SET authorized_organizations = ?
            WHERE username = 'shg_lead' AND (authorized_organizations = '' OR authorized_organizations = ?)
            """,
            ("Pichavaram Women's SHG,Delta Green Initiative", "Pichavaram Women's SHG"),
        )

        # 3. Seed admin account if missing (respecting production password configuration)
        admin_exists = conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        if admin_exists is None:
            env_mode = os.getenv("TIDEPROOF_ENV", "development").strip().lower()
            admin_pw = os.getenv("TIDEPROOF_ADMIN_PASSWORD") or (
                None if env_mode == "production" else "tideproof-admin-2026"
            )
            if admin_pw:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users (
                        username, email, display_name, organization,
                        authorized_organizations, role, password_hash, is_active, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        "admin",
                        "admin@tideproof.local",
                        "S. Iyer",
                        "TideProof Platform Governance",
                        "TideProof Platform Governance",
                        "admin",
                        _hash_pw(admin_pw),
                        now_iso,
                    ),
                )

        # 4. Seed default application configurations idempotently
        default_configs = [
            ("allow_community_registration", "true", "Allow new community organizations to self-register", "system"),
            ("min_sufficiency_threshold", "55.0", "Minimum evidence sufficiency score (0-100) for verification", "system"),
            ("gmw_baseline_threshold_pct", "40.0", "Pre-restoration GMW canopy overlap contradiction threshold (%)", "system"),
            ("max_upload_mb", "10", "Maximum image evidence upload size per file (MB)", "system"),
            ("satellite_mode_label", "Offline Cached + STAC Metadata", "Displayed satellite provenance mode", "system"),
        ]
        for key, val, desc, upd_by in default_configs:
            conn.execute(
                """
                INSERT OR IGNORE INTO app_config (key, value, description, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, val, desc, upd_by, now_iso),
            )

        conn.commit()


def init_db(db_path: Path | None = None, reset: bool = False) -> Path:
    """Initialize the TideProof SQLite database schema."""
    target_path = Path(db_path) if db_path else DB_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)

    with get_connection(target_path) as conn:
        if reset:
            conn.executescript(
                """
                DROP TABLE IF EXISTS evidence_uploads;
                DROP TABLE IF EXISTS inspection_schedules;
                DROP TABLE IF EXISTS verification_decisions;
                DROP TABLE IF EXISTS evidence_requests;
                DROP TABLE IF EXISTS app_config;
                DROP TABLE IF EXISTS password_reset_tokens;
                DROP TABLE IF EXISTS claim_workflow_state;
                DROP TABLE IF EXISTS users;
                DROP TABLE IF EXISTS audit_ledger;
                DROP TABLE IF EXISTS source_records;
                DROP TABLE IF EXISTS time_series;
                DROP TABLE IF EXISTS claims;
                DROP TABLE IF EXISTS gmw_baseline;
                """
            )
        conn.executescript(SCHEMA_SQL)
        conn.commit()

    run_migrations(target_path)
    return target_path


if __name__ == "__main__":
    initialized_path = init_db()
    print(f"Initialized TideProof SQLite database at {initialized_path}")
