import math
import time
import hashlib
from flask import request, jsonify
from db_helpers import (
    _read_json, _write_json, _build_conn_str,
    DB_CONN_FILE, MOISTURE_CFG_FILE, MD_CACHE_FILE, MOISTURE_PROFILE_CFG_FILE,
)


def _q(name):
    return f"[{name}]"


def _build_sql(src_type, src, start, end):
    schema = src.get("schema", "dbo")
    table  = src.get("table", "")
    cols   = src.get("columns", {})
    tbl    = f"{_q(schema)}.{_q(table)}"

    if src_type == 0:
        roll       = cols.get("roll", "")
        start_time = cols.get("start_time", "")
        end_time   = cols.get("end_time", "")
        if not roll:
            return None
        select_parts = [f"{_q(roll)} AS roll"]
        if start_time:
            select_parts.append(f"{_q(start_time)} AS start_time")
        if end_time:
            select_parts.append(f"{_q(end_time)} AS end_time")
        for j, ec in enumerate(src.get("extra_columns", [])):
            col = ec.get("column", "")
            if ec.get("alias") and col:
                select_parts.append(f"{_q(col)} AS _ec{j}")
        # StartTime is nvarchar in ISO format (yyyy-MM-dd HH:mm:ss.fff),
        # so direct string comparison is safe and avoids CONVERT failures
        where = ""
        if start_time and start and end:
            sc = _q(start_time)
            where = f"WHERE {sc} >= '{start}' AND {sc} < '{end}'"
        return f"SELECT {', '.join(select_parts)} FROM {tbl} {where}"

    if src_type == 1:
        roll     = cols.get("roll",     "")
        value    = cols.get("value",    "")
        time_col = cols.get("time_col", "")
        if not roll or not value:
            return None
        where = f"WHERE {_q(time_col)} >= '{start}' AND {_q(time_col)} < '{end}'" if (time_col and start and end) else ""
        return (f"SELECT {_q(roll)} AS roll, {_q(value)} AS cd_json "
                f"FROM {tbl} {where}")

    if src_type == 2:
        import re as _re
        time_col     = cols.get("time_col", "")
        tag_start    = src.get("tag_start", "")
        tag_end      = src.get("tag_end", "")
        interval_min = int(src.get("interval_min", 1))
        if not time_col or not tag_start or not tag_end:
            return None
        m_s = _re.search(r'\d+', tag_start)
        m_e = _re.search(r'\d+', tag_end)
        if not m_s or not m_e:
            return None
        prefix  = tag_start[:m_s.start()]
        suffix  = tag_start[m_s.end():]
        n_start = int(m_s.group())
        n_end   = int(m_e.group())
        width   = len(m_s.group())
        tag_cols = [f"{prefix}{str(n).zfill(width)}{suffix}" for n in range(n_start, n_end + 1)]
        N     = len(tag_cols)
        t_col = _q(time_col)
        # Align to calendar minutes (handles partial first minute naturally)
        if interval_min == 1:
            bucket = f"CAST(CONVERT(VARCHAR(16), {t_col}, 120) AS VARCHAR)"
        else:
            bucket = (f"CONVERT(VARCHAR(16), DATEADD(minute, "
                      f"DATEDIFF(minute, 0, {t_col}) / {interval_min} * {interval_min}, 0), 120)")
        where    = f"WHERE {t_col} >= '{start}' AND {t_col} < '{end}'"
        tag_sum  = " + ".join(f"AVG(TRY_CAST({_q(c)} AS FLOAT))" for c in tag_cols)
        # Returns one row per time bucket: (time_bucket, minute_avg)
        return (f"SELECT {bucket} AS time_bucket, "
                f"({tag_sum}) / {N} AS minute_avg "
                f"FROM {tbl} {where} "
                f"GROUP BY {bucket} ORDER BY {bucket}")
    return None


def _safe_val(v):
    if v is None: return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)): return None
    if isinstance(v, bytes):
        for enc in ('utf-8', 'big5', 'gbk', 'latin-1'):
            try: return v.decode(enc)
            except: continue
        return v.hex()
    try: return str(v) if not isinstance(v, (int, float, bool, str)) else v
    except: return None


