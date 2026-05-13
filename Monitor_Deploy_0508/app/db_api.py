import uuid
import math
import time
from datetime import datetime
from flask import request, jsonify
from db_helpers import (
    _read_json, _write_json, _build_conn_str, _get_best_driver,
    DB_CONN_FILE, DB_TEMPLATES_FILE, DB_HISTORY_FILE, DB_MAPPINGS_FILE,
)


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

    @app.route("/api/db/drivers")
    def api_drivers():
        try:
            import pyodbc
            drivers = [d for d in pyodbc.drivers() if "SQL Server" in d]
            return jsonify({"drivers": drivers, "recommended": _get_best_driver()})
        except Exception as e:
            return jsonify({"drivers": [], "recommended": "", "error": str(e)})

    # ── Connections ───────────────────────────────────────────────────────

    @app.route("/api/db/connections", methods=["GET", "POST"])
    def api_connections():
        if request.method == "GET":
            conns = _read_json(DB_CONN_FILE, [])
            safe = []
            for c in conns:
                s = dict(c)
                if s.get("password"):
                    s["password"] = "••••••"
                safe.append(s)
            return jsonify({"connections": safe})

        req = request.get_json()
        conns = _read_json(DB_CONN_FILE, [])
        now = datetime.now().isoformat()
        if req.get("id"):
            found = False
            for c in conns:
                if c["id"] == req["id"]:
                    c.update({
                        "name": req["name"], "server": req["server"],
                        "database": req["database"], "auth_type": req.get("auth_type", "windows"),
                        "username": req.get("username", ""), "driver": req.get("driver", ""),
                        "updated_at": now,
                    })
                    if req.get("password") and req["password"] != "••••••":
                        c["password"] = req["password"]
                    found = True
                    break
            if not found:
                return jsonify({"ok": False, "error": "連線不存在"}), 404
        else:
            conns.append({
                "id": str(uuid.uuid4()), "name": req["name"],
                "server": req["server"], "database": req["database"],
                "auth_type": req.get("auth_type", "windows"),
                "username": req.get("username", ""), "password": req.get("password", ""),
                "driver": req.get("driver", ""), "created_at": now,
            })
        _write_json(DB_CONN_FILE, conns)
        return jsonify({"ok": True})

    @app.route("/api/db/connections/<conn_id>", methods=["DELETE"])
    def api_delete_connection(conn_id):
        conns = [c for c in _read_json(DB_CONN_FILE, []) if c["id"] != conn_id]
        _write_json(DB_CONN_FILE, conns)
        return jsonify({"ok": True})

    @app.route("/api/db/test", methods=["POST"])
    def api_test_connection():
        req = request.get_json()
        try:
            import pyodbc
            password = req.get("password", "")
            if password == "••••••" and req.get("id"):
                for c in _read_json(DB_CONN_FILE, []):
                    if c["id"] == req["id"]:
                        password = c.get("password", "")
                        break
            tmp = dict(req)
            tmp["password"] = password
            conn_str = _build_conn_str(tmp, req.get("driver") or None)
            with pyodbc.connect(conn_str, timeout=10) as con:
                cur = con.cursor()
                cur.execute("SELECT @@VERSION")
                row = cur.fetchone()
                version = row[0].split("\n")[0].strip() if row else "連線成功"
            return jsonify({"ok": True, "version": version})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)})

    @app.route("/api/db/tables", methods=["POST"])
    def api_tables():
        req = request.get_json()
        conn_id = req.get("connection_id")
        conn = next((c for c in _read_json(DB_CONN_FILE, []) if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "連線不存在"}), 404
        try:
            import pyodbc
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=10) as con:
                cur = con.cursor()
                tables = [{"schema": r.table_schem, "name": r.table_name, "full": f"{r.table_schem}.{r.table_name}"}
                          for r in cur.tables(tableType="TABLE")]
                views  = [{"schema": r.table_schem, "name": r.table_name, "full": f"{r.table_schem}.{r.table_name}"}
                          for r in cur.tables(tableType="VIEW")]
            return jsonify({"tables": tables, "views": views})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/db/preview", methods=["POST"])
    def api_preview():
        req = request.get_json()
        conn_id = req.get("connection_id")
        sql = req.get("sql", "").strip()
        limit = req.get("limit", 200)
        conn = next((c for c in _read_json(DB_CONN_FILE, []) if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "連線不存在"}), 404
        try:
            import pyodbc
            conn_str = _build_conn_str(conn)
            t0 = time.time()
            with pyodbc.connect(conn_str, timeout=30) as con:
                cur = con.cursor()
                cur.execute(sql)
                cols = [d[0] for d in cur.description]
                all_rows = cur.fetchmany(limit)
            elapsed = round((time.time() - t0) * 1000)
            rows = [[_safe_val(v) for v in row] for row in all_rows]
            return jsonify({"columns": cols, "rows": rows, "row_count": len(rows), "duration_ms": elapsed})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/api/db/columns", methods=["POST"])
    def api_columns():
        req = request.get_json()
        conn_id = req.get("connection_id")
        schema = req.get("schema", "dbo")
        table = req.get("table")
        conn = next((c for c in _read_json(DB_CONN_FILE, []) if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "連線不存在"}), 404
        try:
            import pyodbc
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=10) as con:
                cur = con.cursor()
                columns = [{"name": r.column_name, "type": r.type_name}
                           for r in cur.columns(schema=schema, table=table)]
            return jsonify({"columns": columns})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Templates ─────────────────────────────────────────────────────────

    @app.route("/api/db/templates", methods=["GET", "POST"])
    def api_templates():
        if request.method == "GET":
            return jsonify({"templates": _read_json(DB_TEMPLATES_FILE, [])})
        req = request.get_json()
        templates = _read_json(DB_TEMPLATES_FILE, [])
        now = datetime.now().isoformat()
        existing = next((t for t in templates if t.get("id") == req.get("id")), None)
        if existing:
            existing.update({"name": req["name"], "sql": req["sql"],
                             "connection_id": req.get("connection_id", ""), "updated_at": now})
        else:
            templates.insert(0, {"id": str(uuid.uuid4()), "name": req["name"],
                                  "sql": req["sql"], "connection_id": req.get("connection_id", ""),
                                  "created_at": now})
        _write_json(DB_TEMPLATES_FILE, templates)
        return jsonify({"ok": True})

    @app.route("/api/db/templates/<tpl_id>", methods=["DELETE"])
    def api_delete_template(tpl_id):
        _write_json(DB_TEMPLATES_FILE, [t for t in _read_json(DB_TEMPLATES_FILE, []) if t["id"] != tpl_id])
        return jsonify({"ok": True})

    # ── History ───────────────────────────────────────────────────────────

    @app.route("/api/db/history", methods=["GET", "POST"])
    def api_history():
        if request.method == "GET":
            return jsonify({"history": _read_json(DB_HISTORY_FILE, [])})
        req = request.get_json()
        history = _read_json(DB_HISTORY_FILE, [])
        history.insert(0, {
            "id": str(uuid.uuid4()),
            "connection_id": req.get("connection_id", ""),
            "connection_name": req.get("connection_name", ""),
            "sql": req.get("sql", ""), "row_count": req.get("row_count", 0),
            "duration_ms": req.get("duration_ms", 0),
            "executed_at": datetime.now().isoformat(),
        })
        _write_json(DB_HISTORY_FILE, history[:100])
        return jsonify({"ok": True})

    @app.route("/api/db/history/<hist_id>", methods=["DELETE"])
    def api_delete_history(hist_id):
        _write_json(DB_HISTORY_FILE, [h for h in _read_json(DB_HISTORY_FILE, []) if h["id"] != hist_id])
        return jsonify({"ok": True})

    # ── Mappings ──────────────────────────────────────────────────────────

    @app.route("/api/db/mappings", methods=["GET", "POST"])
    def api_mappings():
        if request.method == "GET":
            conn_id = request.args.get("connection_id")
            mappings = _read_json(DB_MAPPINGS_FILE, [])
            if conn_id:
                mappings = [m for m in mappings if m.get("connection_id") == conn_id]
            return jsonify({"mappings": mappings})
        req = request.get_json()
        mappings = _read_json(DB_MAPPINGS_FILE, [])
        mappings.append({
            "id": str(uuid.uuid4()),
            "connection_id": req.get("connection_id", ""),
            "schema": req.get("schema", "dbo"), "table": req.get("table", ""),
            "def_schema": req.get("def_schema", "dbo"), "def_table": req.get("def_table", ""),
            "display_col": req.get("display_col"), "created_at": datetime.now().isoformat(),
        })
        _write_json(DB_MAPPINGS_FILE, mappings)
        return jsonify({"ok": True})

    @app.route("/api/db/mappings/reorder", methods=["POST"])
    def api_reorder_mappings():
        req = request.get_json()
        ids = req.get("ids", [])
        conn_id = request.args.get("connection_id")
        all_m = _read_json(DB_MAPPINGS_FILE, [])
        others  = [m for m in all_m if m.get("connection_id") != conn_id]
        conn_m  = [m for m in all_m if m.get("connection_id") == conn_id]
        ordered = sorted(conn_m, key=lambda m: ids.index(m["id"]) if m["id"] in ids else 999)
        _write_json(DB_MAPPINGS_FILE, others + ordered)
        return jsonify({"ok": True})

    @app.route("/api/db/mappings/<map_id>", methods=["DELETE"])
    def api_delete_mapping(map_id):
        _write_json(DB_MAPPINGS_FILE, [m for m in _read_json(DB_MAPPINGS_FILE, []) if m["id"] != map_id])
        return jsonify({"ok": True})
