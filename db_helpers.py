import json
import os
import threading
from pathlib import Path

BASE_DIR  = Path(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR  = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

CONFIG_PATH       = DATA_DIR / "config.json"
DB_CONN_FILE      = DATA_DIR / "db_connections.json"
DB_TEMPLATES_FILE = DATA_DIR / "db_templates.json"
DB_HISTORY_FILE   = DATA_DIR / "db_history.json"
DB_MAPPINGS_FILE  = DATA_DIR / "db_mappings.json"

# 水分 Profile 監控 — 獨立子資料夾
MOISTURE_DIR      = DATA_DIR / "moisture_monitor"
MOISTURE_DIR.mkdir(exist_ok=True)
MOISTURE_CFG_FILE = MOISTURE_DIR / "moisture_config.json"
MD_CACHE_FILE     = MOISTURE_DIR / "md_cache.json"
MOISTURE_PROFILE_CFG_FILE = MOISTURE_DIR / "profile_config.json"

# 舊版路徑相容：若根層還有舊檔，自動搬移到子資料夾
for _old, _new in [
    (DATA_DIR / "moisture_config.json", MOISTURE_CFG_FILE),
    (DATA_DIR / "md_cache.json",        MD_CACHE_FILE),
]:
    if _old.exists() and not _new.exists():
        _old.rename(_new)

_lock = threading.Lock()


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def _read_json(path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        pass
    return default


def _write_json(path, data):
    with _lock:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_best_driver():
    try:
        import pyodbc
        available = [d for d in pyodbc.drivers() if "SQL Server" in d]
        for p in ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                  "ODBC Driver 13 for SQL Server", "SQL Server"]:
            if p in available:
                return p
        return available[0] if available else "ODBC Driver 17 for SQL Server"
    except Exception:
        return "ODBC Driver 17 for SQL Server"


def _build_conn_str(conn, driver=None):
    drv = driver or conn.get("driver") or _get_best_driver()
    server = conn["server"].strip()
    if ":" in server and not server.startswith("tcp:"):
        host, port = server.rsplit(":", 1)
        server = f"tcp:{host},{port}"
    elif not server.startswith("tcp:"):
        server = f"tcp:{server}"
    s = f"DRIVER={{{drv}}};SERVER={server};DATABASE={conn['database']};"
    if conn.get("auth_type") == "sql":
        s += f"UID={conn.get('username','')};PWD={conn.get('password','')};"
    else:
        s += "Trusted_Connection=yes;"
    s += "Connect Timeout=10;"
    return s


def _db_connect(conn_str, connect_timeout=30, query_timeout=30):
    """pyodbc.connect with both connection and query timeouts set."""
    import pyodbc
    db_conn = pyodbc.connect(conn_str, timeout=connect_timeout)
    db_conn.timeout = query_timeout
    return db_conn
