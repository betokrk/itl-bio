/* ITL Bio — núcleo do cliente.
   Sem framework para carregar rápido no campo (2G/3G). Estado, roteamento,
   HTTP com revalidação de sessão, IndexedDB (não localStorage) e fila offline. */
(function (global) {
'use strict';

const API = '/api/v1';
const STORE = 'itl-db';
const S = {
  token: null, user: null, companies: [], company: null, perms: new Set(),
  scope: 'own', online: navigator.onLine !== false, route: 'home', params: {},
  cache: new Map(), pending: 0, syncing: false, offlineUntil: null,
  ambiente: 'DEMO', notifications: [], boot: null,
};

/* ------------------------------------------------------------- utilidades */
const fmtBR = new Intl.NumberFormat('pt-BR');
const moneyFmt = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
const money0 = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 0 });

function money(v, opts) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return '—';
  return (opts && opts.zero) ? money0.format(n) : moneyFmt.format(n);
}
function num(v, d) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return '—';
  return n.toLocaleString('pt-BR', { minimumFractionDigits: d === undefined ? 1 : d,
                                     maximumFractionDigits: d === undefined ? 1 : d });
}
/* contagem: 7, nunca "R$ 7,00" — confundir os dois deixava a tela com cara de vazia */
function count(v) {
  if (v === null || v === undefined) return '—';
  return Number(v).toLocaleString('pt-BR');
}
function int(v) { return count(v); }
function tons(kg, d) { return num(Number(kg||0) / 1000, d === undefined ? 1 : d) + ' t'; }
function pct(v, d) { return v === null || v === undefined ? '—' : num(v, d === undefined ? 1 : d) + '%'; }
/* Datas de negócio vêm como 'YYYY-MM-DD' (ou ISO com hora). Lemos os campos
   direto da string: new Date() converteria para o fuso do aparelho e poderia
   mostrar o dia anterior. */
function dateBR(iso) {
  if (!iso) return '—';
  const s = String(iso).trim();
  let y, m, d;
  const mIso = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (mIso) { y = mIso[1]; m = mIso[2]; d = mIso[3]; }
  else {
    const dt = new Date(s);
    if (isNaN(dt)) return '—';
    const br = dt.toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo' });
    return br;
  }
  return `${d}/${m}/${y}`;
}
function nowLocalIso() {
  /* data/hora "de parede" em Brasília, para enviar ao servidor sem ambiguidade */
  const d = new Date();
  const p = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Sao_Paulo',
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).formatToParts(d);
  const g = k => p.find(x => x.type === k).value;
  return `${g('year')}-${g('month')}-${g('day')}T${g('hour')}:${g('minute')}:${g('second')}-03:00`;
}
function dateTimeBR(iso) {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit',
      year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'America/Sao_Paulo' });
  } catch (e) { return dateBR(iso); }
}
function relTime(iso) {
  if (!iso) return '';
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return 'agora';
  if (diff < 3600) return Math.floor(diff / 60) + ' min';
  if (diff < 86400) return Math.floor(diff / 3600) + ' h';
  if (diff < 604800) return Math.floor(diff / 86400) + ' d';
  return dateBR(iso);
}
function esc(s) {
  if (s === null || s === undefined) return '';
  return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;',
                                              '"': '&quot;', "'": '&#39;' }[c]));
}
/* Número digitado no padrão brasileiro: "1.234,56" e "1234.56" valem igual. */
function parseNum(v) {
  if (v === null || v === undefined) return null;
  const s = String(v).trim().replace(/\s/g, '').replace(/\./g, '').replace(',', '.');
  if (!s) return null;
  const n = Number(s);
  return isFinite(n) ? n : null;
}
function fmtInput(v) {
  const n = parseNum(v);
  if (n === null) return '';
  return n.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/* Telas que operam SEMPRE na empresa de Serviços. Nelas o cabeçalho mostra
   Serviços, mesmo com a Industrial em foco — senão o diretor lê "Industrial"
   numa tela de originação e conclui que os números estão errados ou zerados. */
const TELAS_DE_SERVICO = ['services', 'tanners', 'collections', 'negotiations'];

/* A empresa de SERVIÇOS é fixa: as telas de originação não seguem a empresa em
   foco, senão um diretor com a Industrial selecionada via "0 curtumes". */
function serviceCompany() {
  const s = S.companies.find(c => c.business_type === 'SERVICE');
  return s ? s.id : (S.company ? S.company.id : null);
}

function initials(n) {
  const parts = String(n || '?').replace(/[()\[\].,-]/g, ' ').trim().split(/\s+/)
    .filter(x => /[A-Za-zÀ-ÿ]/.test(x));
  const two = parts.length > 1 ? [parts[0], parts[parts.length - 1]] : parts.slice(0, 1);
  return (two.map(x => x[0] || '').join('') || 'IT').toUpperCase();
}
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
    const r = Math.random() * 16 | 0;
    return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
  });
}
function debounce(fn, ms) {
  let t; return function (...a) { clearTimeout(t); t = setTimeout(() => fn.apply(this, a), ms); };
}

