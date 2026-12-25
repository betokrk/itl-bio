"""Data de negócio não pode andar de dia por causa de fuso."""
import re


import pytest


@pytest.fixture(scope="module")
def client():
    import app
    return app.create_app().test_client()


def test_datas_do_painel_sao_iso_sem_utc_shift(client):
    """As datas que o servidor devolve são 'YYYY-MM-DD' — o cliente lê os campos."""
    h = client.post("/api/v1/login", json={"email": "roberto@itlbio.com.br",
                                          "password": "itl2026"}).get_json()
    hd = {"Authorization": "Bearer " + h["token"]}
    v = client.get("/api/v1/visits?company_id=c0000000-0000-4000-8000-000000000001",
                   headers=hd).get_json()
    assert v["items"]
    for item in v["items"]:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", item["scheduled_at"])
        assert m, item["scheduled_at"]
        ano = int(m.group(1))
        assert ano >= 2025, f"ano absurdo: {item['scheduled_at']}"


def test_frontend_nao_usa_toisoString_para_data_de_negocio():
    """toISOString() converte para UTC e 'volta um dia' no Brasil."""
    import os
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    problemas = []
    for arq in ("screens-2.js", "screens-3.js", "screens-1.js", "core.js"):
        t = open(os.path.join(base, "static", "js", arq)).read()
        for linha in t.splitlines():
            if "toISOString()" not in linha:
                continue
            # timestamp técnico da fila (instante, não data de negócio) é legítimo
            if "nowLocalIso" in linha or "status:" in linha or "sent_at" in linha:
                continue
            problemas.append(f"{arq}: {linha.strip()[:90]}")
    assert not problemas, "use nowLocalIso(): " + " | ".join(problemas)
