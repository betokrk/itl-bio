"""Varre todas as telas no app real (headless) e diz o que apareceu."""
import json, sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8122"
EMAIL = sys.argv[2] if len(sys.argv) > 2 else "roberto@itlbio.com.br"
LARG = int(sys.argv[3]) if len(sys.argv) > 3 else 390

TELAS = ["home", "industrial", "orders", "clients", "catalog", "commission",
         "services", "negotiations", "tanners", "collections", "visits",
         "opportunities", "integrated", "admin", "order"]

with sync_playwright() as pw:
    b = pw.chromium.launch()
    pg = b.new_page(viewport={"width": LARG, "height": 844})
    erros = []
    pg.on("pageerror", lambda e: erros.append(str(e)))
    pg.on("console", lambda m: erros.append("console: " + m.text) if m.type == "error" else None)
    pg.goto(BASE, wait_until="networkidle")
    pg.fill("#l-email", EMAIL)
    pg.fill("#l-pass", "itl2026")
    pg.click("#lf button[type=submit]")
    pg.wait_for_timeout(4000)
    res = {}
    for t in TELAS:
        try:
            pg.evaluate("t => window.ITL.navigate(t, {}, true)", t)
            pg.wait_for_timeout(1200)
            txt = pg.inner_text("#view")
            h1 = pg.eval_on_selector("#view h1", "e => e.innerText") if pg.query_selector("#view h1") else ""
            if "Não foi possível abrir" in txt:
                res[t] = "ERRO: " + " ".join(txt.split())[:110]
            elif not txt.strip():
                res[t] = "VAZIA"
            else:
                res[t] = (h1 or "(sem titulo)") + " · " + str(len(txt)) + " chars"
        except Exception as e:
            res[t] = "EXC: " + str(e)[:80]
    print(json.dumps({"email": EMAIL, "largura": LARG, "telas": res,
                      "erros_js": erros[:10]}, ensure_ascii=False, indent=1))
    b.close()