/* -------------------------------------------------------------- IndexedDB */
function idb() {
  return new Promise((res, rej) => {
    const r = indexedDB.open(STORE, 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains('kv')) db.createObjectStore('kv');
      if (!db.objectStoreNames.contains('queue')) db.createObjectStore('queue', { keyPath: 'uuid' });
      if (!db.objectStoreNames.contains('blobs')) db.createObjectStore('blobs', { keyPath: 'id' });
    };
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}
async function kvGet(k) {
  try {
    const db = await idb();
    return await new Promise((res, rej) => {
      const t = db.transaction('kv', 'readonly').objectStore('kv').get(k);
      t.onsuccess = () => res(t.result); t.onerror = () => rej(t.error);
    });
  } catch (e) { return undefined; }
}
async function kvSet(k, v) {
  try {
    const db = await idb();
    return await new Promise((res, rej) => {
      const t = db.transaction('kv', 'readwrite').objectStore('kv').put(v, k);
      t.onsuccess = () => res(true); t.onerror = () => rej(t.error);
    });
  } catch (e) { return false; }
}
async function qAll() {
  try {
    const db = await idb();
    return await new Promise((res, rej) => {
      const t = db.transaction('queue', 'readonly').objectStore('queue').getAll();
      t.onsuccess = () => res(t.result || []); t.onerror = () => rej(t.error);
    });
  } catch (e) { return []; }
}
async function qPut(item) {
  const db = await idb();
  return new Promise((res, rej) => {
    const t = db.transaction('queue', 'readwrite').objectStore('queue').put(item);
    t.onsuccess = () => res(true); t.onerror = () => rej(t.error);
  });
}
async function qDel(u) {
  const db = await idb();
  return new Promise((res, rej) => {
    const t = db.transaction('queue', 'readwrite').objectStore('queue').delete(u);
    t.onsuccess = () => res(true); t.onerror = () => rej(t.error);
  });
}

/* ------------------------------------------------------------------- HTTP */
async function api(path, opts) {
  opts = opts || {};
  const url = API + path;
  const headers = { 'Content-Type': 'application/json' };
  if (S.token) headers.Authorization = 'Bearer ' + S.token;
  const init = { method: opts.method || 'GET', headers, credentials: 'same-origin' };
  if (opts.body !== undefined) init.body = JSON.stringify(opts.body);
  let r;
  try {
    r = await fetch(url, init);
  } catch (e) {
    const err = new Error('Sem conexão. O que você preencheu não se perde.');
    err.code = 'OFFLINE';
    throw err;
  }
  let data = null;
  const ct = r.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    data = await r.json().catch(() => null);
  }
  if (r.status === 401) {
    S.token = null;
    kvSet('token', null);
    renderLogin('Sua sessão expirou. Entre novamente para continuar.');
    const err = new Error((data && data.error && data.error.message) || 'Sessão expirada.');
    err.code = 'NAO_AUTENTICADO';
    throw err;
  }
  if (!r.ok) {
    const e = (data && data.error) || {};
    const err = new Error(e.message || ('Erro ' + r.status));
    err.code = e.code || 'ERRO';
    err.details = e.details;
    err.status = r.status;
    err.mfa = e.mfa_required;
    throw err;
  }
  return data;
}
async function apiBlob(path, body) {
  const headers = { 'Content-Type': 'application/json' };
  if (S.token) headers.Authorization = 'Bearer ' + S.token;
  const r = await fetch(API + path, { method: 'POST', headers, body: JSON.stringify(body || {}) });
  if (!r.ok) {
    let d = null; try { d = await r.json(); } catch (e) {}
    throw new Error((d && d.error && d.error.message) || 'Falha ao gerar o documento.');
  }
  return r.blob();
}
const cacheGet = (k) => S.cache.get(k);
async function cached(path, key, ttlMs) {
  const hit = S.cache.get(key || path);
  if (hit && Date.now() - hit.t < (ttlMs || 30000)) return hit.v;
  const v = await api(path);
  S.cache.set(key || path, { t: Date.now(), v });
  return v;
}
function invalidate(prefix) {
  if (!prefix) { S.cache.clear(); return; }
  for (const k of Array.from(S.cache.keys())) if (k.indexOf(prefix) === 0) S.cache.delete(k);
}

/* ----------------------------------------------------------------- toasts */
function toast(msg, kind) {
  const box = document.getElementById('toasts');
  if (!box) return;
  const el = document.createElement('div');
  el.className = 'toast ' + (kind || '');
  el.innerHTML = '<span class="tx">' + esc(msg) + '</span>';
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s';
                     setTimeout(() => el.remove(), 320); }, kind === 'bad' ? 6000 : 3800);
}