def register_routes(app):

    @app.route("/api/moisture/query", methods=["POST"])
    def api_moisture_query():
        req       = request.get_json()
        start     = req.get("start", "").replace("T", " ")
        end       = req.get("end",   "").replace("T", " ")
        config_id = req.get("config_id", "")

        cfg = _read_json(MOISTURE_CFG_FILE, {})
        # Support multi-config format
        configs = cfg.get("configs", [])
        if configs:
            selected = next((c for c in configs if c["id"] == config_id), configs[0])
            sources  = selected.get("sources", [])
        else:
            sources = cfg.get("sources", [])

        if not sources:
            return jsonify({"error": "未設定資料來源，請點擊「⚙ 資料設定」"}), 400

        all_conns = _read_json(DB_CONN_FILE, [])
        merged = {}
        t0 = time.time()

        for idx, src in enumerate(sources):
            conn_id = src.get("connection_id", "")
            if not conn_id or not src.get("table"):
                continue

            conn = next((c for c in all_conns if c["id"] == conn_id), None)
            if not conn:
                if idx == 0:
                    return jsonify({"error": f"來源 {idx+1} 的連線不存在，請重新設定"}), 404
                continue  # CD向/MD向 連線缺失時跳過

            # MD向: per-roll queries with local cache
            if idx == 2:
                cols2 = src.get("columns", {})
                if not (cols2.get("time_col") and src.get("tag_start") and src.get("tag_end")):
                    continue

                # Config hash — invalidates cache when tag range or table changes
                cfg_sig = f"{src.get('schema','dbo')}.{src.get('table')}|{cols2['time_col']}|{src['tag_start']}|{src['tag_end']}|{src.get('interval_min',1)}"
                cfg_hash = hashlib.md5(cfg_sig.encode()).hexdigest()

                cache = _read_json(MD_CACHE_FILE, {})
                if cache.get("config_hash") != cfg_hash:
                    cache = {"config_hash": cfg_hash, "rolls": {}}
                cached_rolls = cache.setdefault("rolls", {})

                # Split rolls into cached vs need-to-fetch
                need_fetch = {
                    rk: rd for rk, rd in merged.items()
                    if rk not in cached_rolls and rd.get("start_time") and rd.get("end_time")
                }

                if need_fetch:
                    try:
                        import pyodbc
                        conn_str = _build_conn_str(conn)
                        with pyodbc.connect(conn_str, timeout=120) as md_con:
                            md_cur = md_con.cursor()
                            for roll_key, roll_data in need_fetch.items():
                                sql = _build_sql(2, src, str(roll_data["start_time"]), str(roll_data["end_time"]))
                                if not sql:
                                    continue
                                md_cur.execute(sql)
                                md_rows = md_cur.fetchall()
                                vals = [row[1] for row in md_rows if row[1] is not None]
                                if vals:
                                    n   = len(vals)
                                    avg = sum(vals) / n
                                    std = (sum((x - avg) ** 2 for x in vals) / (n - 1)) ** 0.5 if n > 1 else 0.0
                                    entry = {
                                        "ms_avg":    round(avg, 4),
                                        "ms_2s":     round(2 * std, 4),
                                        "ms_matrix": [{"t": _safe_val(r[0]), "v": _safe_val(r[1])} for r in md_rows],
                                    }
                                else:
                                    entry = {"ms_avg": None, "ms_2s": None, "ms_matrix": []}
                                cached_rolls[roll_key] = entry
                        _write_json(MD_CACHE_FILE, cache)
                    except Exception as e:
                        # MD向 查詢失敗時跳過，不影響主表/CD向資料
                        pass

                # Apply cache to merged
                for roll_key, roll_data in merged.items():
                    if roll_key in cached_rolls:
                        roll_data.update(cached_rolls[roll_key])
                continue

            # src_type 1 (CD向) matches by roll number in Python — no time filter needed
            sql = _build_sql(idx, src, "" if idx == 1 else start, "" if idx == 1 else end)
            if not sql:
                continue

            try:
                import pyodbc
                conn_str = _build_conn_str(conn)
                with pyodbc.connect(conn_str, timeout=30) as con:
                    cur = con.cursor()
                    cur.execute(sql)
                    result_cols = [d[0] for d in cur.description]
                    all_rows    = cur.fetchall()
            except Exception as e:
                if idx == 0:
                    return jsonify({"error": f"來源 {idx+1} 查詢失敗: {str(e)}"}), 500
                # CD向/MD向 查詢失敗時跳過，不影響其他來源
                continue

            if idx == 1:
                import json as _json
                # Accumulate all scanner-pass arrays per roll before computing stats
                roll_nums = {}
                for row in all_rows:
                    roll_key = _safe_val(row[0])
                    if roll_key is None or roll_key not in merged:
                        continue
                    raw = row[1]
                    try:
                        nums = _json.loads(raw) if isinstance(raw, str) else []
                        nums = [x for x in nums if isinstance(x, (int, float)) and not (isinstance(x, float) and (math.isnan(x) or math.isinf(x)))]
                    except Exception:
                        nums = []
                    if nums:
                        roll_nums.setdefault(roll_key, []).extend(nums)
                for roll_key, all_nums in roll_nums.items():
                    n   = len(all_nums)
                    avg = sum(all_nums) / n
                    std = (sum((x - avg) ** 2 for x in all_nums) / (n - 1)) ** 0.5 if n > 1 else 0.0
                    merged[roll_key].update({
                        "cdAvg":     round(avg, 4),
                        "cd2s":      round(2 * std, 4),
                        "cd_matrix": [round(v, 4) for v in all_nums],
                    })
                continue

            # Build _ec → user-alias map for src_type 0
            ec_map = {}
            if idx == 0:
                for j, ec in enumerate(src.get("extra_columns", [])):
                    alias = ec.get("alias", "")
                    if alias:
                        ec_map[f"_ec{j}"] = alias

            for row in all_rows:
                logical  = {result_cols[i]: _safe_val(row[i]) for i in range(len(result_cols))}
                # Remap ASCII placeholder aliases to user-defined aliases
                for sql_key, user_alias in ec_map.items():
                    if sql_key in logical:
                        logical[user_alias] = logical.pop(sql_key)
                roll_key = logical.get("roll")
                if roll_key is None:
                    continue
                if roll_key not in merged:
                    merged[roll_key] = {}
                merged[roll_key].update(logical)

        elapsed = round((time.time() - t0) * 1000)
        rows = list(merged.values())
        return jsonify({"rows": rows, "row_count": len(rows), "duration_ms": elapsed})

    @app.route("/api/moisture/clear_cache", methods=["POST"])
    def api_clear_md_cache():
        _write_json(MD_CACHE_FILE, {"config_hash": "", "rolls": {}})
        return jsonify({"ok": True})

    @app.route("/api/moisture/profile/data", methods=["GET"])
    def api_moisture_profile_data():
        import re as _re
        from datetime import datetime, timedelta

        cfg = _read_json(MOISTURE_PROFILE_CFG_FILE, {})
        if not cfg.get("connection") or not cfg.get("table") or not cfg.get("time_col"):
            return jsonify({"error": "尚未完整設定"}), 400

        conn_id   = cfg["connection"]
        table     = cfg["table"]   # e.g. "dbo.PMRL_0422"
        time_col  = cfg["time_col"]
        tag_from  = cfg.get("tag_from", "")
        tag_to    = cfg.get("tag_to", "")
        interval  = max(1, int(cfg.get("interval", 1)))
        groups    = max(2, int(cfg.get("groups", 5)))
        group_min = max(1, int(cfg.get("group_min", 15)))
        total_min = groups * group_min

        # Determine end time
        sim_mode = cfg.get("sim_mode", False)
        sim_time = cfg.get("sim_time", "")
        if sim_mode and sim_time:
            end_dt = datetime.fromisoformat(sim_time.replace(" ", "T"))
        else:
            end_dt = datetime.now()
        start_dt = end_dt - timedelta(minutes=total_min)

        start_str = start_dt.strftime("%Y-%m-%d %H:%M:%S")
        end_str   = end_dt.strftime("%Y-%m-%d %H:%M:%S")

        # Parse tag range
        m_s = _re.search(r'\d+', tag_from)
        m_e = _re.search(r'\d+', tag_to)
        if not m_s or not m_e:
            return jsonify({"error": "Tag 範圍格式錯誤"}), 400
        prefix  = tag_from[:m_s.start()]
        n_start = int(m_s.group())
        n_end   = int(m_e.group())
        width   = len(m_s.group())
        tag_cols = [f"{prefix}{str(n).zfill(width)}" for n in range(n_start, n_end + 1)]
        if cfg.get("cd_reverse", False):
            tag_cols = list(reversed(tag_cols))

        # Parse schema.table
        if "." in table:
            schema, tbl_name = table.split(".", 1)
        else:
            schema, tbl_name = "dbo", table

        # Find connection
        all_conns = _read_json(DB_CONN_FILE, [])
        conn_cfg  = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn_cfg:
            return jsonify({"error": f"找不到連線 {conn_id}"}), 404

        try:
            import pyodbc
            conn_str = _build_conn_str(conn_cfg)
            t_col = f"[{time_col}]"
            tbl   = f"[{schema}].[{tbl_name}]"

            # bucket expression
            if interval == 1:
                bucket_expr = f"CAST(CONVERT(VARCHAR(16), {t_col}, 120) AS VARCHAR)"
            else:
                bucket_expr = (f"CONVERT(VARCHAR(16), DATEADD(minute, "
                               f"DATEDIFF(minute, 0, {t_col}) / {interval} * {interval}, 0), 120)")

            avg_parts = ", ".join(
                f"AVG(TRY_CAST([{c}] AS FLOAT)) AS [{c}]" for c in tag_cols
            )
            sql = (f"SELECT {bucket_expr} AS bucket, {avg_parts} "
                   f"FROM {tbl} "
                   f"WHERE {t_col} >= '{start_str}' AND {t_col} < '{end_str}' "
                   f"GROUP BY {bucket_expr} ORDER BY bucket")

            with pyodbc.connect(conn_str, timeout=30) as db_conn:
                cur = db_conn.cursor()
                cur.execute(sql)
                col_names = [d[0] for d in cur.description]  # ["bucket", "tag029", ...]
                rows = cur.fetchall()

            # Build result
            buckets = []
            heatmap = []      # per-bucket, per-tag avg
            bucket_stds = []  # per-bucket std dev across tags (CD spread)
            for row in rows:
                buckets.append(row[0])
                vals = [_safe_val(v) for v in row[1:]]
                heatmap.append(vals)
                nums = [v for v in vals if isinstance(v, (int, float))]
                if len(nums) >= 2:
                    mean = sum(nums) / len(nums)
                    std  = (sum((x - mean) ** 2 for x in nums) / (len(nums) - 1)) ** 0.5
                else:
                    std = 0.0
                bucket_stds.append(std)

            # Build groups
            group_data = []
            for g in range(groups):
                g_end   = end_dt - timedelta(minutes=g * group_min)
                g_start = g_end  - timedelta(minutes=group_min)
                g_start_s = g_start.strftime("%Y-%m-%d %H:%M")
                g_end_s   = g_end.strftime("%Y-%m-%d %H:%M")
                g_idx = [i for i, b in enumerate(buckets) if g_start_s <= b < g_end_s]
                g_rows = [heatmap[i] for i in g_idx]
                g_stds = [bucket_stds[i] for i in g_idx]
                if g_rows:
                    profile = []
                    for ti in range(len(tag_cols)):
                        v2 = [r[ti] for r in g_rows if isinstance(r[ti], (int, float))]
                        profile.append(round(sum(v2) / len(v2), 4) if v2 else None)
                    valid_stds = [s for s in g_stds if s is not None]
                    cd_2sigma = round((sum(valid_stds) / len(valid_stds)) * 2, 4) if valid_stds else None
                    all_p = [v for v in profile if v is not None]
                    cd_mean = round(sum(all_p) / len(all_p), 4) if all_p else None
                else:
                    profile   = [None] * len(tag_cols)
                    cd_2sigma = None
                    cd_mean   = None
                group_data.append({
                    "label":     f"{g_start_s[11:16]}~{g_end_s[11:16]}",
                    "profile":   profile,
                    "cd_2sigma": cd_2sigma,
                    "cd_mean":   cd_mean,
                })
            # group_data[0] = newest → reverse so index 0 = oldest
            group_data.reverse()

            return jsonify({
                "tags":       tag_cols,
                "buckets":    buckets,
                "heatmap":    heatmap,
                "groups":     group_data,
                "sim_mode":   sim_mode,
                "current_time": end_str,
                "y_min":      cfg.get("y_min"),
                "y_max":      cfg.get("y_max"),
            })

        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify({"error": str(e)}), 500
