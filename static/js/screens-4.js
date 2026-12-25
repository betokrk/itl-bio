/* ITL Bio — Negociações de destinação (Bio Serviços).
   A etapa entre o potencial do curtume e o contrato: aqui fica registrado o que
   foi conversado (volume, preço, frete, validade) e em que ponto a conversa está.
   Só negociação ACEITA gera contrato — e o contrato ainda passa por aprovação. */
(function () {
'use strict';
const { api, esc, count, money, tons, dateBR, modal, toast, navigate, hasAny,
        serviceCompany, parseNum, registerScreen } = window.ITL;

const FILTROS = [
  { id: 'TODAS', rotulo: 'Todas' },
  { id: 'ABERTAS', rotulo: 'Em aberto' },
  { id: 'ACEITAS', rotulo: 'Aceitas' },
  { id: 'FECHADAS', rotulo: 'Fechadas' },
];
const SITUACAO = {
  DRAFT: ['warn', 'Rascunho'], SUBMITTED: ['info', 'Enviada'],
  APPROVED: ['ok', 'Aceita'], RETURNED: ['warn', 'Devolvida'],
  REJECTED: ['bad', 'Recusada'], ACTIVE: ['ok', 'Virou contrato'],
  EXPIRED: ['mute', 'Vencida'], CANCELED: ['mute', 'Cancelada'],
};
const CONDICAO = {
  GENERATOR_PAYS: 'Gerador paga', ITL_PAYS: 'ITL paga', NO_CHARGE: 'Sem cobrança',
};
const ABERTA = ['DRAFT', 'SUBMITTED', 'RETURNED'];
const NEG = { filtro: 'TODAS', items: [] };

function hojeLocal() {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Sao_Paulo',
    year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
}

function filtrados() {
  if (NEG.filtro === 'ABERTAS') return NEG.items.filter(x => ABERTA.includes(x.status) || x.status === 'APPROVED');
  if (NEG.filtro === 'ACEITAS') return NEG.items.filter(x => x.status === 'APPROVED');
  if (NEG.filtro === 'FECHADAS') return NEG.items.filter(x => ['ACTIVE', 'REJECTED', 'EXPIRED', 'CANCELED'].includes(x.status));
  return NEG.items;
}

function linhaTabela(x) {
  const [cls, rotulo] = SITUACAO[x.status] || ['mute', x.status];
  const bloqueado = x.qualification_status === 'BLOQUEADO'
    ? ' <span class="chip bad">bloqueado</span>' : '';
  const vencida = (x.valid_until && x.valid_until < hojeLocal()
    && !['ACTIVE', 'REJECTED', 'CANCELED'].includes(x.status))
    ? ' <span class="chip warn">vencida</span>' : '';
  const contrato = x.contract_number
    ? '<div class="small muted">' + esc(x.contract_number) + '</div>' : '';
  return '<tr>'
    + '<td><b>' + esc(x.legal_name) + '</b>' + bloqueado + vencida
    + '<div class="small muted">' + esc(x.owner_name || '') + '</div></td>'
    + '<td>' + esc(x.tipo || '—') + '</td>'
    + '<td class="num">' + tons(x.predicted_kg_month) + '</td>'
    + '<td>' + esc(CONDICAO[x.pricing_direction] || '—') + '</td>'
    + '<td class="num">' + (x.price_per_ton ? money(x.price_per_ton, { zero: true }) : '—') + '</td>'
    + '<td>' + (x.valid_until ? dateBR(x.valid_until) : '—') + '</td>'
    + '<td><span class="chip ' + cls + '">' + rotulo + '</span>' + contrato + '</td>'
    + '<td class="right"><button class="btn xs sec" data-neg="' + esc(x.id) + '">Abrir</button></td>'
    + '</tr>';
}

registerScreen('negotiations', async () => {
  const r = await api('/destination-proposals?company_id=' + serviceCompany());
  NEG.items = r.items || [];
  const aberto = NEG.items.filter(x => ABERTA.includes(x.status));
  const aceitas = NEG.items.filter(x => x.status === 'APPROVED');
  const emRisco = aberto.filter(x => x.qualification_status === 'BLOQUEADO'
    || (x.valid_until && x.valid_until < hojeLocal()));
  const lista = filtrados();
  const previsto = aberto.reduce((s, x) => s + Number(x.predicted_kg_month || 0), 0);
  const doPotencial = NEG.items.reduce((s, x) => s + Number(x.potential_kg_month || 0), 0);

  const aviso = emRisco.length
    ? '<div class="alert warn mb12"><span class="ai">!</span><div><b>'
      + count(emRisco.length) + ' negociação(ões) precisa(m) de atenção.</b>'
      + (emRisco.some(x => x.qualification_status === 'BLOQUEADO')
         ? ' Há unidade bloqueada tecnicamente — nenhum lote sai sem liberação do responsável técnico.' : '')
      + (emRisco.some(x => x.valid_until && x.valid_until < hojeLocal())
         ? ' Há proposta com validade vencida.' : '')
      + '</div></div>'
    : '';

  const tabela = lista.length
    ? '<div class="card"><div class="tw"><table><thead><tr>'
      + '<th>Curtume</th><th>Tipo</th><th>Volume previsto</th><th>Condição</th>'
      + '<th>Preço/t</th><th>Validade</th><th>Situação</th><th></th>'
      + '</tr></thead><tbody>' + lista.map(linhaTabela).join('') + '</tbody></table></div></div>'
    : '<div class="empty"><b>Nenhuma negociação'
      + (NEG.filtro !== 'TODAS' ? ' neste filtro' : '') + '</b>'
      + 'Negociação nasce do potencial de um curtume: registre o que foi conversado '
      + 'e leve para contrato só o que foi aceito.'
      + (hasAny(['destination_proposal.write'])
         ? '<div class="mt12"><button class="btn" data-newnova="1">＋ Nova negociação</button></div>'
         : '')
      + '</div>';

  const tabs = FILTROS.map(f => '<button class="tab' + (NEG.filtro === f.id ? ' on' : '')
    + '" data-negfiltro="' + f.id + '">' + f.rotulo + '</button>').join('');

  return '<div class="ph"><div><h1>Negociações</h1>'
    + '<p>' + count(NEG.items.length) + ' negociação(ões) de destinação · '
    + count(aberto.length) + ' em aberto</p></div>'
    + '<div class="act">' + (hasAny(['destination_proposal.write'])
      ? '<button class="btn" id="neg-new">＋ Nova negociação</button>' : '') + '</div></div>'
    + '<div class="kpis">'
    + "<div class=\"card kpi\"><span>Em aberto</span><b>" + count(aberto.length) + '</b>'
    + '<small>rascunho, enviada ou devolvida</small></div>'
    + "<div class=\"card kpi\"><span>Aceitas sem contrato</span><b>" + count(aceitas.length) + '</b>'
    + '<small>prontas para virar contrato</small></div>'
    + '<div class="card kpi' + (emRisco.length ? ' warn' : '') + '"><span>Em risco</span><b>'
    + count(emRisco.length) + '</b><small>bloqueada ou validade vencida</small></div>'
    + "<div class=\"card kpi\"><span>Potencial em negociação</span><b>" + tons(previsto) + '</b>'
    + '<small>de ' + tons(doPotencial) + ' na carteira de curtumes</small></div>'
    + '</div>'
    + aviso
    + '<div class="tabs mb12">' + tabs + '</div>'
    + tabela;
});

registerScreen('__after_negotiations', (view) => {
  const nb = view.querySelector('#neg-new');
  if (nb) nb.onclick = () => modalNegociacao();
  const nv = view.querySelector('[data-newnova]');
  if (nv) nv.onclick = () => modalNegociacao();
  view.querySelectorAll('[data-negfiltro]').forEach(b => {
    b.onclick = () => { NEG.filtro = b.dataset.negfiltro; navigate('negotiations', {}, true); };
  });
  view.querySelectorAll('[data-neg]').forEach(b => {
    b.onclick = () => modalDetalhe(b.dataset.neg);
  });
});

async function modalNegociacao() {
  const op = await api('/services/opcoes?company_id=' + serviceCompany());
  const cts = await api('/service-contracts?company_id=' + serviceCompany());
  const comAtivo = new Set((cts.items || []).filter(c => c.status === 'ACTIVE')
    .map(c => c.generator_profile_id));
  // cada curtume tem UNIDADE + TIPO; a chave de conflito é a dupla, não o curtume
  const livres = (op.generator_profiles || []).filter(g => !comAtivo.has(g.id));
  if (!livres.length) {
    toast('Todos os curtumes já têm contrato ativo — não há o que negociar.', 'warn');
    return;
  }
  const opcoesHtml = livres.map(g => '<option value="' + esc(g.id) + '">'
    + esc(g.legal_name) + ' — ' + esc(g.qualification_status) + ' · '
    + tons(g.potential_kg_month) + '/mês</option>').join('');

  modal({
    title: 'Nova negociação de destinação',
    wide: true,
    body: '<div class="alert info mb12"><span class="ai">i</span><div>'
      + 'Isto registra uma <b>conversa</b>, não um compromisso. Só quando ela for aceita '
      + 'é que gera contrato — e o contrato ainda passa por aprovação.</div></div>'
      + '<div class="fields">'
      + '<div class="field full"><label>Curtume <span class="req">*</span></label>'
      + '<select id="ng-prof">' + opcoesHtml + '</select></div>'
      + '<div class="field"><label>Volume previsto (t/mês) <span class="req">*</span></label>'
      + '<input id="ng-kg" inputmode="decimal" placeholder="80"></div>'
      + '<div class="field"><label>Quem paga a destinação <span class="req">*</span></label>'
      + '<select id="ng-dir"><option value="">Escolha…</option>'
      + '<option value="GENERATOR_PAYS">Gerador paga</option>'
      + '<option value="ITL_PAYS">ITL paga pelo resíduo</option>'
      + '<option value="NO_CHARGE">Sem cobrança</option></select></div>'
      + '<div class="field"><label>Preço por tonelada (R$)</label>'
      + '<input id="ng-price" inputmode="decimal" placeholder="180"></div>'
      + '<div class="field"><label>Frete</label><select id="ng-freight">'
      + '<option value="CIF">CIF — ITL transporta</option>'
      + '<option value="FOB">FOB — gerador entrega</option>'
      + '<option value="A_DEFINIR">A definir</option></select></div>'
      + '<div class="field"><label>Validade da proposta</label>'
      + '<input id="ng-valid" type="date"></div>'
      + '<div class="field full"><label>O que foi combinado</label>'
      + '<textarea id="ng-terms" placeholder="Ex.: coleta semanal, gerador paga R$ 180/t, '
      + 'limite 30 t por viagem"></textarea></div></div>',
    footer: '<button class="btn sec" data-close>Cancelar</button>'
      + '<button class="btn sec" id="ng-draft">Salvar rascunho</button>'
      + '<button class="btn" id="ng-send">Salvar e enviar</button>',
    onMount(el, close) {
      const criar = async (enviar) => {
        const kg = parseNum(el.querySelector('#ng-kg').value);
        const dir = el.querySelector('#ng-dir').value;
        if (!kg) { toast('Informe o volume previsto.', 'warn'); return; }
        if (!dir) { toast('Diga quem paga a destinação.', 'warn'); return; }
        try {
          const r = await api('/destination-proposals', { method: 'POST', body: {
            generator_profile_id: el.querySelector('#ng-prof').value,
            predicted_kg_month: Math.round(kg * 1000),
            pricing_direction: dir,
            price_per_ton: parseNum(el.querySelector('#ng-price').value),
            freight_policy: el.querySelector('#ng-freight').value,
            valid_until: el.querySelector('#ng-valid').value || null,
            terms: { combinado: el.querySelector('#ng-terms').value },
            company_id: serviceCompany(),
          } });
          if (enviar) {
            await api('/destination-proposals/' + r.id + '/status',
              { method: 'POST', body: { status: 'SUBMITTED' } });
          }
          window.ITL.invalidate();
          close();
          toast(enviar ? 'Negociação enviada.' : 'Negociação salva como rascunho.', 'ok');
          navigate('negotiations', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      el.querySelector('#ng-draft').onclick = () => criar(false);
      el.querySelector('#ng-send').onclick = () => criar(true);
    },
  });
}

async function modalDetalhe(id) {
  const r = await api('/destination-proposals?company_id=' + serviceCompany());
  const x = (r.items || []).find(i => i.id === id);
  if (!x) { toast('Negociação não encontrada.', 'bad'); return; }
  let termos = {};
  try { termos = JSON.parse(x.terms_json || '{}'); } catch (e) { termos = {}; }
  const podeDecidir = ['SUBMITTED', 'RETURNED'].includes(x.status)
    && hasAny(['destination_proposal.write']);
  const podeConverter = x.status === 'APPROVED' && hasAny(['contract.propose']);

  let corpo = '<div class="kv mb12">'
    + '<div><span class="small muted">Volume previsto</span><b>' + tons(x.predicted_kg_month) + '</b></div>'
    + '<div><span class="small muted">Condição</span><b>'
    + esc(CONDICAO[x.pricing_direction] || '—') + '</b></div>'
    + '<div><span class="small muted">Preço por tonelada</span><b>'
    + (x.price_per_ton ? money(x.price_per_ton) : '—') + '</b></div>'
    + '<div><span class="small muted">Frete</span><b>' + esc(x.freight_policy || '—') + '</b></div>'
    + '<div><span class="small muted">Validade</span><b>'
    + (x.valid_until ? dateBR(x.valid_until) : '—') + '</b></div>'
    + '<div><span class="small muted">Situação</span><b>'
    + esc((SITUACAO[x.status] || ['', x.status])[1]) + '</b></div>'
    + '</div>';
  if (termos.combinado) {
    corpo += '<div class="card mb12" style="padding:12px"><b class="small muted">O que foi combinado</b>'
      + '<div class="mt8">' + esc(termos.combinado) + '</div></div>';
  }
  if (termos.motivo_recusa) {
    corpo += '<div class="alert bad mb12"><span class="ai">×</span><div><b>Recusada:</b> '
      + esc(termos.motivo_recusa) + '</div></div>';
  }
  if (x.qualification_status === 'BLOQUEADO') {
    corpo += '<div class="alert bad mb12"><span class="ai">×</span><div>Unidade <b>bloqueada '
      + 'tecnicamente</b>. Nenhum lote pode ser encaminhado sem liberação do responsável '
      + 'técnico da ITL.</div></div>';
  }
  if (x.contrato_gerado) {
    corpo += '<div class="alert ok mb12"><span class="ai">✓</span><div>Esta negociação gerou o '
      + 'contrato <b>' + esc(x.contrato_gerado) + '</b>.</div></div>';
  }
  corpo += '<div class="small muted">Linha do tempo: rascunho → enviada → aceita → contrato. '
    + 'Cada passo fica na auditoria com autor e data.</div>';

  modal({
    title: 'Negociação · ' + x.legal_name,
    wide: true,
    body: corpo,
    footer: '<button class="btn sec" data-close>Fechar</button>'
      + (podeDecidir ? '<button class="btn danger" id="ng-reject">Recusar</button>' : '')
      + (podeDecidir ? '<button class="btn" id="ng-accept">Marcar como aceita</button>' : '')
      + (podeConverter ? '<button class="btn" id="ng-convert">Gerar contrato</button>' : ''),
    onMount(el, close) {
      const acc = el.querySelector('#ng-accept');
      if (acc) acc.onclick = async () => {
        try {
          await api('/destination-proposals/' + id + '/status',
            { method: 'POST', body: { status: 'APPROVED' } });
          window.ITL.invalidate(); close();
          toast('Negociação aceita. Agora pode gerar o contrato.', 'ok');
          navigate('negotiations', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      const conv = el.querySelector('#ng-convert');
      if (conv) conv.onclick = async () => {
        try {
          const res = await api('/destination-proposals/' + id + '/convert',
            { method: 'POST', body: {} });
          window.ITL.invalidate(); close();
          toast('Contrato ' + res.number + ' criado em rascunho.', 'ok');
          navigate('services', {}, true);
        } catch (e) { toast(e.message, 'bad'); }
      };
      const rej = el.querySelector('#ng-reject');
      if (rej) rej.onclick = () => {
        const motivo = prompt('Motivo da recusa (obrigatório):');
        if (!motivo || !motivo.trim()) { toast('O motivo é obrigatório.', 'warn'); return; }
        api('/destination-proposals/' + id + '/status',
          { method: 'POST', body: { status: 'REJECTED', reason: motivo } })
          .then(() => {
            window.ITL.invalidate(); close();
            toast('Negociação recusada.', 'ok');
            navigate('negotiations', {}, true);
          })
          .catch(e => toast(e.message, 'bad'));
      };
    },
  });
}
})();