/* ----------------------------------------------------------------- modais */
let modalStack = [];
function modal(opts) {
  const ov = document.createElement('div');
  ov.className = 'ov';
  const wide = opts.wide ? ' wide' : '';
  ov.innerHTML = `
    <div class="modal${wide}" role="dialog" aria-modal="true" aria-label="${esc(opts.title || '')}">
      <div class="modal-h">
        <h3>${esc(opts.title || '')}</h3>
        <button class="close" data-close aria-label="Fechar">×</button>
      </div>
      <div class="modal-b">${opts.body || ''}</div>
      ${opts.footer ? '<div class="modal-f">' + opts.footer + '</div>' : ''}
    </div>`;
  document.body.appendChild(ov);
  document.body.classList.add('modal-open');
  modalStack.push(ov);
  const close = () => {
    ov.remove();
    modalStack = modalStack.filter(x => x !== ov);
    if (!modalStack.length) document.body.classList.remove('modal-open');
    if (opts.onClose) opts.onClose();
  };
  ov.addEventListener('click', e => {
    if (e.target === ov || e.target.closest('[data-close]')) close();
  });
  ov.close = close;
  if (opts.onMount) setTimeout(() => opts.onMount(ov, close), 0);
  return { el: ov, close };
}
function closeAllModals() { modalStack.slice().forEach(m => m.remove()); modalStack = [];
                            document.body.classList.remove('modal-open'); }
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && modalStack.length) modalStack[modalStack.length - 1].remove() &&
    (modalStack = modalStack.slice(0, -1));
});
function confirmDialog(title, message, confirmLabel, opts) {
  opts = opts || {};
  return new Promise(resolve => {
    const m = modal({
      title: title,
      body: `<div class="alert ${opts.kind || 'warn'}"><span class="ai">!</span>
        <div>${esc(message)}</div></div>
        ${opts.requireReason ? `<div class="field mt12"><label>Motivo <span class="req">*</span></label>
          <textarea id="cd-reason" placeholder="Descreva o motivo (mínimo 5 caracteres)"></textarea>
          <small>O motivo fica registrado na auditoria.</small></div>` : ''}`,
      footer: `<button class="btn sec" data-close>Cancelar</button>
               <button class="btn ${opts.danger ? 'danger' : ''}" id="cd-ok">${esc(confirmLabel || 'Confirmar')}</button>`,
      onMount(el, close) {
        el.querySelector('#cd-ok').onclick = () => {
          const r = el.querySelector('#cd-reason');
          if (opts.requireReason && r && r.value.trim().length < 5) {
            r.classList.add('bad'); r.focus(); return;
          }
          resolve(r ? r.value.trim() : true);
          close();
        };
      },
      onClose() { resolve(false); }
    });
  });
}

/* ------------------------------------------------------------- autenticação */
function renderLogin(msg) {
  const root = document.getElementById('root');
  closeAllModals();
  const demo = [
    ['roberto@itlbio.com.br', 'Roberto — Diretoria geral', 'RG'],
    ['rc@itlbio.com.br', 'Weslei — RC Industrial', 'RC'],
    ['coord@itlbio.com.br', 'Liliane — Coord. Industrial', 'CO'],
    ['originador@itlbio.com.br', 'João — Originador', 'JO'],
    ['admvendas@itlbio.com.br', 'Administração de Vendas', 'AV'],
    ['fiscal@itlbio.com.br', 'Controladoria / Fiscal', 'CF'],
    ['operacao@itlbio.com.br', 'Operação / Logística', 'OL'],
    ['admin@itlbio.com.br', 'Administrador do sistema', 'AS'],
  ];
  root.innerHTML = `
    <div class="login-wrap">
      <div class="login-card">
        <img class="login-logo" src="/static/logos/itl-bio.png"
             alt="ITL Bio" width="240" height="66">
        <p class="sub">Gestão comercial integrada — Serviços e Industrial</p>
        ${msg ? `<div class="alert warn mb12"><span class="ai">!</span><div>${esc(msg)}</div></div>` : ''}
        <form id="lf" novalidate>
          <div class="fields one">
            <div class="field">
              <label for="l-email">E-mail</label>
              <input id="l-email" type="email" autocomplete="username" inputmode="email"
                     placeholder="nome@itlbio.com.br" required>
            </div>
            <div class="field">
              <label for="l-pass">Senha</label>
              <input id="l-pass" type="password" autocomplete="current-password"
                     placeholder="Sua senha" required>
            </div>
            <div class="field hide" id="otp-field">
              <label for="l-otp">Código de verificação</label>
              <input id="l-otp" inputmode="numeric" autocomplete="one-time-code" maxlength="6"
                     placeholder="000000">
            </div>
          </div>
          <div id="login-err" class="hide mt12"></div>
          <button class="btn block mt16" id="l-submit" type="submit">Entrar</button>
        </form>
        <div class="login-by">
          <span>Desenvolvido por</span>
          <img src="/static/logos/amaestria.png" alt="AMAESTRIA" width="120" height="71">
        </div>
        <div class="demo-users">
          <b>Ambiente de demonstração — acesso rápido</b>
          <div id="demo-list"></div>
          <p class="mt8" style="font-size:11px;line-height:1.4">Senha de demonstração:
            <b>itl2026</b>. Dados sintéticos, marcados na tela.</p>
        </div>
      </div>
    </div>`;
  const form = root.querySelector('#lf');
  const errBox = root.querySelector('#login-err');
  const list = root.querySelector('#demo-list');
  list.innerHTML = demo.map(([e, n, i]) =>
    `<button type="button" class="user-chip" data-email="${esc(e)}">
       <span class="rc">${esc(i)}</span><span>${esc(n)}</span></button>`).join('');
  list.querySelectorAll('[data-email]').forEach(b => b.onclick = () => {
    form.querySelector('#l-email').value = b.dataset.email;
    form.querySelector('#l-pass').value = 'itl2026';
    form.querySelector('#l-pass').focus();
  });
  const showErr = (t) => { errBox.className = 'alert bad mt12';
    errBox.innerHTML = '<span class="ai">!</span><div>' + esc(t) + '</div>'; };
  let mfaPending = false;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const email = form.querySelector('#l-email').value.trim();
    const pass = form.querySelector('#l-pass').value;
    const otp = form.querySelector('#l-otp').value.trim();
    if (!email || !pass) { showErr('Informe e-mail e senha.'); return; }
    const btn = form.querySelector('#l-submit');
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Entrando…';
    try {
      const r = await api('/login', { method: 'POST', body: { email, password: pass, otp } });
      S.token = r.token;
      await kvSet('token', r.token);
      await kvSet('offline_until', r.offline_valid_until);
      await loadSession();
    } catch (err) {
      if (err.mfa || (err.code === 'MFA_REQUIRED' || err.code === 'MFA_INVALID')) {
        root.querySelector('#otp-field').classList.remove('hide');
        root.querySelector('#l-otp').focus();
        showErr(err.code === 'MFA_INVALID' ? 'Código inválido.' : 'Digite o código de 6 dígitos do autenticador.');
      } else {
        showErr(err.message || 'Não foi possível entrar.');
      }
      btn.disabled = false; btn.textContent = 'Entrar';
    }
  };
  if (msg) root.querySelector('#l-email').focus();
}

