/* ITL Bio — telas: painel, comercial, pedidos, clientes. */
(function () {
'use strict';
const { S, api, money, num, int, tons, pct, dateBR, dateTimeBR, relTime, esc, toast, modal, confirmDialog, navigate, registerScreen, cached, invalidate, isOnline, enqueue, hasAny, parseNum, fmtInput, count } = window.ITL;

const companyQuery = () => 'company_id=' + encodeURIComponent(S.company ? S.company.id : '');
function serviceCompanyId() {
  const s = S.companies.find(c => c.business_type === 'SERVICE');
  return s ? s.id : (S.company ? S.company.id : '');
}
const isInd = () => S.company && S.company.business_type === 'INDUSTRIAL';

function kpi(label, value, sub, opts) {
  opts = opts || {};
  return `<div class="kpi">
    <div class="lbl">${esc(label)}${opts.chip || ''}</div>
    <div class="val ${opts.small ? 'sm' : ''}">${value}</div>
    ${opts.pct !== undefined && opts.pct !== null ?
      `<div class="bar ${opts.bar || ''}"><i style="width:${Math.min(100, Math.max(0, opts.pct))}%"></i></div>` : ''}
    ${sub ? `<div class="sub">${sub}</div>` : ''}
  </div>`;
}

function bars(series, keyA, keyB, labelFn) {
  const max = Math.max(1, ...series.map(s => Math.max(Number(s[keyA] || 0), Number(s[keyB] || 0))));
  const bars_ = series.map(s => {
    const a = Number(s[keyA] || 0), b = Number(s[keyB] || 0);
    return `<div class="bg">
      <div class="b" style="height:${(a / max * 100).toFixed(1)}%" data-v="${esc(money(a))}"></div>
      ${keyB ? `<div class="b t" style="height:${(b / max * 100).toFixed(1)}%" data-v="${esc(money(b))}"></div>` : ''}
    </div>`;
  }).join('');
  const labels = series.map(s => `<span>${esc(labelFn(s))}</span>`).join('');
  return `<div class="chart">${bars_}</div><div class="xlabels">${labels}</div>`;
}
const monthShort = (m) => {
  const names = ['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'];
  const mm = String(m).slice(5, 7);
  return names[parseInt(mm, 10) - 1] + '/' + String(m).slice(2, 4);
};
function funnel(rows, labelKey, valueKey, fmtFn) {
  const max = Math.max(1, ...rows.map(r => Number(r[valueKey] || 0)));
  return '<div class="funnel">' + rows.map(r =>
    `<div class="fr"><span class="muted">${esc(r[labelKey])}</span>
     <div class="tr"><i style="width:${(Number(r[valueKey] || 0) / max * 100).toFixed(1)}%"></i></div>
     <b>${fmtFn ? fmtFn(r[valueKey]) : int(r[valueKey])}</b></div>`).join('') + '</div>';
}

/* ================================================================ HOME */
registerScreen('home', async () => {
  const [ind, svc] = await Promise.all([
    /* o VENDEDOR também tem BI: sem dashboard.seller aqui, o RC abria o painel
       sem nenhum número — era o "tudo zerado" que ele via */
    isInd() || hasAny(['dashboard.seller', 'dashboard.coord', 'dashboard.director',
                       'dashboard.integrated', 'dashboard.admin'])
      ? api('/dashboard/industrial?' + companyQuery()).catch(() => null) : Promise.resolve(null),
    hasAny(['dashboard.originador', 'dashboard.director.service', 'dashboard.integrated'])
      ? api('/services/dashboard?company_id=' + encodeURIComponent(serviceCompanyId()))
          .catch(() => null) : Promise.resolve(null),
  ]);
  const todo = await api('/notifications').catch(() => ({ items: [] }));
  const unread = (todo.items || []).filter(n => !n.read_at);
  const k = ind ? ind.kpis : null;
  const sk = svc ? svc.kpis : null;
  const isRC = hasAny(['dashboard.seller']) && !hasAny(['dashboard.admin', 'dashboard.director']);

  let html = '';
  html += `<div class="ph"><div>
      <h1>${isRC ? 'Meu dia' : 'Visão integrada'}</h1>
      <p>${esc(S.company ? S.company.trade_name : '')} · ${esc(monthLabel())}</p>
    </div><div class="act">
      ${hasAny(['order.create']) ? '<button class="btn" data-go="order">＋ Novo pedido</button>' : ''}
      ${hasAny(['visit.write']) ? '<button class="btn sec" data-go="visits">Registrar visita</button>' : ''}
    </div></div>`;
  if (S.companies.length > 1) {
    html += `<div class="row-inline mb16">${S.companies.map(c =>
      `<button class="btn ${c.id === (S.company || {}).id ? '' : 'sec'} sm" data-switch="${esc(c.id)}">
        ${esc(c.trade_name)}</button>`).join('')}
      <span class="small muted">troca a empresa em foco</span></div>`;
  }

  if (unread.length) {
    html += `<div class="card mb16"><div class="card-h"><h3>Para você resolver</h3>
      <div class="right"><button class="btn xs ghost" data-act="read-all">Marcar como lidas</button></div></div>
      ${unread.slice(0, 4).map(n => `<div class="lrow">
        <div class="main"><b>${esc(n.title)}</b><small>${esc(n.body || '')} · ${relTime(n.created_at)}</small></div>
        ${n.ref_entity === 'sales_order' ? `<button class="btn xs sec" data-open-order="${n.ref_id}">Abrir</button>` : ''}
        ${n.ref_entity === 'party_role' ? `<button class="btn xs sec" data-open-client="${n.ref_id}">Ver</button>` : ''}
      </div>`).join('')}</div>`;
  }

  if (isRC && k) {
    html += `<div class="banner"><div class="leaves">🌿</div>
      <div><h2>${esc(greeting())}, ${esc((S.user.name || '').split(' ')[0])}.</h2>
        <p>${k.pending_orders ? k.pending_orders + ' pedido(s) aguardando andamento. ' : ''}
        ${k.target_pct !== null ? 'Você está em ' + pct(k.target_pct, 0) + ' da meta do mês.' : 'Sua meta do mês ainda não foi definida.'}</p></div>
      <div class="act"><button class="btn lime" data-go="order">Simular pedido</button></div></div>`;
  }

  html += '<div class="kpis">';
  if (k) {
    html += kpi('Pedidos aprovados · mês', money(k.revenue, { zero: true }),
      `${count(k.orders)} pedido(s) · ticket ${money(k.ticket_medio, { zero: true })}`,
      { pct: k.target_pct, bar: k.target_pct !== null && k.target_pct < 70 ? 'warn' : '' });
    html += kpi('Volume aprovado', tons(k.kg, 1),
      k.target_kg ? `Meta ${tons(k.target_kg, 0)} · ${pct(k.target_kg_pct, 0)}` : 'Sem meta cadastrada',
      { pct: k.target_kg_pct, bar: 'blue' });
  }
  if (sk) {
    html += kpi('Resíduo aceito · mês', tons(sk.accepted_t * 1000, 0),
      sk.target_t ? `Meta ${num(sk.target_t, 0)} t · ${pct(sk.target_pct, 0)}` : 'Sem meta cadastrada',
      { pct: sk.target_pct, bar: 'warn' });
    html += kpi('Curtumes ativos', int(sk.tanners),
      `${sk.qualified} apto(s) tecnicamente`);
  }
  if (!k && !sk) {
    html += kpi('Ambiente', 'DEMO', 'Dados sintéticos');
  }
  html += '</div>';

  if (ind && ind.series) {
    html += `<div class="g2">
      <div class="card"><div class="card-h"><h3>Pedidos aprovados × meta</h3>
        <p class="small muted">${esc(ind.period)} · valores de demonstração</p></div>
        <div style="padding:14px 18px 18px">
          ${bars(ind.series, 'revenue', 'target', s => monthShort(s.month))}
          <div class="legend"><span><i></i>Aprovado</span><span><i class="t"></i>Meta</span></div>
        </div></div>
      <div class="card"><div class="card-h"><h3>Funil de oportunidades</h3>
        <p class="small muted">Aberto e ganho no período</p></div>
        <div style="padding:14px 18px 18px">${funnel((ind.funnel || []).map(f => ({
          label: stageLabel(f.stage), n: f.n })), 'label', 'n')}
        <div class="alert neutral mt12"><span class="ai">i</span><div>Pipeline ponderado é
          estimativa; não é receita realizada.</div></div></div></div></div>`;
  }

  if (svc) {
    html += `<div class="g2">
      <div class="card"><div class="card-h"><h3>Originação por estágio</h3>
        <p class="small muted">Toneladas — estágios diferentes, nunca somados</p></div>
        <div style="padding:14px 18px 18px"><div class="kpis" style="grid-template-columns:repeat(2,1fr);margin:0">
          ${['potential_t','contracted_t','scheduled_t','received_t','accepted_t'].map((key, i) => {
            const labels = ['Potencial','Contratado','Programado','Recebido','Aceito'];
            return `<div class="kpi" style="box-shadow:none"><div class="lbl">${labels[i]}</div>
              <div class="val sm">${num(svc.kpis[key], 0)} t</div></div>`;
          }).join('')}
        </div>
        <div class="alert warn mt12"><span class="ai">!</span><div>
          <b>Cobertura industrial não calculada.</b> Depende de coeficiente de transformação
          validado pela Industrial — não presumimos 1 t de resíduo = 1 t de fertilizante.</div></div>
        </div></div>
      <div class="card"><div class="card-h"><h3>Captação por estado</h3>
        <p class="small muted">Potencial mensal indicado</p></div>
        <div style="padding:14px 18px 18px">${(svc.by_state || []).length ?
          funnel((svc.by_state || []).map(s => ({ label: s.uf, t: s.t })), 'label', 't',
                 v => num(v, 0) + ' t') :
          '<div class="empty"><b>Sem unidades</b>Cadastre curtumes e perfis de geração.</div>'}</div></div>
    </div>`;
  }

  if (!isRC) {
    html += `<div class="g2 eq">
      <div class="card"><div class="card-h"><h3>Atalhos</h3></div>
        <div class="lrow"><div class="main"><b>Simular um pedido</b>
          <small>Preço, frete, prazo e alçada calculados no servidor</small></div>
          <button class="btn xs sec" data-go="order">Abrir</button></div>
        <div class="lrow"><div class="main"><b>Aprovações pendentes</b>
          <small>Exceções de preço, prazo e liberação administrativa</small></div>
          <button class="btn xs sec" data-go="approvals">Ver fila</button></div>
        <div class="lrow"><div class="main"><b>Catálogo e tabelas</b>
          <small>9 SKUs, versões de preço e vigência</small></div>
          <button class="btn xs sec" data-go="catalog">Abrir</button></div>
      </div>
      <div class="card"><div class="card-h"><h3>Pendências de configuração</h3>
        <p class="small muted">O que depende da ITL real</p></div>
        <div style="padding:14px 18px">
          <div class="alert warn"><span class="ai">!</span><div>
            Ambiente de <b>demonstração</b>: preços, alçadas, prazos e tributos são sintéticos.
            Nenhuma venda real deve ser fechada aqui.</div></div>
          <button class="btn sec block mt12" data-go="admin">Ver lista completa</button>
        </div></div></div>`;
  }
  return html;
});

registerScreen('__after_home', (view) => {
  view.querySelectorAll('[data-switch]').forEach(b => b.onclick = async () => {
    S.company = S.companies.find(c => c.id === b.dataset.switch);
    await window.ITL.kvSet('company', S.company.id);
    window.ITL.invalidate();
    window.ITL.navigate('home', {}, true);
  });
  view.querySelectorAll('[data-open-order]').forEach(b => b.onclick = () =>
    openOrderModal(b.dataset.openOrder));
  view.querySelectorAll('[data-open-client]').forEach(b => b.onclick = () =>
    openClientModal(b.dataset.openClient));
  const ra = view.querySelector('[data-act="read-all"]');
  if (ra) ra.onclick = async () => {
    try { await api('/notifications/read', { method: 'POST', body: {} });
      toast('Notificações marcadas como lidas.', 'ok');
      window.ITL.updatePendingBadge(); navigate('home', {}, true); } catch (e) { toast(e.message, 'bad'); }
  };
});

function greeting() {
  const h = new Date().getHours();
  return h < 12 ? 'Bom dia' : h < 18 ? 'Boa tarde' : 'Boa noite';
}
function monthLabel() {
  return new Date().toLocaleDateString('pt-BR', { month: 'long', year: 'numeric' });
}
function stageLabel(s) {
  return { PROSPECT: 'Prospecção', QUALIFICATION: 'Qualificação', PROPOSAL: 'Proposta',
           NEGOTIATION: 'Negociação', WON: 'Ganho', LOST: 'Perdido' }[s] || s;
}

/* ========================================================== INDUSTRIAL */
registerScreen('industrial', async () => {
  const d = await api('/dashboard/industrial?' + companyQuery());
  const k = d.kpis;
  const st = { APPROVED: 'Aprovado', AWAITING_ADMIN: 'Aguard. admin', IN_APPROVAL: 'Diretoria',
               DRAFT: 'Rascunho', PENDING_GATES: 'Gates pendentes', REJECTED: 'Recusado',
               PENDING_REVALIDATION: 'Revalidar', IN_PROCESS: 'Em processo', INVOICED: 'Faturado',
               DELIVERED: 'Entregue', COMPLETED: 'Concluído', CANCELED: 'Cancelado', RETURNED: 'Devolvido' };
  return `<div class="ph"><div><h1>Comercial Industrial</h1>
      <p>${esc(monthLabel())} · ${d.scope === 'own' ? 'minha carteira' : d.scope === 'team' ? 'minha equipe' : 'visão ampla'}</p></div>
    <div class="act">${hasAny(['order.create']) ? '<button class="btn" data-go="order">＋ Novo pedido</button>' : ''}</div></div>
  <div class="kpis">
    ${kpi('Vendas aprovadas', money(k.revenue, { zero: true }), k.target_revenue ? `Meta ${money(k.target_revenue, { zero: true })}` : 'Sem meta',
      { pct: k.target_pct, bar: k.target_pct < 70 ? 'warn' : '' })}
    ${kpi('Volume aprovado', tons(k.kg, 1), k.target_kg ? `Meta ${tons(k.target_kg, 0)}` : 'Sem meta',
      { pct: k.target_kg_pct, bar: 'blue' })}
    ${kpi('Pedidos no mês', int(k.orders), 'Aprovados e em andamento')}
    ${kpi('Em aberto', int(k.pending_orders), 'Rascunhos e aprovações')}
    ${hasAny(['commission.read.own', 'commission.read.team', 'commission.read.all']) ?
      kpi('Comissão prevista', money(k.commission_forecast), 'Não apurada · separada da paga') : ''}
  </div>
  <div class="g2">
    <div class="card"><div class="card-h"><h3>Evolução mensal</h3><p class="small muted">Aprovado × meta</p></div>
      <div style="padding:14px 18px 18px">${bars(d.series, 'revenue', 'target', s => monthShort(s.month))}
      <div class="legend"><span><i></i>Aprovado</span><span><i class="t"></i>Meta</span></div></div></div>
    <div class="card"><div class="card-h"><h3>Ranking</h3><p class="small muted">Aprovado no mês</p></div>
      <div style="padding:6px 0">${(d.ranking || []).length ? d.ranking.map((r, i) =>
        `<div class="lrow"><div class="main"><b>${i + 1}. ${esc(r.name)}</b>
          <small>${count(r.n)} pedido(s)</small></div>
          <b class="tnum">${money(r.v, { zero: true })}</b></div>`).join('') :
        '<div class="empty"><b>Sem vendas aprovadas</b>O ranking aparece quando houver pedido liberado.</div>'}</div></div>
  </div>
  <div class="card"><div class="card-h"><h3>Pedidos por situação</h3></div>
    <div style="padding:14px 18px">${(d.by_status || []).length ?
      funnel(d.by_status.map(s => ({ label: st[s.status] || s.status, n: s.n })), 'label', 'n') :
      '<div class="empty"><b>Nenhum pedido</b>Crie um pedido para começar.</div>'}</div></div>`;
});

/* =============================================================== PEDIDOS */
registerScreen('orders', async (p) => {
  const q = new URLSearchParams({ company_id: S.company.id });
  if (p.status) q.set('status', p.status);
  const r = await api('/orders?' + q.toString());
  const badges = { APPROVED: 'ok', AWAITING_ADMIN: 'warn', IN_APPROVAL: 'warn',
    PENDING_GATES: 'bad', REJECTED: 'bad', DRAFT: 'neutral', CANCELED: 'gray',
    PENDING_REVALIDATION: 'warn', INVOICED: 'info', IN_PROCESS: 'info', RETURNED: 'warn' };
  const lbl = { APPROVED: 'Aprovado', AWAITING_ADMIN: 'Aguard. admin', IN_APPROVAL: 'Diretoria',
    PENDING_GATES: 'Gates', REJECTED: 'Recusado', DRAFT: 'Rascunho', CANCELED: 'Cancelado',
    PENDING_REVALIDATION: 'Revalidar', IN_PROCESS: 'Em processo', INVOICED: 'Faturado',
    RETURNED: 'Devolvido', DELIVERED: 'Entregue', COMPLETED: 'Concluído', SUBMITTED: 'Enviado' };
  const filters = [['', 'Todos'], ['APPROVED', 'Aprovados'], ['AWAITING_ADMIN', 'Aguard. admin'],
                   ['IN_APPROVAL', 'Diretoria'], ['PENDING_GATES', 'Gates'],
                   ['INVOICED', 'Faturados'], ['DRAFT', 'Rascunhos']];
  return `<div class="ph"><div><h1>Pedidos</h1>
      <p>${count(r.items.length)} pedido(s) · protocolo, situação e trilha</p></div>
    <div class="act">${hasAny(['order.create']) ? '<button class="btn" data-go="order">＋ Novo pedido</button>' : ''}</div></div>
  <div class="tabs">${filters.map(([v, l]) =>
    `<button class="${(p.status || '') === v ? 'on' : ''}" data-filter="${v}">${l}</button>`).join('')}</div>
  <div class="card">${r.items.length ? `<div class="tw"><table class="t clickable">
    <thead><tr><th>Pedido</th><th>Cliente</th><th class="r">Volume</th><th class="r">Total</th>
    <th>Situação</th><th>Comissão</th><th class="r">Data</th><th></th></tr></thead><tbody>
    ${r.items.map(o => `<tr data-order="${esc(o.id)}">
      <td class="strong">${esc(o.number || '—')}</td>
      <td>${esc(o.trade_name || o.legal_name)}<br><small class="muted">${esc(o.rc_name)}</small></td>
      <td class="r">${tons(o.total_kg, 1)}</td>
      <td class="r strong">${money(o.grand_total)}</td>
      <td><span class="chip ${badges[o.status] || 'neutral'}">${lbl[o.status] || o.status}</span></td>
      <td>${(o.comissoes_pagas ? '<span class="chip ok">paga</span>'
            : o.comissoes_apuradas ? '<span class="chip info">apurada</span>'
            : ['APPROVED', 'IN_PROCESS'].includes(o.status) ? '<span class="chip warn">a apurar</span>'
            : '<span class="small muted">—</span>')}</td>
      <td class="r small muted">${dateBR(o.created_at)}</td>
      <td class="r">${['APPROVED', 'IN_PROCESS'].includes(o.status) && hasAny(['order.release'])
        ? `<button class="btn xs sec" data-faturar="${esc(o.id)}">Faturar</button>` : ''}</td></tr>`).join('')}
    </tbody></table></div>` : `<div class="empty"><b>Nenhum pedido nesta situação</b>
      ${hasAny(['order.create']) ? '<button class="btn mt12" data-go="order">Criar o primeiro pedido</button>' : ''}</div>`}</div>
  <script type="application/json" id="orders-data">${JSON.stringify(r.items)}</script>`;
});
registerScreen('__after_orders', (view) => {
  view.querySelectorAll('[data-faturar]').forEach(b => b.onclick = (ev) => {
    ev.stopPropagation();
    faturarPedido(b.dataset.faturar);
  });
  view.querySelectorAll('[data-order]').forEach(tr => tr.onclick = () => openOrderModal(tr.dataset.order));
  view.querySelectorAll('[data-filter]').forEach(b => b.onclick = () =>
    navigate('orders', b.dataset.filter ? { status: b.dataset.filter } : {}));
});

/* Faturar fecha o ciclo e APURA a comissão. Sem isso o pedido ficava aprovado
   para sempre e a comissão nunca saía de "elegível". */
function faturarPedido(id) {
  modal({
    title: 'Faturar pedido',
    body: `<div class="alert info mb12"><span class="ai">i</span><div>
      Faturar encerra a etapa comercial e <b>apura a comissão</b> do vendedor com o
      valor que foi congelado na aprovação. Não altera o que já foi aprovado.</div></div>
      <div class="fields"><div class="field full">
        <label>Número da nota fiscal <span class="req">*</span></label>
        <input id="ft-nf" placeholder="Ex.: 001234"></div></div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn" id="ft-ok">Faturar e apurar comissão</button>`,
    onMount(el, close) {
      el.querySelector('#ft-ok').onclick = async () => {
        const nf = el.querySelector('#ft-nf').value.trim();
        if (!nf) { toast('Informe o número da nota fiscal.', 'warn'); return; }
        try {
          const r = await api('/orders/' + id + '/invoice', { method: 'POST',
            body: { invoice_number: nf } });
          close();
          toast('Pedido faturado. ' + (r.comissoes_apuradas
            ? 'Comissão apurada: ' + count(r.comissoes_apuradas) + ' linha(s).'
            : 'Nenhuma comissão elegível neste pedido.'), 'ok');
          window.ITL.invalidate();
          navigate('orders', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    },
  });
}

function gateChip(state) {
  const m = { PASSED: ['ok', '✓', 'Liberado'], PENDING: ['warn', '·', 'Pendente'],
              BLOCKED: ['bad', '×', 'Bloqueado'], SKIPPED: ['gray', '–', 'Não se aplica'] };
  const v = m[state] || m.PENDING;
  return `<span class="chip ${v[0]}">${v[1]} ${v[2]}</span>`;
}
async function openOrderModal(id) {
  let d;
  try { d = await api('/orders/' + id); } catch (e) { toast(e.message, 'bad'); return; }
  const o = d.order, cur = d.current_revision;
  const canAct = hasAny(['order.approve.exception', 'order.release', 'customer_approval.decide']);
  const reasons = (() => { try { return JSON.parse(cur.approval_reasons_json || '[]'); } catch (e) { return []; } })();
  const body = `
    <div class="flex between wrap gap8 mb12">
      <div><b style="font-size:15px">${esc(o.number)}</b>
        <div class="small muted">${esc(o.trade_name || o.legal_name)} · RC ${esc(o.rc_name)}</div></div>
      <div class="right">${gateChip(o.status === 'APPROVED' ? 'PASSED' :
        ['REJECTED','PENDING_GATES'].includes(o.status) ? 'BLOCKED' : 'PENDING')}
        <div class="small muted mt4">rev. ${o.current_revision} · ${dateBR(o.created_at)}</div></div>
    </div>
    ${reasons.length ? `<div class="alert warn mb12"><span class="ai">!</span><div>
      <b>Exceção solicitada</b><ul style="margin:6px 0 0 16px;padding:0">${reasons.map(r =>
        `<li>${esc(r.message || r.code)}</li>`).join('')}</ul></div></div>` : ''}
    <div class="g2 eq" style="gap:12px">
      <div class="card" style="box-shadow:none"><div style="padding:13px">
        <div class="small muted">Total</div>
        <div style="font-size:24px;font-weight:800;letter-spacing:-.03em">${money(cur.grand_total)}</div>
        <div class="small muted mt4">${tons(cur.total_kg, 1)} · ${money(
          Number(cur.grand_total) / Math.max(1, Number(cur.total_kg) / 1000))}/t</div>
      </div></div>
      <div class="card" style="box-shadow:none"><div style="padding:13px">
        <div class="sline"><span>Produtos</span><b>${money(cur.product_subtotal)}</b></div>
        <div class="sline"><span>Frete ITL</span><b>${money(cur.freight_total)}</b></div>
        <div class="sline"><span>Tributos</span><b>${money(cur.tax_total)}</b></div>
        <div class="sline"><span>Encargos</span><b>${money(cur.charges_total)}</b></div>
      </div></div>
    </div>
    <h4 class="mt16 mb8" style="font-size:13px">Itens</h4>
    <div class="tw"><table class="t"><thead><tr><th>SKU</th><th class="r">Qtd</th>
      <th class="r">R$/t</th><th class="r">Desc.</th><th class="r">Subtotal</th></tr></thead><tbody>
      ${d.items.map(i => `<tr><td><b>${esc(i.sku_code)}</b><br>
        <small class="muted">${esc(i.product_name)}</small></td>
        <td class="r">${tons(i.quantity_kg, 2)}${i.pack_count ? `<br><small class="muted">${count(i.pack_count)} emb.</small>` : ''}</td>
        <td class="r">${money(i.price_per_ton)}</td>
        <td class="r">${Number(i.discount_pct) ? pct(i.discount_pct, 2) : '—'}</td>
        <td class="r strong">${money(i.subtotal)}</td></tr>`).join('')}
    </tbody></table></div>
    <h4 class="mt16 mb8" style="font-size:13px">Gates desta revisão</h4>
    <div class="gates">${d.gates.map(g => `<div class="gate">
      <span class="gi ${g.state}">${g.state === 'PASSED' ? '✓' : g.state === 'BLOCKED' ? '×' : '·'}</span>
      <span><span class="gt">${gateName(g.type)}</span><span class="gm">${esc(g.message || '')}</span></span>
    </div>`).join('')}</div>
    ${d.decisions.length ? `<h4 class="mt16 mb8" style="font-size:13px">Decisões</h4>
      <div class="tl">${d.decisions.map(x => `<div class="tl-i"><b>${gateName(x.gate_type)} · ${esc(x.decision)}
        </b><small>${esc(x.decided_by_name)} · ${dateTimeBR(x.decided_at)}</small>
        ${x.reasons_json && x.reasons_json !== '[]' ? `<div class="small muted">${esc(
          (JSON.parse(x.reasons_json) || []).join(' · '))}</div>` : ''}</div>`).join('')}</div>` : ''}
    <h4 class="mt16 mb8" style="font-size:13px">Histórico</h4>
    <div class="tl">${d.events.slice(0, 10).map(e => `<div class="tl-i">
      <b>${esc(eventName(e.type))}</b>
      <small>${dateTimeBR(e.at)} · rev. ${e.order_revision || '—'}</small>
      ${e.payload_json ? `<div class="small muted">${esc(safeMsg(e.payload_json))}</div>` : ''}
    </div>`).join('')}</div>`;
  let footer = `<button class="btn sec" data-close>Fechar</button>`;
  if (canAct && (o.status === 'IN_APPROVAL' || o.status === 'AWAITING_ADMIN' ||
                 o.status === 'PENDING_GATES')) {
    footer = `<button class="btn danger" data-decide="REJECT">Recusar</button>
      <button class="btn sec" data-decide="RETURN">Devolver</button>
      ${o.status === 'IN_APPROVAL' ? '<button class="btn" data-gate="DIRECTOR">Aprovar exceção</button>' : ''}
      ${o.status === 'AWAITING_ADMIN' && digits(d.gates, 'CREDIT') !== 'PASSED' ?
        '<button class="btn ghost" data-credit="1">Validar crédito</button>' : ''}
      ${o.status === 'AWAITING_ADMIN' ? '<button class="btn" data-gate="ADMIN">Liberar pedido</button>' : ''}
      ${o.status === 'PENDING_GATES' ? '' : ''}
      <button class="btn sec" data-close>Fechar</button>`;
  }
  modal({
    title: 'Pedido ' + (o.number || ''),
    wide: true, body, footer,
    onMount(el, close) {
      el.querySelectorAll('[data-decide]').forEach(b => b.onclick = async () => {
        const reason = await confirmDialog(
          b.dataset.decide === 'REJECT' ? 'Recusar pedido' : 'Devolver para ajuste',
          'O motivo é obrigatório e fica na trilha de auditoria.',
          b.dataset.decide === 'REJECT' ? 'Recusar' : 'Devolver',
          { danger: b.dataset.decide === 'REJECT', requireReason: true });
        if (!reason) return;
        try {
          await api(`/orders/${id}/gates/ADMIN/decisions`, { method: 'POST',
            body: { decision: b.dataset.decide, reason, revision: o.current_revision } });
          toast('Decisão registrada.', 'ok'); close();
          navigate('approvals', {}, true); window.ITL.updatePendingBadge();
        } catch (e) { toast(e.message, 'bad'); }
      });
      el.querySelectorAll('[data-credit]').forEach(b => b.onclick = () => {
        modal({
          title: 'Validar crédito do cliente',
          body: `<div class="alert info"><span class="ai">i</span><div>
            O crédito é aprovado pela Administração/Financeiro, separado do desconto.
            A liberação fica recusada enquanto este gate estiver pendente.</div></div>
            <div class="fields mt12">
              <div class="field"><label>Limite de crédito do cliente (R$)</label>
                <input id="cr-limit" inputmode="decimal" placeholder="250000"></div>
              <div class="field"><label>Situação</label><select id="cr-ok">
                <option value="1">Crédito aprovado</option><option value="0">Crédito recusado</option>
              </select></div>
              <div class="field full"><label>Observação</label>
                <textarea id="cr-note" placeholder="Consulta, parecer, restrição encontrada"></textarea></div>
            </div>`,
          footer: `<button class="btn sec" data-close>Cancelar</button>
            <button class="btn" id="cr-save">Registrar decisão</button>`,
          onMount(e2, close2) {
            e2.querySelector('#cr-save').onclick = async () => {
              const approved = e2.querySelector('#cr-ok').value === '1';
              try {
                await api(`/orders/${id}/credit-check`, { method: 'POST', body: {
                  approved, reason: e2.querySelector('#cr-note').value,
                  credit_limit: e2.querySelector('#cr-limit').value || null } });
                close2(); close(); toast('Crédito registrado.', 'ok');
                navigate(S.route, S.params, true);
              } catch (err) { toast(err.message, 'bad'); }
            };
          }
        });
      });
      el.querySelectorAll('[data-gate]').forEach(b => b.onclick = async () => {
        const gate = b.dataset.gate;
        const reason = await confirmDialog(
          gate === 'DIRECTOR' ? 'Aprovar exceção comercial' : 'Liberar pedido',
          gate === 'DIRECTOR'
            ? 'Você aprova as exceções desta revisão. O sistema revalida o cadastro do cliente neste instante.'
            : 'A liberação revalida cadastro, fiscal, frete e direção. Sem todos os gates, é recusada.',
          'Aprovar', { requireReason: true });
        if (!reason) return;
        try {
          await api(`/orders/${id}/gates/${gate}/decisions`, { method: 'POST',
            body: { decision: 'APPROVE', reason, revision: o.current_revision } });
          toast('Aprovado.', 'ok'); close(); navigate(S.route, S.params, true);
        } catch (e) { toast(e.message, 'bad'); }
      });
    }
  });
}
function digits(gates, type) {
  const g = (gates || []).find(x => x.type === type);
  return g ? g.state : null;
}
function safeMsg(json) {
  try { const j = JSON.parse(json); return j.message || ''; } catch (e) { return ''; }
}
function gateName(t) {
  return { CUSTOMER: 'Cadastro do cliente', FISCAL: 'Fiscal', FREIGHT: 'Frete/rota',
           CREDIT: 'Crédito', DIRECTOR: 'Alçada do diretor',
           ADMIN: 'Liberação administrativa' }[t] || t;
}
function eventName(t) {
  return { CREATE: 'Pedido criado', SUBMITTED: 'Enviado', SUBMIT_BLOCKED: 'Envio bloqueado',
    REVISION_CREATED: 'Nova revisão', REVALIDATION_REQUIRED: 'Revalidação necessária',
    GATE_DIRECTOR_APPROVED: 'Exceção aprovada', RELEASED: 'Pedido liberado',
    REJECTED: 'Recusado', RETURNED_FOR_FIX: 'Devolvido', CANCELED: 'Cancelado' }[t] || t;
}

/* =============================================================== CLIENTES */
registerScreen('clients', async (p) => {
  const q = (p.q || '');
  const params = new URLSearchParams({ company_id: S.company.id });
  if (q) params.set('q', q);
  const r = await api('/parties?' + params.toString());
  const ap = { APPROVED: ['ok', 'Liberado'], PENDING: ['warn', 'Em análise'],
    DRAFT: ['neutral', 'Rascunho'], REJECTED: ['bad', 'Recusado'],
    RETURNED: ['warn', 'Devolvido'], REVOKED: ['bad', 'Revogado'], EXPIRED: ['bad', 'Vencido'] };
  return `<div class="ph"><div><h1>Clientes</h1>
      <p>${count(r.items.length)} cadastro(s) · ${S.scope === 'own' ? 'minha carteira' : 'escopo autorizado'}</p></div>
    <div class="act">${hasAny(['party.write.draft', 'party.write.all']) ?
      '<button class="btn" data-act="new-client">＋ Novo cliente</button>' : ''}</div></div>
  <div class="card mb16"><div style="padding:12px">
    <input id="client-search" placeholder="Buscar por nome, cidade ou documento" value="${esc(q)}"
      inputmode="search" autocomplete="off">
  </div></div>
  <div class="card">${r.items.length ? `<div class="tw"><table class="t clickable">
    <thead><tr><th>Cliente</th><th>UF</th><th>Segmento</th><th>Cadastro</th><th>Responsável</th></tr></thead>
    <tbody>${r.items.map(c => {
      const a = ap[c.approval_status] || ['neutral', 'Sem cadastro'];
      return `<tr data-client="${esc(c.party_role_id)}">
        <td><b>${esc(c.trade_name || c.legal_name)}</b>
          ${c.trade_name && c.trade_name !== c.legal_name ? `<br><small class="muted">${esc(c.legal_name)}</small>` : ''}
          <br><small class="muted">${esc(c.document || '')}</small></td>
        <td>${esc(c.state || '—')}</td>
        <td class="small">${esc(segmentLabel(c.role_type, c.segment))}</td>
        <td><span class="chip ${a[0]}">${a[1]}</span></td>
        <td class="small muted">${esc(c.owner_name || '—')}</td></tr>`;
    }).join('')}</tbody></table></div>` :
    `<div class="empty"><b>Nenhum cliente encontrado</b>
      ${hasAny(['party.write.draft']) ? '<button class="btn mt12" data-act="new-client">Cadastrar cliente</button>' : ''}</div>`}
  </div>`;
});
function segmentLabel(role, seg) {
  return { TANNERY: 'Curtume', PRODUCER: 'Produtor rural', DISTRIBUTOR: 'Distribuidor',
           FERTILIZER_INDUSTRY: 'Indústria de fertilizantes' }[role] || seg || '—';
}
registerScreen('__after_clients', (view) => {
  view.querySelectorAll('[data-client]').forEach(tr => tr.onclick = () =>
    openClientModal(tr.dataset.client));
  view.querySelectorAll('[data-act="new-client"]').forEach(b => b.onclick = openNewClient);
  const s = view.querySelector('#client-search');
  if (s) s.oninput = window.ITL.debounce(() => navigate('clients', { q: s.value.trim() }, true), 420);
});

async function openClientModal(roleId) {
  let d;
  try { d = await api('/parties/' + roleId); } catch (e) { toast(e.message, 'bad'); return; }
  const pr = d.party_role, st = d.approval_state;
  const ap = (d.approvals || [])[0];
  const canDecide = hasAny(['customer_approval.decide']);
  const canSubmit = hasAny(['customer_approval.submit', 'party.write.all', 'party.write.draft']);
  const body = `
    <div class="flex between wrap gap8 mb12">
      <div><b style="font-size:15px">${esc(pr.trade_name || pr.legal_name)}</b>
        <div class="small muted">${esc(pr.legal_name)} · ${esc(pr.document || '')} · ${esc(pr.state || '')}</div></div>
      <span class="chip ${st.state === 'PASSED' ? 'ok' : 'bad'}">${st.state === 'PASSED' ? 'Cadastro liberado' : 'Venda bloqueada'}</span>
    </div>
    <div class="alert ${st.state === 'PASSED' ? 'ok' : 'bad'}"><span class="ai">${st.state === 'PASSED' ? '✓' : '!'}</span>
      <div>${esc(st.message)}</div></div>
    ${ap ? `<div class="g4 mt12" style="gap:8px">
      <div class="kpi" style="box-shadow:none;padding:10px"><div class="lbl">Situação</div>
        <div class="val sm" style="font-size:14px">${esc(ap.status)}</div></div>
      <div class="kpi" style="box-shadow:none;padding:10px"><div class="lbl">Vigência</div>
        <div class="val sm" style="font-size:14px">${dateBR(ap.valid_until)}</div></div>
      <div class="kpi" style="box-shadow:none;padding:10px"><div class="lbl">Crédito</div>
        <div class="val sm" style="font-size:14px">${esc(ap.credit_decision || '—')}</div></div>
      <div class="kpi" style="box-shadow:none;padding:10px"><div class="lbl">Limite</div>
        <div class="val sm" style="font-size:14px">${ap.credit_limit ? money(ap.credit_limit, { zero: true }) : '—'}</div></div>
    </div>` : ''}
    ${(d.sites || []).length ? `<h4 class="mt16 mb8" style="font-size:13px">Locais</h4>
      ${d.sites.map(s => `<div class="lrow" style="border:1px solid var(--line-2);border-radius:9px;margin-bottom:6px">
        <div class="main"><b>${esc(s.name || 'Local')}</b>
          <small>${esc(s.address_line || '')} ${esc(s.city || '')}/${esc(s.state || '')}
          ${s.lat ? ' · pin confirmado' : ' · sem coordenadas'}</small></div>
        <span class="chip ${s.purpose === 'GENERATOR' ? 'info' : 'neutral'}">${esc(s.purpose)}</span>
      </div>`).join('')}` : ''}
    ${(d.generator_profiles || []).length ? `<h4 class="mt16 mb8" style="font-size:13px">Perfis de geração</h4>
      ${d.generator_profiles.map(g => `<div class="lrow" style="border:1px solid var(--line-2);border-radius:9px;margin-bottom:6px">
        <div class="main"><b>Resíduo ${esc(g.commercial_code || '—')} · ${tons(g.potential_kg_month, 0)}/mês</b>
          <small>${esc(g.frequency || '')} · qualificação ${esc(g.qualification_status)}</small></div>
        <span class="chip ${g.qualification_status === 'APTO' ? 'ok' : 'warn'}">${esc(g.qualification_status)}</span>
      </div>`).join('')}` : ''}
    ${(d.visits || []).length ? `<h4 class="mt16 mb8" style="font-size:13px">Últimas visitas</h4>
      <div class="tl">${d.visits.slice(0, 4).map(v => `<div class="tl-i">
        <b>${esc(v.goal || 'Visita')} · ${esc(v.result || '')}</b>
        <small>${dateBR(v.scheduled_at)} · ${esc(v.next_action || 'sem follow-up')}</small></div>`).join('')}</div>` : ''}
    ${(d.orders || []).length ? `<h4 class="mt16 mb8" style="font-size:13px">Pedidos</h4>
      ${d.orders.slice(0, 5).map(o => `<div class="lrow" style="border:1px solid var(--line-2);border-radius:9px;margin-bottom:6px">
        <div class="main"><b>${esc(o.number || '—')}</b><small>${dateBR(o.created_at)}</small></div>
        <b>${money(o.grand_total)}</b></div>`).join('')}` : ''}`;
  let footer = '<button class="btn sec" data-close>Fechar</button>';
  if (canSubmit && (!ap || ['DRAFT', 'RETURNED', 'REJECTED', 'EXPIRED'].includes(ap.status))) {
    footer = `<button class="btn ghost" data-act="add-site">＋ Endereço</button>
      <button class="btn" data-act="submit-approval">Enviar para análise</button>` + footer;
  }
  if (canDecide && ap && ap.status === 'PENDING') {
    footer = `<button class="btn danger" data-act="reject">Recusar</button>
      <button class="btn" data-act="approve">Aprovar cadastro</button>` + footer;
  }
  modal({
    title: 'Cliente', body, footer,
    onMount(el, close) {
      const ad = el.querySelector('[data-act="add-site"]');
      if (ad) ad.onclick = () => addSiteModal(roleId, close);
      const sub = el.querySelector('[data-act="submit-approval"]');
      if (sub) sub.onclick = async () => {
        try {
          await api(`/parties/${roleId}/approval/submit`, { method: 'POST',
            body: { fiscal_complete: true, docs_complete: true } });
          toast('Enviado para análise da Administração.', 'ok'); close();
          navigate(S.route, S.params, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      const apv = el.querySelector('[data-act="approve"]');
      if (apv) apv.onclick = async () => {
        try {
          await api(`/customer-approvals/${ap.id}/decision`, { method: 'POST',
            body: { decision: 'APPROVE' } });
          toast('Cadastro aprovado e vigente.', 'ok'); close();
          navigate(S.route, S.params, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      const rj = el.querySelector('[data-act="reject"]');
      if (rj) rj.onclick = async () => {
        const reason = await confirmDialog('Recusar cadastro', 'Informe o motivo — o solicitante será avisado.',
          'Recusar', { danger: true, requireReason: true });
        if (!reason) return;
        try {
          await api(`/customer-approvals/${ap.id}/decision`, { method: 'POST',
            body: { decision: 'REJECT', reason } });
          toast('Cadastro recusado.', 'ok'); close(); navigate(S.route, S.params, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

function openNewClient() {
  modal({
    title: 'Novo cliente',
    body: `<div class="alert info mb12"><span class="ai">i</span><div>
      O cadastro nasce <b>em análise</b>. Você pode simular, mas a venda só é liberada
      depois da aprovação da Administração de Vendas.</div></div>
      <div class="fields">
        <div class="field full"><label>Razão social / nome <span class="req">*</span></label>
          <input id="nc-name" placeholder="Ex.: Agro Vale Verde Ltda"></div>
        <div class="field"><label>Tipo</label><select id="nc-kind"><option value="PJ">Pessoa jurídica</option>
          <option value="PF">Pessoa física</option></select></div>
        <div class="field"><label>CPF/CNPJ</label><input id="nc-doc" inputmode="numeric" placeholder="00.000.000/0000-00"></div>
        <div class="field"><label>Segmento</label><select id="nc-seg">
          <option value="PRODUCER">Produtor rural</option><option value="DISTRIBUTOR">Distribuidor / cooperativa</option>
          <option value="FERTILIZER_INDUSTRY">Indústria de fertilizantes</option></select></div>
        <div class="field"><label>Natureza fiscal</label><select id="nc-fisc">
          <option value="PJ">PJ</option><option value="PF">PF</option>
          <option value="PRODUTOR_RURAL">Produtor rural</option></select></div>
        <div class="field"><label>Município</label><input id="nc-city"></div>
        <div class="field"><label>UF</label><select id="nc-state">
          ${['SC','PR','RS','SP','MG','GO','MS','MT','BA','ES'].map(u => `<option>${u}</option>`).join('')}
        </select></div>
        <div class="field full"><label>Endereço de entrega</label>
          <input id="nc-addr" placeholder="Rodovia, km, referência"></div>
      </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
             <button class="btn" id="nc-save">Cadastrar cliente</button>`,
    onMount(el, close) {
      el.querySelector('#nc-save').onclick = async () => {
        const name = el.querySelector('#nc-name').value.trim();
        if (!name) { toast('Informe a razão social.', 'warn'); return; }
        const btn = el.querySelector('#nc-save');
        btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Salvando…';
        try {
          const r = await api('/parties', { method: 'POST', body: {
            legal_name: name, kind: el.querySelector('#nc-kind').value,
            document: el.querySelector('#nc-doc').value,
            role_type: el.querySelector('#nc-seg').value,
            segment: 'B2C', fiscal_nature: el.querySelector('#nc-fisc').value,
            city: el.querySelector('#nc-city').value, state: el.querySelector('#nc-state').value,
            address_line: el.querySelector('#nc-addr').value,
            company_id: S.company.id,
          }});
          close(); toast('Cliente cadastrado. Cadastro em análise.', 'ok');
          navigate('clients', {}, true);
        } catch (e) {
          btn.disabled = false; btn.textContent = 'Cadastrar cliente';
          toast(e.message, 'bad');
        }
      };
    }
  });
}

/* =========================================================== APROVAÇÕES */
registerScreen('approvals', async () => {
  const q = await api('/approvals/queue?' + companyQuery());
  const temCadastro = hasAny(['customer_approval.decide', 'customer_approval.read.all']);
  const temPedido = hasAny(['order.release', 'order.approve.exception', 'order.approve.review']);
  const tabs = []; 
  if (temCadastro) tabs.push('cadastros');
  if (temPedido) tabs.push('comerciais');
  const active = S.params.tab || tabs[0];

  let lista = '';
  if (active === 'cadastros') {
    lista = (q.cadastros || []).length ? q.cadastros.map(a => `
      <div class="lrow">
        <div class="main"><b>${esc(a.trade_name || a.legal_name)}</b>
          <small>${esc(a.document || '')} · enviado ${relTime(a.submitted_at)} por ${esc(a.submitted_by_name || '—')}</small></div>
        <div class="act">
          <button class="btn xs sec" data-approval-client="${esc(a.party_role_id)}">Analisar</button>
        </div></div>`).join('') :
      '<div class="empty"><b>Nenhum cadastro na fila</b>Cadastros enviados aparecem aqui.</div>';
  } else {
    const pend = q.pedidos || [];
    lista = pend.length ? pend.map(o => {
      let reasons = [];
      try { reasons = JSON.parse(o.approval_reasons_json || '[]'); } catch (e) { reasons = []; }
      return `<div class="lrow">
        <div class="main"><b>${esc(o.number)} · ${esc(o.trade_name || o.legal_name)}</b>
          <small>${money(o.grand_total)} · ${tons(o.total_kg, 1)} ·
          ${o.status === 'IN_APPROVAL' ? 'exceção para o diretor' :
            o.status === 'AWAITING_ADMIN' ? 'liberação administrativa' : 'gates pendentes'}
          ${reasons.length ? ' · ' + reasons.map(x => esc(x.type || x.code || '')).join(', ') : ''}</small></div>
        <div class="act"><button class="btn xs" data-open-order="${esc(o.id)}">Decidir</button></div>
      </div>`;
    }).join('') : '<div class="empty"><b>Nada aguardando você</b>Quando um pedido cruzar uma alçada, ele aparece aqui.</div>';
  }

  const nCad = (q.cadastros || []).length, nPed = (q.pedidos || []).length;
  return `<div class="ph"><div><h1>Aprovações</h1>
      <p>${count(q.total)} decisão(ões) esperando · uma decisão por revisão, sem autoaprovação</p></div></div>
    <div class="kpis">
      <div class="card kpi${nCad ? ' warn' : ''}"><span>Cadastros na fila</span><b>${count(nCad)}</b>
        <small>${nCad ? 'cliente não vende até aprovar' : 'nada pendente'}</small></div>
      <div class="card kpi${nPed ? ' warn' : ''}"><span>Pedidos na fila</span><b>${count(nPed)}</b>
        <small>${nPed ? 'exceção, liberação ou gate' : 'nada pendente'}</small></div>
      <div class="card kpi ok"><span>Total esperando</span><b>${count(q.total)}</b>
        <small>este é o número do menu</small></div>
    </div>
    ${tabs.length > 1 ? `<div class="tabs">${tabs.map(t =>
      `<button class="${t === active ? 'on' : ''}" data-tab="${t}">${t === 'cadastros'
        ? 'Cadastros (' + nCad + ')' : 'Exceções e liberação (' + nPed + ')'}</button>`).join('')}</div>` : ''}
    <div class="card">${lista}</div>
    <div class="alert neutral mt16"><span class="ai">i</span><div>
      Aprovar não é editar. O servidor revalida cadastro, fiscal, frete e limites no instante
      da decisão — se algo mudou, a liberação é recusada em vez de passar com valor antigo.</div></div>`;
});
registerScreen('__after_approvals', (view) => {
  view.querySelectorAll('[data-tab]').forEach(b => b.onclick = () =>
    navigate('approvals', { tab: b.dataset.tab }, true));
  view.querySelectorAll('[data-open-order]').forEach(b => b.onclick = () =>
    openOrderModal(b.dataset.openOrder));
  view.querySelectorAll('[data-approval-client]').forEach(b => b.onclick = () =>
    openClientModal(b.dataset.approvalClient));
});

function addSiteModal(roleId, onDone) {
  modal({
    title: 'Endereço do cliente',
    body: `<div class="fields">
      <div class="field full"><label>Identificação</label><input id="as-name" placeholder="Sede, fazenda, unidade"></div>
      <div class="field full"><label>Endereço <span class="req">*</span></label><input id="as-addr"></div>
      <div class="field"><label>Município</label><input id="as-city"></div>
      <div class="field"><label>UF</label><select id="as-state">
        ${['SC','PR','RS','SP','MG','GO','MS','MT','BA','ES'].map(u => `<option>${u}</option>`).join('')}</select></div>
      <div class="field"><label>Finalidade</label><select id="as-purpose">
        <option value="BOTH">Faturamento e entrega</option><option value="FISCAL">Faturamento</option>
        <option value="DELIVERY">Entrega</option><option value="GENERATOR">Unidade geradora</option></select></div>
      <div class="field"><label>Latitude</label><input id="as-lat" inputmode="decimal"></div>
      <div class="field"><label>Longitude</label><input id="as-lng" inputmode="decimal"></div>
      <div class="field full"><div class="alert info"><span class="ai">i</span><div>
        Sem coordenadas o frete fica <b>pendente</b> — o sistema não estima rota no escuro.</div></div></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn sec" id="as-gps">Usar GPS</button>
      <button class="btn" id="as-save">Salvar endereço</button>`,
    onMount(el, close) {
      el.querySelector('#as-gps').onclick = () => {
        if (!navigator.geolocation) { toast('Sem GPS neste aparelho.', 'warn'); return; }
        navigator.geolocation.getCurrentPosition(p => {
          el.querySelector('#as-lat').value = p.coords.latitude.toFixed(6);
          el.querySelector('#as-lng').value = p.coords.longitude.toFixed(6);
          toast('Coordenadas preenchidas.', 'ok');
        }, () => toast('Sem GPS; digite as coordenadas.', 'warn'), { timeout: 12000 });
      };
      el.querySelector('#as-save').onclick = async () => {
        const addr = el.querySelector('#as-addr').value.trim();
        if (!addr) { toast('Informe o endereço.', 'warn'); return; }
        try {
          await api('/parties/' + roleId + '/sites', { method: 'POST', body: {
            name: el.querySelector('#as-name').value, address_line: addr,
            city: el.querySelector('#as-city').value, state: el.querySelector('#as-state').value,
            purpose: el.querySelector('#as-purpose').value,
            lat: parseNum(el.querySelector('#as-lat').value),
            lng: parseNum(el.querySelector('#as-lng').value), consent: true } });
          close(); toast('Endereço salvo.', 'ok');
          if (onDone) onDone();
          navigate(S.route, S.params, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

window.ITL.openOrderModal = openOrderModal;
window.ITL.openClientModal = openClientModal;
})();
