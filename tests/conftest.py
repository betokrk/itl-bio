"""
Cada arquivo de teste ganha banco e módulos próprios.

O pacote importa `db` uma única vez, então o caminho do banco fica grudado no
módulo. Sem reset, o segundo arquivo de teste reaproveita o banco do primeiro e
o seed falha por chave estrangeira — foi o que aconteceu.
"""
import os
import sys
import tempfile

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

MODS = ("app", "db", "auth", "engines", "orders", "seed", "seed_demo", "guard", "boot",
        "routes_auth", "routes_customers", "routes_catalog", "routes_orders",
        "routes_field", "routes_services", "routes_dashboard", "routes_admin", "routes_sync",
        "routes_comissoes")


def _reset(db_path: str):
    for m in MODS:
        sys.modules.pop(m, None)
    os.environ["ITL_DB"] = db_path
    os.environ["ITL_AMBIENTE"] = "DEMO"


@pytest.fixture(scope="session", autouse=True)
def _isolated_db(request):
    """Um banco por arquivo de teste, semeado uma vez."""
    caminho = os.path.join(tempfile.mkdtemp(prefix="itl-t-"), "itl.db")
    _reset(caminho)
    import seed
    import seed_demo
    seed.seed_all(force=True)
    seed_demo.seed_demo_data(force=True)
    yield caminho
    for m in MODS:
        sys.modules.pop(m, None)