async function loadSession() {
  const s = await api('/session');
  if (!s.authenticated) { renderLogin(); return; }
  S.user = s.user;
  S.roles = s.roles || [];
  S.perms = new Set(s.permissions || []);
  S.companies = s.companies || [];
  S.scope = s.scope;
  S.offlineUntil = s.offline_until;
  S.ambiente = s.ambiente || 'DEMO';
  S.notifications = s.notifications || [];
  const saved = await kvGet('company');
  const industrial = S.companies.find(c => c.business_type === 'INDUSTRIAL');
  const service = S.companies.find(c => c.business_type === 'SERVICE');
  const prefer = hasAny(['dashboard.seller']) ? industrial :
                 hasAny(['dashboard.originador']) ? service : (industrial || service);
  S.company = S.companies.find(c => c.id === saved) || prefer || S.companies[0];
  if (S.user && s.user.name) S.user.name = s.user.name;
  renderShell();
  const inicial = (location.hash || '').replace(/^#\/?/, '') || 'home';
  S.params = {};
  navigate(inicial, {}, true);
  startBackgroundSync();
}
function hasAny(perms) { return perms.some(p => S.perms.has(p)); }

/* ---------------------------------------------------------------- shell */
const NAV = [
  { group: 'Visão geral', items: [
    { id: 'home', label: 'Painel', ico: '▦', perms: [] },
    { id: 'approvals', label: 'Aprovações', ico: '✓', perms: ['order.approve.exception', 'order.release', 'customer_approval.decide'] },
  ]},
  { group: 'Bio Industrial', items: [
    { id: 'industrial', label: 'Comercial', ico: '◉', perms: ['dashboard.seller', 'dashboard.coord', 'dashboard.director', 'dashboard.admin'] },
    { id: 'order', label: 'Novo pedido', ico: '＋', perms: ['order.create'] },
    { id: 'orders', label: 'Pedidos', ico: '▤', perms: ['order.read.own', 'order.read.team', 'order.read.all', 'order.read.operational'] },
    { id: 'clients', label: 'Clientes', ico: '☰', perms: ['party.read.own', 'party.read.team', 'party.read.all'] },
    { id: 'catalog', label: 'Catálogo e preços', ico: '◫', perms: ['catalog.read', 'price.read', 'price.write'] },
    { id: 'commission', label: 'Comissões', ico: '％', perms: ['commission.read.own', 'commission.read.team', 'commission.read.all', 'commission.write'] },
  ]},
  { group: 'Bio Serviços', items: [
    { id: 'services', label: 'Originação', ico: '↻', perms: ['dashboard.originador', 'dashboard.director.service', 'contract.read.all'] },
    { id: 'negotiations', label: 'Negociações', ico: '◆', perms: ['destination_proposal.write', 'contract.read.all', 'dashboard.director.service'] },
    { id: 'tanners', label: 'Curtumes', ico: '⌂', perms: ['generator.read.own', 'generator.read.team', 'generator.read.all'] },
    { id: 'collections', label: 'Coletas', ico: '⇄', perms: ['collection.read.own', 'collection.read.team', 'collection.read.all'] },
  ]},
  { group: 'Campo', items: [
    { id: 'visits', label: 'Visitas', ico: '▣', perms: ['visit.read.own', 'visit.read.team', 'visit.read.all'] },
    { id: 'opportunities', label: 'Pipeline', ico: '◈', perms: ['opportunity.read.own', 'opportunity.read.team', 'opportunity.read.all'] },
    { id: 'sync', label: 'Sincronização', ico: '⟳', perms: ['sync.use'] },
  ]},
  { group: 'Gestão', items: [
    { id: 'integrated', label: 'Balanço integrado', ico: '⬡', perms: ['dashboard.integrated', 'dashboard.director'] },
    { id: 'admin', label: 'Administração', ico: '⚙', perms: ['user.manage', 'param.manage', 'price.write', 'audit.read.all'] },
  ]},
];
const MOBILE_NAV = [
  { id: 'home', label: 'Início', ico: '▦' },
  { id: 'clients', label: 'Clientes', ico: '☰', perms: ['party.read.own', 'party.read.team', 'party.read.all'] },
  { id: 'order', label: 'Pedido', ico: '＋', primary: true, perms: ['order.create'] },
  { id: 'visits', label: 'Visitas', ico: '▣', perms: ['visit.read.own', 'visit.read.team', 'visit.read.all'] },
  { id: 'more', label: 'Mais', ico: '⋯' },
];

/* Redesenha nome + marcação do seletor. O nome sozinho deixava o botão da
   Industrial aceso numa tela de Serviços — parecia empresa errada. */
function atualizarCabecalhoEmpresa() {
  const nome = document.getElementById('ctx-name');
  if (nome) nome.textContent = empresaDaTela();
  const emUso = empresaEmUso();
  document.querySelectorAll('.csw-b[data-switch]').forEach(b => {
    b.classList.toggle('on', b.dataset.switch === emUso);
  });
}

/* Empresa que a tela atual realmente usa. */
function empresaEmUso() {
  if (TELAS_DE_SERVICO.includes(S.route)) {
    const sv = S.companies.find(c => c.business_type === 'SERVICE');
    if (sv) return sv.id;
  }
  return S.company ? S.company.id : null;
}

/* Qual empresa o cabeçalho deve mostrar para a tela atual. */
function empresaDaTela() {
  if (TELAS_DE_SERVICO.includes(S.route)) {
    const sv = S.companies.find(c => c.business_type === 'SERVICE');
    if (sv) return sv.trade_name;
  }
  return S.company ? S.company.trade_name : '—';
}

function navAllowed(item) {
  if (!item.perms || !item.perms.length) return true;
  return item.perms.some(p => S.perms.has(p));
}
function renderShell() {
  const root = document.getElementById('root');
  const nav = NAV.map(g => {
    const items = g.items.filter(navAllowed);
    if (!items.length) return '';
    return `<div class="nav-group"><div class="nav-label">${esc(g.group)}</div>` +
      items.map(i => `<button class="nav-item" data-go="${i.id}">
        <span class="ico">${i.ico}</span><span>${esc(i.label)}</span>
        ${i.id === 'approvals' ? '<span class="badge hide" id="nav-pending"></span>' : ''}
      </button>`).join('') + '</div>';
  }).join('');
  const mn = MOBILE_NAV.filter(navAllowed);
  root.innerHTML = `
  <div class="shell">
    <aside class="nav" id="nav">
      <div class="brand">
        <img class="brand-logo" src="/static/logos/itl-bio.png" alt="ITL Bio" height="40">
      </div>
      ${nav}
      <div class="nav-foot">
        <b>${esc(S.user ? S.user.name : '')}</b>
        ${esc(roleLabel())}
        <div class="mt8"><button class="btn xs sec" data-act="logout">Sair</button></div>
        <div class="nav-by">
          <img src="/static/logos/amaestria-branca.png" alt="" width="70" height="41">
          <span>Desenvolvido por AMAESTRIA</span>
        </div>
      </div>
    </aside>
    <div class="nav-scrim" id="scrim"></div>
    <div class="main">
      <header class="top">
        <button class="burger" id="burger" aria-label="Abrir menu">☰</button>
        <div class="ctx">
          <b id="ctx-name">${esc(empresaDaTela())}</b>
          ${S.ambiente === 'DEMO' ? '<span class="chip demo">DEMO</span>' : ''}
          ${S.companies.length > 1 ? `<span class="csw" role="group" aria-label="Empresa em foco">
            ${S.companies.map(c => `<button class="csw-b ${c.id === empresaEmUso() ? 'on' : ''}"
              data-switch="${esc(c.id)}" title="Trocar para ${esc(c.trade_name)}">
              ${c.business_type === 'SERVICE' ? 'Serviços' : 'Industrial'}</button>`).join('')}
          </span>` : ''}
        </div>
        <div class="spacer"></div>
        <button class="chip neutral" id="net-pill" data-act="net" title="Conectividade">● Online</button>
        <button class="chip info" id="queue-pill" data-go="sync" style="display:none">⟳ 0</button>
        <button class="avatar" data-avatar="1" style="width:36px;height:36px;border-radius:50%;
          background:var(--green-l);color:var(--green-d);font-weight:800;font-size:12px;
          display:grid;place-items:center">${esc(initials(S.user && S.user.name))}</button>
      </header>
      <main class="content" id="view"></main>
    </div>
  </div>
  <nav class="mnav">
    ${mn.map(n => `<button data-go="${n.id}" data-mnav="${n.id}" class="${n.primary ? 'primary' : ''}">
      <span class="mi">${n.ico}</span><span>${esc(n.label)}</span></button>`).join('')}
  </nav>`;
  root.querySelectorAll('[data-switch]').forEach(b => b.onclick = async () => {
    S.company = S.companies.find(c => c.id === b.dataset.switch);
    await kvSet('company', S.company.id);
    window.ITL.invalidate();
    renderShell();
    navigate(S.route, {}, true);
  });
  root.querySelector('#burger').onclick = () => {
    root.querySelector('#nav').classList.add('open');
    root.querySelector('#scrim').classList.add('on');
  };
  root.querySelector('#scrim').onclick = () => {
    root.querySelector('#nav').classList.remove('open');
    root.querySelector('#scrim').classList.remove('on');
  };
  updateNetUI();
  updateQueueUI();
}
function roleLabel() {
  const codes = (S.roles || []).map(r => r.code);
  const map = { RC_INDUSTRIAL: 'RC Industrial', ORIGINADOR: 'Originador',
    COORD_INDUSTRIAL: 'Coord. Industrial', COORD_SERVICOS: 'Coord. Serviços',
    DIRETOR_INDUSTRIAL: 'Diretor Industrial', DIRETOR_SERVICOS: 'Diretor Serviços',
    ADMIN_VENDAS: 'Administração de Vendas', CONTROLADORIA: 'Controladoria',
    OPERACAO_LOGISTICA: 'Operação / Logística', ADMIN_SISTEMA: 'Admin do sistema',
    DIRETORIA_GERAL: 'Diretoria geral' };
  const uniq = Array.from(new Set(codes.map(c => map[c] || c)));
  return uniq.join(' · ');
}

/* ------------------------------------------------------------- navegação */
const SCREENS = {};
function registerScreen(id, fn) { SCREENS[id] = fn; }
async function navigate(id, params, initial) {
  if (!id) id = 'home';
  params = params || {};
  /* Não sair cedo quando a URL já aponta para outra tela: S.route e hash podem
     divergir (login, reload, clique duplo) e a tela pedida nunca abria. */
  const mesmoHash = location.hash === '#/' + id;
  if (!initial && S.route === id && mesmoHash &&
      JSON.stringify(params) === JSON.stringify(S.params)) return;
  S.route = id;
  S.params = params;
  if (location.hash !== '#/' + id) history.replaceState(null, '', '#/' + id);
  document.querySelectorAll('.nav-item[data-go]').forEach(b =>
    b.classList.toggle('active', b.dataset.go === id));
  document.querySelectorAll('.mnav button').forEach(b =>
    b.classList.toggle('on', b.dataset.mnav === id));
  const nav = document.getElementById('nav');
  if (nav) nav.classList.remove('open');
  const scrim = document.getElementById('scrim');
  if (scrim) scrim.classList.remove('on');
  window.scrollTo(0, 0);
  const view = document.getElementById('view');
  if (!view) return;
  const fn = SCREENS[id] || SCREENS.home;
  view.innerHTML = '<div style="padding:40px 0;text-align:center"><span class="spin" style="border-color:#c9d6cc;border-top-color:var(--green)"></span></div>';
  try {
    const html = await fn(S.params);
    view.innerHTML = html;
    atualizarCabecalhoEmpresa();
    if (SCREENS['__after_' + id]) SCREENS['__after_' + id](view, S.params);
    bindCommon();
  } catch (err) {
    if (err.code === 'NAO_AUTENTICADO') return;
    view.innerHTML = screenError(err);
    atualizarCabecalhoEmpresa();
  }
}
function screenTitle(id) {
  for (const g of NAV) for (const i of g.items) if (i.id === id) return i.label;
  return { more: 'Mais', login: 'Entrar' }[id] || 'ITL Bio';
}
function screenError(err) {
  return `<div class="card pad"><div class="alert bad"><span class="ai">!</span><div>
    <b>Não foi possível abrir esta tela</b><br>${esc(err.message || 'Erro inesperado.')}
    ${err.code ? '<br><span class="small">Código: ' + esc(err.code) + '</span>' : ''}
  </div></div>
  <button class="btn sec mt12" onclick="location.reload()">Recarregar</button></div>`;
}
/* Delegação no documento: sobrevive a qualquer re-render de tela. */
function bindCommon() {
  if (bindCommon.__done) return;
  bindCommon.__done = true;
  document.addEventListener('click', (ev) => {
    const go = ev.target.closest('[data-go]');
    if (go) {
      ev.preventDefault();
      const params = go.dataset.params ? JSON.parse(go.dataset.params) : {};
      if (go.dataset.go === 'more' && go.tagName !== 'BUTTON') return;
      navigate(go.dataset.go, params);
      return;
    }
    if (ev.target.closest('[data-avatar]')) { navigate('more'); return; }
    const act = ev.target.closest('[data-act]');
    if (act) {
      const a = act.dataset.act;
      if (a === 'logout') { ev.preventDefault(); doLogout(); }
      else if (a === 'net') { ev.preventDefault(); toggleNet(); }
    }
  });
}

/* ------------------------------------------------------------ conectividade */
function toggleNet() {
  S.online = !S.online;
  updateNetUI();
  toast(S.online ? 'Simulação: conectado. A fila será sincronizada.'
                 : 'Simulação: offline. Você pode registrar visitas e rascunhos.',
        S.online ? 'ok' : 'warn');
  if (S.online) syncNow();
  invalidate();
  navigate(S.route, S.params, true);
}
function updateNetUI() {
  const p = document.getElementById('net-pill');
  if (!p) return;
  const real = navigator.onLine !== false;
  const on = S.online && real;
  p.textContent = on ? '● Online' : '● Offline';
  p.className = 'chip ' + (on ? 'neutral' : 'warn');
  p.title = on ? 'Conectado' : 'Sem conexão — modo campo';
}
function updateQueueUI() {
  const q = document.getElementById('queue-pill');
  if (!q) return;
  q.style.display = S.pending > 0 ? '' : 'none';
  q.textContent = '⟳ ' + S.pending;
}

/* -------------------------------------------------------- fila e sync */
function isOnline() { return S.online && navigator.onLine !== false; }
async function enqueue(resource, action, payload, deps) {
  const item = { uuid: uuid(), resource, action, payload, dep: deps || [],
                 at: new Date().toISOString(), status: 'local', tries: 0 };
  await qPut(item);
  S.pending += 1;
  updateQueueUI();
  return item;
}
async function refreshQueue() {
  const items = await qAll();
  S.pending = items.length;
  updateQueueUI();
  return items;
}
async function syncNow(quiet) {
  if (S.syncing || !isOnline() || !S.token) return { ok: 0, fail: 0 };
  S.syncing = true;
  const items = await qAll();
  if (!items.length) { S.syncing = false; await refreshQueue(); return { ok: 0, fail: 0 }; }
  // envia em ordem, com dependências
  const events = items.map(i => ({ uuid: i.uuid, resource: i.resource, action: i.action,
    payload: i.payload, dependency_uuids: i.dep, sent_at: i.at }));
  try {
    const r = await api('/sync/events/batch', { method: 'POST',
      body: { device_id: deviceId(), events } });
    let ok = 0, fail = 0;
    for (const res of r.results) {
      if (res.status === 'ACCEPTED' || res.status === 'DUPLICATE') { await qDel(res.uuid); ok++; }
      else {
        fail++;
        const it = items.find(x => x.uuid === res.uuid);
        if (it) {
          it.status = res.status; it.reason = res.reason; it.code = res.reason_code;
          it.tries = (it.tries || 0) + 1;
          if (res.status === 'BLOCKED' && it.tries >= 3) it.status = 'FAILED';
          await qPut(it);
        }
      }
    }
    await refreshQueue();
    S.syncing = false;
    if (!quiet) {
      if (ok && !fail) toast(ok + ' registro(s) sincronizado(s).', 'ok');
      else if (fail) toast(fail + ' registro(s) precisam de atenção.', 'warn');
    }
    return { ok, fail, results: r.results };
  } catch (e) {
    S.syncing = false;
    if (!quiet) toast(e.code === 'OFFLINE' ? 'Sem conexão. A fila continua guardada.'
                                           : e.message, 'bad');
    return { ok: 0, fail: items.length };
  }
}
function deviceId() {
  let d = localStorage.getItem('itl-device');
  if (!d) { d = uuid(); localStorage.setItem('itl-device', d); }
  return d;
}
window.addEventListener('hashchange', () => {
  const alvo = (location.hash || '').replace(/^#\/?/, '') || 'home';
  if (alvo !== S.route) navigate(alvo, {}, true);
});
let bgTimer = null;
function startBackgroundSync() {
  if (bgTimer) clearInterval(bgTimer);
  bgTimer = setInterval(() => { if (isOnline() && S.pending > 0) syncNow(true); }, 45000);
  window.addEventListener('online', () => { S.online = true; updateNetUI(); syncNow(); });
  window.addEventListener('offline', () => { updateNetUI(); });
  // verifica notificações para o badge de aprovações
  updatePendingBadge();
}
async function updatePendingBadge() {
  if (!S.token) return;
  try {
    const r = await api('/notifications');
    S.notifications = r.items || [];
  } catch (e) {}
  /* O número ao lado de "Aprovações" é a FILA, não o aviso lido: antes o menu
     mostrava 1 (notificação) enquanto 3 coisas esperavam decisão. */
  try {
    if (!hasAny(['customer_approval.decide', 'customer_approval.read.all', 'order.release',
                 'order.approve.exception', 'order.approve.review'])) return;
    const f = await api('/approvals/queue?company_id=' + encodeURIComponent(S.company.id));
    const n = f.total || 0;
    S.filaAprovacao = n;
    const b = document.getElementById('nav-pending');
    if (b) { b.textContent = n; b.classList.toggle('hide', !n); }
  } catch (e) {}
}

async function doLogout() {
  try { await api('/logout', { method: 'POST' }); } catch (e) {}
  S.token = null; await kvSet('token', null); await kvSet('bootstrap', null);
  renderLogin();
}
async function changePassword() {
  modal({
    title: 'Trocar senha',
    body: `<div class="fields one">
      <div class="field"><label>Senha atual</label><input type="password" id="cp-cur" autocomplete="current-password"></div>
      <div class="field"><label>Nova senha</label><input type="password" id="cp-new" autocomplete="new-password">
        <small>Mínimo 8 caracteres.</small></div>
      <div class="field"><label>Repetir nova senha</label><input type="password" id="cp-rep" autocomplete="new-password"></div>
    </div>`,
    footer: `<button class="btn sec" data-close>Cancelar</button>
             <button class="btn" id="cp-ok">Trocar senha</button>`,
    onMount(el, close) {
      el.querySelector('#cp-ok').onclick = async () => {
        const cur = el.querySelector('#cp-cur').value;
        const nw = el.querySelector('#cp-new').value;
        const rp = el.querySelector('#cp-rep').value;
        if (nw.length < 8) { toast('A nova senha precisa de 8 caracteres.', 'warn'); return; }
        if (nw !== rp) { toast('As senhas não conferem.', 'warn'); return; }
        try {
          await api('/senha', { method: 'POST', body: { current: cur, new: nw } });
          close(); toast('Senha alterada. Entre novamente.', 'ok');
          renderLogin('Senha alterada com sucesso. Entre com a nova senha.');
        } catch (e) { toast(e.message, 'bad'); }
      };
    }
  });
}

/* ---------------------------------------------------------------- boot */
async function boot() {
  if ('serviceWorker' in navigator && location.protocol === 'https:') {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
  S.token = await kvGet('token');
  S.offlineUntil = await kvGet('offline_until');
  await refreshQueue();
  if (!S.token) { renderLogin(); return; }
  try {
    await loadSession();
  } catch (e) {
    if (e.code === 'NAO_AUTENTICADO') return;
    // offline com token válido: tenta trabalhar com o pacote em cache
    const boot = await kvGet('bootstrap');
    if (boot) {
      S.boot = boot;
      S.online = false;
      renderShell();
      navigate('home');
      toast('Sem conexão. Trabalhando com dados salvos no aparelho.', 'warn');
    } else {
      renderLogin('Sem conexão e sem dados salvos neste aparelho. Conecte-se para entrar a primeira vez.');
    }
  }
}

/* ---------------------------------------------------------------- export */
/* Rede de segurança: se um arquivo de tela pedir um helper que o núcleo deste
   aparelho ainda não tem (cache antigo), a tela não cai inteira — o helper
   devolve vazio e a tela aparece. Sem isso o usuário vê "count is not a
   function" e não consegue usar nada. */
const HELPERS_RESERVA = {
  count: v => (v === null || v === undefined ? '—' : String(v)),
  money: v => (v === null || v === undefined || v === '' ? '—' : 'R$ ' + Number(v).toFixed(2)),
  num: (v, d) => (v === null || v === undefined || v === '' ? '—'
    : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: d === undefined ? 1 : d,
                                         maximumFractionDigits: d === undefined ? 1 : d })),
  tons: (kg, d) => (Number(kg || 0) / 1000).toLocaleString('pt-BR',
    { minimumFractionDigits: d === undefined ? 1 : d, maximumFractionDigits: d === undefined ? 1 : d }) + ' t',
  pct: (v, d) => (v === null || v === undefined ? '—'
    : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: d === undefined ? 1 : d,
                                         maximumFractionDigits: d === undefined ? 1 : d }) + '%'),
  dateBR: iso => (iso ? String(iso).slice(0, 10).split('-').reverse().join('/') : '—'),
  esc: s => String(s === null || s === undefined ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
  parseNum: v => {
    if (v === null || v === undefined) return null;
    const s = String(v).trim().replace(/\s/g, '').replace(/\./g, '').replace(',', '.');
    if (!s) return null;
    const n = Number(s);
    return isFinite(n) ? n : null;
  },
  hasAny: () => false,
  serviceCompany: () => (S.company ? S.company.id : null),
  showVer: () => {},
};

global.ITL = {
  S, api, apiBlob, money, num, int, tons, pct, dateBR, dateTimeBR, relTime, esc, initials,
  uuid, debounce, toast, modal, confirmDialog, nowLocalIso, navigate, registerScreen, cached, invalidate,
  isOnline, enqueue, syncNow, refreshQueue, qAll, qDel, qPut, kvGet, kvSet, boot,
  renderShell, renderLogin, changePassword, updatePendingBadge, closeAllModals, hasAny,
  TELAS_DE_SERVICO, empresaDaTela, atualizarCabecalhoEmpresa,
  deviceId, NAV, MOBILE_NAV, SCREENS, parseNum, fmtInput, count, money, num, tons, pct, esc,
  serviceCompany, HELPERS_RESERVA,
};
})(window);
