import json
import numpy as np
from scipy import stats
import sqlite3
from datetime import datetime
from pathlib import Path
from db_helpers import BASE_DIR

T2_DB = BASE_DIR / "data" / "t2_records.db"


def _init_t2_db():
    with sqlite3.connect(str(T2_DB)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS t2_records (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                written_at    TEXT    NOT NULL,
                recorded_at   TEXT    NOT NULL,
                group_id      TEXT,
                group_name    TEXT,
                t2_value      REAL,
                ucl_95        REAL,
                ucl_99        REAL,
                status        TEXT,
                window_size   INTEGER,
                n_features    INTEGER,
                contributions TEXT
            )
        """)
        for col, defn in [("written_at", "TEXT"), ("contributions", "TEXT"),
                          ("n_comp", "INTEGER"), ("var_explained", "REAL"),
                          ("field_hash", "TEXT")]:
            try:
                conn.execute(f"ALTER TABLE t2_records ADD COLUMN {col} {defn}")
            except Exception:
                pass
        # Drop ALL unique indexes on t2_records that do NOT include field_hash.
        # (Old 2-column index on (group_id, recorded_at) blocks INSERT OR IGNORE for new rows.)
        _idx_rows = conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='t2_records' AND sql IS NOT NULL"
        ).fetchall()
        for _idx_name, _idx_sql in _idx_rows:
            if "UNIQUE" in (_idx_sql or "").upper() and "field_hash" not in (_idx_sql or ""):
                try:
                    conn.execute(f"DROP INDEX IF EXISTS [{_idx_name}]")
                    print(f"[T2] dropped old unique index: {_idx_name}", flush=True)
                except Exception:
                    pass
        # Unique index: (group_id, recorded_at, field_hash)
        # recorded_at is now monitoring-frequency precision (e.g. second),
        # so each monitoring cycle produces a distinct record.
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_t2_group_datats_v2 "
                "ON t2_records(group_id, recorded_at, field_hash)"
            )
        except Exception:
            pass
        # Performance indexes
        for idx_sql in [
            # fetch_latest_t2 / fetch_t2_history: WHERE group_id+field_hash ORDER BY written_at
            "CREATE INDEX IF NOT EXISTS ix_t2_group_hash_written "
            "ON t2_records(group_id, field_hash, written_at DESC)",
            # api_t2_records time-range queries: WHERE group_id + recorded_at range + status
            "CREATE INDEX IF NOT EXISTS ix_t2_group_recorded "
            "ON t2_records(group_id, recorded_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_t2_recorded "
            "ON t2_records(recorded_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_t2_status "
            "ON t2_records(status, recorded_at DESC)",
        ]:
            try:
                conn.execute(idx_sql)
            except Exception:
                pass


_init_t2_db()


def compute_t2(window: np.ndarray, current: np.ndarray,
               field_names: list = None,
               grand_mean: np.ndarray = None,
               grand_sigma: np.ndarray = None) -> dict:
    """
    Hotelling T² using PCA decomposition.

    Normalization strategy:
      - If grand_mean + grand_sigma provided: standardize using those statistics.
        grand_mean  = mean of ALL raw rows in the 100-minute window.
        grand_sigma = std (ddof=1) of ALL raw rows in the 100-minute window.
      - Otherwise: center by window mean only (no scaling).

    Steps:
      1. Standardize window and current
      2. PCA → n_comp = min(p, N-1, 10)
      3. T² = Σ (score_i)² / λ_i  in PC space
      4. UCL via Chi-Square with df = n_comp
      5. Contributions mapped back to original feature space
    """
    from sklearn.decomposition import PCA

    if window.ndim != 2 or current.ndim != 1:
        return {"valid": False, "reason": "維度錯誤"}

    N, p = window.shape
    if p < 2:
        return {"valid": False, "reason": "至少需要 2 個欄位"}
    if N < 5:
        return {"valid": False, "reason": f"窗口資料不足（目前 {N} 筆，至少需要 5 筆）"}

    # When p >= N (more features than samples), PCA is capped at N-1 components.
    # Cap further at 100 to keep computation tractable for very wide datasets.
    max_comp = min(p, N - 1, 100)

    if grand_mean is not None and grand_sigma is not None:
        # Standardize with raw-data statistics — sigma includes full cyclical amplitude
        sigma = np.where(grand_sigma < 1e-9, 1.0, grand_sigma)
        window_scaled  = (window  - grand_mean) / sigma
        current_scaled = (current - grand_mean) / sigma
    else:
        # Fallback: center by window mean only
        mu             = window.mean(axis=0)
        window_scaled  = window  - mu
        current_scaled = current - mu

    # Fit PCA capped at max_comp, then keep only components needed to reach 95% variance
    pca_full = PCA(n_components=max_comp)
    pca_full.fit(window_scaled)
    cum_var = np.cumsum(pca_full.explained_variance_ratio_)
    n_comp  = max(2, int(np.searchsorted(cum_var, 0.95) + 1))
    n_comp  = min(n_comp, max_comp)

    eigenvalues   = pca_full.explained_variance_[:n_comp]
    loadings      = pca_full.components_[:n_comp]
    var_explained = float(cum_var[n_comp - 1])

    current_score = (loadings @ current_scaled)          # shape (n_comp,)
    t2 = float(np.sum((current_score ** 2) / eigenvalues))

    ucl_95 = float(stats.chi2.ppf(0.95, df=n_comp))
    ucl_99 = float(stats.chi2.ppf(0.99, df=n_comp))

    if t2 > ucl_99:
        status = "alert"
    elif t2 > ucl_95:
        status = "warn"
    else:
        status = "ok"

    weights       = current_score / eigenvalues          # shape (n_comp,)
    cont_original = (weights @ loadings) * current_scaled  # shape (p,)

    contributions = []
    for i in range(p):
        name = field_names[i] if field_names and i < len(field_names) else f"f{i}"
        contributions.append({"column": name, "z": round(float(cont_original[i]), 3)})
    contributions.sort(key=lambda x: abs(x["z"]), reverse=True)

    return {
        "valid":         True,
        "t2":            round(t2,     4),
        "ucl_95":        round(ucl_95, 4),
        "ucl_99":        round(ucl_99, 4),
        "status":        status,
        "n":             int(N),
        "p":             int(p),
        "n_comp":        int(n_comp),
        "var_explained": round(var_explained * 100, 1),
        "contributions": contributions,       # all fields stored; UI slices top-N
    }


def make_field_hash(field_names: list) -> str:
    """Stable identifier for a field combination: sorted, comma-joined."""
    return ",".join(sorted(field_names)) if field_names else ""


def save_t2(recorded_at: str, group_id: str, group_name: str, result: dict,
            window_size: int, field_names: list = None):
    """
    recorded_at : data timestamp (from MSSQL row)
    field_hash  : sorted field names — together with group_id+recorded_at forms the unique key,
                  so different field combinations on the same data row are stored separately.
    written_at  : wall-clock time of insertion — used for ordering / display
    """
    if not result.get("valid"):
        return
    written_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    contributions_json = json.dumps(result.get("contributions", []), ensure_ascii=False)
    fhash = make_field_hash(field_names)
    with sqlite3.connect(str(T2_DB)) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO t2_records "
            "(written_at, recorded_at, group_id, group_name, t2_value, ucl_95, ucl_99, "
            " status, window_size, n_features, contributions, n_comp, var_explained, field_hash) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                written_at,
                recorded_at,
                group_id,
                group_name,
                result["t2"],
                result["ucl_95"],
                result["ucl_99"],
                result["status"],
                window_size,
                result["p"],
                contributions_json,
                result.get("n_comp"),
                result.get("var_explained"),
                fhash,
            )
        )


def fetch_latest_t2(group_id: str, field_hash: str = None) -> dict:
    """Return the most-recently written T² record for a group (optionally filtered by field_hash)."""
    try:
        with sqlite3.connect(str(T2_DB)) as conn:
            conn.row_factory = sqlite3.Row
            if field_hash is not None:
                row = conn.execute(
                    "SELECT written_at, recorded_at, t2_value, ucl_95, ucl_99, status, "
                    "       window_size, n_features, contributions, n_comp, var_explained, field_hash "
                    "FROM t2_records WHERE group_id = ? AND field_hash = ? "
                    "ORDER BY written_at DESC LIMIT 1",
                    (group_id, field_hash)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT written_at, recorded_at, t2_value, ucl_95, ucl_99, status, "
                    "       window_size, n_features, contributions, n_comp, var_explained, field_hash "
                    "FROM t2_records WHERE group_id = ? "
                    "ORDER BY written_at DESC LIMIT 1",
                    (group_id,)
                ).fetchone()
        if not row:
            return {}
        d = dict(row)
        try:
            d["contributions"] = json.loads(d["contributions"]) if d["contributions"] else []
        except Exception:
            d["contributions"] = []
        return d
    except Exception:
        return {}


def fetch_t2_history(group_id: str, limit: int = 60, field_hash: str = None) -> list:
    """Return recent T² records ordered chronologically (oldest first)."""
    try:
        with sqlite3.connect(str(T2_DB)) as conn:
            conn.row_factory = sqlite3.Row
            if field_hash is not None:
                rows = conn.execute(
                    "SELECT written_at, recorded_at, t2_value, ucl_95, ucl_99, status, contributions "
                    "FROM t2_records WHERE group_id = ? AND field_hash = ? "
                    "ORDER BY written_at DESC LIMIT ?",
                    (group_id, field_hash, limit)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT written_at, recorded_at, t2_value, ucl_95, ucl_99, status, contributions "
                    "FROM t2_records WHERE group_id = ? "
                    "ORDER BY written_at DESC LIMIT ?",
                    (group_id, limit)
                ).fetchall()
        result = []
        for r in reversed(rows):
            d = dict(r)
            try:
                d["contributions"] = json.loads(d["contributions"]) if d["contributions"] else []
            except Exception:
                d["contributions"] = []
            result.append(d)
        return result
    except Exception:
        return []
