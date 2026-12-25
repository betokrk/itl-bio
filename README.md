# ITL Bio — Plataforma de Gestão Comercial

Aplicação web da ITL Bio (Serviços + Industrial): originação de resíduos, venda de
fertilizantes, aprovação por alçada, liberação administrativa, comissões, visitas e
sincronização offline.

## Stack
- Python 3 + Flask (API `/api/v1`), SQLite em volume persistente (`ITL_DATA_DIR`).
- Frontend sem framework (JS puro, PWA), servido pela própria aplicação.
- Cálculo no servidor: preço, frete, fiscal, prazo/juros, comissão e alçada são
  funções determinísticas versionadas (`engines.py`, `orders.py`).

## Rodar
```bash
pip install -r requirements.txt
python3 boot.py            # cria schema + base DEMO e sobe em :8080
python3 seed.py --force    # recria parâmetros globais (demonstração)
```
Acesso de demonstração: `rc@itlbio.com.br` / `itl2026` (todos os perfis na tela de login).

## Testes
```bash
python3 -m pytest tests/ -q     # matriz de aceite E01–E44 + invariantes
```

## Ambientes
- `ITL_AMBIENTE=DEMO` (padrão): base sintética, rótulo DEMO na tela. **O seed de
  demonstração se recusa a rodar em PROD.**
- `ITL_AMBIENTE=PROD`: começa vazio; só parâmetros homologados pela ITL.

## Variáveis
| Variável | Uso |
|---|---|
| `ITL_DATA_DIR` | Diretório do banco (volume Railway `/dados`) |
| `ITL_AMBIENTE` | `DEMO` ou `PROD` |
| `ITL_SECRET` | Chave de sessão/cookies |
| `ITL_ROTA_PROVIDER` | `DEMO`/`NONE`/provedor de rotas |
| `ITL_ROTA_FATOR_RODOVIA` | Fator linha reta → rodovia (demo) |
| `ITL_WEBHOOK_SECRET` | Assinatura HMAC do webhook do ERP |
| `ITL_OFFLINE_HOURS` | Validade do pacote offline |
| `PORT` | Porta HTTP |

## Gates do pedido
`CUSTOMER` (cadastro pré-aprovado) · `FISCAL` · `FREIGHT` · `CREDIT` · `DIRECTOR`
(exceção de alçada) · `ADMIN` (liberação). Nenhum pedido é liberado com gate
obrigatório pendente ou bloqueado; a decisão revalida tudo no instante do clique.

## Pendências que dependem da ITL
Ver tela **Administração → Pendências da ITL** (endpoint `/api/v1/admin/pendencias`):
CNPJs, peso do big bag, preços reais, fiscal homologado, provedor de rotas, prazo e
crédito, alçadas, comissão, metas, ERP, coeficientes industriais, qualidade/ambiental
e LGPD. Nada disso é inventado: o sistema bloqueia ou marca `n/d`.
