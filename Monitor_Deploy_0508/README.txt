========================================
  Monitor Reports - Deploy Package
  Built: 2026-05-08 09:08:36
  Mode:  AppOnly
========================================

[Structure]
  Monitor_Deploy_0508/
    app/              Application code
    app/data/         Settings files (keep these!)
    python/           Embedded Python + site-packages
    start.bat         Launch server (double-click)
    restart.bat       Stop & restart

[Fresh Deploy]
  1. Copy entire Monitor_Deploy_0508 folder to target machine
  2. Double-click start.bat
  3. Open http://localhost:8081

[Update Code Only (-AppOnly -SkipSettings)]
  1. Stop the server on target machine
  2. Overwrite app\ (NOT app\data\) with new app\ files
  3. Re-run start.bat

[Pages]
  /              -> 頞???    (monitor.html)
  /              -> 瘞游? Profile ??  (moisture_monitor.html)

[Do NOT overwrite when updating]
  app\data\config.json                          - port/host settings
  app\data\db_connections.json                  - DB credentials
  app\data\db_history.json                      - query history
  app\data\moisture_monitor\moisture_config.json - 瘞游??? data source config
  app\data\moisture_monitor\profile_config.json  - 瘞游? Profile ??閮剖?
  app\data\moisture_monitor\md_cache.json        - MD cache (safe to delete to recalculate)
