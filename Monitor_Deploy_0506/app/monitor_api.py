import sqlite3
from flask import request, jsonify
from db_helpers import _read_json, _write_json, _build_conn_str, DB_CONN_FILE
from monitor_engine import engine, MONITOR_CFG_FILE, ALERTS_DB

_EMPTY_CFG = {"enabled": False, "groups": []}


def register_routes(app):

    # ── Connections list (for settings UI) ────────────────────────────────────
    @app.route("/api/monitor/connections", methods=["GET"])
    def api_monitor_connections():
        conns = _read_json(DB_CONN_FILE, [])
        return jsonify([
            {"id": c["id"], "name": c.get("name") or c.get("server", c["id"])}
            for c in conns
        ])

    # ── Monitor config ────────────────────────────────────────────────────────
    @app.route("/api/monitor/config", methods=["GET", "POST"])
    def api_monitor_config():
        if request.method == "GET":
            return jsonify(_read_json(MONITOR_CFG_FILE, _EMPTY_CFG))
        body = request.get_json(force=True, silent=True) or {}
        # Check if any running group's id is being removed/replaced
        running_ids = {gid for gid, r in engine.get_all_status().items() if r}
        new_ids     = {g.get("id") for g in body.get("groups", [])}
        blocked     = running_ids - new_ids
        if blocked:
            names = ", ".join(blocked)
            return jsonify({"ok": False,
                            "error": f"請先停止以下監控組再修改：{names}"}), 409
        _write_json(MONITOR_CFG_FILE, body)
        return jsonify({"ok": True})

    # ── Toggle start / stop all ───────────────────────────────────────────────
    @app.route("/api/monitor/toggle", methods=["POST"])
    def api_monitor_toggle():
        if engine.is_running():
            engine.stop()
        else:
            engine.start()
        status = engine.get_all_status()
        return jsonify({"running": engine.is_running(), "group_status": status})

    # ── Start / stop individual group ─────────────────────────────────────────
    @app.route("/api/monitor/start_group", methods=["POST"])
    def api_monitor_start_group():
        body     = request.get_json(force=True, silent=True) or {}
        group_id = body.get("group_id", "").strip()
        if not group_id:
            return jsonify({"ok": False, "error": "缺少 group_id"}), 400
        cfg    = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
        group  = next((g for g in cfg.get("groups", []) if g.get("id") == group_id), None)
        if not group:
            return jsonify({"ok": False, "error": "找不到監控組"}), 404
        # Reset sim_current_time to sim_start_time when (re)starting
        if group.get("sim_mode") and group.get("sim_start_time"):
            group["sim_current_time"] = group["sim_start_time"]
            _write_json(MONITOR_CFG_FILE, cfg)
        engine.start_group(group_id)
        return jsonify({"ok": True, "running": True})

    @app.route("/api/monitor/stop_group", methods=["POST"])
    def api_monitor_stop_group():
        body     = request.get_json(force=True, silent=True) or {}
        group_id = body.get("group_id", "").strip()
        if not group_id:
            return jsonify({"ok": False, "error": "缺少 group_id"}), 400
        engine.stop_group(group_id)
        return jsonify({"ok": True, "running": False})

    # ── Status ────────────────────────────────────────────────────────────────
    @app.route("/api/monitor/status", methods=["GET"])
    def api_monitor_status():
        status = engine.get_all_status()
        # Include sim_current_time for each group (so UI can display it)
        cfg    = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
        group_info = {}
        for g in cfg.get("groups", []):
            gid = g.get("id")
            if gid:
                group_info[gid] = {
                    "running":          status.get(gid, False),
                    "sim_mode":         bool(g.get("sim_mode", False)),
                    "sim_current_time": g.get("sim_current_time", "") or "",
                    "interval_sec":     g.get("interval_sec", 15),
                    "t2_window":        g.get("t2_window", 30),
                }
        return jsonify({"running": engine.is_running(), "groups": group_info})

    # ── Preview tables in a connection ───────────────────────────────────────
    @app.route("/api/monitor/preview_tables", methods=["POST"])
    def api_monitor_preview_tables():
        body    = request.get_json(force=True, silent=True) or {}
        conn_id = body.get("connection_id")
        if not conn_id:
            return jsonify({"error": "缺少連線 ID"}), 400

        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線設定"}), 404

        try:
            import pyodbc
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=15) as db_conn:
                cur = db_conn.cursor()
                cur.execute("""
                    SELECT TABLE_SCHEMA, TABLE_NAME
                    FROM INFORMATION_SCHEMA.TABLES
                    WHERE TABLE_TYPE = 'BASE TABLE'
                    ORDER BY TABLE_SCHEMA, TABLE_NAME
                """)
                tables = [{"schema": r[0], "table": r[1]} for r in cur.fetchall()]
            return jsonify({"tables": tables})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Preview columns in a table ────────────────────────────────────────────
    @app.route("/api/monitor/preview_columns", methods=["POST"])
    def api_monitor_preview_columns():
        body    = request.get_json(force=True, silent=True) or {}
        conn_id = body.get("connection_id")
        schema  = body.get("schema", "dbo")
        table   = body.get("table", "")
        if not conn_id or not table:
            return jsonify({"error": "缺少連線或資料表名稱"}), 400

        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線設定"}), 404

        try:
            import pyodbc
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=15) as db_conn:
                cur = db_conn.cursor()
                cur.execute(f"SELECT TOP 0 * FROM [{schema}].[{table}]")
                cols = [d[0] for d in cur.description]
            return jsonify({"columns": cols})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Distinct values for a column (used by observer filter dropdown) ──────
    @app.route("/api/monitor/distinct_values", methods=["POST"])
    def api_monitor_distinct_values():
        body    = request.get_json(force=True, silent=True) or {}
        conn_id = body.get("connection_id")
        schema  = body.get("schema", "dbo")
        table   = body.get("table", "")
        column  = body.get("column", "")
        limit   = min(int(body.get("limit", 200)), 500)
        if not conn_id or not table or not column:
            return jsonify({"values": []})
        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線設定"}), 404
        try:
            import pyodbc
            safe_col   = column.replace("]", "]]")
            safe_sch   = schema.replace("]", "]]")
            safe_tbl   = table.replace("]", "]]")
            conn_str   = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=15) as db_conn:
                cur = db_conn.cursor()
                cur.execute(
                    f"SELECT DISTINCT TOP {limit} CAST([{safe_col}] AS NVARCHAR(MAX)) "
                    f"FROM [{safe_sch}].[{safe_tbl}] "
                    f"WHERE [{safe_col}] IS NOT NULL "
                    f"ORDER BY CAST([{safe_col}] AS NVARCHAR(MAX))"
                )
                values = [r[0] for r in cur.fetchall() if r[0] is not None]
            return jsonify({"values": values})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Simulation mode control ───────────────────────────────────────────────
    @app.route("/api/monitor/sim", methods=["POST"])
    def api_monitor_sim():
        body = request.get_json(force=True, silent=True) or {}
        cfg  = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
        enabled    = bool(body.get("enabled", False))
        start_time = body.get("start_time", "").strip()
        cfg["sim_mode"] = enabled
        if enabled and start_time:
            cfg["sim_current_time"] = start_time
        elif not enabled:
            cfg["sim_current_time"] = ""
        _write_json(MONITOR_CFG_FILE, cfg)
        return jsonify({"ok": True, "sim_mode": enabled,
                        "sim_current_time": cfg.get("sim_current_time", "")})

    # ── Real-time data for dashboard ─────────────────────────────────────────
    @app.route("/api/monitor/realtime", methods=["GET"])
    def api_monitor_realtime():
        from datetime import datetime
        from t2_utils import fetch_latest_t2, fetch_t2_history, make_field_hash
        cfg            = _read_json(MONITOR_CFG_FILE, _EMPTY_CFG)
        groups         = cfg.get("groups", [])
        n_points       = 60
        sparkline_mode = request.args.get("mode", "raw")
        all_conns      = _read_json(DB_CONN_FILE, [])
        result         = []
        now_default    = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        for group in groups:
            g_out = {
                "group_id":   group.get("id"),
                "group_name": group.get("name"),
                "fields":     [],
                "observers":  [],
                "error":      None,
                "t2":         None,
                "t2_history": [],
                "data_ts":    None,
                # compat fields (first source)
                "connection_id": group.get("connection_id"),
                "schema":        group.get("schema", "dbo"),
                "tbl_name":      group.get("table", ""),
                "table":         f"{group.get('schema','dbo')}.{group.get('table','')}",
                "time_col":      group.get("time_col", ""),
            }
            try:
                import pyodbc
                from t2_utils import make_field_hash
                from monitor_engine import _build_display_names

                # ── Per-group sim / t2 settings ───────────────────────────────
                group_id_key  = group.get("id", "")
                g_sim_mode    = bool(group.get("sim_mode", False))
                g_sim_time    = (group.get("sim_current_time") or group.get("sim_start_time") or "").strip()
                t2_mins       = max(1, int(group.get("t2_window") or (cfg.get("t2") or {}).get("window", 30)))
                g_running     = engine.is_group_running(group_id_key)

                if g_sim_mode and g_sim_time:
                    time_expr  = f"CONVERT(DATETIME, '{g_sim_time}')"
                    queried_at = g_sim_time
                else:
                    time_expr  = "GETDATE()"
                    queried_at = now_default

                g_out["sim_mode"]         = g_sim_mode
                g_out["sim_current_time"] = g_sim_time if g_sim_mode else ""
                g_out["queried_at"]       = queried_at
                g_out["group_running"]    = g_running

                # ── Resolve monitoring sources ────────────────────────────────
                sources = group.get("sources") or [{
                    "connection_id": group.get("connection_id"),
                    "schema":        group.get("schema", "dbo"),
                    "table":         group.get("table", ""),
                    "time_col":      group.get("time_col", ""),
                    "fields":        group.get("fields", []),
                }]

                # ── Per-source: sparkline data（只在該組監控運行中才查詢）────
                for src in (sources if g_running else []):
                    src_conn_id = src.get("connection_id")
                    src_conn    = next((c for c in all_conns if c.get("id") == src_conn_id), None)
                    src_schema  = src.get("schema", "dbo")
                    src_table   = src.get("table", "")
                    src_tcol    = src.get("time_col", "")
                    src_fields  = src.get("fields", [])
                    if not src_conn or not src_table or not src_tcol or not src_fields:
                        continue

                    src_tbl      = f"[{src_schema}].[{src_table}]"
                    src_conn_str = _build_conn_str(src_conn)

                    with pyodbc.connect(src_conn_str, timeout=15) as db_conn:
                        field_cols = [f["column"] for f in src_fields]

                        # 分鐘平均，與 T² 視窗相同的時間區間 [time_expr - t2_mins, time_expr]
                        avg_sel = ", ".join(
                            f"AVG(TRY_CAST([{c}] AS FLOAT)) AS [{c}]" for c in field_cols
                        )
                        cur = db_conn.cursor()
                        cur.execute(
                            f"SELECT "
                            f"  CONVERT(VARCHAR(16), DATEADD(MINUTE, DATEDIFF(MINUTE,0,[{src_tcol}]),0),120) AS minute_ts,"
                            f"  {avg_sel} "
                            f"FROM {src_tbl} "
                            f"WHERE [{src_tcol}] >= DATEADD(MINUTE, -{t2_mins}, {time_expr}) "
                            f"  AND [{src_tcol}] <= {time_expr} "
                            f"GROUP BY DATEADD(MINUTE, DATEDIFF(MINUTE,0,[{src_tcol}]),0) "
                            f"ORDER BY minute_ts"
                        )
                        rows_asc  = cur.fetchall()
                        col_names = [d[0] for d in cur.description]
                        rows_desc = list(reversed(rows_asc))
                        t_fmt     = lambda t_val: str(t_val)[11:16] if t_val else ""

                        if not rows_desc:
                            for field in src_fields:
                                g_out["fields"].append({
                                    "column": field["column"], "spec_type": field.get("spec_type","static"),
                                    "current_value": None, "lower_limit": None, "upper_limit": None,
                                    "status": "no_data", "data_points": [],
                                    "src_conn_id": src_conn_id, "src_schema": src_schema,
                                    "src_table": src_table, "src_time_col": src_tcol,
                                })
                        else:
                            latest = rows_desc[0]

                            for field in src_fields:
                                col = field["column"]
                                ci  = col_names.index(col) if col in col_names else -1
                                cur_val = float(latest[ci]) if ci >= 0 and latest[ci] is not None else None

                                data_points = []
                                if ci >= 0:
                                    for r in rows_asc:
                                        t_val = r[0]
                                        data_points.append({
                                            "t": t_fmt(t_val),
                                            "v": round(float(r[ci]), 4) if r[ci] is not None else None
                                        })

                                spec_type = field.get("spec_type", "static")
                                lower = upper = None
                                if spec_type == "static":
                                    lo = field.get("lower"); hi = field.get("upper")
                                    lower = float(lo) if lo not in (None, "") else None
                                    upper = float(hi) if hi not in (None, "") else None
                                else:
                                    n = int(field.get("dynamic_n", 100))
                                    k = float(field.get("dynamic_k", 3.0))
                                    vals = [float(r[ci]) for r in rows_desc
                                            if ci >= 0 and r[ci] is not None][:n]
                                    if len(vals) >= 2:
                                        mu    = sum(vals) / len(vals)
                                        sigma = (sum((x-mu)**2 for x in vals) / (len(vals)-1)) ** 0.5
                                        lower = mu - k * sigma
                                        upper = mu + k * sigma

                                if cur_val is None:
                                    status = "no_data"
                                elif ((upper is not None and cur_val > upper) or
                                      (lower is not None and cur_val < lower)):
                                    status = "alert"
                                else:
                                    status = "ok"

                                g_out["fields"].append({
                                    "column":        col,
                                    "spec_type":     spec_type,
                                    "current_value": round(cur_val, 4) if cur_val is not None else None,
                                    "lower_limit":   round(lower, 4)   if lower  is not None else None,
                                    "upper_limit":   round(upper, 4)   if upper  is not None else None,
                                    "status":        status,
                                    "data_points":   data_points,
                                    "src_conn_id":   src_conn_id,
                                    "src_schema":    src_schema,
                                    "src_table":     src_table,
                                    "src_time_col":  src_tcol,
                                })

                # ── Unified T²: one hash across all sources ───────────────────
                all_fields_info = _build_display_names(sources)
                display_names   = [af[2] for af in all_fields_info]
                unified_fhash   = make_field_hash(display_names) if display_names else ""

                latest_t2 = fetch_latest_t2(g_out["group_id"], field_hash=unified_fhash)
                if latest_t2:
                    g_out["t2"] = {
                        "valid":         True,
                        "t2":            latest_t2["t2_value"],
                        "ucl_95":        latest_t2["ucl_95"],
                        "ucl_99":        latest_t2["ucl_99"],
                        "status":        latest_t2["status"],
                        "n":             latest_t2["window_size"],
                        "p":             latest_t2["n_features"],
                        "n_comp":        latest_t2.get("n_comp"),
                        "var_explained": latest_t2.get("var_explained"),
                        "contributions": latest_t2["contributions"],
                        "field_hash":    unified_fhash,
                    }
                    g_out["data_ts"]    = latest_t2["recorded_at"]
                    g_out["written_at"] = latest_t2["written_at"]
                    g_out["t2_history"] = fetch_t2_history(
                        g_out["group_id"], limit=60, field_hash=unified_fhash)
                else:
                    g_out["t2"] = {"valid": False, "reason": "引擎尚未產生 T² 資料"}
                    g_out["t2_history"] = []

                # Map display_name → source info (for contribution tag click)
                g_out["field_source_map"] = {
                    dname: {
                        "connection_id": src.get("connection_id"),
                        "schema":        src.get("schema", "dbo"),
                        "table":         src.get("table", ""),
                        "time_col":      src.get("time_col", ""),
                        "column":        col,
                    }
                    for src, col, dname in all_fields_info
                }

                g_out["sources_info"] = [
                    {"schema": s.get("schema","dbo"), "table": s.get("table",""),
                     "time_col": s.get("time_col",""), "field_count": len(s.get("fields",[]))}
                    for s in sources if s.get("table")
                ]

                # ── Observer fields（只在監控運行中才查詢）───────────────────
                from collections import defaultdict
                obs_by_src = defaultdict(list)
                for obs in (group.get("observers", []) if g_running else []):
                    key = (obs.get("connection_id"), obs.get("schema","dbo"),
                           obs.get("table",""), obs.get("time_col",""))
                    obs_by_src[key].append(obs)

                # Build a map: (cid, sch, tbl, tcol) → filters list from observer_sources config
                obs_src_filters = {}
                for os_cfg in (group.get("observer_sources") or []):
                    key = (os_cfg.get("connection_id"), os_cfg.get("schema","dbo"),
                           os_cfg.get("table",""), os_cfg.get("time_col",""))
                    obs_src_filters[key] = os_cfg.get("filters") or []

                for (obs_cid, obs_sch, obs_tbl_name, obs_tcol), obs_list in obs_by_src.items():
                    obs_conn = next((c for c in all_conns if c.get("id") == obs_cid), None)
                    if not obs_conn or not obs_tbl_name or not obs_tcol:
                        continue
                    obs_tbl = f"[{obs_sch}].[{obs_tbl_name}]"
                    with pyodbc.connect(_build_conn_str(obs_conn), timeout=15) as obs_db:
                        # Build per-column agg expressions (group by minute)
                        def _obs_agg_expr(col, agg):
                            agg = (agg or "mean").lower()
                            if agg == "count":
                                return f"COUNT(*) AS [{col}]"
                            elif agg == "sum":
                                return f"SUM(TRY_CAST([{col}] AS FLOAT)) AS [{col}]"
                            elif agg == "max":
                                return f"MAX(TRY_CAST([{col}] AS FLOAT)) AS [{col}]"
                            elif agg == "min":
                                return f"MIN(TRY_CAST([{col}] AS FLOAT)) AS [{col}]"
                            elif agg == "std":
                                return f"STDEV(TRY_CAST([{col}] AS FLOAT)) AS [{col}]"
                            else:  # mean
                                return f"AVG(TRY_CAST([{col}] AS FLOAT)) AS [{col}]"

                        # Build extra WHERE conditions from filters
                        src_key = (obs_cid, obs_sch, obs_tbl_name, obs_tcol)
                        filter_clauses = []
                        for flt in obs_src_filters.get(src_key, []):
                            fcol = (flt.get("column") or "").strip()
                            fop  = (flt.get("op") or "contains")
                            fval = (flt.get("value") or "").strip()
                            if not fcol or not fval:
                                continue
                            safe_col = fcol.replace("]", "]]")
                            safe_val = fval.replace("'", "''")
                            if fop == "contains":
                                filter_clauses.append(f"[{safe_col}] LIKE N'%{safe_val}%'")
                            elif fop == "not_contains":
                                filter_clauses.append(f"[{safe_col}] NOT LIKE N'%{safe_val}%'")
                            elif fop == "eq":
                                filter_clauses.append(f"CAST([{safe_col}] AS NVARCHAR(MAX)) = N'{safe_val}'")
                            elif fop == "neq":
                                filter_clauses.append(f"CAST([{safe_col}] AS NVARCHAR(MAX)) <> N'{safe_val}'")
                            elif fop == "gt":
                                filter_clauses.append(f"TRY_CAST([{safe_col}] AS FLOAT) > {safe_val}")
                            elif fop == "lt":
                                filter_clauses.append(f"TRY_CAST([{safe_col}] AS FLOAT) < {safe_val}")
                        extra_where = (" AND " + " AND ".join(filter_clauses)) if filter_clauses else ""

                        obs_sel = ", ".join(
                            _obs_agg_expr(o["column"], o.get("agg")) for o in obs_list
                        )
                        minute_bucket = (
                            f"DATEADD(MINUTE, DATEDIFF(MINUTE, 0, [{obs_tcol}]), 0)"
                        )
                        obs_cur = obs_db.cursor()
                        obs_cur.execute(
                            f"SELECT TOP {n_points} {minute_bucket} AS minute_ts, {obs_sel} "
                            f"FROM {obs_tbl} "
                            f"WHERE [{obs_tcol}] <= {time_expr}{extra_where} "
                            f"GROUP BY {minute_bucket} "
                            f"ORDER BY minute_ts DESC"
                        )
                        obs_rows   = obs_cur.fetchall()
                        obs_names  = [d[0] for d in obs_cur.description]
                        obs_asc    = list(reversed(obs_rows))
                        obs_latest = obs_rows[0] if obs_rows else None
                        for obs in obs_list:
                            col = obs["column"]
                            oi  = obs_names.index(col) if col in obs_names else -1
                            cur_val = None
                            if oi >= 0 and obs_latest and obs_latest[oi] is not None:
                                try:
                                    cur_val = round(float(obs_latest[oi]), 4)
                                except (TypeError, ValueError):
                                    cur_val = None
                            pts = []
                            if oi >= 0:
                                for r in obs_asc:
                                    t_val = r[0]
                                    t_str = (t_val.strftime("%H:%M:%S")
                                             if hasattr(t_val, "strftime") else str(t_val)[:8])
                                    try:
                                        v = round(float(r[oi]), 4) if r[oi] is not None else None
                                    except (TypeError, ValueError):
                                        v = None
                                    pts.append({"t": t_str, "v": v})
                            g_out["observers"].append({
                                "column":        col,
                                "current_value": cur_val,
                                "data_points":   pts,
                            })

            except Exception as e:
                g_out["error"] = str(e)
            result.append(g_out)

        return jsonify({
            "groups":   result,
            "n_points": n_points,
            # Legacy top-level fields (first running group or now)
            "queried_at":       now_default,
            "sim_mode":         any(g.get("sim_mode") for g in result),
            "sim_current_time": "",
        })

    # ── Field value history (for secondary axis on T² chart) ─────────────────
    @app.route("/api/monitor/field_history", methods=["POST"])
    def api_field_history():
        from datetime import datetime
        body       = request.get_json(force=True, silent=True) or {}
        conn_id    = body.get("connection_id")
        schema     = body.get("schema", "dbo")
        table      = body.get("table", "")
        time_col   = body.get("time_col", "")
        column     = body.get("column", "")
        limit      = min(int(body.get("limit", 60)), 500)
        sim_time   = body.get("sim_time",   "")
        start_time = body.get("start_time", "")
        end_time   = body.get("end_time",   "")

        if not conn_id or not table or not column:
            return jsonify({"error": "參數不完整"}), 400

        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c.get("id") == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線設定"}), 404

        # Determine upper-bound time expression
        if end_time:
            time_expr = f"CONVERT(DATETIME, '{end_time}')"
        elif sim_time:
            time_expr = f"CONVERT(DATETIME, '{sim_time}')"
        else:
            cfg = _read_json(MONITOR_CFG_FILE, {})
            if cfg.get("sim_mode") and cfg.get("sim_current_time"):
                time_expr = f"CONVERT(DATETIME, '{cfg['sim_current_time']}')"
            else:
                time_expr = "GETDATE()"

        try:
            import pyodbc
            cfg      = _read_json(MONITOR_CFG_FILE, {})
            t2_mins  = max(1, int((cfg.get("t2") or {}).get("window", 30)))
            conn_str = _build_conn_str(conn)
            tbl      = f"[{schema}].[{table}]"

            # 分鐘平均，與 T² 視窗和 sparkline 對齊
            if start_time:
                where_start = f"[{time_col}] >= CONVERT(DATETIME, '{start_time}')"
            else:
                where_start = f"[{time_col}] >= DATEADD(MINUTE, -{t2_mins}, {time_expr})"

            with pyodbc.connect(conn_str, timeout=15) as db_conn:
                cur = db_conn.cursor()
                cur.execute(
                    f"SELECT "
                    f"  CONVERT(VARCHAR(16), DATEADD(MINUTE, DATEDIFF(MINUTE,0,[{time_col}]),0),120) AS minute_ts, "
                    f"  AVG(TRY_CAST([{column}] AS FLOAT)) AS val "
                    f"FROM {tbl} "
                    f"WHERE {where_start} AND [{time_col}] <= {time_expr} "
                    f"GROUP BY DATEADD(MINUTE, DATEDIFF(MINUTE,0,[{time_col}]),0) "
                    f"ORDER BY minute_ts ASC"
                )
                rows   = cur.fetchall()
                points = [
                    {"t": str(r[0])[11:16], "v": round(float(r[1]), 4) if r[1] is not None else None}
                    for r in rows
                ]
            return jsonify({"column": column, "points": points})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── T² history (for external sparkline fetch) ────────────────────────────
    @app.route("/api/monitor/t2_history/<group_id>", methods=["GET"])
    def api_t2_history(group_id):
        from t2_utils import fetch_t2_history
        limit = min(int(request.args.get("limit", 60)), 200)
        return jsonify({"history": fetch_t2_history(group_id, limit=limit)})

    # ── T² records management ────────────────────────────────────────────────
    @app.route("/api/monitor/t2_records", methods=["GET", "DELETE"])
    def api_t2_records():
        from t2_utils import T2_DB
        start  = request.args.get("start", "")
        end    = request.args.get("end", "")
        status = request.args.get("status", "")
        limit  = min(int(request.args.get("limit", 1000)), 5000)

        group_id = request.args.get("group_id", "")
        conds, params = [], []
        if group_id: conds.append("group_id = ?");     params.append(group_id)
        if start:  conds.append("recorded_at >= ?"); params.append(start)
        if end:    conds.append("recorded_at <= ?"); params.append(end)
        if status: conds.append("status = ?");       params.append(status)
        where = ("WHERE " + " AND ".join(conds)) if conds else ""

        try:
            if request.method == "DELETE":
                with sqlite3.connect(str(T2_DB)) as db:
                    cur = db.execute(f"DELETE FROM t2_records {where}", params)
                    deleted = cur.rowcount
                return jsonify({"deleted": deleted})

            params.append(limit)
            with sqlite3.connect(str(T2_DB)) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute(
                    f"SELECT recorded_at, group_id, group_name, t2_value, "
                    f"ucl_95, ucl_99, status, window_size, n_features, contributions "
                    f"FROM t2_records {where} ORDER BY recorded_at DESC LIMIT ?",
                    params
                ).fetchall()
            import json as _json
            records = []
            for r in rows:
                d = dict(r)
                try:
                    d["contributions"] = _json.loads(d["contributions"]) if d["contributions"] else []
                except Exception:
                    d["contributions"] = []
                records.append(d)
            return jsonify({"records": records, "total": len(records)})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Alert history ─────────────────────────────────────────────────────────
    @app.route("/api/monitor/raw_multifields", methods=["POST"])
    def api_raw_multifields():
        """Fetch MSSQL values for multiple columns.

        Modes:
        - timestamps + group_by_minute=true (default): use min/max of timestamps
          as range bounds, GROUP BY minute, return one averaged row per minute.
          ts_str is 16-char "YYYY-MM-DD HH:MM" — matches T² granularity exactly.
        - timestamps (list, group_by_minute=false): exact row match by second-level
          timestamp. One row per T² record.
        - start_time + end_time: fetch all rows in range (legacy).
        """
        body            = request.get_json(force=True, silent=True) or {}
        group_id        = body.get("group_id", "")
        columns         = body.get("columns", [])
        timestamps      = body.get("timestamps", [])
        start_time      = body.get("start_time", "")
        end_time        = body.get("end_time", "")
        group_by_minute  = body.get("group_by_minute", True)   # default: minute avg
        group_by_seconds = int(body.get("group_by_seconds", 0))  # 0 = not used

        if not group_id or not columns or (not timestamps and not (start_time and end_time)):
            return jsonify({"error": "參數不完整"}), 400

        cfg   = _read_json(MONITOR_CFG_FILE, {})
        group = next((g for g in cfg.get("groups", []) if g.get("id") == group_id), None)
        if not group:
            return jsonify({"error": "找不到群組"}), 404

        all_conn = _read_json(DB_CONN_FILE, [])

        # Resolve source: find the source whose fields contain any of the requested columns
        sources = group.get("sources") or [{
            "connection_id": group.get("connection_id", ""),
            "schema":        group.get("schema", "dbo"),
            "table":         group.get("table", ""),
            "time_col":      group.get("time_col", ""),
            "fields":        group.get("fields", []),
        }]
        col_set = set(columns)
        src = next(
            (s for s in sources if col_set & {f["column"] for f in s.get("fields", [])}),
            sources[0]
        )

        conn_id  = src.get("connection_id", "")
        conn     = next((c for c in all_conn if c.get("id") == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線設定"}), 404

        schema   = src.get("schema", "dbo")
        table    = src.get("table", "")
        time_col = src.get("time_col", "")
        tbl      = f"[{schema}].[{table}]"

        import re as _re
        # Strip "S{n}:" source prefix from display names; keep raw col name for SQL
        def _raw_col(name):
            m = _re.match(r'^S\d+:(.+)$', name)
            return m.group(1) if m else name
        # Only accept cols whose RAW name is safe (word chars only)
        safe_cols     = [c for c in columns if _re.match(r'^\w+$', _raw_col(c))]
        col_to_raw    = {c: _raw_col(c) for c in safe_cols}  # display → raw SQL col

        try:
            import pyodbc
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=30) as db_conn:
                cur = db_conn.cursor()

                # SQL uses raw column names (strip "S{n}:" prefix)
                if timestamps and group_by_seconds > 0:
                    # GROUP BY monitoring-frequency bucket (e.g. every 5 sec)
                    ts_list = sorted(timestamps[:500])
                    min_ts, max_ts = ts_list[0], ts_list[-1]
                    avg_sel = ", ".join(
                        f"AVG(TRY_CAST([{col_to_raw[c]}] AS FLOAT)) AS [{col_to_raw[c]}]"
                        for c in safe_cols
                    )
                    sec_bucket = (
                        f"DATEADD(SECOND, "
                        f"(DATEDIFF(SECOND, '2000-01-01', [{time_col}]) / {group_by_seconds}) * {group_by_seconds}, "
                        f"'2000-01-01')"
                    )
                    cur.execute(
                        f"SELECT CONVERT(VARCHAR(19), {sec_bucket}, 120) AS ts_str, "
                        f"{avg_sel} "
                        f"FROM {tbl} "
                        f"WHERE [{time_col}] >= CONVERT(DATETIME, ?) "
                        f"  AND [{time_col}] <= CONVERT(DATETIME, ?) "
                        f"GROUP BY {sec_bucket} "
                        f"ORDER BY ts_str ASC",
                        (min_ts, max_ts)
                    )

                elif timestamps and group_by_minute:
                    ts_list = sorted(timestamps[:500])
                    min_ts, max_ts = ts_list[0], ts_list[-1]
                    avg_sel = ", ".join(
                        f"AVG(TRY_CAST([{col_to_raw[c]}] AS FLOAT)) AS [{col_to_raw[c]}]"
                        for c in safe_cols
                    )
                    minute_bucket = (
                        f"DATEADD(MINUTE, DATEDIFF(MINUTE, 0, [{time_col}]), 0)"
                    )
                    cur.execute(
                        f"SELECT CONVERT(VARCHAR(16), {minute_bucket}, 120) AS ts_str, "
                        f"{avg_sel} "
                        f"FROM {tbl} "
                        f"WHERE [{time_col}] >= CONVERT(DATETIME, ?) "
                        f"  AND [{time_col}] <= CONVERT(DATETIME, ?) "
                        f"GROUP BY {minute_bucket} "
                        f"ORDER BY ts_str ASC",
                        (min_ts, max_ts)
                    )

                elif timestamps:
                    ts_list = timestamps[:500]
                    placeholders = ",".join("?" * len(ts_list))
                    sel = ", ".join(
                        f"TRY_CAST([{col_to_raw[c]}] AS FLOAT) AS [{col_to_raw[c]}]"
                        for c in safe_cols
                    )
                    cur.execute(
                        f"SELECT CONVERT(VARCHAR(19), [{time_col}], 120) AS ts_str, {sel} "
                        f"FROM {tbl} "
                        f"WHERE CONVERT(VARCHAR(19), [{time_col}], 120) IN ({placeholders}) "
                        f"ORDER BY [{time_col}] ASC",
                        ts_list
                    )

                else:
                    avg_sel = ", ".join(
                        f"AVG(TRY_CAST([{col_to_raw[c]}] AS FLOAT)) AS [{col_to_raw[c]}]"
                        for c in safe_cols
                    )
                    if group_by_minute:
                        minute_bucket = (
                            f"DATEADD(MINUTE, DATEDIFF(MINUTE, 0, [{time_col}]), 0)"
                        )
                        cur.execute(
                            f"SELECT CONVERT(VARCHAR(16), {minute_bucket}, 120) AS ts_str, "
                            f"{avg_sel} "
                            f"FROM {tbl} "
                            f"WHERE [{time_col}] >= CONVERT(DATETIME, ?) "
                            f"  AND [{time_col}] <= CONVERT(DATETIME, ?) "
                            f"GROUP BY {minute_bucket} "
                            f"ORDER BY ts_str ASC",
                            (start_time, end_time)
                        )
                    else:
                        row_limit = min(int(body.get("limit", 500)), 2000)
                        sel = ", ".join(
                            f"TRY_CAST([{col_to_raw[c]}] AS FLOAT) AS [{col_to_raw[c]}]"
                            for c in safe_cols
                        )
                        cur.execute(
                            f"SELECT TOP {row_limit} "
                            f"CONVERT(VARCHAR(19), [{time_col}], 120) AS ts_str, {sel} "
                            f"FROM {tbl} "
                            f"WHERE [{time_col}] >= CONVERT(DATETIME, ?) "
                            f"  AND [{time_col}] <= CONVERT(DATETIME, ?) "
                            f"ORDER BY [{time_col}] ASC",
                            (start_time, end_time)
                        )

                rows = cur.fetchall()

            # Response uses display names (original col) as keys, not raw SQL names
            out_ts   = []
            out_data = {c: [] for c in safe_cols}
            for row in rows:
                out_ts.append(str(row[0]))
                for j, c in enumerate(safe_cols):
                    v = row[j + 1]
                    out_data[c].append(round(float(v), 6) if v is not None else None)

            return jsonify({"timestamps": out_ts, "data": out_data})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/monitor/obs_raw", methods=["POST"])
    def api_obs_raw():
        """Fetch AVG-aggregated observer data bucketed by monitoring interval (interval_sec)."""
        body          = request.get_json(force=True, silent=True) or {}
        connection_id = body.get("connection_id", "")
        schema        = body.get("schema", "dbo")
        table         = body.get("table", "")
        time_col      = body.get("time_col", "")
        columns       = body.get("columns", [])
        start_time    = body.get("start_time", "")
        end_time      = body.get("end_time", "")
        interval_sec  = max(5, int(body.get("interval_sec", 60)))
        agg_map       = body.get("agg_map", {})   # {col: 'mean'|'max'|'min'|'std'|'sum'}
        if not all([connection_id, table, time_col, columns, start_time, end_time]):
            return jsonify({"error": "參數不完整"}), 400
        import re as _re
        safe_cols = [c for c in columns if _re.match(r"^\w+$", c)]
        if not safe_cols:
            return jsonify({"error": "無有效欄位"}), 400
        all_conn = _read_json(DB_CONN_FILE, [])
        conn     = next((c for c in all_conn if c.get("id") == connection_id), None)
        if not conn:
            return jsonify({"error": "找不到連線"}), 404
        tbl     = f"[{schema}].[{table}]"
        _agg_sql = {'mean': 'AVG', 'max': 'MAX', 'min': 'MIN', 'std': 'STDEV', 'sum': 'SUM'}
        agg_sel_parts = []
        for c in safe_cols:
            fn = _agg_sql.get(agg_map.get(c, 'mean'), 'AVG')
            agg_sel_parts.append(f"{fn}(TRY_CAST([{c}] AS FLOAT)) AS [{c}]")
        avg_sel = ", ".join(agg_sel_parts)
        # Bucket by monitoring interval to match T² timestamp granularity
        bucket = (
            f"DATEADD(SECOND, "
            f"(DATEDIFF(SECOND, '2000-01-01', [{time_col}]) / {interval_sec}) * {interval_sec}, "
            f"'2000-01-01')"
        )
        ts_fmt  = "CONVERT(VARCHAR(19), {b}, 120)".format(b=bucket)
        try:
            import pyodbc
            with pyodbc.connect(_build_conn_str(conn), timeout=30) as db_conn:
                cur = db_conn.cursor()
                cur.execute(
                    f"SELECT {ts_fmt} AS ts_str, {avg_sel} "
                    f"FROM {tbl} "
                    f"WHERE [{time_col}] >= CONVERT(DATETIME, ?) AND [{time_col}] <= CONVERT(DATETIME, ?) "
                    f"GROUP BY {bucket} ORDER BY ts_str ASC",
                    (start_time, end_time)
                )
                rows      = cur.fetchall()
                col_names = [d[0] for d in cur.description]
            out_ts   = [str(r[0]) for r in rows]
            out_data = {}
            for c in safe_cols:
                idx = col_names.index(c) if c in col_names else -1
                out_data[c] = [round(float(r[idx]), 6) if idx >= 0 and r[idx] is not None else None for r in rows]
            return jsonify({"timestamps": out_ts, "data": out_data})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/monitor/alerts", methods=["GET"])
    def api_monitor_alerts():
        start       = request.args.get("start", "")
        end         = request.args.get("end", "")
        group_name  = request.args.get("group_name", "")
        column_name = request.args.get("column_name", "")
        limit       = min(int(request.args.get("limit", 500)), 2000)

        conds, params = [], []
        if start:
            conds.append("triggered_at >= ?"); params.append(start)
        if end:
            conds.append("triggered_at <= ?"); params.append(end)
        if group_name:
            conds.append("group_name = ?"); params.append(group_name)
        if column_name:
            conds.append("column_name = ?"); params.append(column_name)

        where = ("WHERE " + " AND ".join(conds)) if conds else ""
        sql   = f"SELECT * FROM alerts {where} ORDER BY triggered_at DESC LIMIT ?"
        params.append(limit)

        try:
            with sqlite3.connect(str(ALERTS_DB)) as db_conn:
                db_conn.row_factory = sqlite3.Row
                rows = db_conn.execute(sql, params).fetchall()
            return jsonify({"alerts": [dict(r) for r in rows]})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
