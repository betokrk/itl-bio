/* ITL Bio — catálogo, serviços, coletas, visitas, pipeline, sync, admin, "mais". */
(function () {
'use strict';
const { S, api, money, num, int, count, tons, pct, dateBR, dateTimeBR, relTime, esc, toast, modal, confirmDialog, navigate, registerScreen, cached, invalidate, isOnline, enqueue, hasAny, qAll, qDel, syncNow, refreshQueue, parseNum, fmtInput, serviceCompany } = window.ITL;
function kpi(label, value, sub) {
  return `<div class="kpi"><div class="lbl">${esc(label)}</div>
    <div class="val">${value}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ''}</div>`;
}

const companyQ = () => 'company_id=' + encodeURIComponent(S.company.id);
/* Telas de SERVIÇOS não usam a empresa em foco: um diretor com a Industrial
   selecionada via "0 curtumes" e concluía que não havia dado. */
const serviceQ = () => 'company_id=' + encodeURIComponent(serviceCompany());

/* ============================================================= CATÁLOGO */
registerScreen('catalog', async (p) => {
  const tab = p.tab || 'skus';
  const tabs = [['skus', 'Grade de SKUs'], ['tables', 'Tabelas de preço'],
                ['policies', 'Políticas e alçadas']];
  let inner = '';
  if (tab === 'skus') {
    const r = await api('/catalog/skus?' + companyQ());
    const byPres = {};
    for (const s of r.items) (byPres[s.presentation] = byPres[s.presentation] || []).push(s);
    inner = `<div class="alert neutral mb16"><span class="ai">i</span><div>
      Nove combinações: 3 apresentações × 3 embalagens. Cada uma é um SKU independente com
      preço, peso e quantidade mínima próprios.</div></div>
      ${Object.keys(byPres).map(pres => `<div class="card mb12">
        <div class="card-h"><h3>${esc(pres)}</h3></div>
        <div class="tw"><table class="t"><thead><tr><th>SKU</th><th>Embalagem</th>
          <th class="r">Peso</th><th class="r">Mínimo</th><th class="r">R$/t</th><th>Situação</th></tr></thead>
        <tbody>${byPres[pres].map(s => `<tr>
          <td class="strong">${esc(s.code)}</td>
          <td>${esc(s.packaging_name)}</td>
          <td class="r">${s.kg_per_pack ? num(s.kg_per_pack, 0) + ' kg' : '—'}</td>
          <td class="r">${int(s.min_quantity)}${s.sales_unit === 'BULK' ? ' kg' : ' emb.'}</td>
          <td class="r strong">${s.price_per_ton ? money(s.price_per_ton) : 'sem preço'}</td>
          <td>${s.sellable ? '<span class="chip ok">vendável</span>' :
            '<span class="chip bad">peso a confirmar</span>'}</td></tr>`).join('')}
        </tbody></table></div></div>`).join('')}`;
  } else if (tab === 'tables') {
    const r = await api('/price-tables?' + companyQ());
    const canWrite = hasAny(['price.write']);
    inner = `<div class="card">${r.items.map(t => `<div class="lrow">
      <div class="main"><b>Tabela v${t.version} — ${esc(t.label)}</b>
        <small>Vigência ${dateBR(t.valid_from)} a ${t.valid_to ? dateBR(t.valid_to) : 'sem fim'} ·
        ${int(t.total_skus)} SKU(s) · ${int(t.rules_count)} regra(s)</small></div>
      <div class="act"><span class="chip ${t.status === 'PUBLISHED' ? 'ok' :
        t.status === 'DRAFT' ? 'warn' : 'gray'}">${t.status === 'PUBLISHED' ? 'Publicada' :
        t.status === 'DRAFT' ? 'Rascunho' : 'Encerrada'}</span>
        <button class="btn xs sec" data-table="${esc(t.id)}">Abrir</button>
        ${canWrite && t.status === 'DRAFT' ? `<button class="btn xs" data-publish="${esc(t.id)}">Publicar</button>` : ''}
      </div></div>`).join('')}</div>
      ${canWrite ? `<div class="flex gap8 mt12 wrap">
        <button class="btn sec" id="new-table">＋ Nova versão</button>
        <button class="btn sec" id="import-csv">Importar CSV</button></div>` : ''}
      <div class="alert neutral mt16"><span class="ai">i</span><div>
        Tabela publicada é <b>imutável</b>. Mudar preço exige nova versão — o pedido já aprovado
        preserva a versão em que foi decidido.</div></div>`;
  } else {
    const [pay, auth, comm, freight] = await Promise.all([
      api('/policies/payment?' + companyQ()).catch(() => ({ items: [] })),
      api('/policies/authority/effective?' + companyQ()).catch(() => ({ policy: null, rules: [] })),
      api('/policies/commission?' + companyQ()).catch(() => ({ items: [] })),
      api('/policies/freight?' + companyQ()).catch(() => ({ items: [] })),
    ]);
    const payv = (pay.items || [])[0];
    const fre = (freight.items || [])[0];
    inner = `<div class="g2 eq">
      <div class="card"><div class="card-h"><h3>Alçadas vigentes</h3>
        <p class="small muted">Versão ${auth.policy ? auth.policy.version : '—'}</p></div>
        <div class="tw"><table class="t"><thead><tr><th>Papel</th><th class="r">Desconto</th>
          <th class="r">Prazo</th><th>Tipo</th></tr></thead><tbody>
          ${(auth.rules || []).map(r => `<tr><td>${esc(roleName(r.role_code))}</td>
            <td class="r">${pct(r.max_discount_pct, 1)}</td>
            <td class="r">${r.max_days ? r.max_days + ' dias' : '—'}</td>
            <td>${r.absolute ? '<span class="chip bad">absoluto</span>' : '<span class="chip neutral">negociável</span>'}</td>
          </tr>`).join('')}</tbody></table></div></div>
      <div class="card"><div class="card-h"><h3>Prazo e encargos</h3></div>
        <div style="padding:14px 18px">
          ${payv ? `<div class="sline"><span>Prazo padrão (sem encargo)</span><b>${payv.standard_days} dias</b></div>
          <div class="sline"><span>Limite do RC</span><b>${payv.max_rc_days} dias</b></div>
          <div class="sline"><span>Limite do diretor</span><b>${payv.max_director_days} dias</b></div>
          <div class="sline"><span>Máximo absoluto</span><b>${payv.absolute_max_days} dias</b></div>
          <div class="sline"><span>Taxa de encargo</span><b>${pct(payv.interest_rate_month, 2)}/mês</b></div>
          <div class="sline"><span>Método</span><b>${esc(payv.interest_method)}</b></div>
          <div class="sline"><span>Base</span><b>${esc(payv.interest_base)}</b></div>` :
          '<div class="empty">Sem política publicada</div>'}
        </div></div>
    </div>
    <div class="g2 eq">
      <div class="card"><div class="card-h"><h3>Comissão</h3></div>
        <div style="padding:14px 18px">
          ${(comm.items || []).map(c => `<div class="sline"><span>Versão ${c.version}</span>
            <b>${esc(c.base)} · gatilho ${esc(c.accrual_gate)}</b></div>`).join('') ||
            '<div class="empty">Sem política publicada</div>'}
          <div class="alert info mt12"><span class="ai">i</span><div>
            Previsão, elegível, apurada e paga são estados <b>separados</b> — nunca somados.</div></div>
        </div></div>
      <div class="card"><div class="card-h"><h3>Frete</h3></div>
        <div style="padding:14px 18px">
          ${fre ? `<div class="sline"><span>Tarifa</span><b>${money(fre.rate_per_km)}/km</b></div>
            <div class="sline"><span>Sentido</span><b>${fre.direction === 'ROUND_TRIP' ? 'ida e volta' : 'ida'}</b></div>
            <div class="sline"><span>Capacidade</span><b>${num(fre.capacity_t, 0)} t</b></div>
            <div class="sline"><span>Mínimo</span><b>${money(fre.minimum_charge)}</b></div>` :
            '<div class="empty">Sem tarifário publicado</div>'}
        </div></div>
    </div>`;
  }
  return `<div class="ph"><div><h1>Catálogo e preços</h1>
      <p>Somente gestores e controladoria editam. RC apenas consulta.</p></div></div>
    <div class="tabs">${tabs.map(([v, l]) => `<button class="${v === tab ? 'on' : ''}" data-tab="${v}">${l}</button>`).join('')}</div>
    ${inner}`;
});
function roleName(r) {
  return { RC_INDUSTRIAL: 'RC', COORD_INDUSTRIAL: 'Coordenação', DIRETOR_INDUSTRIAL: 'Diretor',
           ABSOLUTE: 'Limite absoluto' }[r] || r;
}
registerScreen('__after_catalog', (view) => {
  view.querySelectorAll('[data-tab]').forEach(b => b.onclick = () =>
    navigate('catalog', { tab: b.dataset.tab }, true));
  view.querySelectorAll('[data-table]').forEach(b => b.onclick = () => openTable(b.dataset.table));
  view.querySelectorAll('[data-publish]').forEach(b => b.onclick = async () => {
    const ok = await confirmDialog('Publicar tabela',
      'A versão anterior é encerrada e todo pedido novo passa a usar esta tabela. Pedidos aprovados mantêm a versão antiga.',
      'Publicar');
    if (!ok) return;
    try { await api(`/price-tables/${b.dataset.publish}/publish`, { method: 'POST', body: {} });
      toast('Tabela publicada.', 'ok'); invalidate(); navigate('catalog', { tab: 'tables' }, true);
    } catch (e) { toast(e.message, 'bad'); }
  });
  const nt = view.querySelector('#new-table');
  if (nt) nt.onclick = async () => {
    try {
      const r = await api('/price-tables/draft', { method: 'POST', body: { company_id: S.company.id } });
      toast('Versão ' + r.version + ' criada como rascunho.', 'ok');
      navigate('catalog', { tab: 'tables' }, true);
    } catch (e) { toast(e.message, 'bad'); }
  };
  const ic = view.querySelector('#import-csv');
  if (ic) ic.onclick = importCsvModal;
});

