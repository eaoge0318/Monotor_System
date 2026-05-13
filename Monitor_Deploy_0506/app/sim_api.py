from flask import request, jsonify
from db_helpers import _read_json, _write_json, DB_CONN_FILE
from sim_engine import sim_engine, SIM_CFG_FILE

_EMPTY_CFG = {}


def register_routes(app):

    # ── Connections ───────────────────────────────────────────────────────────
    @app.route("/api/sim/connections", methods=["GET"])
    def api_sim_connections():
        conns = _read_json(DB_CONN_FILE, [])
        return jsonify([
            {"id": c["id"], "name": c.get("name") or c.get("server", c["id"])}
            for c in conns
        ])

    # ── Config ────────────────────────────────────────────────────────────────
    @app.route("/api/sim/config", methods=["GET", "POST"])
    def api_sim_config():
        if request.method == "GET":
            return jsonify(_read_json(SIM_CFG_FILE, _EMPTY_CFG))
        body = request.get_json(force=True, silent=True) or {}
        _write_json(SIM_CFG_FILE, body)
        return jsonify({"ok": True})

    # ── Start ─────────────────────────────────────────────────────────────────
    @app.route("/api/sim/start", methods=["POST"])
    def api_sim_start():
        body = request.get_json(force=True, silent=True) or {}
        if not body.get("connection_id"):
            return jsonify({"error": "缺少連線 ID"}), 400
        _write_json(SIM_CFG_FILE, body)
        sim_engine.start(body)
        return jsonify(sim_engine.get_status())

    # ── Stop ──────────────────────────────────────────────────────────────────
    @app.route("/api/sim/stop", methods=["POST"])
    def api_sim_stop():
        sim_engine.stop()
        return jsonify(sim_engine.get_status())

    # ── Status ────────────────────────────────────────────────────────────────
    @app.route("/api/sim/status", methods=["GET"])
    def api_sim_status():
        return jsonify(sim_engine.get_status())

    # ── Preview target table (last N rows) ────────────────────────────────────
    @app.route("/api/sim/preview", methods=["POST"])
    def api_sim_preview():
        body    = request.get_json(force=True, silent=True) or {}
        conn_id = body.get("connection_id")
        schema  = body.get("target_schema") or body.get("schema", "dbo")
        table   = body.get("target_table")
        limit   = min(int(body.get("limit", 20)), 100)

        if not conn_id or not table:
            return jsonify({"error": "缺少參數"}), 400

        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線"}), 404

        try:
            import pyodbc
            from db_helpers import _build_conn_str
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=15) as db:
                cur = db.cursor()
                # Check table exists
                cur.execute(f"""
                    SELECT 1 FROM INFORMATION_SCHEMA.TABLES
                    WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
                """, schema, table)
                if not cur.fetchone():
                    return jsonify({"rows": [], "columns": [], "exists": False})

                cur.execute(f"SELECT TOP {limit} * FROM [{schema}].[{table}] ORDER BY (SELECT NULL)")
                columns = [d[0] for d in cur.description]
                rows = []
                for r in cur.fetchall():
                    rows.append({columns[i]: (str(v) if v is not None else None) for i, v in enumerate(r)})
            return jsonify({"rows": rows, "columns": columns, "exists": True})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Tables (same as monitor) ──────────────────────────────────────────────
    @app.route("/api/sim/tables", methods=["POST"])
    def api_sim_tables():
        body    = request.get_json(force=True, silent=True) or {}
        conn_id = body.get("connection_id")
        if not conn_id:
            return jsonify({"error": "缺少連線 ID"}), 400
        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線"}), 404
        try:
            import pyodbc
            from db_helpers import _build_conn_str
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=15) as db:
                cur = db.cursor()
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

    # ── Columns ───────────────────────────────────────────────────────────────
    @app.route("/api/sim/columns", methods=["POST"])
    def api_sim_columns():
        body    = request.get_json(force=True, silent=True) or {}
        conn_id = body.get("connection_id")
        schema  = body.get("schema", "dbo")
        table   = body.get("table", "")
        if not conn_id or not table:
            return jsonify({"error": "缺少參數"}), 400
        all_conns = _read_json(DB_CONN_FILE, [])
        conn = next((c for c in all_conns if c["id"] == conn_id), None)
        if not conn:
            return jsonify({"error": "找不到連線"}), 404
        try:
            import pyodbc
            from db_helpers import _build_conn_str
            conn_str = _build_conn_str(conn)
            with pyodbc.connect(conn_str, timeout=15) as db:
                cur = db.cursor()
                cur.execute(f"SELECT TOP 0 * FROM [{schema}].[{table}]")
                cols = [d[0] for d in cur.description]
            return jsonify({"columns": cols})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
