import threading
from datetime import datetime
from db_helpers import _read_json, _build_conn_str, DB_CONN_FILE, BASE_DIR

SIM_CFG_FILE = BASE_DIR / "data" / "sim_config.json"


class SimEngine:
    def __init__(self):
        self._thread     = None
        self._stop_event = threading.Event()
        self._running    = False
        self._stats      = {"rows_inserted": 0, "last_at": None, "error": None, "target_table": None}

    # ── Control ───────────────────────────────────────────────────────────────
    def start(self, cfg):
        if self._running:
            return
        self._cfg        = cfg
        self._stats      = {"rows_inserted": 0, "last_at": None, "error": None,
                            "target_table": cfg.get("target_table", "")}
        self._stop_event.clear()
        self._thread     = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._running    = True
        print("[Sim] engine started", flush=True)

    def stop(self):
        self._stop_event.set()
        self._running = False
        print("[Sim] engine stopped", flush=True)

    def is_running(self):
        return self._running

    def get_status(self):
        return {**self._stats, "running": self._running}

    # ── Main ──────────────────────────────────────────────────────────────────
    def _run(self):
        try:
            self._do_run()
        except Exception as e:
            self._stats["error"] = str(e)
            self._running = False
            print(f"[Sim] error: {e}", flush=True)

    def _do_run(self):
        import pyodbc
        cfg = self._cfg

        all_conns    = _read_json(DB_CONN_FILE, [])
        conn_cfg     = next((c for c in all_conns if c["id"] == cfg["connection_id"]), None)
        if not conn_cfg:
            raise ValueError("找不到連線設定")

        conn_str     = _build_conn_str(conn_cfg)
        src_schema   = cfg["schema"]
        src_table    = cfg["table"]
        time_col     = cfg["time_col"]
        interval_sec = max(0.5, float(cfg.get("interval_sec", 1)))
        tgt_schema   = cfg.get("target_schema") or src_schema
        tgt_table    = cfg.get("target_table")  or (src_table + "_sim")
        fetch_limit  = max(100, int(cfg.get("fetch_limit", 1000)))

        self._stats["target_table"] = f"{tgt_schema}.{tgt_table}"

        with pyodbc.connect(conn_str, timeout=30, autocommit=False) as db:
            cur = db.cursor()

            # ── Non-identity columns ──────────────────────────────────────────
            cur.execute(f"""
                SELECT c.name
                FROM sys.columns c
                WHERE c.object_id = OBJECT_ID('[{src_schema}].[{src_table}]')
                  AND c.is_identity = 0
                ORDER BY c.column_id
            """)
            cols = [r[0] for r in cur.fetchall()]
            if not cols:
                raise ValueError("無法取得欄位資訊")
            if time_col not in cols:
                raise ValueError(f"時間欄位 '{time_col}' 未在非識別欄位中")

            col_list = ", ".join(f"[{c}]" for c in cols)

            # ── Create target table if needed ─────────────────────────────────
            cur.execute(f"""
                IF OBJECT_ID('[{tgt_schema}].[{tgt_table}]', 'U') IS NULL
                BEGIN
                    SELECT TOP 0 {col_list}
                    INTO [{tgt_schema}].[{tgt_table}]
                    FROM [{src_schema}].[{src_table}]
                END
            """)
            db.commit()
            print(f"[Sim] target table: [{tgt_schema}].[{tgt_table}]", flush=True)

            # ── Fetch source rows ─────────────────────────────────────────────
            cur.execute(
                f"SELECT TOP {fetch_limit} {col_list} "
                f"FROM [{src_schema}].[{src_table}] ORDER BY [{time_col}] ASC"
            )
            rows = cur.fetchall()
            if not rows:
                raise ValueError("來源資料表無資料")
            print(f"[Sim] loaded {len(rows)} source rows", flush=True)

            time_idx   = cols.index(time_col)
            placeholders = ",".join(["?"] * len(cols))
            insert_sql = (
                f"INSERT INTO [{tgt_schema}].[{tgt_table}] ({col_list}) "
                f"VALUES ({placeholders})"
            )

            i = 0
            while not self._stop_event.is_set():
                row = list(rows[i % len(rows)])
                row[time_idx] = datetime.now()
                cur2 = db.cursor()
                cur2.execute(insert_sql, row)
                db.commit()
                i += 1
                self._stats["rows_inserted"] = i
                self._stats["last_at"]       = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._stop_event.wait(interval_sec)


sim_engine = SimEngine()
