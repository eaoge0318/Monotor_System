import threading
import sqlite3
from datetime import datetime, timedelta
from db_helpers import _read_json, _write_json, _build_conn_str, DB_CONN_FILE, BASE_DIR

MONITOR_CFG_FILE = BASE_DIR / "data" / "monitor_config.json"
ALERTS_DB        = BASE_DIR / "data" / "alerts.db"

_EMPTY_CFG = {"enabled": False, "groups": []}


def _init_db():
    with sqlite3.connect(str(ALERTS_DB)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                triggered_at TEXT    NOT NULL,
                group_id     TEXT,
                group_name   TEXT,
                table_name   TEXT,
                column_name  TEXT,
                window_avg   REAL,
                lower_limit  REAL,
                upper_limit  REAL,
                spec_type    TEXT,
                deviation    REAL
            )
        """)
        for idx_sql in [
            "CREATE INDEX IF NOT EXISTS ix_alerts_triggered "
            "ON alerts(triggered_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_alerts_group_triggered "
            "ON alerts(group_id, triggered_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_alerts_col "
            "ON alerts(column_name, triggered_at DESC)",
        ]:
            try:
                conn.execute(idx_sql)
            except Exception:
                pass


def _build_display_names(sources):
    """
    Build internal keys for all fields across all sources.
    Unique column names: key = column (e.g. "tag003")
    Duplicate column names: key = "S{i+1}:column" (e.g. "S1:tag003", "S2:tag003")
    Returns list of (src, actual_column, key).
    """
    col_counts = {}
    for src in sources:
        for f in src.get("fields", []):
            c = f["column"]
            col_counts[c] = col_counts.get(c, 0) + 1

    result = []
    for si, src in enumerate(sources):
        for f in src.get("fields", []):
            c = f["column"]
            key = f"S{si+1}:{c}" if col_counts[c] > 1 else c
            result.append((src, c, key))
    return result


def _parse_sim_time(s):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(f"Cannot parse sim_time: {s}")


class MonitorEngine:
    def __init__(self):
        self._group_threads = {}   # group_id -> Thread
        self._group_stops   = {}   # group_id -> Event
        self._group_running = {}   # group_id -> bool
        self._lock = threading.Lock()
        _init_db()

    # ── Control ──────────────────────────────────────────────────────────────
    def start(self):
        """Start all groups."""
        cfg = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
        for group in cfg.get("groups", []):
            gid = group.get("id")
            if gid:
                self.start_group(gid)

    def stop(self):
        """Stop all groups."""
        for gid in list(self._group_running.keys()):
            if self._group_running.get(gid):
                self.stop_group(gid)

    def start_group(self, group_id):
        with self._lock:
            if self._group_running.get(group_id):
                return
            stop_event = threading.Event()
            self._group_stops[group_id]   = stop_event
            self._group_running[group_id] = True
        t = threading.Thread(target=self._run_group, args=(group_id, stop_event), daemon=True)
        with self._lock:
            self._group_threads[group_id] = t
        t.start()
        print(f"[Monitor] group {group_id} started", flush=True)

    def stop_group(self, group_id):
        ev = self._group_stops.get(group_id)
        if ev:
            ev.set()
        with self._lock:
            self._group_running[group_id] = False
        print(f"[Monitor] group {group_id} stopped", flush=True)

    def is_running(self):
        return any(self._group_running.values())

    def is_group_running(self, group_id):
        return bool(self._group_running.get(group_id, False))

    def get_all_status(self):
        return dict(self._group_running)

    # ── Per-group loop ────────────────────────────────────────────────────────
    def _run_group(self, group_id, stop_event):
        while not stop_event.is_set():
            cfg    = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
            groups = cfg.get("groups", [])
            group  = next((g for g in groups if g.get("id") == group_id), None)
            if not group:
                print(f"[Monitor] group {group_id} not found in config, stopping", flush=True)
                break

            interval_sec = max(5, int(group.get("interval_sec") or 15))
            t2_window    = max(1, int(group.get("t2_window") or 30))
            t2_cfg       = {"window": t2_window}
            sim_mode     = bool(group.get("sim_mode", False))
            # sim_current_time tracks running position; falls back to sim_start_time
            sim_time_str = (group.get("sim_current_time") or group.get("sim_start_time") or "").strip()

            if sim_mode and sim_time_str:
                time_expr = f"CONVERT(DATETIME, '{sim_time_str}')"
                now_str   = sim_time_str
                print(f"[Monitor] '{group.get('name')}' sim time={sim_time_str}", flush=True)
            else:
                time_expr = "GETDATE()"
                now_str   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            all_conns = _read_json(DB_CONN_FILE, [])
            try:
                self._check_group(group, all_conns, t2_cfg, time_expr, now_str)
            except Exception as e:
                print(f"[Monitor] group '{group.get('name')}' error: {e}", flush=True)

            # Advance sim time for this group only
            if sim_mode and sim_time_str:
                try:
                    new_dt = _parse_sim_time(sim_time_str) + timedelta(seconds=interval_sec)
                    cfg2   = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
                    for g in cfg2.get("groups", []):
                        if g.get("id") == group_id:
                            g["sim_current_time"] = new_dt.strftime("%Y-%m-%d %H:%M:%S")
                            break
                    _write_json(MONITOR_CFG_FILE, cfg2)
                except Exception as e:
                    print(f"[Monitor] '{group.get('name')}' sim_time advance error: {e}", flush=True)

            stop_event.wait(interval_sec)

        with self._lock:
            self._group_running[group_id] = False
        print(f"[Monitor] group {group_id} thread exiting", flush=True)

    # ── Per-group check ───────────────────────────────────────────────────────
    def _check_group(self, group, all_conns, t2_cfg=None, time_expr="GETDATE()", now_str=None):
        if now_str is None:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sources = group.get("sources") or []
        if not sources:
            sources = [{
                "connection_id": group.get("connection_id"),
                "schema":        group.get("schema", "dbo"),
                "table":         group.get("table", ""),
                "time_col":      group.get("time_col", ""),
                "fields":        group.get("fields", []),
            }]

        for src in sources:
            conn_id = src.get("connection_id")
            conn    = next((c for c in all_conns if c.get("id") == conn_id), None)
            if not conn:
                continue
            if not src.get("table") or not src.get("time_col") or not src.get("fields"):
                continue
            try:
                self._check_source_alerts(src, conn, group, time_expr)
            except Exception as e:
                print(f"[Monitor] alerts '{src.get('table')}' in '{group.get('name')}': {e}", flush=True)

        try:
            self._compute_unified_t2(sources, all_conns, group, t2_cfg, time_expr, now_str)
        except Exception as e:
            print(f"[Monitor] unified T² '{group.get('name')}': {e}", flush=True)

    # ── Per-source: individual field alerts only ──────────────────────────────
    def _check_source_alerts(self, src, conn, group, time_expr="GETDATE()"):
        import pyodbc

        schema   = src.get("schema", "dbo")
        table    = src.get("table", "")
        time_col = src.get("time_col", "")
        fields   = src.get("fields", [])
        tbl      = f"[{schema}].[{table}]"
        conn_str = _build_conn_str(conn)

        with pyodbc.connect(conn_str, timeout=30) as db_conn:
            cur = db_conn.cursor()

            field_cols = [f["column"] for f in fields]
            sel = ", ".join(
                f"TRY_CAST([{c}] AS FLOAT) AS [{c}]" for c in field_cols
            )
            cur.execute(
                f"SELECT TOP 1 [{time_col}], {sel} FROM {tbl} "
                f"WHERE [{time_col}] IS NOT NULL AND [{time_col}] <= {time_expr} "
                f"ORDER BY [{time_col}] DESC"
            )
            row = cur.fetchone()
            if not row:
                return

            col_names = [d[0] for d in cur.description]
            latest    = {col_names[i]: row[i] for i in range(1, len(col_names))}
            now_str   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            for field in fields:
                col     = field["column"]
                avg_val = latest.get(col)
                if avg_val is None:
                    continue
                avg_val = float(avg_val)

                spec_type = field.get("spec_type", "static")

                if spec_type == "static":
                    lo    = field.get("lower")
                    hi    = field.get("upper")
                    lower = float(lo) if lo not in (None, "") else None
                    upper = float(hi) if hi not in (None, "") else None
                else:
                    n  = int(field.get("dynamic_n", 100))
                    k  = float(field.get("dynamic_k", 3.0))
                    cur2 = db_conn.cursor()
                    cur2.execute(
                        f"SELECT TOP {n} TRY_CAST([{col}] AS FLOAT) FROM {tbl} "
                        f"WHERE [{time_col}] IS NOT NULL AND [{time_col}] <= {time_expr} "
                        f"ORDER BY [{time_col}] DESC"
                    )
                    vals = [r[0] for r in cur2.fetchall() if r[0] is not None]
                    if len(vals) < 2:
                        continue
                    mu    = sum(vals) / len(vals)
                    sigma = (sum((x - mu) ** 2 for x in vals) / (len(vals) - 1)) ** 0.5
                    lower = mu - k * sigma
                    upper = mu + k * sigma

                out_of_spec = False
                deviation   = 0.0
                if upper is not None and avg_val > upper:
                    out_of_spec = True
                    deviation   = avg_val - upper
                elif lower is not None and avg_val < lower:
                    out_of_spec = True
                    deviation   = avg_val - lower

                if out_of_spec:
                    with sqlite3.connect(str(ALERTS_DB)) as adb:
                        adb.execute(
                            "INSERT INTO alerts "
                            "(triggered_at, group_id, group_name, table_name, column_name, "
                            " window_avg, lower_limit, upper_limit, spec_type, deviation) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (
                                now_str,
                                group.get("id"),
                                group.get("name"),
                                table, col,
                                round(avg_val, 4),
                                round(lower, 4) if lower is not None else None,
                                round(upper, 4) if upper is not None else None,
                                spec_type,
                                round(deviation, 4),
                            )
                        )

    # ── Unified T² across all sources ─────────────────────────────────────────
    def _compute_unified_t2(self, sources, all_conns, group, t2_cfg, time_expr, now_str=None):
        import pyodbc
        import numpy as np
        from collections import defaultdict
        from t2_utils import compute_t2, save_t2

        if now_str is None:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if t2_cfg is None:
            t2_cfg = {}
        t2_mins = max(1, int(t2_cfg.get("window", 30))) if t2_cfg else 30

        all_fields    = _build_display_names(sources)
        display_names = [af[2] for af in all_fields]
        if len(display_names) < 2:
            return

        window_by_minute = {}
        raw_vals = {dn: [] for dn in display_names}

        conn_groups = defaultdict(list)
        for src, col, dname in all_fields:
            conn_groups[src.get("connection_id")].append((src, col, dname))

        for conn_id, items in conn_groups.items():
            conn = next((c for c in all_conns if c.get("id") == conn_id), None)
            if not conn:
                continue

            tbl_groups = defaultdict(list)
            for src, col, dname in items:
                key = (src.get("schema","dbo"), src.get("table",""), src.get("time_col",""))
                tbl_groups[key].append((col, dname))

            with pyodbc.connect(_build_conn_str(conn), timeout=30) as db_conn:
                for (schema, table, time_col), fields_for_tbl in tbl_groups.items():
                    if not table or not time_col:
                        return
                    cols   = [f[0] for f in fields_for_tbl]
                    dnames = [f[1] for f in fields_for_tbl]
                    tbl    = f"[{schema}].[{table}]"

                    avg_sel = ", ".join(
                        f"AVG(TRY_CAST([{c}] AS FLOAT)) AS [{c}]" for c in cols
                    )
                    cur = db_conn.cursor()
                    cur.execute(
                        f"SELECT "
                        f"  CONVERT(VARCHAR(16), DATEADD(MINUTE, DATEDIFF(MINUTE, 0, [{time_col}]), 0), 120) AS minute_ts, "
                        f"  {avg_sel} "
                        f"FROM {tbl} "
                        f"WHERE [{time_col}] >= DATEADD(MINUTE, -{t2_mins}, {time_expr}) "
                        f"  AND [{time_col}] <= {time_expr} "
                        f"GROUP BY DATEADD(MINUTE, DATEDIFF(MINUTE, 0, [{time_col}]), 0) "
                        f"ORDER BY minute_ts"
                    )
                    for r in cur.fetchall():
                        ts_key = str(r[0])
                        if ts_key not in window_by_minute:
                            window_by_minute[ts_key] = {}
                        for i, dname in enumerate(dnames):
                            v = r[i + 1]
                            window_by_minute[ts_key][dname] = float(v) if v is not None else None
                    cur.close()

                    raw_sel = ", ".join(
                        f"TRY_CAST([{c}] AS FLOAT) AS [{c}]" for c in cols
                    )
                    cur2 = db_conn.cursor()
                    cur2.execute(
                        f"SELECT {raw_sel} FROM {tbl} "
                        f"WHERE [{time_col}] >= DATEADD(MINUTE, -{t2_mins}, {time_expr}) "
                        f"  AND [{time_col}] <= {time_expr} "
                        f"  AND [{time_col}] IS NOT NULL"
                    )
                    for r in cur2.fetchall():
                        for i, dname in enumerate(dnames):
                            v = r[i]
                            if v is not None:
                                raw_vals[dname].append(float(v))
                    cur2.close()

        src_minute_counts = {}
        for src, col, dname in all_fields:
            key = f"{src.get('table')}({src.get('time_col')})"
            if key not in src_minute_counts:
                src_minute_counts[key] = sum(
                    1 for vals in window_by_minute.values() if vals.get(dname) is not None
                )

        common_minutes = sorted([
            ts for ts, vals in window_by_minute.items()
            if all(vals.get(dn) is not None for dn in display_names)
        ])

        src_info = ", ".join(f"{k}={v}筆" for k, v in src_minute_counts.items())
        print(f"[Monitor] unified T² '{group.get('name')}': "
              f"各來源分鐘數 [{src_info}] → 共同分鐘={len(common_minutes)} p={len(display_names)}",
              flush=True)

        if len(common_minutes) < 3:
            return

        win_arr = np.array(
            [[window_by_minute[ts][dn] for dn in display_names] for ts in common_minutes],
            dtype=float
        )

        mask      = ~np.isnan(win_arr).any(axis=1)
        win_clean = win_arr[mask]
        if len(win_clean) < 3:
            return

        cur_vec     = win_clean[-1]
        grand_mean  = np.mean(win_clean, axis=0)
        grand_sigma = np.std(win_clean, axis=0, ddof=1)
        grand_sigma = np.where(grand_sigma < 1e-9, 1.0, grand_sigma)

        t2_result = compute_t2(win_clean, cur_vec,
                               field_names=display_names,
                               grand_mean=grand_mean,
                               grand_sigma=grand_sigma)

        if t2_result.get("valid"):
            save_t2(now_str, group.get("id"), group.get("name"),
                    t2_result, len(win_clean), field_names=display_names)
            print(f"[Monitor] T² {group.get('name')} unified "
                  f"p={len(display_names)} N={len(win_clean)}: "
                  f"T²={t2_result.get('t2')} status={t2_result.get('status')}",
                  flush=True)
        else:
            print(f"[Monitor] unified T² '{group.get('name')}': "
                  f"compute_t2 失敗 — {t2_result.get('reason','?')} "
                  f"N={len(win_clean)} p={len(display_names)}", flush=True)


engine = MonitorEngine()