async function openTable(id) {
  let d;
  try { d = await api('/price-tables/' + id); } catch (e) { toast(e.message, 'bad'); return; }
  const t = d.table;
  const editable = t.status === 'DRAFT' && hasAny(['price.write']);
  modal({
    title: `Tabela v${t.version} — ${t.label}`,
    wide: true,
    body: `<div class="flex between wrap gap8 mb12">
      <span class="chip ${t.status === 'PUBLISHED' ? 'ok' : 'warn'}">${t.status}</span>
      <span class="small muted">Vigência ${dateBR(t.valid_from)} a ${t.valid_to ? dateBR(t.valid_to) : 'sem fim'}</span></div>
      ${d.previous_version ? `<div class="alert info mb12"><span class="ai">i</span><div>
        Comparando com a versão ${d.previous_version}.</div></div>` : ''}
      <div class="tw"><table class="t"><thead><tr><th>SKU</th><th class="r">Preço</th>
        <th class="r">Anterior</th><th class="r">Δ</th><th class="r">Prioridade</th><th>Inclui</th></tr></thead>
      <tbody>${d.rules.map(r => `<tr><td class="strong">${esc(r.sku_code)}</td>
        <td class="r">${money(r.price_per_ton)}</td>
        <td class="r muted">${r.previous_price ? money(r.previous_price) : '—'}</td>
        <td class="r ${Number(r.delta_pct) > 0 ? '' : Number(r.delta_pct) < 0 ? 'muted' : ''}">
          ${r.delta_pct ? (Number(r.delta_pct) > 0 ? '+' : '') + num(r.delta_pct, 2) + '%' : '—'}</td>
        <td class="r">${int(r.priority)}</td>
        <td class="small">${r.price_includes_tax ? 'tributo' : ''}${r.price_includes_freight ? ' + frete' : ''}
          ${!r.price_includes_tax && !r.price_includes_freight ? '—' : ''}</td></tr>`).join('')}
      </tbody></table></div>`,
    footer: '<button class="btn sec" data-close>Fechar</button>'
  });
}
function importCsvModal() {
  modal({
    title: 'Importar preços por CSV',
    body: `<div class="alert info mb12"><span class="ai">i</span><div>
      Colunas: <b>sku;preco_t</b>. Nada é gravado antes da prévia.</div></div>
      <div class="field"><label>Cole o conteúdo do CSV</label>
        <textarea id="csv-txt" style="min-height:160px" placeholder="sku;preco_t
GRA-S25;1820,00
MIC-S25;1960,00"></textarea></div>
      <div id="csv-prev" class="mt12"></div>
      <div class="field mt12"><label>Gravar na tabela</label>
        <select id="csv-table">${''}</select></div>`,
    footer: `<button class="btn sec" data-close>Fechar</button>
             <button class="btn sec" id="csv-check">Prévia</button>
             <button class="btn" id="csv-go" disabled>Importar</button>`,
    onMount(el, close) {
      (async () => {
        const r = await api('/price-tables?' + companyQ());
        const drafts = r.items.filter(t => t.status === 'DRAFT');
        el.querySelector('#csv-table').innerHTML = drafts.length ?
          drafts.map(t => `<option value="${esc(t.id)}">v${t.version} — ${esc(t.label)}</option>`).join('') :
          '<option value="">Nenhum rascunho — crie uma versão primeiro</option>';
      })();
      const prev = () => el.querySelector('#csv-prev');
      el.querySelector('#csv-check').onclick = async () => {
        const tid = el.querySelector('#csv-table').value;
        if (!tid) { toast('Crie uma versão em rascunho primeiro.', 'warn'); return; }
        try {
          const r = await api(`/price-tables/${tid}/import`, { method: 'POST',
            body: { csv: el.querySelector('#csv-txt').value } });
          prev().innerHTML = `<div class="tw"><table class="t"><thead><tr><th>SKU</th><th class="r">R$/t</th></tr></thead>
            <tbody>${r.preview.map(x => `<tr><td>${esc(x.sku)}</td><td class="r">${money(x.price_per_ton)}</td></tr>`).join('')}
            </tbody></table></div>
            ${r.errors.length ? `<div class="alert bad mt8"><span class="ai">×</span><div>
              ${r.errors.map(e => `Linha ${e.line}: ${esc(e.error)}`).join('<br>')}</div></div>` : ''}`;
          el.querySelector('#csv-go').disabled = !!r.errors.length || !r.preview.length;
          el.__csv = { tid, csv: el.querySelector('#csv-txt').value };
        } catch (e) { toast(e.message, 'bad'); }
      };
      el.querySelector('#csv-go').onclick = async () => {
        try {
          const c = el.__csv;
          await api(`/price-tables/${c.tid}/import`, { method: 'POST',
            body: { csv: c.csv, confirm: true } });
          close(); toast('Preços importados no rascunho.', 'ok');
          navigate('catalog', { tab: 'tables' }, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

/* ============================================================== SERVIÇOS */
registerScreen('services', async () => {
  const d = await api('/services/dashboard?' + serviceQ());
  const k = d.kpis;
  return `<div class="ph"><div><h1>Originação</h1>
      <p>${esc(d.period)} · captação de resíduos nos estados de atuação</p></div>
    <div class="act">${hasAny(['generator.write']) ?
      '<button class="btn" data-go="tanners">＋ Novo curtume</button>' : ''}
      ${hasAny(['contract.propose', 'contract.approve']) ?
        '<button class="btn sec" id="new-contract">＋ Contrato</button>' : ''}
      ${hasAny(['collection.write', 'contract.propose']) ?
        '<button class="btn sec" id="new-collection">＋ Programar coleta</button>' : ''}</div></div>
  <div class="kpis">
    ${kpi2('Receita de destinação', money(k.receita_t, { zero: true }),
           'tonelada aceita × preço do contrato' + (k.receita_contratada_t
             ? ' · contratado no mês ' + money(k.receita_contratada_t, { zero: true }) : ''), 'ok')}
    ${kpi2('Preço médio realizado', k.preco_medio_t !== null ? money(k.preco_medio_t) + '/t' : 'n/d',
           k.preco_medio_t === null ? 'nenhuma tonelada aceita no mês' : 'por tonelada aceita')}
    ${kpi2('Potencial mensal', num(k.potential_t, 0) + ' t', 'estimativa das unidades ativas')}
    ${kpi2('Contratado', num(k.contracted_t, 0) + ' t', 'previsão contratual do mês')}
    ${kpi2('Aceito', num(k.accepted_t, 0) + ' t',
      k.target_t ? `meta ${num(k.target_t, 0)} t · ${pct(k.target_pct, 0)}` : 'sem meta',
      { pct: k.target_pct })}
  </div>
  <div class="g2">
    <div class="card"><div class="card-h"><h3>Captação por estado</h3>
      <p class="small muted">Potencial indicado, toneladas/mês</p></div>
      <div style="padding:14px 18px">${(d.by_state || []).length ?
        d.by_state.map(s => `<div class="fr" style="margin-bottom:8px"><span class="muted">${esc(s.uf)}</span>
          <div class="tr"><i style="width:${(s.t / Math.max(...d.by_state.map(x => x.t), 1) * 100).toFixed(0)}%"></i></div>
          <b>${num(s.t, 0)}</b></div>`).join('') :
        '<div class="empty"><b>Sem dados</b>Cadastre curtumes com potencial.</div>'}</div></div>
    <div class="card"><div class="card-h"><h3>Realização</h3><p class="small muted">Aceito sobre contratado</p></div>
      <div style="padding:18px">
        <div style="font-size:34px;font-weight:850;letter-spacing:-.04em">
          ${k.contract_realization_pct !== null ? pct(k.contract_realization_pct, 0) : 'n/d'}</div>
        <div class="small muted">Considera só o aceito da competência — não soma programado nem recebido.</div>
        <div class="bar mt12"><i style="width:${Math.min(100, k.contract_realization_pct || 0)}%"></i></div>
        <div class="ldiv"></div>
        <div class="sline"><span>Curtumes</span><b>${int(k.tanners)}</b></div>
        <div class="sline"><span>Aptos tecnicamente</span><b>${int(k.qualified)}</b></div>
        <div class="sline"><span>Rejeitado no mês</span><b>${num(k.rejected_t, 1)} t</b></div>
      </div></div>
  </div>
  ${k.sem_preco_contratos ? `<div class="alert warn mb12"><span class="ai">!</span><div>
    <b>${count(k.sem_preco_contratos)} contrato(s) ativo(s) sem preço por tonelada</b>
    (${num(k.sem_preco_t, 0)} t/mês). Sem preço a receita dessa tonelada não existe no painel —
    o peso é contado e o dinheiro fica zero. <button class="btn xs sec mt8" data-go="services"
    type="button" id="abrir-contratos">Precificar contratos</button></div></div>` : ''}

  <div class="kpis">
    ${kpi2('Programado', num(k.scheduled_t, 0) + ' t', 'coletas não canceladas')}
    ${kpi2('Recebido', num(k.received_t, 0) + ' t', 'pesagem confirmada')}
    ${kpi2('Rejeitado', num(k.rejected_t, 1) + ' t', 'recusado na recepção', k.rejected_t ? 'warn' : '')}
  </div>

  <div class="card mb16"><div class="card-h"><h3>Valor por tonelada, por tipo de resíduo</h3>
    <p class="small muted">Preço médio praticado nos contratos ativos</p></div>
    ${(d.valor_por_tipo || []).length ? `<div class="tw"><table class="t"><thead><tr>
      <th>Tipo comercial</th><th class="r">Preço médio</th><th class="r">Contratos</th>
      <th class="r">Volume</th><th class="r">Receita estimada/mês</th></tr></thead>
      <tbody>${d.valor_por_tipo.map(v => `<tr>
        <td><b>${esc(v.tipo || '—')}</b></td>
        <td class="r"><b>${v.preco_medio ? money(v.preco_medio) + '/t' : '—'}</b></td>
        <td class="r">${count(v.contratos)}</td>
        <td class="r">${num(v.volume_t, 0)} t</td>
        <td class="r">${v.preco_medio ? money(v.volume_t * v.preco_medio) : '—'}</td></tr>`).join('')}
      </tbody></table></div>` :
      '<div class="empty"><b>Nenhum contrato com preço</b>Preço por tonelada é o que transforma resíduo em receita.</div>'}
  </div>

  <div class="card mb16"><div class="card-h"><h3>Contratos e receita</h3>
    <p class="small muted">Do que foi contratado ao que já entrou de dinheiro</p></div>
    ${(d.contratos_valor || []).length ? `<div class="tw"><table class="t"><thead><tr>
      <th>Contrato</th><th>Curtume</th><th>Tipo</th><th class="r">Volume/mês</th>
      <th class="r">Preço/t</th><th class="r">Receita/mês</th><th class="r">Realizado</th>
      <th>Situação</th></tr></thead>
      <tbody>${d.contratos_valor.map(c => `<tr>
        <td><b>${esc(c.number || '—')}</b></td>
        <td>${esc(c.legal_name)}</td>
        <td>${esc(c.tipo || '—')}</td>
        <td class="r">${num(c.volume_t, 0)} t</td>
        <td class="r">${c.price_per_ton ? money(c.price_per_ton)
          : `<button class="btn xs" data-precificar="${esc(c.id)}">definir preço</button>`}</td>
        <td class="r">${c.receita_mes !== null ? money(c.receita_mes, { zero: true }) : '—'}</td>
        <td class="r">${c.receita_realizada ? money(c.receita_realizada, { zero: true }) : '—'}</td>
        <td><span class="chip ${c.status === 'ACTIVE' ? 'ok' : 'info'}">${
          c.status === 'ACTIVE' ? 'Ativo' : 'Em aprovação'}</span></td></tr>`).join('')}
      </tbody></table></div>` : '<div class="empty"><b>Nenhum contrato</b></div>'}
  </div>

  <div class="card"><div class="card-h"><h3>Coletas recentes</h3>
    <div class="right"><button class="btn xs sec" data-go="collections">Ver todas</button></div></div>
    ${(d.recent || []).length ? `<div class="tw"><table class="t"><thead><tr><th>Origem</th><th>Tipo</th>
      <th class="r">Programado</th><th class="r">Recebido</th><th class="r">Aceito</th><th>Situação</th></tr></thead>
      <tbody>${d.recent.slice(0, 8).map(c => `<tr>
        <td><b>${esc(c.legal_name)}</b><br><small class="muted">${dateBR(c.scheduled_date)}</small></td>
        <td>${esc(c.tipo || '—')}</td>
        <td class="r">${tons(c.scheduled_kg, 1)}</td>
        <td class="r">${c.net_kg ? tons(c.net_kg, 1) : '—'}</td>
        <td class="r">${c.accepted_kg ? tons(c.accepted_kg, 1) : '—'}</td>
        <td>${collectChip(c.status || c.acceptance)}</td></tr>`).join('')}</tbody></table></div>` :
      '<div class="empty"><b>Nenhuma coleta</b>Contratos ativos geram programação de coleta.</div>'}</div>`;
});
registerScreen('__after_services', (view) => {
  view.querySelectorAll('[data-precificar]').forEach(b => b.onclick = () =>
    modalPrecificar(b.dataset.precificar));
  const c = view.querySelector('#new-contract');
  if (c) c.onclick = () => modalContract();
  const co = view.querySelector('#new-collection');
  if (co) co.onclick = () => modalCollection();
});

/* Contrato de destinação: sem ele a coleta não existe e o potencial não vira tonelada. */
async function modalContract() {
  const o = await opcoes();
  const aptos = o.generator_profiles;
  if (!aptos.length) {
    toast('Cadastre o perfil de geração de um curtume primeiro.', 'warn');
    return;
  }
  modal({
    title: 'Novo contrato de destinação',
    wide: true,
    body: `<div class="fields">
      <div class="field full"><label>Curtume / unidade geradora <span class="req">*</span></label>
        <select id="cc-prof">${aptos.map(g =>
          `<option value="${esc(g.id)}">${esc(g.legal_name)} — ${esc(g.qualification_status)}</option>`).join('')}</select></div>
      <div class="field"><label>Tipo de resíduo</label><select id="cc-res">
        ${o.residue_types.map(r => `<option value="${esc(r.id)}">Tipo ${esc(r.commercial_code)}</option>`).join('')}</select></div>
      <div class="field"><label>Unidade receptora</label><select id="cc-recv">
        ${o.receiver_units.map(u => `<option value="${esc(u.id)}">${esc(u.name)}</option>`).join('')}</select></div>
      <div class="field"><label>Volume mensal (t) <span class="req">*</span></label>
        <input id="cc-kg" inputmode="decimal" placeholder="120"></div>
      <div class="field"><label>Duração (meses)</label><input id="cc-months" inputmode="numeric" value="12"></div>
      <div class="field"><label>Início</label><input id="cc-start" type="date" value="${hojeLocal()}"></div>
      <div class="field"><label>Fim</label><input id="cc-end" type="date"></div>
      <div class="field"><label>Condição econômica</label><select id="cc-dir">
        <option value="GENERATOR_PAYS">Gerador paga a destinação</option>
        <option value="ITL_PAYS">ITL paga pelo resíduo</option>
        <option value="NO_CHARGE">Sem cobrança</option></select></div>
      <div class="field"><label>Preço por tonelada (R$)</label><input id="cc-price" inputmode="decimal" placeholder="180"></div>
      <div class="field full"><label>Observações contratuais</label>
        <textarea id="cc-terms" placeholder="Janela de coleta, exigências técnicas, documentos"></textarea></div>
      <div class="field full"><div class="alert warn"><span class="ai">!</span><div>
        O contrato nasce como <b>rascunho</b>. Ele só vale (e só gera coleta) depois de ativado.</div></div></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn sec" id="cc-save">Salvar rascunho</button>
      <button class="btn" id="cc-save-activate">Salvar e ativar</button>`,
    onMount(el, close) {
      const criar = async (ativar) => {
        const kg = parseNum(el.querySelector('#cc-kg').value);
        if (!kg) { toast('Informe o volume mensal.', 'warn'); return; }
        try {
          const r = await api('/service-contracts', { method: 'POST', body: {
            generator_profile_id: el.querySelector('#cc-prof').value,
            residue_type_id: el.querySelector('#cc-res').value,
            receiver_unit_id: el.querySelector('#cc-recv').value,
            monthly_kg: Math.round(kg * 1000),
            months: Number(el.querySelector('#cc-months').value) || 12,
            starts_on: el.querySelector('#cc-start').value || null,
            ends_on: el.querySelector('#cc-end').value || null,
            direction: el.querySelector('#cc-dir').value,
            price_per_ton: parseNum(el.querySelector('#cc-price').value),
            terms: { observacoes: el.querySelector('#cc-terms').value },
            company_id: serviceCompany() } });
          if (ativar) {
            // fluxo do contrato: rascunho -> em aprovação -> ativo (não pula etapa)
            await api(`/service-contracts/${r.id}/status`, { method: 'POST', body: { status: 'IN_APPROVAL' } });
            await api(`/service-contracts/${r.id}/status`, { method: 'POST', body: { status: 'ACTIVE' } });
          }
          window.ITL.invalidate(); close();
          toast(ativar ? 'Contrato ' + r.number + ' ativo.' : 'Contrato ' + r.number + ' salvo como rascunho.', 'ok');
          navigate('services', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      el.querySelector('#cc-save').onclick = () => criar(false);
      el.querySelector('#cc-save-activate').onclick = () => criar(true);
    }
  });
}

/* Programar coleta: a "entrada" da originação. */
/* Precificar um contrato vivo: sem preço, a tonelada é contada e a receita é zero. */
async function modalPrecificar(id) {
  const d = await api('/services/dashboard?' + serviceQ());
  const c = (d.contratos_valor || []).find(x => x.id === id);
  if (!c) { toast('Contrato não encontrado.', 'bad'); return; }
  modal({
    title: 'Preço da destinação · ' + c.number,
    body: `<div class="alert info mb12"><span class="ai">i</span><div>
      <b>${esc(c.legal_name)}</b> · ${esc(c.tipo || '—')} · ${num(c.volume_t, 0)} t/mês<br>
      O preço por tonelada é o que transforma o peso em receita. Sem ele, o painel mostra
      tonelada e esconde dinheiro.</div></div>
    <div class="fields">
      <div class="field"><label>Preço por tonelada (R$) <span class="req">*</span></label>
        <input id="pc-price" inputmode="decimal" value="${c.price_per_ton || ''}" placeholder="180"></div>
      <div class="field"><label>Quem paga</label><select id="pc-dir">
        ${['GENERATOR_PAYS|Gerador paga', 'ITL_PAYS|ITL paga pelo resíduo', 'NO_CHARGE|Sem cobrança']
          .map(o => { const [v, l] = o.split('|');
            return `<option value="${v}" ${c.direction === v ? 'selected' : ''}>${l}</option>`; }).join('')}
      </select></div>
    </div>
    <div class="small muted">A mudança vale do mês corrente em diante e fica registrada na auditoria
      com autor e data. Os meses já fechados não são reescritos.</div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn" id="pc-save">Salvar preço</button>`,
    onMount(el, close) {
      el.querySelector('#pc-save').onclick = async () => {
        const preco = parseNum(el.querySelector('#pc-price').value);
        if (preco === null) { toast('Informe o preço por tonelada.', 'warn'); return; }
        try {
          await api('/service-contracts/' + id, { method: 'PATCH', body: {
            price_per_ton: preco, direction: el.querySelector('#pc-dir').value } });
          window.ITL.invalidate(); close();
          toast('Preço salvo. A receita passa a considerar esta tonelada.', 'ok');
          navigate('services', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

async function modalCollection() {
  const o = await opcoes();
  const [ct] = await Promise.all([api('/service-contracts?company_id=' + serviceCompany())]);
  const ativos = (ct.items || []).filter(c => c.status === 'ACTIVE');
  modal({
    title: 'Programar coleta',
    body: ativos.length ? `<div class="fields">
      <div class="field full"><label>Contrato ativo <span class="req">*</span></label>
        <select id="cl-ct">${ativos.map(c => `<option value="${esc(c.id)}">${esc(c.number)} · ${esc(c.legal_name)}
          (${esc(c.tipo || '')})</option>`).join('')}</select></div>
      <div class="field"><label>Data prevista</label>
        <input id="cl-date" type="date" value="${hojeLocal()}"></div>
      <div class="field"><label>Quantidade prevista (t)</label>
        <input id="cl-kg" inputmode="decimal" placeholder="30"></div>
      <div class="field"><label>Transportador</label><input id="cl-carrier" placeholder="Nome do transportador"></div>
      <div class="field"><label>Janela até</label><input id="cl-window" type="date"></div>
      <div class="field full"><label>Observações</label><input id="cl-notes" placeholder="Acesso, horário permitido, balança"></div>
    </div>` : `<div class="empty"><b>Nenhum contrato ativo</b>
      Só contrato ativo gera coleta. Crie e ative um contrato de destinação.</div>`,
    footer: ativos.length ? `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn" id="cl-save">Programar coleta</button>` :
      `<button class="btn sec" data-close>Fechar</button>
       <button class="btn" id="cl-go">Criar contrato</button>`,
    onMount(el, close) {
      const s = el.querySelector('#cl-save');
      if (s) s.onclick = async () => {
        try {
          await api('/collections', { method: 'POST', body: {
            contract_id: el.querySelector('#cl-ct').value,
            scheduled_date: el.querySelector('#cl-date').value || null,
            scheduled_kg: Math.round((parseNum(el.querySelector('#cl-kg').value) || 0) * 1000),
            carrier: el.querySelector('#cl-carrier').value,
            window_end: el.querySelector('#cl-window').value || null,
            notes: el.querySelector('#cl-notes').value } });
          window.ITL.invalidate(); close(); toast('Coleta programada.', 'ok');
          navigate('collections', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      const g = el.querySelector('#cl-go');
      if (g) g.onclick = () => { close(); modalContract(); };
    }
  });
}

function kpi2(l, v, sub, o) {
  if (typeof o === 'string') o = { tone: o };   // aceita atalho: kpi2(..., 'ok')
  o = o || {};
  return `<div class="kpi${o.tone ? ' ' + o.tone : ''}"><div class="lbl">${esc(l)}</div>
    <div class="val sm">${v}</div>
    ${o.pct !== undefined && o.pct !== null ? `<div class="bar warn"><i style="width:${Math.min(100, o.pct || 0)}%"></i></div>` : ''}
    ${sub ? `<div class="sub">${esc(sub)}</div>` : ''}</div>`;
}
/* soma numérica tolerante a texto decimal vindo do banco */
function soma(itens, campo) {
  return (itens || []).reduce((s, x) => s + (Number(x[campo]) || 0), 0);
}
function collectChip(s) {
  const m = { ACEITA_TOTAL: ['ok', 'Aceito'], ACEITA_PARCIAL: ['warn', 'Aceite parcial'],
    EM_ANALISE: ['info', 'Em análise'], RECUSADA: ['bad', 'Recusado'],
    PROGRAMADA: ['neutral', 'Programada'], EM_TRANSITO: ['info', 'Em trânsito'],
    CANCELADA: ['gray', 'Cancelada'], RECEBIDA: ['ok', 'Recebida'],
    ACEITO: ['ok', 'Aceito'], PENDENTE: ['info', 'Pendente'], RECUSADO: ['bad', 'Recusado'] };
  const v = m[s] || ['neutral', s];
  return `<span class="chip ${v[0]}">${v[1]}</span>`;
}

/* ============================================================== CURTUMES */
registerScreen('tanners', async () => {
  const r = await api('/generator-profiles?' + serviceQ());
  const q = { APTO: ['ok', 'Apto'], EM_ANALISE: ['info', 'Em análise'],
              PENDENTE: ['warn', 'Pendente'], BLOQUEADO: ['bad', 'Bloqueado'] };
  return `<div class="ph"><div><h1>Curtumes</h1>
      <p>${int(r.items.length)} perfil(is) de geração · tipos comerciais A e B</p></div>
    <div class="act">${hasAny(['generator.write']) ?
      '<button class="btn" id="new-tanner">＋ Novo curtume</button>' : ''}
      ${hasAny(['generator.write']) ? '<button class="btn sec" id="new-profile">＋ Perfil em curtume existente</button>' : ''}</div></div>
  <div class="alert warn mb16"><span class="ai">!</span><div>
    <b>Tipo comercial não é classificação ambiental.</b> A classificação técnica oficial é
    campo separado e exige validação do responsável habilitado da ITL.</div></div>
  <div class="kpis">
    ${kpi2('Curtumes', count(r.items.length), 'unidades geradoras cadastradas')}
    ${kpi2('Potencial total', num(soma(r.items, 'potential_kg_month') / 1000, 0) + ' t/mês',
           'soma do potencial indicado')}
    ${kpi2('Valor gerado no mês', money(soma(r.items, 'valor_mes'), { zero: true }),
           'aceito × preço do contrato', 'ok')}
    ${kpi2('Sem contrato ativo', count(r.items.filter(g => g.sem_contrato).length),
           'potencial que ainda não é receita',
           r.items.filter(g => g.sem_contrato).length ? 'warn' : '')}
    ${kpi2('Potencial sem contrato',
           num(soma(r.items.filter(g => g.sem_contrato), 'potential_kg_month') / 1000, 0) + ' t/mês',
           'o que está na mesa e não foi fechado',
           r.items.filter(g => g.sem_contrato).length ? 'warn' : '')}
  </div>
  <div class="card">${r.items.length ? `<div class="tw"><table class="t">
    <thead><tr><th>Curtume</th><th>UF</th><th>Tipo</th><th class="r">Potencial</th>
      <th class="r">Aceito mês</th><th class="r">Preço/t</th><th class="r">Valor mês</th>
      <th>Contrato</th><th>Qualificação</th></tr></thead>
    <tbody>${r.items.map(g => { const v = q[g.qualification_status] || ['neutral', g.qualification_status];
      const ctr = g.sem_contrato ? '<span class="chip warn">sem contrato</span>'
        : `<span class="chip ${g.contrato_status === 'ACTIVE' ? 'ok' : 'info'}">${esc(g.contrato_numero || '')}</span>`;
      return `<tr data-profile="${esc(g.id)}" style="cursor:pointer">
        <td><b>${esc(g.legal_name)}</b><br><small class="muted">${esc(g.site_name || '')}</small></td>
        <td>${esc(g.state || '—')}</td>
        <td><span class="chip info">${esc(g.tipo || '—')}</span></td>
        <td class="r">${tons(g.potential_kg_month, 0)}/mês</td>
        <td class="r">${g.aceito_mes_kg ? tons(g.aceito_mes_kg, 1) : '—'}</td>
        <td class="r">${g.preco_ton ? money(g.preco_ton) : '<span class="chip warn">sem preço</span>'}</td>
        <td class="r"><b>${g.valor_mes ? money(g.valor_mes, { zero: true }) : '—'}</b></td>
        <td>${ctr}</td>
        <td><span class="chip ${v[0]}">${v[1]}</span></td></tr>`; }).join('')}
    </tbody></table></div>` : `<div class="empty"><b>Nenhum perfil de geração</b>
      Cadastre um curtume e o perfil de resíduo dele.</div>`}</div>`;
});
registerScreen('__after_tanners', (view) => {
  const b = view.querySelector('#new-tanner');
  if (b) b.onclick = () => modalTanner();
  const b2 = view.querySelector('#new-profile');
  if (b2) b2.onclick = () => modalProfile();
  view.querySelectorAll('[data-profile]').forEach(tr => tr.onclick = () => openProfile(tr.dataset.profile));
});

const OP = { loaded: false, residue_types: [], receiver_units: [], generator_profiles: [],
             tanners: [], sites: [] };
async function opcoes() {
  if (!OP.loaded) {
    const r = await api('/services/opcoes?company_id=' + serviceCompany());
    Object.assign(OP, r, { loaded: true });
  }
  return OP;
}

/* Cadastro de um curtume novo: identifica, cria o local e o PERFIL DE GERAÇÃO.
   Sem o perfil não há originação — foi o que faltava na tela. */
async function modalTanner() {
  const o = await opcoes();
  modal({
    title: 'Novo curtume',
    wide: true,
    body: `<div class="alert info mb12"><span class="ai">i</span><div>
      O cadastro entra <b>em análise</b> pela Administração de Vendas. Você já pode registrar
      o perfil de resíduo e trabalhar a originação em paralelo.</div></div>
    <h4 style="font-size:13px" class="mb8">1. Identificação</h4>
    <div class="fields">
      <div class="field full"><label>Razão social <span class="req">*</span></label>
        <input id="ct-name" placeholder="Ex.: Curtume Vale do Couro Ltda"></div>
      <div class="field"><label>CNPJ</label><input id="ct-doc" inputmode="numeric" placeholder="00.000.000/0000-00">
        <small>Duplicidade por CNPJ é bloqueada.</small></div>
      <div class="field"><label>Município</label><input id="ct-city"></div>
      <div class="field"><label>UF</label><select id="ct-state">
        ${['SC','PR','RS','SP','MG','GO'].map(u => `<option>${u}</option>`).join('')}</select></div>
      <div class="field"><label>Contato / decisor</label><input id="ct-contact" placeholder="Nome e função"></div>
      <div class="field full"><label>Endereço da unidade geradora</label>
        <input id="ct-addr" placeholder="Rodovia, km, referência"></div>
      <div class="field"><label>Latitude</label><input id="ct-lat" inputmode="decimal" placeholder="-27.28"></div>
      <div class="field"><label>Longitude</label><input id="ct-lng" inputmode="decimal" placeholder="-50.58"></div>
    </div>
    <h4 style="font-size:13px;margin-top:18px" class="mb8">2. Perfil de geração</h4>
    <div class="fields">
      <div class="field"><label>Tipo comercial <span class="req">*</span></label>
        <select id="ct-res">${o.residue_types.map(r =>
          `<option value="${esc(r.id)}">Tipo ${esc(r.commercial_code)} — ${esc(r.description || '')}</option>`).join('')}</select></div>
      <div class="field"><label>Potencial mensal (t) <span class="req">*</span></label>
        <input id="ct-pot" inputmode="decimal" placeholder="120"></div>
      <div class="field"><label>Periodicidade</label><select id="ct-freq">
        <option>SEMANAL</option><option>QUINZENAL</option><option>MENSAL</option><option>A CONFIRMAR</option></select></div>
      <div class="field"><label>Qualificação técnica</label><select id="ct-qual">
        <option value="PENDENTE">Pendente de análise</option><option value="EM_ANALISE">Em análise</option>
        <option value="APTO">Apto</option></select></div>
      <div class="field"><label>Destinação atual</label><input id="ct-dest" placeholder="Aterro, outro receptor…"></div>
      <div class="field"><label>Transportador</label><input id="ct-carrier" placeholder="Quem transporta hoje"></div>
      <div class="field full"><label>Condição comercial</label>
        <input id="ct-terms" placeholder="Ex.: gerador paga a destinação por tonelada"></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
             <button class="btn sec" id="ct-gps">Usar GPS</button>
             <button class="btn" id="ct-save">Cadastrar curtume</button>`,
    onMount(el, close) {
      el.querySelector('#ct-gps').onclick = () => usarGps(el, '#ct-lat', '#ct-lng');
      el.querySelector('#ct-save').onclick = async () => {
        const nome = el.querySelector('#ct-name').value.trim();
        const pot = parseNum(el.querySelector('#ct-pot').value);
        if (!nome) { toast('Informe a razão social.', 'warn'); return; }
        if (!pot) { toast('Informe o potencial mensal — é o que permite a originação.', 'warn'); return; }
        const btn = el.querySelector('#ct-save');
        btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Salvando…';
        try {
          const novo = await api('/parties', { method: 'POST', body: {
            legal_name: nome, kind: 'PJ', document: el.querySelector('#ct-doc').value,
            role_type: 'TANNERY', segment: 'B2C', fiscal_nature: 'PJ',
            city: el.querySelector('#ct-city').value, state: el.querySelector('#ct-state').value,
            address_line: el.querySelector('#ct-addr').value,
            lat: parseNum(el.querySelector('#ct-lat').value),
            lng: parseNum(el.querySelector('#ct-lng').value),
            contacts: el.querySelector('#ct-contact').value ?
              [{ name: el.querySelector('#ct-contact').value, decision_maker: true }] : [],
            company_id: serviceCompany() } });
          const det = await api('/parties/' + novo.party_role_id);
          const site = (det.sites || [])[0];
          await api('/generator-profiles', { method: 'POST', body: {
            party_role_id: novo.party_role_id,
            site_id: site ? site.id : null,
            residue_type_id: el.querySelector('#ct-res').value,
            potential_kg_month: Math.round(pot * 1000),
            frequency: el.querySelector('#ct-freq').value,
            qualification_status: el.querySelector('#ct-qual').value,
            current_destination: el.querySelector('#ct-dest').value,
            carrier: el.querySelector('#ct-carrier').value,
            commercial_terms: el.querySelector('#ct-terms').value,
            analyses_required: true } });
          OP.loaded = false; window.ITL.invalidate();
          close(); toast('Curtume e perfil de geração cadastrados.', 'ok');
          navigate('tanners', {}, true);
        } catch (e) {
          btn.disabled = false; btn.textContent = 'Cadastrar curtume';
          toast(e.message, 'bad');
        }
      };
    }
  });
}

/* Perfil de geração num curtume que já existe (sem duplicar o cadastro). */
async function modalProfile() {
  const o = await opcoes();
  const sem = o.tanners.filter(t => !o.generator_profiles.some(g => g.party_role_id === t.id));
  modal({
    title: 'Perfil de geração',
    body: sem.length ? `<div class="fields">
      <div class="field full"><label>Curtume <span class="req">*</span></label>
        <select id="pf-party">${sem.map(t => `<option value="${esc(t.id)}">${esc(t.legal_name)}</option>`).join('')}</select>
        <small>${sem.length} curtume(s) sem perfil de resíduo.</small></div>
      <div class="field"><label>Tipo comercial</label><select id="pf-res">
        ${o.residue_types.map(r => `<option value="${esc(r.id)}">Tipo ${esc(r.commercial_code)}</option>`).join('')}</select></div>
      <div class="field"><label>Potencial mensal (t) <span class="req">*</span></label>
        <input id="pf-pot" inputmode="decimal" placeholder="80"></div>
      <div class="field"><label>Periodicidade</label><select id="pf-freq">
        <option>SEMANAL</option><option>QUINZENAL</option><option>MENSAL</option></select></div>
      <div class="field"><label>Qualificação</label><select id="pf-qual">
        <option value="PENDENTE">Pendente</option><option value="EM_ANALISE">Em análise</option>
        <option value="APTO">Apto</option></select></div>
    </div>` : `<div class="empty"><b>Todos os curtumes já têm perfil</b>
      Cadastre um curtume novo para criar outro perfil.</div>`,
    footer: sem.length ? `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn" id="pf-save">Salvar perfil</button>` : '<button class="btn" data-close>Fechar</button>',
    onMount(el, close) {
      const b = el.querySelector('#pf-save');
      if (!b) return;
      b.onclick = async () => {
        const pot = parseNum(el.querySelector('#pf-pot').value);
        if (!pot) { toast('Informe o potencial mensal.', 'warn'); return; }
        try {
          const det = await api('/parties/' + el.querySelector('#pf-party').value);
          const site = (det.sites || [])[0];
          await api('/generator-profiles', { method: 'POST', body: {
            party_role_id: el.querySelector('#pf-party').value, site_id: site ? site.id : null,
            residue_type_id: el.querySelector('#pf-res').value,
            potential_kg_month: Math.round(pot * 1000),
            frequency: el.querySelector('#pf-freq').value,
            qualification_status: el.querySelector('#pf-qual').value } });
          OP.loaded = false; window.ITL.invalidate();
          close(); toast('Perfil de geração criado.', 'ok'); navigate('tanners', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}
function usarGps(el, selLat, selLng) {
  if (!navigator.geolocation) { toast('Este aparelho não expõe GPS.', 'warn'); return; }
  toast('Buscando localização…');
  navigator.geolocation.getCurrentPosition(
    pos => { el.querySelector(selLat).value = pos.coords.latitude.toFixed(6);
             el.querySelector(selLng).value = pos.coords.longitude.toFixed(6);
             toast('Coordenadas preenchidas.', 'ok'); },
    () => toast('Sem GPS. Você pode digitar as coordenadas.', 'warn'),
    { enableHighAccuracy: true, timeout: 12000 });
}
async function openProfile(id) {
  const r = await api('/generator-profiles?' + serviceQ());
  const g = r.items.find(x => x.id === id);
  if (!g) return;
  const canWrite = hasAny(['generator.write']);
  modal({
    title: g.legal_name,
    body: `<div class="g4" style="gap:8px">
      ${['potential_kg_month', 'frequency', 'qualification_status', 'carrier'].map((k, i) => {
        const labels = ['Potencial', 'Periodicidade', 'Qualificação', 'Transportador'];
        const vals = [tons(g.potential_kg_month, 0) + '/mês', g.frequency || '—',
                      g.qualification_status, g.carrier || '—'];
        return `<div class="kpi" style="box-shadow:none;padding:10px">
          <div class="lbl">${labels[i]}</div><div class="val sm" style="font-size:13px">${esc(vals[i])}</div></div>`;
      }).join('')}
    </div>
    <div class="mt12">
      <div class="sline"><span>Destino atual</span><b>${esc(g.current_destination || '—')}</b></div>
      <div class="sline"><span>Restrição logística</span><b>${esc(g.logistics_restriction || '—')}</b></div>
      <div class="sline"><span>Análises exigidas</span><b>${g.analyses_required ? 'sim' : 'não'}</b></div>
      <div class="sline"><span>Coleta própria</span><b>${g.collection_own ? 'sim' : 'não'}</b></div>
    </div>
    ${canWrite ? `<div class="field mt12"><label>Qualificação técnica</label>
      <select id="pf-qual">${['PENDENTE','EM_ANALISE','APTO','BLOQUEADO'].map(x =>
        `<option ${x === g.qualification_status ? 'selected' : ''}>${x}</option>`).join('')}</select>
      <small>Só o responsável técnico altera. Unidade bloqueada não recebe coleta.</small></div>` : ''}`,
    footer: `<button class="btn sec" data-close>Fechar</button>
      ${canWrite ? '<button class="btn" id="pf-save">Salvar qualificação</button>' : ''}`,
    onMount(el, close) {
      const s = el.querySelector('#pf-save');
      if (s) s.onclick = async () => {
        try {
          await api('/generator-profiles/' + id, { method: 'PATCH',
            body: { qualification_status: el.querySelector('#pf-qual').value } });
          toast('Qualificação atualizada.', 'ok'); close(); navigate('tanners', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

/* ============================================================== COLETAS */
registerScreen('collections', async () => {
  const r = await api('/collections?' + serviceQ());
  const canReceipt = hasAny(['receipt.write']);
  return `<div class="ph"><div><h1>Coletas e recebimento</h1>
      <p>Programado × recebido × aceito são medições diferentes, nunca somadas</p></div>
    <div class="act">${hasAny(['contract.propose']) ?
      '<button class="btn" id="col-new">＋ Programar coleta</button>' : ''}</div></div>
  <div class="kpis">
    ${kpi2('Programado no mês', tons(soma(r.items, 'scheduled_kg'), 0), 'coletas não canceladas')}
    ${kpi2('Aceito no mês', tons(soma(r.items, 'accepted_kg'), 1), 'pesagem confirmada')}
    ${kpi2('Valor recebido', money(soma(r.items, 'valor'), { zero: true }),
           'aceito × preço do contrato', 'ok')}
    ${kpi2('Sem preço', count(r.items.filter(c => c.accepted_kg && c.valor === null).length),
           'coleta aceita que não vira receita', 'warn')}
  </div>
  <div class="card"><div class="tw"><table class="t"><thead><tr>
    <th>Origem / contrato</th><th>Tipo</th><th class="r">Programado</th><th class="r">Recebido</th>
    <th class="r">Aceito</th><th class="r">Preço/t</th><th class="r">Valor</th>
    <th>Situação</th>${canReceipt ? '<th></th>' : ''}</tr></thead>
  <tbody>${r.items.map(c => `<tr>
    <td><b>${esc(c.legal_name)}</b><br><small class="muted">${esc(c.contrato || '')} · ${dateBR(c.scheduled_date)}</small></td>
    <td>${esc(c.tipo || '—')}</td>
    <td class="r">${tons(c.scheduled_kg, 1)}</td>
    <td class="r">${c.net_kg ? tons(c.net_kg, 1) : '—'}</td>
    <td class="r">${c.accepted_kg ? tons(c.accepted_kg, 1) : '—'}</td>
    <td class="r">${c.price_per_ton ? money(c.price_per_ton) : '<span class="chip warn">sem preço</span>'}</td>
    <td class="r"><b>${c.valor !== null && c.valor !== undefined ? money(c.valor, { zero: true }) : '—'}</b></td>
    <td>${collectChip(c.status)}</td>
    ${canReceipt ? `<td class="r">${c.measurement_id ? '<span class="chip ok">pesado</span>' :
      `<button class="btn xs sec" data-receipt="${esc(c.id)}">Pesar</button>`}</td>` : ''}
  </tr>`).join('') || `<tr><td colspan="9"><div class="empty"><b>Sem coletas</b>
    Contratos ativos programam coletas.</div></td></tr>`}</tbody></table></div></div>
  ${canReceipt ? `<div class="alert neutral mt16"><span class="ai">i</span><div>
    A pesagem é registrada pela <b>Operação</b>, não pelo comercial. O aceito nunca pode
    passar do recebido, e a mesma referência de ticket não entra duas vezes.</div></div>` : ''}`;
});
/* data de hoje no fuso de Brasília, sem passar por UTC */
function hojeLocal() {
  const p = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Sao_Paulo',
    year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
  return p;
}
registerScreen('__after_collections', (view) => {
  const nb = view.querySelector('#col-new');
  if (nb) nb.onclick = () => modalCollection();
  view.querySelectorAll('[data-receipt]').forEach(b => b.onclick = () => receiptModal(b.dataset.receipt));
});
function receiptModal(id) {
  modal({
    title: 'Registrar pesagem',
    body: `<div class="fields">
      <div class="field"><label>Peso bruto (kg)</label><input id="rc-gross" inputmode="decimal"></div>
      <div class="field"><label>Tara (kg)</label><input id="rc-tare" inputmode="decimal"></div>
      <div class="field"><label>Peso líquido (kg)</label><input id="rc-net" inputmode="decimal">
        <small>Calculado do bruto − tara se deixar vazio.</small></div>
      <div class="field"><label>Aceito (kg)</label><input id="rc-acc" inputmode="decimal"></div>
      <div class="field"><label>Situação do aceite</label><select id="rc-accept">
        <option value="ACEITO">Aceito total</option><option value="ACEITO_PARCIAL">Aceite parcial</option>
        <option value="RECUSADO">Recusado</option><option value="PENDENTE">Em análise</option></select></div>
      <div class="field"><label>Ticket / referência</label><input id="rc-ref" placeholder="TICKET-1234">
        <small>Impede lançamento duplicado.</small></div>
      <div class="field"><label>Lote</label><input id="rc-lot"></div>
      <div class="field"><label>Documento de transporte</label><input id="rc-doc"></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn" id="rc-save">Registrar</button>`,
    onMount(el, close) {
      el.querySelector('#rc-save').onclick = async () => {
        const g = el.querySelector('#rc-gross').value;
        const t = el.querySelector('#rc-tare').value;
        const n = el.querySelector('#rc-net');
        if (g && t && !n.value) n.value = String((Number(g) || 0) - (Number(t) || 0));
        try {
          await api(`/collections/${id}/receipt`, { method: 'POST', body: {
            gross_kg: g || null, tare_kg: t || null, net_kg: n.value || null,
            accepted_kg: el.querySelector('#rc-acc').value || null,
            acceptance: el.querySelector('#rc-accept').value,
            duplicate_ref: el.querySelector('#rc-ref').value || null,
            lot: el.querySelector('#rc-lot').value, transport_doc: el.querySelector('#rc-doc').value } });
          close(); toast('Pesagem registrada.', 'ok'); navigate('collections', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

/* ================================================================ VISITAS */
registerScreen('visits', async () => {
  const [r, ag0] = await Promise.all([api('/visits?' + companyQ()),
                                      api('/agenda?' + companyQ()).catch(() => ({ items: [] }))]);
  let ag = ag0;
  if (!(ag.items || []).length) {
    // perfil de Serviços com a Industrial em foco: busca também na de Serviços
    ag = await api('/agenda?' + serviceQ()).catch(() => ag0);
  }
  const overdue = r.overdue || [];
  return `<div class="ph"><div><h1>Visitas</h1>
      <p>${int(r.items.length)} registro(s) · ${overdue.length} follow-up(s) vencido(s)</p></div>
    <div class="act">${hasAny(['visit.write']) ?
      '<button class="btn" id="new-visit">＋ Nova visita</button>' : ''}</div></div>
  ${overdue.length ? `<div class="alert warn mb16"><span class="ai">!</span><div>
    <b>${overdue.length} follow-up(s) vencido(s).</b> ${overdue.slice(0, 3).map(f =>
      esc(f.action)).join(' · ')}</div></div>` : ''}
  <div class="g2 eq mb16">
    <div class="card"><div class="card-h"><h3>${(ag.items || []).length ? 'Agenda · 7 dias atrás a 21 à frente' : 'Últimas visitas realizadas'}</h3></div>
      <div>${((ag.items || []).length ? ag.items : (ag.recentes || []).map(a => ({...a, _passada: true})))
        .map(a => `<div class="lrow">
        <div class="main"><b>${esc(a.legal_name)}</b>
          <small>${dateBR(a.scheduled_at)} · ${esc(a.goal || '')}${a.owner_name ? ' · ' + esc(a.owner_name) : ''}
          ${a._passada && a.result ? ' · ' + esc(a.result) : ''}</small></div>
        <span class="chip ${a._passada ? 'neutral' : 'info'}">${esc(a.kind)}</span></div>`).join('') ||
        '<div class="empty"><b>Agenda livre</b>Nenhuma visita no período nem no histórico recente.</div>'}</div></div>
    <div class="card"><div class="card-h"><h3>Follow-ups abertos</h3></div>
      <div>${(r.followups || []).length ? r.followups.slice(0, 6).map(f => `<div class="lrow">
        <div class="main"><b>${esc(f.action)}</b><small>${esc(f.legal_name || '')} · vence ${dateBR(f.due_at)}</small></div>
        <button class="btn xs sec" data-done-fu="${esc(f.id)}">Concluir</button></div>`).join('') :
        '<div class="empty"><b>Sem pendências</b>Todos os retornos em dia.</div>'}</div></div>
  </div>
  <div class="card"><div class="card-h"><h3>Histórico</h3></div>
    ${r.items.length ? r.items.slice(0, 20).map(v => `<div class="lrow">
      <div class="main"><b>${esc(v.legal_name)} · ${esc(v.goal || 'visita')}</b>
        <small>${dateTimeBR(v.scheduled_at || v.created_at)} · ${esc(v.kind)} ·
        ${esc(v.result || 'sem resultado')} ${v.next_action ? '→ ' + esc(v.next_action) : ''}</small>
        ${v.location_unavailable_reason ? `<small class="muted">Localização: ${esc(v.location_unavailable_reason)}</small>` : ''}</div>
      <span class="chip ${v.result === 'Avançou' ? 'ok' : v.result === 'Retorno necessário' ? 'warn' : 'neutral'}">
        ${esc(v.result || '—')}</span></div>`).join('') :
      '<div class="empty"><b>Nenhuma visita registrada</b>Registre a primeira visita de campo.</div>'}</div>`;
});
registerScreen('__after_visits', (view) => {
  const b = view.querySelector('#new-visit');
  if (b) b.onclick = () => visitModal();
  view.querySelectorAll('[data-done-fu]').forEach(x => x.onclick = async () => {
    try { await api('/followups/' + x.dataset.doneFu + '/done', { method: 'POST', body: {} });
      toast('Follow-up concluído.', 'ok'); navigate('visits', {}, true); } catch (e) { toast(e.message, 'bad'); }
  });
});
async function visitModal() {
  let clients = [];
  try { const r = await api('/parties?' + companyQ()); clients = r.items; } catch (e) {}
  const online = isOnline();
  modal({
    title: 'Registrar visita',
    wide: true,
    body: `<div class="fields">
      <div class="field full"><label>Cliente / curtume <span class="req">*</span></label>
        <select id="v-client">${clients.map(c =>
          `<option value="${esc(c.party_role_id)}">${esc(c.trade_name || c.legal_name)}</option>`).join('')}</select></div>
      <div class="field"><label>Tipo</label><select id="v-kind">
        <option value="PRESENCIAL">Presencial</option><option value="REMOTA">Remota</option></select></div>
      <div class="field"><label>Objetivo</label><select id="v-goal">
        <option>Prospecção</option><option>Diagnóstico</option><option>Negociação</option>
        <option>Pós-venda</option><option>Acompanhamento</option></select></div>
      <div class="field"><label>Participantes e decisor</label><input id="v-parts" placeholder="Nome / função"></div>
      <div class="field"><label>Resultado</label><select id="v-result">
        <option>Avançou</option><option>Sem avanço</option><option>Retorno necessário</option>
        <option>Perdida</option></select></div>
      <div class="field full"><label>Relatório — necessidades, volume, objeções <span class="req">*</span></label>
        <textarea id="v-notes" placeholder="Cultura, demanda estimada, concorrente, objeções, próximo passo"></textarea></div>
      <div class="field"><label>Próxima ação</label><input id="v-next" placeholder="Ex.: enviar proposta revisada"></div>
      <div class="field"><label>Prazo do retorno</label><input id="v-due" type="date">
        <small>Gera o follow-up automaticamente.</small></div>
      <div class="field full">
        <div class="alert ${online ? 'info' : 'warn'}"><span class="ai">${online ? 'i' : '!'}</span><div>
          ${online ? 'Localização é <b>opcional</b> e depende de consentimento. Não exigimos GPS para concluir a visita.'
                   : 'Offline: a visita fica na fila do aparelho e sobe quando houver sinal.'}</div></div>
      </div>
      <div class="field full"><label>Localização (opcional)</label>
        <div class="row-inline"><button class="btn sec sm" type="button" id="v-gps">Usar GPS</button>
          <span class="small muted" id="v-gps-txt">não capturada</span></div></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      ${online ? '' : '<button class="btn ghost" id="v-save-off">Salvar offline</button>'}
      <button class="btn" id="v-save">Registrar visita</button>`,
    onMount(el, close) {
      let loc = null;
      el.querySelector('#v-gps').onclick = () => {
        if (!navigator.geolocation) { toast('Este aparelho não expõe GPS.', 'warn'); return; }
        el.querySelector('#v-gps').innerHTML = '<span class="spin"></span>';
        navigator.geolocation.getCurrentPosition(
          p => { loc = { lat: p.coords.latitude, lng: p.coords.longitude,
                         accuracy: p.coords.accuracy };
                 el.querySelector('#v-gps').textContent = 'Atualizar GPS';
                 el.querySelector('#v-gps-txt').textContent =
                   `capturada (±${Math.round(p.coords.accuracy)} m)`; },
          () => { el.querySelector('#v-gps').textContent = 'Usar GPS';
                  el.querySelector('#v-gps-txt').textContent = 'indisponível — siga sem';
                  toast('Sem GPS. Você pode registrar a visita normalmente.', 'warn'); },
          { enableHighAccuracy: true, timeout: 10000 });
      };
      const collect = () => ({
        company_id: S.company.id,
        party_role_id: el.querySelector('#v-client').value,
        kind: el.querySelector('#v-kind').value, goal: el.querySelector('#v-goal').value,
        participants: el.querySelector('#v-parts').value,
        result: el.querySelector('#v-result').value,
        findings: { relato: el.querySelector('#v-notes').value },
        next_action: el.querySelector('#v-next').value,
        next_action_due: el.querySelector('#v-due').value || null,
        location: loc || {},
        location_unavailable_reason: loc ? null : 'Localização não capturada (opcional)',
        scheduled_at: window.ITL.nowLocalIso(),
        local_uuid: window.ITL.uuid(),
      });
      const save = async (offlineMode) => {
        const body = collect();
        if (!body.findings.relato.trim()) { toast('Descreva o que aconteceu na visita.', 'warn'); return; }
        try {
          if (offlineMode || !isOnline()) {
            await enqueue('visit', 'create', body);
            close(); toast('Visita guardada no aparelho.', 'ok'); navigate('sync'); return;
          }
          await api('/visits', { method: 'POST', body });
          close(); toast('Visita registrada com follow-up.', 'ok'); navigate('visits', {}, true);
        } catch (e) {
          if (e.code === 'OFFLINE') {
            await enqueue('visit', 'create', body);
            close(); toast('Sem conexão: visita na fila.', 'warn'); navigate('sync');
          } else toast(e.message, 'bad');
        }
      };
      el.querySelector('#v-save').onclick = () => save(false);
      const off = el.querySelector('#v-save-off');
      if (off) off.onclick = () => save(true);
    }
  });
}

/* =============================================================== PIPELINE */
registerScreen('opportunities', async () => {
  const r = await api('/opportunities?' + companyQ());
  const stages = ['PROSPECT', 'QUALIFICATION', 'PROPOSAL', 'NEGOTIATION', 'WON'];
  const labels = { PROSPECT: 'Prospecção', QUALIFICATION: 'Qualificação', PROPOSAL: 'Proposta',
                   NEGOTIATION: 'Negociação', WON: 'Ganho', LOST: 'Perdido' };
  return `<div class="ph"><div><h1>Pipeline</h1>
      <p>${int(r.items.length)} oportunidade(s) · ponderado ${money(r.weighted_open, { zero: true })}</p></div>
    <div class="act">${hasAny(['opportunity.write']) ?
      '<button class="btn" id="new-opp">＋ Oportunidade</button>' : ''}</div></div>
  <div class="alert neutral mb16"><span class="ai">i</span><div>
    Ponderado é <b>estimativa</b> por probabilidade do estágio — nunca receita realizada.</div></div>
  <div class="tw" style="padding-bottom:8px">
    <div style="display:flex;gap:10px;min-width:min-content">
    ${stages.map(st => {
      const items = (r.board[st] || []);
      const sum = items.reduce((a, x) => a + Number(x.amount || 0), 0);
      return `<div class="card" style="min-width:216px;max-width:216px;flex:0 0 auto">
        <div class="card-h" style="padding:11px 13px"><h3 style="font-size:12.5px">${labels[st]}</h3>
          <div class="right"><span class="chip neutral">${items.length}</span></div></div>
        <div class="small muted" style="padding:0 13px 8px">${sum ? money(sum, { zero: true }) : '—'}</div>
        <div style="padding:0 8px 8px">${items.length ? items.map(o => `<div class="card" style="box-shadow:none;
          padding:10px;margin-bottom:6px;border-color:var(--line-2)">
          <b style="font-size:12.5px;display:block">${esc(o.trade_name || o.legal_name || o.title || '—')}</b>
          <div class="small muted">${o.estimated_kg ? tons(o.estimated_kg, 0) : money(o.amount, { zero: true })}</div>
          <div class="small muted">${o.expected_close ? dateBR(o.expected_close) : ''}</div>
        </div>`).join('') : '<div class="small muted" style="padding:8px">vazio</div>'}</div>
      </div>`;
    }).join('')}
    </div>
  </div>`;
});
registerScreen('__after_opportunities', (view) => {
  const b = view.querySelector('#new-opp');
  if (b) b.onclick = () => toast('Cadastro de oportunidade rápida: use a visita para originar.', 'warn');
});

/* ============================================================ SINCRONIZAÇÃO */
registerScreen('sync', async () => {
  const items = await qAll();
  const byStatus = {};
  items.forEach(i => { byStatus[i.status] = (byStatus[i.status] || 0) + 1; });
  const label = { local: 'Aguardando envio', ACCEPTED: 'Aceito', DUPLICATE: 'Duplicado (ignorado)',
                  CONFLICT: 'Conflito', BLOCKED: 'Bloqueado', PENDING: 'Aguardando dependência',
                  FAILED: 'Falhou' };
  return `<div class="ph"><div><h1>Sincronização</h1>
      <p>${isOnline() ? 'Conectado' : 'Sem conexão'} · ${items.length} item(ns) na fila</p></div>
    <div class="act"><button class="btn" id="sync-now" ${!isOnline() || !items.length ? 'disabled' : ''}>
      Sincronizar agora</button></div></div>
  <div class="kpis">
    <div class="kpi"><div class="lbl">Na fila</div><div class="val">${items.length}</div>
      <div class="sub">guardados no aparelho</div></div>
    ${Object.keys(byStatus).map(k => `<div class="kpi"><div class="lbl">${label[k] || k}</div>
      <div class="val">${byStatus[k]}</div></div>`).join('')}
  </div>
  <div class="card">${items.length ? items.map(i => `<div class="lrow">
    <div class="main"><b>${resourceLabel(i.resource)} · ${relTime(i.at)}</b>
      <small>${esc(summaryOf(i))} ${i.reason ? ' — ' + esc(i.reason) : ''}</small></div>
    <div class="act">
      <span class="chip ${i.status === 'CONFLICT' ? 'bad' : i.status === 'local' ? 'warn' : 'neutral'}">
        ${label[i.status] || i.status}</span>
      <button class="btn xs sec" data-drop="${esc(i.uuid)}">Descartar</button>
    </div></div>`).join('') :
    '<div class="empty"><b>Tudo sincronizado</b>Nada pendente no aparelho.</div>'}</div>
  <div class="g2 eq mt16">
    <div class="card"><div class="card-h"><h3>Como funciona offline</h3></div>
      <div style="padding:14px 18px" class="small">
        <p class="mb8">Você pode abrir a carteira salva, registrar visitas, tirar fotos e montar
          rascunhos de pedido sem sinal.</p>
        <p class="mb8"><b>Não</b> aprovamos venda, não consultamos crédito nem inventamos frete
          ou tributo offline.</p>
        <p>Os dados são guardados no aparelho com identificador único: reenviar não duplica.</p>
      </div></div>
    <div class="card"><div class="card-h"><h3>Validade do acesso offline</h3></div>
      <div style="padding:14px 18px">
        <div class="sline"><span>Sessão offline até</span><b>${dateTimeBR(S.offlineUntil)}</b></div>
        <div class="sline"><span>Aparelho</span><b class="small">${esc(window.ITL.deviceId().slice(0, 8))}</b></div>
        <button class="btn sec sm mt12" id="change-pass">Trocar senha</button>
      </div></div>
  </div>`;
});
function resourceLabel(r) {
  return { visit: 'Visita', order: 'Pedido', party: 'Cadastro', opportunity: 'Oportunidade' }[r] || r;
}
function summaryOf(i) {
  const p = i.payload || {};
  if (i.resource === 'visit') return p.goal || 'visita';
  if (i.resource === 'order') return (p.items || []).length + ' item(ns) · ' + p.modality;
  if (i.resource === 'party') return p.legal_name || '';
  return '';
}
registerScreen('__after_sync', (view) => {
  const b = view.querySelector('#sync-now');
  if (b) b.onclick = async () => {
    b.disabled = true; b.innerHTML = '<span class="spin"></span> Sincronizando…';
    const r = await syncNow();
    navigate('sync', {}, true);
  };
  view.querySelectorAll('[data-drop]').forEach(x => x.onclick = async () => {
    const ok = await confirmDialog('Descartar item', 'Este registro será removido do aparelho sem enviar.',
      'Descartar', { danger: true });
    if (!ok) return;
    await qDel(x.dataset.drop); await refreshQueue(); navigate('sync', {}, true);
  });
  const cp = view.querySelector('#change-pass');
  if (cp) cp.onclick = () => window.ITL.changePassword();
});

/* ======================================================= BALANÇO INTEGRADO */
registerScreen('integrated', async () => {
  const d = await api('/dashboard/integrated?' + companyQ());
  const k = d.kpis;
  return `<div class="ph"><div><h1>Balanço integrado</h1>
      <p>Originação × demanda · ${esc(d.period)}</p></div></div>
  <div class="kpis">
    ${kpi2('Demanda aprovada', num(k.demand_t, 0) + ' t', 'fertilizante, Industrial')}
    ${kpi2('Resíduo aceito', num(k.supply_t, 0) + ' t', 'Serviços, no mês')}
    ${kpi2('Cobertura', d.conversion.coverage === null ? 'n/d' : pct(d.conversion.coverage, 0),
      d.conversion.configured ? 'coeficientes cadastrados' : 'conversão não configurada')}
  </div>
  <div class="card mb16"><div class="card-h"><h3>Duas curvas, sem equivalência automática</h3>
    <p class="small muted">Toneladas por mês</p></div>
    <div style="padding:14px 18px 18px">
      <div class="chart">${d.curves.map(c => {
        const max = Math.max(1, ...d.curves.map(x => Math.max(x.demand_t, x.supply_t)));
        return `<div class="bg">
          <div class="b" style="height:${(c.demand_t / max * 100).toFixed(1)}%" data-v="demanda ${num(c.demand_t,0)} t"></div>
          <div class="b t" style="height:${(c.supply_t / max * 100).toFixed(1)}%" data-v="resíduo ${num(c.supply_t,0)} t"></div>
        </div>`;
      }).join('')}</div>
      <div class="xlabels">${d.curves.map(c => `<span>${monthShort(c.month)}</span>`).join('')}</div>
      <div class="legend"><span><i></i>Demanda (fertilizante)</span><span><i class="t"></i>Oferta (resíduo aceito)</span></div>
    </div></div>
  <div class="alert ${d.conversion.configured ? 'info' : 'warn'}"><span class="ai">!</span><div>
    ${esc(d.conversion.message)}</div></div>
  <div class="card mt16"><div class="card-h"><h3>Decisões pendentes</h3></div>
    ${(d.pending_approvals || []).length ? d.pending_approvals.map(o => `<div class="lrow">
      <div class="main"><b>${esc(o.number)} · ${esc(o.legal_name)}</b>
        <small>${money(o.grand_total)} · ${esc(o.status)}</small></div>
      <button class="btn xs sec" data-open-order="${esc(o.id)}">Abrir</button></div>`).join('') :
      '<div class="empty"><b>Nada pendente</b>Nenhuma aprovação parada.</div>'}</div>`;
});
function monthShort(m) {
  const names = ['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'];
  return names[parseInt(String(m).slice(5, 7), 10) - 1] + '/' + String(m).slice(2, 4);
}
registerScreen('__after_integrated', (view) => {
  view.querySelectorAll('[data-open-order]').forEach(b => b.onclick = () =>
    window.ITL.openOrderModal(b.dataset.openOrder));
});

/* ============================================================= COMISSÕES */
registerScreen('commission', async () => {
  const r = await api('/commission/statement');
  const st = { ESTIMATED: ['neutral', 'Previsão'], ELIGIBLE: ['info', 'Elegível'],
               ACCRUED: ['ok', 'Apurada'], PAID: ['ok', 'Paga'], REVERSED: ['bad', 'Estornada'] };
  return `<div class="ph"><div><h1>Comissões</h1>
      <p>Previsão, elegível, apurada e paga são estados separados</p></div></div>
  <div class="kpis">${Object.keys(r.by_state).map(k => `<div class="kpi">
    <div class="lbl">${st[k] ? st[k][1] : k}</div><div class="val sm">${money(r.by_state[k])}</div></div>`).join('') ||
    '<div class="kpi"><div class="lbl">Sem lançamentos</div><div class="val sm">—</div></div>'}</div>
  <div class="card"><div class="tw"><table class="t"><thead><tr><th>Pedido</th><th>RC</th>
    <th class="r">Base</th><th class="r">%</th><th class="r">Valor</th><th>Estado</th><th>Criado</th></tr></thead>
    <tbody>${r.items.map(c => `<tr>
      <td><b>${esc(c.number)}</b></td><td class="small">${esc(c.rc)}</td>
      <td class="r">${money(c.base_amount)}</td><td class="r">${num(c.rate_pct, 2)}%</td>
      <td class="r strong">${money(c.amount)}</td>
      <td><span class="chip ${(st[c.state] || ['neutral'])[0]}">${(st[c.state] || ['', c.state])[1]}</span></td>
      <td class="small muted">${dateBR(c.created_at)}</td></tr>`).join('')}</tbody></table></div></div>
  <div class="alert neutral mt16"><span class="ai">i</span><div>${esc(r.note)}</div></div>`;
});

/* ============================================================== ADMIN */
registerScreen('admin', async () => {
  const tab = S.params.tab || 'pendencias';
  const tabs = [['pendencias', 'Pendências da ITL']];
  if (hasAny(['user.manage'])) tabs.push(['users', 'Usuários']);
  if (hasAny(['param.manage', 'price.write'])) tabs.push(['params', 'Parâmetros']);
  if (hasAny(['audit.read.all', 'audit.read.scope'])) tabs.push(['audit', 'Auditoria']);
  let inner = '';
  if (tab === 'pendencias') {
    const r = await api('/admin/pendencias');
    const stc = { PENDENTE: ['warn', 'Pendente'], OK: ['ok', 'Configurado'], PARCIAL: ['info', 'Parcial'] };
    inner = `<div class="alert info mb16"><span class="ai">i</span><div>
      Estas são as decisões que <b>só a ITL pode tomar</b>. Enquanto não forem fornecidas, o sistema
      opera com valores de demonstração e bloqueia o que é crítico.</div></div>
      <div class="card">${r.items.map(p => `<div class="lrow" style="align-items:flex-start">
        <div class="main"><b>${esc(p.tema)}</b>
          <small style="white-space:normal;line-height:1.45">${esc(p.decisao)}</small>
          <small class="muted" style="white-space:normal">Impacto: ${esc(p.impacto)}</small></div>
        <span class="chip ${(stc[p.status] || ['neutral'])[0]}">${(stc[p.status] || ['', p.status])[1]}</span>
      </div>`).join('')}</div>`;
  } else if (tab === 'users') {
    const r = await api('/admin/users');
    inner = `<div class="flex between mb12 wrap gap8">
        <span class="small muted">${int(r.items.length)} usuário(s)</span>
        <button class="btn sm" id="new-user">＋ Novo usuário</button></div>
      <div class="card"><div class="tw"><table class="t"><thead><tr><th>Usuário</th><th>Papéis</th>
        <th>MFA</th><th>Último acesso</th><th></th></tr></thead><tbody>
        ${r.items.map(u => `<tr><td><b>${esc(u.name)}</b><br><small class="muted">${esc(u.email)}</small></td>
          <td class="small">${u.roles.map(x => esc(roleLabel2(x))).join('<br>')}</td>
          <td>${u.mfa_required ? '<span class="chip ok">on</span>' : '<span class="chip neutral">off</span>'}</td>
          <td class="small muted">${u.last_login_at ? dateTimeBR(u.last_login_at) : 'nunca'}</td>
          <td class="r"><button class="btn xs sec" data-reset="${esc(u.id)}">Nova senha</button>
            <button class="btn xs ${u.active ? 'danger' : 'ghost'}" data-toggle="${esc(u.id)}"
              data-active="${u.active}">${u.active ? 'Desativar' : 'Ativar'}</button></td></tr>`).join('')}
      </tbody></table></div></div>
      <div class="alert neutral mt16"><span class="ai">i</span><div>
        MFA é exigido nos perfis críticos. Desativar um usuário revoga as sessões dele na hora,
        inclusive as offline.</div></div>
      <script id="roles-json" type="application/json">${JSON.stringify(r.roles)}</script>`;
  } else if (tab === 'params') {
    const [p, h] = await Promise.all([api('/admin/parametros'), api('/health-integrations').catch(() => null)]);
    inner = h ? `<div class="g2 eq mb16">
        <div class="card"><div class="card-h"><h3>Integrações</h3></div>
          <div style="padding:14px 18px">
            <div class="sline"><span>Rota / mapa</span><b>${esc(h.rota.provider)} · ${esc(h.rota.status)}</b></div>
            <div class="sline"><span>Fiscal</span><b>${h.fiscal.homologado ? 'homologado' :
              esc(h.fiscal.provider || '—') + ' (não homologado)'}</b></div>
            <div class="sline"><span>ERP</span><b>${esc(h.erp.status)}</b></div>
            <div class="alert warn mt12"><span class="ai">!</span><div>
              Sem provedor de rotas configurado, o frete fica pendente. Sem fiscal homologado,
              a liberação é bloqueada em produção.</div></div>
          </div></div>
        <div class="card"><div class="card-h"><h3>Parâmetros</h3></div>
          <div style="padding:14px 18px">${(p.items || []).map(x => `<div class="sline">
            <span class="small">${esc(x.key)}</span><b class="small">${esc(String(x.value).slice(0, 60))}</b>
          </div>`).join('') || '<div class="empty">Sem parâmetros</div>'}</div></div>
      </div>` : '';
  } else {
    const r = await api('/admin/audit');
    inner = `<div class="card"><div class="tw"><table class="t"><thead><tr><th>Quando</th>
      <th>Ator</th><th>Entidade</th><th>Ação</th><th>Motivo</th></tr></thead><tbody>
      ${r.items.map(a => `<tr><td class="small nowrap">${dateTimeBR(a.at)}</td>
        <td class="small">${esc(a.actor_email || 'sistema')}</td>
        <td class="small">${esc(a.entity)}${a.entity_id ? '<br><small class="muted">' + esc(a.entity_id.slice(0, 8)) + '</small>' : ''}</td>
        <td><span class="chip neutral">${esc(a.action)}</span></td>
        <td class="small muted">${esc(a.reason || '—')}</td></tr>`).join('')}
    </tbody></table></div></div>`;
  }
  return `<div class="ph"><div><h1>Administração</h1>
      <p>Parâmetros, usuários e trilha de auditoria</p></div></div>
    <div class="tabs">${tabs.map(([v, l]) => `<button class="${v === tab ? 'on' : ''}" data-tab="${v}">${l}</button>`).join('')}</div>
    ${inner}`;
});
function roleLabel2(c) {
  return { RC_INDUSTRIAL: 'RC Industrial', ORIGINADOR: 'Originador',
    COORD_INDUSTRIAL: 'Coord. Industrial', COORD_SERVICOS: 'Coord. Serviços',
    DIRETOR_INDUSTRIAL: 'Diretor Industrial', DIRETOR_SERVICOS: 'Diretor Serviços',
    ADMIN_VENDAS: 'Admin. de Vendas', CONTROLADORIA: 'Controladoria',
    OPERACAO_LOGISTICA: 'Operação', ADMIN_SISTEMA: 'Admin. sistema',
    DIRETORIA_GERAL: 'Diretoria geral' }[c] || c;
}
registerScreen('__after_admin', (view) => {
  view.querySelectorAll('[data-tab]').forEach(b => b.onclick = () =>
    navigate('admin', { tab: b.dataset.tab }, true));
  view.querySelectorAll('[data-toggle]').forEach(b => b.onclick = async () => {
    const active = b.dataset.active === '1' || b.dataset.active === 'true';
    const ok = await confirmDialog(active ? 'Desativar usuário' : 'Ativar usuário',
      active ? 'As sessões dele serão revogadas imediatamente, inclusive offline.' : 'O usuário volta a poder entrar.',
      active ? 'Desativar' : 'Ativar', { danger: active });
    if (!ok) return;
    try { await api(`/admin/users/${b.dataset.toggle}/status`, { method: 'POST', body: { active: !active } });
      toast('Feito.', 'ok'); navigate('admin', { tab: 'users' }, true); } catch (e) { toast(e.message, 'bad'); }
  });
  view.querySelectorAll('[data-reset]').forEach(b => b.onclick = async () => {
    try {
      const r = await api(`/admin/users/${b.dataset.reset}/reset`, { method: 'POST', body: {} });
      modal({ title: 'Senha temporária', body: `<div class="alert ok"><span class="ai">✓</span><div>
        Entregue esta senha ao usuário com segurança. Ele troca no primeiro acesso.</div></div>
        <div class="card pad mt12"><b style="font-size:18px;letter-spacing:.02em">${esc(r.temporary_password)}</b></div>`,
        footer: '<button class="btn" data-close>Entendi</button>' });
    } catch (e) { toast(e.message, 'bad'); }
  });
  const nu = view.querySelector('#new-user');
  if (nu) nu.onclick = () => newUserModal();
});
function newUserModal() {
  const rolesEl = document.getElementById('roles-json');
  const roles = rolesEl ? JSON.parse(rolesEl.textContent) : [];
  modal({
    title: 'Novo usuário',
    body: `<div class="fields">
      <div class="field full"><label>Nome</label><input id="nu-name"></div>
      <div class="field full"><label>E-mail</label><input id="nu-email" type="email" inputmode="email"></div>
      <div class="field full"><label>Papel na empresa</label>
        <select id="nu-role">${roles.map(r => `<option value="${esc(r.code)}">${esc(r.name)}</option>`).join('')}</select></div>
      <div class="field full"><label>Empresa</label><select id="nu-company">
        ${S.companies.map(c => `<option value="${esc(c.id)}">${esc(c.trade_name)}</option>`).join('')}</select></div>
      <div class="field full"><label class="switch"><input type="checkbox" id="nu-mfa" checked>
        Exigir verificação em dois fatores</label></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
      <button class="btn" id="nu-save">Criar usuário</button>`,
    onMount(el, close) {
      el.querySelector('#nu-save').onclick = async () => {
        try {
          const r = await api('/admin/users', { method: 'POST', body: {
            name: el.querySelector('#nu-name').value,
            email: el.querySelector('#nu-email').value,
            mfa: el.querySelector('#nu-mfa').checked,
            roles: [{ code: el.querySelector('#nu-role').value,
                      company_id: el.querySelector('#nu-company').value }] } });
          close();
          modal({ title: 'Usuário criado', body: `<div class="alert ok"><span class="ai">✓</span><div>
            Senha temporária — troca obrigatória no primeiro acesso.</div></div>
            <div class="card pad mt12"><b style="font-size:18px">${esc(r.temporary_password)}</b></div>`,
            footer: '<button class="btn" data-close>Entendi</button>' });
          navigate('admin', { tab: 'users' }, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

/* ================================================================= MAIS */
registerScreen('more', async () => {
  const groups = [];
  for (const g of window.ITL.NAV) {
    const items = g.items.filter(i => !i.perms.length || i.perms.some(p => S.perms.has(p)));
    if (items.length) groups.push({ g: g.group, items });
  }
  return `<div class="ph"><div><h1>Mais</h1><p>${esc(S.user.name)} · ${esc(S.company.trade_name)}</p></div></div>
  <div class="card mb16"><div style="padding:16px" class="flex gap12 aic">
    <div style="width:48px;height:48px;border-radius:50%;background:var(--green-l);color:var(--green-d);
      display:grid;place-items:center;font-weight:800">${esc(initials(S.user.name))}</div>
    <div><b>${esc(S.user.name)}</b><div class="small muted">${esc(S.user.email)}</div>
      <div class="small muted">${esc(S.scope === 'all' ? 'visão ampla' : S.scope === 'team' ? 'minha equipe' : 'minha carteira')}</div></div>
  </div></div>
  ${groups.map(g => `<div class="card mb12"><div class="card-h"><h3>${esc(g.g)}</h3></div>
    ${g.items.map(i => `<div class="lrow"><div class="main"><b>${esc(i.label)}</b></div>
      <button class="btn xs sec" data-go="${i.id}">Abrir</button></div>`).join('')}</div>`).join('')}
  <div class="flex gap8 wrap mt16">
    <button class="btn sec" data-act="logout">Sair</button>
    <button class="btn sec" id="chg-pass">Trocar senha</button>
  </div>
  <div class="alert neutral mt16"><span class="ai">i</span><div>
    ${S.ambiente === 'DEMO' ? 'Ambiente de <b>demonstração</b>: dados sintéticos. Nenhuma venda real.' :
      'Ambiente de produção.'}</div></div>`;
});
registerScreen('__after_more', (view) => {
  view.querySelectorAll('[data-go]').forEach(b => b.onclick = () => navigate(b.dataset.go));
  const cp = view.querySelector('#chg-pass');
  if (cp) cp.onclick = () => window.ITL.changePassword();
});
function initials(n) { return window.ITL.initials(n); }
})();
