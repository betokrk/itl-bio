/* ITL Bio — simulador de pedido (tela principal de campo). */
(function () {
'use strict';
const { S, api, apiBlob, money, num, int, tons, pct, dateBR, esc, toast, modal, confirmDialog, navigate, registerScreen, hasAny, uuid, isOnline, enqueue, parseNum, fmtInput, count } = window.ITL;

const P = {
  step: 1, items: [], skus: [], clients: [], sites: [], units: [],
  client: null, billing: null, delivery: null, dispatch: null,
  modality: 'CIF', days: 30, installments: 1, notes: '',
  sim: null, clientView: false, editing: null, clientOrderUuid: null,
  saving: false, draftSaved: false, priceOverride: {},
};

registerScreen('order', async (params) => {
  /* Catálogo e unidades ficam em cache; a CARTEIRA nunca: cliente cadastrado
     agora precisa aparecer para vender na mesma hora. */
  const [sk, cl, co] = await Promise.all([
    P.skus.length ? Promise.resolve({ items: P.skus }) : api('/catalog/skus?' + companyQ()),
    api('/parties?' + companyQ()),
    api('/companies').catch(() => ({ units: [] })),
  ]);
  P.skus = sk.items || P.skus;
  P.clients = cl.items || [];
  P.units = (co.units || []).filter(u => u.company_id === S.company.id);
  if (params && params.client) {
    const salvo = P.clients.find(x => x.party_role_id === params.client);
    if (salvo) P.client = salvo;
  }
  if (!P.client && P.clients.length) await selectClient(P.clients[0]);
  if (P.client && !P.sites.length) await selectClient(P.client);
  if (!P.items.length) P.items = [newItem()];
  if (!P.dispatch) {
    const fab = P.units.find(u => u.kind === 'DISPATCH');
    P.dispatch = fab || null;
  }
  P.clientView = false;
  P.draftSaved = false;
  P.clientOrderUuid = uuid();
  P.priceOverride = {};
  return shell();
});

const companyQ = () => 'company_id=' + encodeURIComponent(S.company.id);

async function selectClient(c) {
  P.client = c;
  const d = await api('/parties/' + c.party_role_id).catch(() => null);
  P.sites = d ? (d.sites || []) : [];
  const fiscal = P.sites.find(s => s.purpose === 'FISCAL') || P.sites[0];
  P.billing = fiscal ? fiscal.id : null;
  P.delivery = fiscal ? fiscal.id : null;
  P.detail = d;
}
function newItem() {
  /* começa pelo saco de 25 kg (o mais vendido em campo), nunca pelo big bag */
  const first = P.skus.find(s => s.sellable && s.sales_unit === 'SACK') ||
                P.skus.find(s => s.sellable) || P.skus[0];
  const packs = first && first.sales_unit === 'BULK' ? '' : 80;
  return { key: uuid(), sku: first ? first.code : '', packs: packs,
           kg: first && first.sales_unit === 'BULK' ? 2000 : '',
           price: first ? first.price_per_ton : '' };
}
const skuOf = (code) => P.skus.find(s => s.code === code);

function shell() {
  const c = P.client;
  const st = P.detail ? P.detail.approval_state : null;
  return `
  <div class="ph">
    <div><h1>Novo pedido</h1>
      <p>Monte a proposta com o cliente. Os valores são calculados no servidor.</p></div>
    <div class="act">
      <button class="btn sec" id="client-mode" type="button">Visão cliente</button>
    </div>
  </div>
  <div class="sim">
    <div class="steps" id="steps">
      ${stepClient(st)}
      ${stepItems()}
      ${stepFreight()}
      ${stepTerms()}
    </div>
    <aside class="card summary" id="summary"></aside>
  </div>`;
}

/* ------------------------------------------------------------- passo 1 */
function stepClient(st) {
  return `<div class="step">
    <div class="step-h"><span class="n done">1</span><h3>Cliente e destino</h3>
      ${st ? `<span class="chip ${st.state === 'PASSED' ? 'ok' : 'bad'}" id="cli-chip">
        ${st.state === 'PASSED' ? 'Cadastro liberado' : 'Venda bloqueada'}</span>` : ''}</div>
    <div class="step-b">
      <div class="fields">
        <div class="field full">
          <label for="o-client">Cliente <span class="req">*</span></label>
          <select id="o-client">
            ${P.clients.map(c => `<option value="${esc(c.party_role_id)}" ${P.client && c.party_role_id === P.client.party_role_id ? 'selected' : ''}>
              ${esc(c.trade_name || c.legal_name)} — ${esc(c.state || '')}${c.approval_status === 'APPROVED' ? '' : ' (cadastro pendente)'}
            </option>`).join('')}
          </select>
          <small>Somente carteira autorizada para você.</small>
        </div>
        <div class="field">
          <label for="o-billing">Local de faturamento</label>
          <select id="o-billing">
            ${P.sites.map(s => `<option value="${esc(s.id)}" ${P.billing === s.id ? 'selected' : ''}>
              ${esc(s.name || 'Local')} — ${esc(s.city || '')}/${esc(s.state || '')}</option>`).join('') ||
              '<option value="">Sem local cadastrado</option>'}
          </select>
        </div>
        <div class="field">
          <label for="o-delivery">Local de entrega</label>
          <select id="o-delivery">
            ${P.sites.map(s => `<option value="${esc(s.id)}" ${P.delivery === s.id ? 'selected' : ''}>
              ${esc(s.name || 'Local')} — ${esc(s.city || '')}/${esc(s.state || '')}${s.lat ? ' ✓' : ' (sem pin)'}</option>`).join('') ||
              '<option value="">Sem local cadastrado</option>'}
          </select>
          <small>A entrega pode ser em outra propriedade.</small>
        </div>
      </div>
      ${(!P.sites || !P.sites.length) ? `<div class="alert warn mt12" id="sem-local">
        <span class="ai">!</span><div><b>Este cliente ainda não tem endereço.</b>
        Você pode simular, mas o frete fica pendente até cadastrar o local de entrega.
        <button class="btn xs sec mt8" type="button" id="criar-local">＋ Cadastrar endereço agora</button>
        </div></div>` : ''}
      <div id="client-status" class="mt12"></div>
      <div class="row-inline mt12">
        ${hasAny(['party.write.draft', 'party.write.all']) ?
          '<button class="btn xs sec" type="button" id="add-site">＋ Endereço de entrega</button>' : ''}
        ${hasAny(['party.write.draft', 'party.write.all']) ?
          '<button class="btn xs sec" type="button" data-act="new-client">＋ Cliente novo</button>' : ''}
      </div>
    </div></div>`;
}

/* ------------------------------------------------------------- passo 2 */
function stepItems() {
  return `<div class="step">
    <div class="step-h"><span class="n done">2</span><h3>Produtos</h3>
      <span class="chip neutral" id="items-count">${P.items.length} item(ns)</span></div>
    <div class="step-b">
      <div id="items-box">${P.items.map(itemRow).join('')}</div>
      <button class="btn ghost mt12" type="button" id="add-item">＋ Adicionar produto</button>
      <p class="small muted mt8">Big bag só entra quando o peso está confirmado pela ITL —
        hoje está bloqueado na demonstração.</p>
    </div></div>`;
}
function itemRow(it, i) {
  const sku = skuOf(it.sku);
  const bulk = sku && sku.sales_unit === 'BULK';
  const weight = sku && sku.kg_per_pack ? Number(sku.kg_per_pack) : 0;
  const qtyText = bulk ? '' : (it.packs && weight ? tons(it.packs * weight, 2) : '—');
  return `<div class="item" data-idx="${i}">
    <div class="field span2"><label>SKU</label>
      <select class="it-sku" data-idx="${i}">
        ${P.skus.map(s => `<option value="${esc(s.code)}" ${s.code === it.sku ? 'selected' : ''}
          ${s.sellable ? '' : 'disabled'}>${esc(s.code)} · ${esc(s.presentation)} / ${esc(s.packaging_name)}
          ${s.sellable ? '' : ' — peso pendente'}${s.price_per_ton ? '' : ' — sem preço'}</option>`).join('')}
      </select></div>
    <div class="field"><label>${bulk ? 'kg' : 'Embalagens'}</label>
      <input class="it-qty" data-idx="${i}" type="text" inputmode="decimal"
        value="${bulk ? (it.kg || '') : (it.packs || '')}" placeholder="${bulk ? '2000' : '80'}">
      <div class="qty-hint">${bulk ? 'quantidade livre' : (weight ? weight + ' kg por embalagem' : 'peso pendente')}
        ${qtyText ? ' · ' + qtyText : ''}</div></div>
    <div class="field"><label>R$ / t</label>
      <input class="it-price" data-idx="${i}" type="text" inputmode="decimal"
        value="${fmtInput(it.price)}" placeholder="${sku && sku.price_per_ton ? sku.price_per_ton : ''}">
      <div class="qty-hint" id="ref-${i}">${sku && sku.price_per_ton ? 'tabela ' + money(sku.price_per_ton) : 'sem preço de tabela'}</div></div>
    <button class="x it-del" data-idx="${i}" type="button" aria-label="Remover item">×</button>
  </div>`;
}

/* ------------------------------------------------------------- passo 3 */
function stepFreight() {
  const fd = P.sim ? P.sim.freight_detail : null;
  return `<div class="step">
    <div class="step-h"><span class="n done">3</span><h3>Frete e logística</h3></div>
    <div class="step-b">
      <div class="seg" id="modality">
        <button type="button" data-mod="CIF" class="${P.modality === 'CIF' ? 'on' : ''}">CIF · entrega ITL</button>
        <button type="button" data-mod="FOB" class="${P.modality === 'FOB' ? 'on' : ''}">FOB · retirada</button>
      </div>
      <div class="fields mt12">
        <div class="field full">
          <label for="o-dispatch">Unidade expedidora</label>
          <select id="o-dispatch">
            ${P.units.filter(u => u.kind === 'DISPATCH').map(u =>
              `<option value="${esc(u.id)}" ${P.dispatch && P.dispatch.id === u.id ? 'selected' : ''}>
                ${esc(u.name)} — ${esc(u.city || '')}/${esc(u.state || '')}</option>`).join('')}
          </select>
        </div>
      </div>
      <div id="freight-status" class="mt12">${freightAlert(fd)}</div>
    </div></div>`;
}
function freightAlert(fd) {
  if (!fd) return '<div class="alert neutral"><span class="ai">i</span><div>Calculando frete…</div></div>';
  if (P.modality === 'FOB') {
    return `<div class="alert info"><span class="ai">i</span><div>
      <b>FOB — retirada pelo cliente.</b> O frete da ITL é zero por padrão.
      ${fd.trips === 0 ? '' : 'Eventual exceção contratual exige aprovação.'}</div></div>`;
  }
  if (fd.status === 'PENDING') {
    return `<div class="alert warn"><span class="ai">!</span><div>
      <b>Frete pendente.</b> ${esc(fd.reason || '')}
      <br><span class="small">Sem rota validada o pedido não avança — não inventamos distância nem preço.</span></div></div>`;
  }
  return `<div class="alert ${fd.composition === 'INCLUDED_IN_PRICE' ? 'info' : 'ok'}"><span class="ai">${fd.composition === 'INCLUDED_IN_PRICE' ? 'i' : '✓'}</span><div>
    <b>${num(fd.km, 1)} km</b> × ${money(fd.rate)}/km × ${fd.trips} viagem(ns) =
    <b>${money(fd.component)}</b>
    ${fd.composition === 'INCLUDED_IN_PRICE' ? ' (embutido no preço — não somado)' : ''}
    <br><span class="small">${esc(fd.source || '')}${fd.homologated === false ?
      ' · distância ESTIMADA em modo demonstração, não validada por provedor de rotas' : ''}</span>
  </div></div>`;
}

/* ------------------------------------------------------------- passo 4 */
function stepTerms() {
  return `<div class="step">
    <div class="step-h"><span class="n done">4</span><h3>Condições</h3></div>
    <div class="step-b">
      <div class="fields">
        <div class="field"><label for="o-days">Prazo (dias)</label>
          <input id="o-days" type="text" inputmode="numeric" value="${P.days}">
          <small>Padrão da política; acima do padrão gera encargo e exige diretor.</small></div>
        <div class="field"><label for="o-inst">Parcelas</label>
          <select id="o-inst">${[1,2,3,4,6].map(n =>
            `<option value="${n}" ${P.installments === n ? 'selected' : ''}>${n}x</option>`).join('')}</select></div>
        <div class="field full"><label for="o-notes">Observações para o pedido</label>
          <textarea id="o-notes" placeholder="Condição de entrega, janela, combinação com o cliente">${esc(P.notes)}</textarea></div>
      </div>
      <div id="terms-extra" class="mt12"></div>
    </div></div>`;
}

/* ----------------------------------------------------------- resumo */
function summaryHTML() {
  const sim = P.sim;
  const cur = sim ? sim.totals : null;
  const gates = sim ? sim.gates : {};
  const blocked = sim ? sim.blocking_gates : [];
  const internal = !P.clientView;
  return `<div class="card-h"><h3>Resumo da proposta</h3>
    <div class="right"><span class="chip ${sim && sim.can_submit ? 'ok' : 'warn'}" id="tot-vol">
      ${cur ? tons(cur.total_kg, 1) : '—'}</span></div></div>
  <div style="padding:15px 18px">
    <div class="tot" id="tot-main">${cur ? money(cur.grand_total) : '—'}</div>
    <div class="small muted">${sim ? (sim.can_submit ? 'Estimativa válida para envio' : 'Proposta estimada · não vinculante') : 'Preencha para calcular'}</div>
    <div class="ldiv"></div>
    <div class="sline"><span>Produtos</span><b>${cur ? money(cur.product_subtotal) : '—'}</b></div>
    <div class="sline"><span>Frete ITL ${P.modality}</span><b>${cur ? money(cur.freight) : '—'}</b></div>
    <div class="sline"><span>Tributos</span><b>${sim ? (Number(sim.fiscal.added_total) ? money(sim.fiscal.added_total) : 'incluídos') : '—'}</b></div>
    <div class="sline"><span>Encargos de prazo</span><b>${cur ? money(cur.interest) : '—'}</b></div>
    <div class="ldiv"></div>
    <div class="sline"><span>Total por tonelada</span><b>${cur ? money(cur.per_ton_effective) : '—'}</b></div>
    ${internal && sim && sim.commission ? `<div class="sline internal"><span>Comissão prevista${
      sim.authority && sim.authority.requester === 'RC_INDUSTRIAL' ? '' : ' (RC responsável)'}</span>
      <b>${money(sim.commission.total)}</b></div>
      <div class="small internal muted">Previsão — não apurada.</div>` : ''}
    <div class="mt12 internal" id="gates-box">
      ${sim ? `<div class="gates">${Object.keys(gates).map(k => `<div class="gate">
        <span class="gi ${gates[k].state}">${gates[k].state === 'PASSED' ? '✓' : gates[k].state === 'BLOCKED' ? '×' : '·'}</span>
        <span><span class="gt">${gateName(k)}</span><span class="gm">${esc(gates[k].message || '')}</span></span>
      </div>`).join('')}</div>` : ''}
    </div>
    ${sim && sim.authority && sim.authority.status !== 'WITHIN' && internal ? authorityBox(sim) : ''}
    ${sim && sim.fiscal && sim.fiscal.status === 'OK_DEMO' && internal ?
      `<div class="alert warn mt12 internal"><span class="ai">!</span><div>${esc(sim.fiscal.reason)}</div></div>` : ''}
    <div class="mt12 internal">
      <button class="btn block" id="btn-submit" ${!sim || blocked.length || P.saving ? 'disabled' : ''}>
        ${!isOnline() ? 'Salvar e enviar quando conectar' :
          blocked.length ? 'Envio bloqueado (' + blocked.length + ')' : 'Enviar pedido'}
      </button>
      <button class="btn sec block mt8" id="btn-draft">Guardar rascunho</button>
      <button class="btn sec block mt8" id="btn-pdf">Proposta em PDF</button>
      ${!isOnline() ? '<div class="alert warn mt8"><span class="ai">!</span><div>Offline: o pedido fica na fila e será revalidado ao conectar.</div></div>' : ''}
    </div>
    <div class="mt12 hide" id="client-actions">
      <button class="btn block" id="btn-back">Voltar ao vendedor</button>
    </div>
  </div>`;
}
function authorityBox(sim) {
  const a = sim.authority;
  return `<div class="alert ${a.status === 'BLOCKED' ? 'bad' : 'warn'} mt12 internal"><span class="ai">!</span><div>
    <b>${a.status === 'BLOCKED' ? 'Bloqueado por regra absoluta' : 'Exige aprovação do diretor'}</b>
    <ul style="margin:6px 0 0 16px;padding:0">${a.reasons.concat(a.blocked || []).map(r =>
      `<li>${esc(r.message)}</li>`).join('')}</ul></div></div>`;
}
function gateName(t) {
  return { CUSTOMER: 'Cadastro', FISCAL: 'Fiscal', FREIGHT: 'Frete', CREDIT: 'Crédito',
           DIRECTOR: 'Alçada comercial', ADMIN: 'Liberação' }[t] || t;
}

/* -------------------------------------------------------- comportamento */
registerScreen('__after_order', (view) => {
  const q = (sel) => view.querySelector(sel);
  const on = (sel, ev, fn) => { const el = q(sel); if (el) el.addEventListener(ev, fn); };

  const runSim = window.ITL.debounce(doSimulate, 380);
  async function doSimulate() {
    if (!P.client || !P.client.party_role_id) return;
    const items = P.items.map(it => ({ sku: it.sku, packs: parseNum(it.packs), kg: parseNum(it.kg),
                                       price_per_ton: parseNum(it.price) }));
    const body = {
      company_id: S.company.id, party_role_id: P.client.party_role_id,
      billing_site_id: P.billing, delivery_site_id: P.delivery,
      dispatch_unit_id: P.dispatch ? P.dispatch.id : null,
      modality: P.modality, items, payment_days: Number(P.days) || 0,
      installments: P.installments, channel: P.client.segment || 'B2C',
    };
    try {
      const sim = await api('/quotes/simulate', { method: 'POST', body });
      P.sim = sim;
      renderSummary();
      renderStatuses(sim);
    } catch (e) {
      P.sim = null;
      const box = q('#client-status');
      const amigavel = {
        SEM_PRECO_ELEGIVEL: 'Não existe preço publicado para este produto no seu escopo. '
          + 'A administração precisa publicar a tabela.',
        PESO_NAO_CONFIRMADO: 'Este big bag ainda não tem peso confirmado pela ITL — não pode ser vendido.',
        PESO_NAO_CONFIGURADO: 'O peso desta embalagem não está configurado.',
        MINIMO_NAO_ATINGIDO: e.message, MULTIPLO_INVALIDO: e.message,
        QTD_OBRIGATORIA: 'Informe a quantidade de embalagens.',
      }[e.code];
      if (box) box.innerHTML = `<div class="alert bad"><span class="ai">×</span><div>
        <b>${esc(amigavel || e.message)}</b>
        ${!amigavel && e.details ? '<br><span class="small">' + esc(JSON.stringify(e.details)).slice(0, 200) + '</span>' : ''}
        </div></div>`;
      renderSummary();
    }
  }
  window.__doSimulate = doSimulate;

  on('#o-client', 'change', async (ev) => {
    const c = P.clients.find(x => x.party_role_id === ev.target.value);
    if (!c) return;
    await selectClient(c);
    P.items = [newItem()];
    rerenderAll();
  });
  on('#o-billing', 'change', (ev) => { P.billing = ev.target.value; runSim(); });
  on('#o-delivery', 'change', (ev) => { P.delivery = ev.target.value; runSim(); });
  on('#o-dispatch', 'change', (ev) => {
    P.dispatch = P.units.find(u => u.id === ev.target.value); runSim();
  });
  on('#o-days', 'input', (ev) => {
    P.days = Math.max(0, Math.min(365, parseNum(ev.target.value) || 0));
    runSim();
  });
  on('#o-inst', 'change', (ev) => { P.installments = Number(ev.target.value); runSim(); });
  on('#o-notes', 'input', (ev) => { P.notes = ev.target.value; });
  on('#add-item', 'click', () => { P.items.push(newItem()); rerenderItems(); runSim(); });
  on('#add-site', 'click', addSiteModal);
  on('#criar-local', 'click', addSiteModal);
  view.querySelectorAll('[data-act="new-client"]').forEach(b => b.onclick = () => {
    const m = window.ITL.openClientModal; navigate('clients'); setTimeout(() => {
      const nb = document.querySelector('[data-act="new-client"]'); if (nb) nb.click();
    }, 320);
  });
  view.querySelectorAll('#modality button').forEach(b => b.onclick = () => {
    P.modality = b.dataset.mod;
    view.querySelectorAll('#modality button').forEach(x => x.classList.toggle('on', x.dataset.mod === P.modality));
    runSim();
  });
  bindItems(view, runSim);
  on('#client-mode', 'click', () => {
    P.clientView = !P.clientView;
    q('#client-mode').textContent = P.clientView ? 'Voltar ao vendedor' : 'Visão cliente';
    document.querySelectorAll('.internal').forEach(el => el.classList.toggle('hide', P.clientView));
    renderSummary();
    toast(P.clientView ? 'Visão cliente: comissão, alçada e notas internas ocultas.'
                       : 'Visão do vendedor restaurada.');
  });
  on('#btn-submit', 'click', submitOrder);
  on('#btn-draft', 'click', saveDraft);
  on('#btn-pdf', 'click', downloadPdf);
  on('#btn-back', 'click', () => q('#client-mode').click());

  function renderSummary() {
    const s = q('#summary');
    if (s) { s.innerHTML = summaryHTML(); bindSummary(); renderStatuses(P.sim); }
  }
  function renderStatuses(sim) {
    const cs = q('#client-status');
    const st = P.detail ? P.detail.approval_state : null;
    if (cs && st) {
      cs.className = 'mt12';
      cs.innerHTML = `<div class="alert ${st.state === 'PASSED' ? 'ok' : 'bad'}"><span class="ai">${st.state === 'PASSED' ? '✓' : '!'}</span>
        <div>${esc(st.message)}${st.state !== 'PASSED' ?
          ' <b>Somente simulação e rascunho.</b>' : ''}</div></div>`;
    }
    const fs = q('#freight-status');
    if (fs && sim) fs.innerHTML = freightAlert(sim.freight_detail);
    const te = q('#terms-extra');
    if (te && sim) {
      const inst = sim.payment.installments || [];
      te.innerHTML = inst.length ? `<div class="card" style="box-shadow:none;border-color:var(--line-2)">
        <div style="padding:12px"><b class="small">Parcelas</b>
        ${inst.map(i => `<div class="sline"><span>${i.seq}ª · vence ${dateBR(i.due_date)} (${i.days}d)</span>
          <b>${money(i.total)}${Number(i.charge) ? `<br><small class="muted">encargo ${money(i.charge)}</small>` : ''}</b></div>`).join('')}
        </div></div>` : '';
    }
  }
  function bindSummary() {
    const s = q('#summary');
    if (!s) return;
    const sub = s.querySelector('#btn-submit');
    if (sub) sub.onclick = submitOrder;
    const dr = s.querySelector('#btn-draft');
    if (dr) dr.onclick = saveDraft;
    const pdf = s.querySelector('#btn-pdf');
    if (pdf) pdf.onclick = downloadPdf;
    const back = s.querySelector('#btn-back');
    if (back) back.onclick = () => q('#client-mode').click();
  }
  function rerenderItems() {
    const box = q('#items-box');
    if (box) { box.innerHTML = P.items.map(itemRow).join(''); bindItems(view, runSim); }
    const cnt = q('#items-count');
    if (cnt) cnt.textContent = P.items.length + ' item(ns)';
  }
  window.__rerenderItems = rerenderItems;
  function rerenderAll() {
    const steps = q('#steps');
    const st = P.detail ? P.detail.approval_state : null;
    steps.innerHTML = stepClient(st) + stepItems() + stepFreight() + stepTerms();
    // reattach
    q('#o-client').onchange = async (ev) => {
      const c = P.clients.find(x => x.party_role_id === ev.target.value);
      if (!c) return;
      await selectClient(c); P.items = [newItem()]; rerenderAll(); runSim();
    };
    q('#o-billing').onchange = (ev) => { P.billing = ev.target.value; runSim(); };
    q('#o-delivery').onchange = (ev) => { P.delivery = ev.target.value; runSim(); };
    q('#o-dispatch').onchange = (ev) => { P.dispatch = P.units.find(u => u.id === ev.target.value); runSim(); };
    q('#o-days').oninput = (ev) => { P.days = Math.max(0, parseNum(ev.target.value) || 0); runSim(); };
    q('#o-inst').onchange = (ev) => { P.installments = Number(ev.target.value); runSim(); };
    q('#o-notes').oninput = (ev) => { P.notes = ev.target.value; };
    q('#add-item').onclick = () => { P.items.push(newItem()); rerenderItems(); runSim(); };
    q('#add-site').onclick = addSiteModal;
    view.querySelectorAll('[data-act="new-client"]').forEach(b => {
      b.onclick = () => { navigate('clients'); setTimeout(() => {
        const nb = document.querySelector('[data-act="new-client"]'); if (nb) nb.click(); }, 320); };
    });
    view.querySelectorAll('#modality button').forEach(b => b.onclick = () => {
      P.modality = b.dataset.mod;
      view.querySelectorAll('#modality button').forEach(x => x.classList.toggle('on', x.dataset.mod === P.modality));
      runSim();
    });
    bindItems(view, runSim);
    renderSummary();
    runSim();
  }

  function bindItems(scope, runSim) {
    scope.querySelectorAll('.it-sku').forEach(sel => sel.onchange = (ev) => {
      const i = Number(ev.target.dataset.idx);
      P.items[i].sku = ev.target.value;
      const sku = skuOf(ev.target.value);
      P.items[i].price = sku ? sku.price_per_ton : '';
      P.items[i].packs = sku && sku.sales_unit !== 'BULK' ? 80 : '';
      P.items[i].kg = sku && sku.sales_unit === 'BULK' ? 2000 : '';
      rerenderItems(); runSim();
    });
    scope.querySelectorAll('.it-qty').forEach(inp => inp.oninput = (ev) => {
      const i = Number(ev.target.dataset.idx);
      const sku = skuOf(P.items[i].sku);
      if (sku && sku.sales_unit === 'BULK') P.items[i].kg = ev.target.value;
      else P.items[i].packs = ev.target.value;
      runSim();
    });
    scope.querySelectorAll('.it-price').forEach(inp => inp.oninput = (ev) => {
      const i = Number(ev.target.dataset.idx);
      P.items[i].price = ev.target.value;
      runSim();
    });
    scope.querySelectorAll('.it-del').forEach(btn => btn.onclick = () => {
      if (P.items.length === 1) { toast('O pedido precisa de ao menos um item.', 'warn'); return; }
      P.items.splice(Number(btn.dataset.idx), 1);
      rerenderItems(); runSim();
    });
  }

  /* --------------------------------------------------- ações finais */
  async function submitOrder() {
    if (!P.sim) { toast('Calcule a proposta antes de enviar.', 'warn'); return; }
    if (P.sim.blocking_gates.length) {
      toast('Há gates bloqueados: ' + P.sim.blocking_gates.join(', '), 'bad'); return;
    }
    const btn = q('#btn-submit');
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Enviando…'; }
    const payload = buildPayload();
    if (!isOnline()) {
      await enqueue('order', 'create', payload);
      toast('Pedido guardado no aparelho. Será enviado quando houver sinal.', 'ok');
      navigate('sync');
      return;
    }
    try {
      const r = await api('/orders', { method: 'POST', body: payload });
      toast('Pedido ' + r.number + ' criado. Enviando para aprovação…', 'ok');
      const sub = await api(`/orders/${r.order_id}/submit`, { method: 'POST', body: {} });
      if (sub.ok === false && sub.status === 'PENDING_REVALIDATION') {
        toast('Os valores mudaram durante o envio. Revise as diferenças.', 'warn');
        showRevalidation(r.order_id, sub);
        return;
      }
      if (sub.ok === false) {
        toast('Pedido criado, mas há pendências: ' + (sub.blocking_gates || []).join(', '), 'warn');
        navigate('orders');
        return;
      }
      toast('Pedido enviado. Situação: ' + statusLabel(sub.status), 'ok');
      navigate('orders');
    } catch (e) {
      if (e.code === 'OFFLINE') {
        await enqueue('order', 'create', payload);
        toast('Sem conexão: pedido na fila do aparelho.', 'warn');
        navigate('sync');
      } else {
        toast(e.message, 'bad');
        if (btn) { btn.disabled = false; btn.textContent = 'Enviar pedido'; }
      }
    }
  }
  function statusLabel(s) {
    return { IN_APPROVAL: 'aguardando o diretor', AWAITING_ADMIN: 'aguardando liberação administrativa',
             APPROVED: 'liberado', PENDING_GATES: 'com pendências' }[s] || s;
  }
  function showRevalidation(orderId, sub) {
    modal({
      title: 'Os valores mudaram',
      body: `<div class="alert warn"><span class="ai">!</span><div>
        Entre a simulação e o envio a política mudou. Nada foi aprovado com o valor antigo.</div></div>
        <div class="tw mt12"><table class="t"><thead><tr><th>Campo</th><th class="r">Antes</th><th class="r">Agora</th></tr></thead>
        <tbody>${(sub.diffs || []).map(d => `<tr><td>${esc(labelField(d.field))}</td>
          <td class="r">${money(d.before)}</td><td class="r strong">${money(d.after)}</td></tr>`).join('')}
        </tbody></table></div>
        <p class="small muted mt12">Confira com o cliente. Se a mudança for material, a anuência
        do cliente deve ser refeita.</p>`,
      footer: `<button class="btn sec" data-close>Deixar para depois</button>
        <button class="btn" id="rv-ok">Aceitar e seguir</button>`,
      onMount(el, close) {
        el.querySelector('#rv-ok').onclick = async () => {
          try {
            await api(`/orders/${orderId}/submit`, { method: 'POST', body: { accepted: true } });
            close(); toast('Pedido reenviado com os valores atuais.', 'ok'); navigate('orders');
          } catch (e) { toast(e.message, 'bad'); }
        };
      }
    });
  }
  function labelField(f) {
    return { product_subtotal: 'Produtos', freight: 'Frete', tax_added: 'Tributos',
             interest: 'Encargos', grand_total: 'Total' }[f] || f;
  }

  function buildPayload() {
    return {
      company_id: S.company.id, party_role_id: P.client.party_role_id,
      billing_site_id: P.billing, delivery_site_id: P.delivery,
      dispatch_unit_id: P.dispatch ? P.dispatch.id : null,
      modality: P.modality,
      items: P.items.map(it => ({ sku: it.sku, packs: parseNum(it.packs), kg: parseNum(it.kg),
                                  price_per_ton: parseNum(it.price) })),
      payment_days: Number(P.days) || 0, installments: P.installments,
      channel: P.client.segment || 'B2C',
      notes: P.notes, client_order_uuid: P.clientOrderUuid,
      created_at_client: window.ITL.nowLocalIso(),
    };
  }
  async function saveDraft() {
    const payload = buildPayload();
    try {
      if (!isOnline()) {
        await enqueue('order', 'create', payload);
        toast('Rascunho guardado no aparelho (não é venda).', 'ok');
        return;
      }
      const r = await api('/orders', { method: 'POST', body: payload });
      P.clientOrderUuid = uuid();
      toast('Rascunho ' + r.number + ' salvo. Não é pedido enviado.', 'ok');
    } catch (e) { toast(e.message, 'bad'); }
  }
  async function downloadPdf() {
    if (!P.client) return;
    try {
      const blob = await apiBlob('/proposals/render', buildPayload());
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = 'proposta-itl-bio.pdf';
      a.target = '_blank'; a.rel = 'noopener';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 20000);
      toast('Proposta gerada. Só condições do cliente — sem comissão nem margem.', 'ok');
    } catch (e) { toast(e.message, 'bad'); }
  }
  function addSiteModal() {
    modal({
      title: 'Novo endereço de entrega',
      body: `<div class="fields">
        <div class="field full"><label>Identificação</label>
          <input id="st-name" placeholder="Ex.: Fazenda Boa Vista — talhão 3"></div>
        <div class="field full"><label>Endereço</label><input id="st-addr" placeholder="Rodovia, km, referência"></div>
        <div class="field"><label>Município</label><input id="st-city"></div>
        <div class="field"><label>UF</label><select id="st-state">${['SC','PR','RS','SP','MG','GO','MS','MT','BA','ES']
          .map(u => `<option>${u}</option>`).join('')}</select></div>
        <div class="field"><label>Latitude</label><input id="st-lat" inputmode="decimal" placeholder="-27.8156"></div>
        <div class="field"><label>Longitude</label><input id="st-lng" inputmode="decimal" placeholder="-50.3261"></div>
        <div class="field full"><div class="alert info"><span class="ai">i</span><div>
          Sem coordenadas confirmadas o frete fica <b>pendente</b> — não estimamos rota no escuro.
          Use o GPS do aparelho quando estiver no local.</div></div></div>
      </div>`,
      footer: `<button class="btn sec" data-close>Cancelar</button>
        <button class="btn sec" id="st-gps">Usar meu GPS</button>
        <button class="btn" id="st-save">Salvar endereço</button>`,
      onMount(el, close) {
        el.querySelector('#st-gps').onclick = () => {
          if (!navigator.geolocation) { toast('Este aparelho não expõe GPS.', 'warn'); return; }
          navigator.geolocation.getCurrentPosition(
            p => { el.querySelector('#st-lat').value = p.coords.latitude.toFixed(6);
                   el.querySelector('#st-lng').value = p.coords.longitude.toFixed(6);
                   toast('Coordenadas preenchidas. Confirme se é o local de entrega.', 'ok'); },
            () => toast('Não foi possível obter a localização.', 'warn'),
            { enableHighAccuracy: true, timeout: 12000 });
        };
        el.querySelector('#st-save').onclick = async () => {
          const addr = el.querySelector('#st-addr').value.trim();
          if (!addr) { toast('Informe o endereço.', 'warn'); return; }
          try {
            const r = await api(`/parties/${P.client.party_role_id}/sites`, { method: 'POST', body: {
              name: el.querySelector('#st-name').value, address_line: addr,
              city: el.querySelector('#st-city').value, state: el.querySelector('#st-state').value,
              lat: parseNum(el.querySelector('#st-lat').value),
              lng: parseNum(el.querySelector('#st-lng').value),
              purpose: 'DELIVERY', geo_source: 'GPS_APARELHO', consent: true } });
            const d = await api('/parties/' + P.client.party_role_id);
            const cl = await api('/parties?' + companyQ());
            P.clients = cl.items || P.clients;
            P.sites = d.sites || []; P.detail = d;
            P.delivery = r.site_id;
            close(); toast('Endereço salvo.', 'ok');
            navigate('order', { client: P.client.party_role_id }, true);
          } catch (e) { toast(e.message, 'bad'); }
        };
      }
    });
  }

  runSim();
});
})();
