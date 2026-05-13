from flask import Flask, send_from_directory, request, jsonify
from waitress import serve
from db_helpers import BASE_DIR, load_config, _read_json, _write_json, MOISTURE_CFG_FILE, MOISTURE_PROFILE_CFG_FILE
import db_api
import moisture_api
import monitor_api
import sim_api
from monitor_engine import engine, MONITOR_CFG_FILE

app = Flask(__name__)

# ── Moisture config ───────────────────────────────────────────────────────
@app.route("/api/moisture/config", methods=["GET", "POST"])
def api_moisture_config():
    if request.method == "GET":
        cfg = _read_json(MOISTURE_CFG_FILE, {})
        # Migrate old format (sources at top level) to new multi-config format
        if "sources" in cfg and "configs" not in cfg:
            cfg = {"configs": [{"id": "default", "name": "預設", "sources": cfg["sources"], "chart_range": cfg.get("chart_range", {})}]}
            _write_json(MOISTURE_CFG_FILE, cfg)
        return jsonify(cfg)
    body = request.get_json(force=True, silent=True) or {}
    _write_json(MOISTURE_CFG_FILE, body)
    return jsonify({"ok": True})

@app.route("/api/moisture/profile/config", methods=["GET", "POST"])
def api_moisture_profile_config():
    if request.method == "GET":
        return jsonify(_read_json(MOISTURE_PROFILE_CFG_FILE, {}))
    body = request.get_json(force=True, silent=True) or {}
    _write_json(MOISTURE_PROFILE_CFG_FILE, body)
    return jsonify({"ok": True})

# ── All other API routes ──────────────────────────────────────────────────
db_api.register_routes(app)
moisture_api.register_routes(app)
monitor_api.register_routes(app)
sim_api.register_routes(app)

# ── Error handlers ────────────────────────────────────────────────────────
@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found", "path": request.path}), 404
    return send_from_directory(BASE_DIR, "index.html")

@app.errorhandler(405)
def method_not_allowed(e):
    return jsonify({"error": "Method not allowed", "path": request.path, "method": request.method}), 405

@app.errorhandler(500)
def internal_error(e):
    return jsonify({"error": str(e)}), 500

@app.errorhandler(Exception)
def unhandled(e):
    import traceback
    print(traceback.format_exc(), flush=True)
    return jsonify({"error": str(e)}), 500

# ── Static files & root ───────────────────────────────────────────────────
@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")

@app.route("/<string:filename>")
def static_files(filename):
    return send_from_directory(BASE_DIR, filename)

# ── Start ─────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    cfg  = load_config()
    port = cfg.get("port", 8081)
    host = cfg.get("host", "0.0.0.0")

    # Reset enabled flag so monitor always starts stopped after server restart
    _mcfg = _read_json(MONITOR_CFG_FILE, {})
    if _mcfg.get("enabled"):
        _mcfg["enabled"] = False
        _write_json(MONITOR_CFG_FILE, _mcfg)

    print(f"Server running at http://localhost:{port}")
    serve(app, host=host, port=port, threads=16)
