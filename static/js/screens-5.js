/* ITL Bio — Gestão de comissões.
   A regra é em FAIXAS e cada faixa tem três gatilhos:
     produto (SKU ou geral) · teto de desconto · teto de prazo de pagamento.
   Quem vende dentro de 100% da tabela à vista recebe mais; cada ponto de
   desconto e cada faixa de prazo reduzem a taxa. A faixa é TETO: sem faixa
   aplicável a comissão é zero, nunca a da última faixa. */
(function () {
'use strict';
const { S, api, esc, count, money, num, dateBR, modal, toast, navigate, hasAny,
        parseNum, registerScreen, confirmDialog } = window.ITL;
/* comissão pertence à empresa em foco: Industrial e Serviços têm tabelas próprias */
const empresaComissao = () => (S.company ? S.company.id : null);

const COM = { policy: null, rules: [], skus: [], policies: [] };
const PODER = () => hasAny(['commission.write']);

function brl(v) { return money(v, { zero: true }); }
function dias(v) {
  if (v === null || v === undefined || v === '') return 'sem limite';
  return Number(v) === 0 ? 'à vista' : Number(v) + ' dias';
}
function pctTabela(teto) {
  if (teto === null || teto === undefined || teto === '') return '100% da tabela';
  const d = Number(teto);
  return d === 0 ? '100% da tabela' : Math.round(100 - d) + '% da tabela';
}
function skuLabel(r) { return r.sku_code ? r.sku_code : 'Todos os produtos'; }

registerScreen('commission', async (p) => {
  const aba = p && p.tab ? p.tab : 'tabela';
  const [pol, list] = await Promise.all([
    api('/commission/policies/effective?company_id=' + empresaComissao()),
    api('/commission/policies?company_id=' + empresaComissao()),
  ]);
  COM.skus = pol.skus || [];
  COM.policies = list.items || [];
  /* A tela edita o RASCUNHO mais recente, se existir; senão mostra a vigente.
     Sem isso, "Nova versão" criava o rascunho e a tela voltava para a publicada,
     deixando o usuário sem como cadastrar a faixa. */
  const rascunhos = (list.items || []).filter(v => v.status === 'DRAFT');
  const vigente = (list.items || []).filter(v => v.status === 'PUBLISHED')[0] || null;
  const emEdicao = rascunhos[0] || vigente;
  COM.policy = emEdicao ? {
    id: emEdicao.id, version: emEdicao.version, status: emEdicao.status,
    valid_from: emEdicao.valid_from, base: emEdicao.base,
  } : pol.policy;
  COM.rules = emEdicao ? (emEdicao.rules || []) : (pol.rules || []);
  COM.vigente = vigente;

  const [extrato] = await Promise.all([
    api('/commission/statement').catch(() => ({ items: [], by_state: {} })),
  ]);

  const tabs = [['tabela', 'Tabela de comissão'], ['extrato', 'Extrato apurado'],
                ['versoes', 'Versões'], ['simular', 'Simular']];
  const tabsHtml = tabs.map(([id, rot]) =>
    '<button class="tab' + (aba === id ? ' on' : '') + '" data-cotab="' + id + '">' + rot + '</button>').join('');

  let corpo = '';
  if (aba === 'tabela') corpo = corpoTabela();
  else if (aba === 'extrato') corpo = corpoExtrato(extrato);
  else if (aba === 'versoes') corpo = corpoVersoes();
  else corpo = corpoSimular();

  return '<div class="ph"><div><h1>Comissões</h1>'
    + '<p>Faixa por produto, desconto e prazo de pagamento · '
    + (COM.policy
        ? (COM.policy.status === 'DRAFT'
            ? 'versão ' + COM.policy.version + ' em rascunho — ainda não vale'
            : 'versão ' + COM.policy.version + ' vigente desde ' + dateBR(COM.policy.valid_from))
        : 'nenhuma tabela publicada') + '</p></div>'
    + '<div class="act">' + (PODER() ? '<button class="btn" id="com-nova">＋ Nova versão</button>' : '')
    + '</div></div>'
    + '<div class="tabs mb12">' + tabsHtml + '</div>'
    + corpo;
});

registerScreen('__after_commission', (view, params) => {
  view.querySelectorAll('[data-cotab]').forEach(b => b.onclick = () =>
    navigate('commission', { tab: b.dataset.cotab }, true));
  const nb = view.querySelector('#com-nova');
  if (nb) nb.onclick = () => novaVersao();
  view.querySelectorAll('[data-edit-rule]').forEach(b => b.onclick = () =>
    editarFaixa(b.dataset.editRule));
  view.querySelectorAll('[data-del-rule]').forEach(b => b.onclick = () =>
    apagarFaixa(b.dataset.delRule));
  view.querySelectorAll('[data-add-rule]').forEach(b => b.onclick = () =>
    novaFaixa(b.dataset.addRule));
  const pub = view.querySelector('#com-publicar');
  if (pub) pub.onclick = () => publicar(pub.dataset.policy);
  const sim = view.querySelector('#com-simular');
  if (sim) sim.onclick = () => simular(view);
});


function corpoTabela() {
  const r = COM.rules;
  const editavel = COM.policy && COM.policy.status === 'DRAFT' && PODER();
  if (!COM.policy) {
    return '<div class="empty"><b>Nenhuma tabela de comissão publicada</b>'
      + 'Sem tabela publicada, ninguém recebe comissão — o pedido sai com zero.'
      + (PODER() ? '<div class="mt12"><button class="btn" data-add-rule="">＋ Criar tabela</button></div>' : '')
      + '</div>';
  }
  // agrupa por produto para ler como matriz
  const porSku = {};
  r.forEach(x => {
    const k = x.sku_id || '__geral__';
    (porSku[k] = porSku[k] || { sku: skuLabel(x), regras: [] }).regras.push(x);
  });
  const blocos = Object.keys(porSku).map(k => {
    const g = porSku[k];
    const linhas = g.regras.map(x => '<tr>'
      + '<td>' + pctTabela(x.max_discount_pct)
      + (x.max_discount_pct !== null && x.max_discount_pct !== '' ?
         ' <small class="muted">(desconto até ' + num(x.max_discount_pct, 2) + '%)</small>' : '') + '</td>'
      + '<td>' + dias(x.max_payment_days) + '</td>'
      + '<td class="r"><b>' + num(x.rate_pct, 2) + '%</b></td>'
      + (editavel ? '<td class="r">'
        + '<button class="btn xs sec" data-edit-rule="' + esc(x.id) + '">Editar</button> '
        + '<button class="btn xs danger" data-del-rule="' + esc(x.id) + '">Remover</button></td>' : '')
      + '</tr>').join('');
    return '<div class="card mb16"><div class="card-h"><h3>' + esc(g.sku) + '</h3>'
      + '<p class="small muted">' + count(g.regras.length) + ' faixa(s)</p></div>'
      + '<div class="tw"><table class="t"><thead><tr><th>Faixa (desconto)</th><th>Prazo</th>'
      + '<th class="r">Comissão</th>' + (editavel ? '<th></th>' : '') + '</tr></thead>'
      + '<tbody>' + linhas + '</tbody></table></div></div>';
  }).join('');

  const baseRotulo = { PRODUCT_NET: 'valor líquido do produto', PRODUCT_GROSS: 'valor bruto do produto',
                       TOTAL: 'total do pedido' }[COM.policy.base] || COM.policy.base;
  const publicada = COM.policy.status === 'PUBLISHED';

  return '<div class="kpis">'
    + '<div class="card kpi ok"><span>Versão vigente</span><b>v' + COM.policy.version + '</b>'
    + '<small>desde ' + dateBR(COM.policy.valid_from) + '</small></div>'
    + '<div class="card kpi"><span>Faixas cadastradas</span><b>' + count(r.length) + '</b>'
    + '<small>' + count(Object.keys(porSku).length) + ' produto(s)/grupo(s)</small></div>'
    + '<div class="card kpi"><span>Base de cálculo</span><b style="font-size:15px">' + esc(baseRotulo) + '</b>'
    + '<small>sobre o que a taxa incide</small></div>'
    + '<div class="card kpi"><span>Maior taxa</span><b>'
    + (r.length ? num(Math.max.apply(null, r.map(x => Number(x.rate_pct))), 2) + '%' : '—') + '</b>'
    + '<small>melhor condição da tabela</small></div>'
    + '</div>'
    + '<div class="alert info mb12"><span class="ai">i</span><div>'
    + '<b>A faixa é um teto.</b> Ela vale para desconto ATÉ aquele ponto e prazo ATÉ aqueles dias. '
    + 'Ganha a faixa mais estreita que ainda cobre o pedido; <b>desconto que não cai em nenhuma faixa '
    + 'resulta em comissão zero</b> — nunca na taxa da última faixa.</div></div>'
    + (publicada ? '<div class="alert warn mb12"><span class="ai">!</span><div>'
      + 'A versão vigente está <b>publicada</b> e não é editada: mudança de regra exige versão nova, '
      + 'senão a comissão já apurada passaria a apontar para regra que mudou. '
      + '<button class="btn xs mt8" id="com-nova2" onclick="document.querySelector(\'#com-nova\').click()">'
      + 'Criar nova versão</button></div></div>' : '')
    + blocos
    + (editavel ? '<div class="mt12"><button class="btn" data-add-rule="1">＋ Nova faixa</button> '
      + '<button class="btn sec" id="com-publicar" data-policy="' + esc(COM.policy.id) + '">Publicar versão</button></div>' : '');
}

function corpoExtrato(ex) {
  const st = { ESTIMATED: ['neutral', 'Previsão'], ELIGIBLE: ['info', 'Elegível'],
               ACCRUED: ['ok', 'Apurada'], PAID: ['ok', 'Paga'], REVERSED: ['bad', 'Estornada'] };
  const estados = Object.keys(ex.by_state || {});
  return '<div class="kpis">' + (estados.length ? estados.map(k => '<div class="card kpi">'
    + '<span>' + (st[k] ? st[k][1] : k) + '</span><b>' + brl(ex.by_state[k]) + '</b>'
    + '<small>soma dos lançamentos</small></div>').join('')
    : '<div class="card kpi"><span>Sem lançamentos</span><b>—</b><small>nenhuma comissão apurada</small></div>')
    + '</div>'
    + '<div class="card"><div class="tw"><table class="t"><thead><tr><th>Pedido</th><th>Vendedor</th>'
    + '<th class="r">Base</th><th class="r">%</th><th class="r">Valor</th><th>Estado</th><th>Criado</th>'
    + '</tr></thead><tbody>'
    + ((ex.items || []).length ? ex.items.map(c => '<tr>'
      + '<td><b>' + esc(c.number) + '</b></td><td class="small">' + esc(c.rc) + '</td>'
      + '<td class="r">' + money(c.base_amount) + '</td>'
      + '<td class="r">' + num(c.rate_pct, 2) + '%</td>'
      + '<td class="r"><b>' + money(c.amount) + '</b></td>'
      + '<td><span class="chip ' + (st[c.state] || ['neutral'])[0] + '">'
      + (st[c.state] ? st[c.state][1] : c.state) + '</span></td>'
      + '<td class="small muted">' + dateBR(c.created_at) + '</td></tr>').join('')
      : '<tr><td colspan="7"><div class="empty"><b>Nenhuma comissão apurada</b>'
        + 'O lançamento nasce quando o pedido é aprovado e faturado.</div></td></tr>')
    + '</tbody></table></div></div>'
    + '<div class="alert neutral mt16"><span class="ai">i</span><div>'
    + 'Previsão, elegível, apurada e paga são estados distintos — não somar entre si.</div></div>';
}

function corpoVersoes() {
  return '<div class="card"><div class="tw"><table class="t"><thead><tr>'
    + '<th>Versão</th><th>Rótulo</th><th>Vigência</th><th>Situação</th><th>Publicada por</th>'
    + '</tr></thead><tbody>'
    + COM.policies.map(v => '<tr><td><b>v' + v.version + '</b></td><td>' + esc(v.label) + '</td>'
      + '<td class="small">' + dateBR(v.valid_from) + ' → ' + (v.valid_to ? dateBR(v.valid_to) : 'sem fim') + '</td>'
      + '<td><span class="chip ' + (v.status === 'PUBLISHED' ? 'ok'
        : v.status === 'DRAFT' ? 'warn' : 'mute') + '">'
      + (v.status === 'PUBLISHED' ? 'Vigente' : v.status === 'DRAFT' ? 'Rascunho' : 'Encerrada') + '</span></td>'
      + '<td class="small muted">' + esc(v.published_by_name || '—') + '</td></tr>').join('')
    + '</tbody></table></div></div>';
}

function corpoSimular() {
  return '<div class="card" style="padding:16px"><h3 class="mb8">Simular comissão</h3>'
    + '<p class="small muted mb12">Veja quanto sai para um produto em cada faixa de desconto e prazo. '
    + 'Serve para mostrar ao vendedor antes de fechar.</p>'
    + '<div class="fields">'
    + '<div class="field"><label>Produto</label><select id="sim-sku">'
    + COM.skus.map(s => '<option value="' + esc(s.id) + '">' + esc(s.code) + ' · ' + esc(s.sales_unit)
      + '</option>').join('') + '</select></div>'
    + '<div class="field"><label>Quantidade (kg)</label>'
    + '<input id="sim-kg" inputmode="decimal" value="2000"></div>'
    + '<div class="field"><label>Prazo (dias)</label>'
    + '<input id="sim-dias" inputmode="numeric" value="30"></div>'
    + '</div>'
    + '<button class="btn mt12" id="com-simular">Calcular nas faixas</button>'
    + '<div id="sim-out" class="mt16"></div></div>';
}

async function simular(view) {
  const sku = view.querySelector('#sim-sku').value;
  const kg = parseNum(view.querySelector('#sim-kg').value) || 0;
  const d = parseNum(view.querySelector('#sim-dias').value) || 0;
  const out = view.querySelector('#sim-out');
  out.innerHTML = '<span class="spin"></span>';
  try {
    const r = await api('/commission/simulate', { method: 'POST', body: {
      sku_id: sku, kg: kg, payment_days: d,
      discounts: [0, 2, 3, 5, 8, 10, 15],
      company_id: empresaComissao(),
    } });
    out.innerHTML = '<div class="tw"><table class="t"><thead><tr>'
      + '<th>% da tabela</th><th class="r">Desconto</th><th class="r">Prazo</th>'
      + '<th class="r">Base</th><th class="r">Comissão</th><th class="r">%</th></tr></thead><tbody>'
      + r.itens.map(i => '<tr>'
        + '<td><b>' + num(i.pct_da_tabela, 0) + '%</b></td>'
        + '<td class="r">' + num(i.discount_pct, 2) + '%</td>'
        + '<td class="r">' + dias(i.payment_days) + '</td>'
        + '<td class="r">' + brl(i.base) + '</td>'
        + '<td class="r"><b>' + brl(i.comissao) + '</b></td>'
        + '<td class="r">' + (i.regra_encontrada ? num(i.rate_pct, 2) + '%'
           : '<span class="chip warn">sem faixa</span>') + '</td></tr>').join('')
      + '</tbody></table></div>'
      + '<div class="small muted mt8">' + esc(r.aviso) + '</div>';
  } catch (e) {
    out.innerHTML = '<div class="alert bad"><span class="ai">×</span><div>' + esc(e.message) + '</div></div>';
  }
}

async function novaVersao() {
  try {
    const r = await api('/commission/policies', { method: 'POST', body: {
      company_id: empresaComissao() } });
    toast('Versão ' + r.version + ' criada em rascunho, copiando as faixas da anterior.', 'ok');
    navigate('commission', { tab: 'tabela' }, true);
  } catch (e) { toast(e.message, 'bad'); }
}

function novaFaixa() {
  modal({
    title: 'Nova faixa de comissão',
    wide: true,
    body: '<div class="alert info mb12"><span class="ai">i</span><div>'
      + 'Uma faixa diz: <b>até este desconto</b> e <b>até este prazo</b>, a comissão é esta taxa. '
      + 'Deixe o produto em branco para valer a todos.</div></div>'
      + '<div class="fields">'
      + '<div class="field full"><label>Produto</label><select id="fa-sku">'
      + '<option value="">Todos os produtos (geral)</option>'
      + COM.skus.map(s => '<option value="' + esc(s.id) + '">' + esc(s.code) + ' · '
        + esc(s.sales_unit) + '</option>').join('') + '</select></div>'
      + '<div class="field"><label>Teto de desconto (%)</label>'
      + '<input id="fa-desc" inputmode="decimal" placeholder="0 = 100% da tabela"></div>'
      + '<div class="field"><label>Prazo máximo (dias)</label>'
      + '<input id="fa-dias" inputmode="numeric" placeholder="0 = à vista · vazio = sem limite"></div>'
      + '<div class="field"><label>Comissão (%) <span class="req">*</span></label>'
      + '<input id="fa-taxa" inputmode="decimal" placeholder="2.5"></div>'
      + '</div>'
      + '<div class="small muted">Exemplo: desconto 0% e prazo 0 dia = "100% da tabela à vista". '
      + 'Desconto 10% e prazo 60 = "90% da tabela em até 60 dias".</div>',
    footer: '<button class="btn sec" data-close>Cancelar</button>'
      + '<button class="btn" id="fa-save">Adicionar faixa</button>',
    onMount(el, close) {
      el.querySelector('#fa-save').onclick = async () => {
        const taxa = parseNum(el.querySelector('#fa-taxa').value);
        if (taxa === null) { toast('Informe a comissão em %.', 'warn'); return; }
        const descV = el.querySelector('#fa-desc').value.trim();
        const diasV = el.querySelector('#fa-dias').value.trim();
        try {
          await api('/commission/policies/' + COM.policy.id + '/rules', { method: 'POST', body: {
            sku_id: el.querySelector('#fa-sku').value || null,
            max_discount_pct: descV === '' ? null : parseNum(descV),
            max_payment_days: diasV === '' ? null : parseInt(diasV, 10),
            rate_pct: taxa,
            company_id: empresaComissao(),
          } });
          close(); toast('Faixa adicionada.', 'ok');
          navigate('commission', { tab: 'tabela' }, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    },
  });
}

function editarFaixa(id) {
  const r = COM.rules.find(x => x.id === id);
  if (!r) return;
  modal({
    title: 'Editar faixa · ' + skuLabel(r),
    body: '<div class="fields">'
      + '<div class="field"><label>Teto de desconto (%)</label>'
      + '<input id="fe-desc" inputmode="decimal" value="' + (r.max_discount_pct === null ? '' : r.max_discount_pct) + '"></div>'
      + '<div class="field"><label>Prazo máximo (dias)</label>'
      + '<input id="fe-dias" inputmode="numeric" value="' + (r.max_payment_days === null ? '' : r.max_payment_days) + '"></div>'
      + '<div class="field"><label>Comissão (%)</label>'
      + '<input id="fe-taxa" inputmode="decimal" value="' + r.rate_pct + '"></div>'
      + '</div>',
    footer: '<button class="btn sec" data-close>Cancelar</button>'
      + '<button class="btn" id="fe-save">Salvar</button>',
    onMount(el, close) {
      el.querySelector('#fe-save').onclick = async () => {
        try {
          await api('/commission/rules/' + id, { method: 'PATCH', body: {
            max_discount_pct: el.querySelector('#fe-desc').value === '' ? null
              : parseNum(el.querySelector('#fe-desc').value),
            max_payment_days: el.querySelector('#fe-dias').value === '' ? null
              : parseInt(el.querySelector('#fe-dias').value, 10),
            rate_pct: parseNum(el.querySelector('#fe-taxa').value),
            company_id: empresaComissao(),
          } });
          close(); toast('Faixa atualizada.', 'ok');
          navigate('commission', { tab: 'tabela' }, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    },
  });
}

async function apagarFaixa(id) {
  const ok = await confirmDialog('Remover faixa', 'Remover esta faixa da comissão? '
    + 'Só vale para o rascunho — a versão publicada não muda.', 'Remover', { danger: true });
  if (!ok) return;
  try {
    await api('/commission/rules/' + id, { method: 'DELETE',
      body: { company_id: empresaComissao() } });
    toast('Faixa removida.', 'ok');
    navigate('commission', { tab: 'tabela' }, true);
  } catch (e) { toast(e.message, 'bad'); }
}

async function publicar(id) {
  const ok = await confirmDialog('Publicar versão',
    'A versão vigente é encerrada no dia anterior. Pedidos já aprovados mantêm '
    + 'a comissão que foi calculada.', 'Publicar');
  if (!ok) return;
  try {
    await api('/commission/policies/' + id + '/publish', { method: 'POST', body: {} });
    toast('Versão publicada. Passa a valer para os próximos pedidos.', 'ok');
    navigate('commission', { tab: 'tabela' }, true);
  } catch (e) { toast(e.message, 'bad'); }
}
})();
