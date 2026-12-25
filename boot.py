"""
Boot do servidor: cria o schema, aplica o seed de demonstração uma única vez e
sobe a aplicação. Em ITL_AMBIENTE=PROD o seed de demonstração NÃO roda.
"""
import os
import sys

DB_DIR = os.environ.get("ITL_DATA_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "dados")
os.environ.setdefault("ITL_DB", os.path.join(DB_DIR, "itl.db"))
os.makedirs(DB_DIR, exist_ok=True)

import app as appmod
import db
import seed

db.init_db()

if os.environ.get("ITL_AMBIENTE", "DEMO").upper() != "PROD":
    conn = db.get_conn()
    try:
        has_users = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] > 0
    finally:
        conn.close()
    if not has_users:
        print("[boot] criando base de demonstração…", flush=True)
        seed.seed_all(force=False)
        try:
            import seed_demo
            seed_demo.seed_demo_data(force=False)
        except Exception as e:
            print("[boot] seed_demo falhou:", e, flush=True)
        print("[boot] base pronta.", flush=True)

application = appmod.create_app()

if __name__ == "__main__":
    application.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
