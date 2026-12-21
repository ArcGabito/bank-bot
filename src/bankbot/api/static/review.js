'use strict';

// Pantalla de conciliación: propuestas por confirmar, movimientos sin conciliar y partidas abiertas.
// Todo el texto se inserta con textContent (sin innerHTML con datos).

const csrf = document.querySelector('meta[name="csrf-token"]').content;
const state = { view: 'proposed', categories: [] };

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function toast(message) {
  const box = document.getElementById('toast');
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, 5000);
}

async function api(path, { method = 'GET', body } = {}) {
  const res = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: { 'content-type': 'application/json', 'x-csrf-token': csrf },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401) { window.location.assign('/login'); throw new Error('Sesión vencida'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${res.status}`);
  return data;
}

const money = (cents) => (cents === null || cents === undefined ? '' : (Number(cents) / 100).toLocaleString('es-PE', { minimumFractionDigits: 2 }));
const row = (...cells) => el('tr', {}, cells.map((c) => el('td', {}, c)));
const head = (...cells) => el('tr', {}, cells.map((c) => el('th', {}, c)));
const act = (label, fn, cls = '') => el('button', { class: cls, onclick: async () => {
  try { await fn(); toast('Hecho'); await load(); } catch (error) { toast(error.message); }
} }, label);

async function load() {
  const grid = document.getElementById('grid');
  const status = await api('/api/v1/status');
  state.categories = status.categories;
  const s = status.summary;
  document.getElementById('summary').textContent =
    `Movimientos: ${JSON.stringify(s.transactions)} · Partidas: ${JSON.stringify(s.open_items)} · Extractos: ${s.statements}`;
  if (state.view === 'proposed' || state.view === 'matched') {
    const data = await api(`/api/v1/matches?status=${state.view === 'matched' ? 'confirmed' : 'proposed'}`);
    grid.replaceChildren(
      head('Fecha', 'Importe', 'Movimiento', 'Partidas', 'Regla', 'Confianza', ''),
      ...data.items.map((m) => row(
        m.booking_date, `${m.currency} ${money(m.amount_cents)}`, m.description,
        m.items.map((i) => `${i.document_number} (${i.counterparty ?? ''}) ${money(i.amount_cents)}`).join('; ') || m.category,
        `${m.rule}: ${m.explanation}`, `${Math.round(m.confidence * 100)} %`,
        state.view === 'matched'
          ? act('Deshacer', () => api(`/api/v1/matches/${m.id}/undo`, { method: 'POST', body: { note: prompt('Motivo') } }), 'danger')
          : el('span', {}, act('Confirmar', () => api(`/api/v1/matches/${m.id}/confirm`, { method: 'POST', body: {} }), 'primary'), ' ',
            act('Rechazar', () => api(`/api/v1/matches/${m.id}/reject`, { method: 'POST', body: {} }), 'danger')),
      )),
    );
  } else if (state.view === 'unmatched') {
    const data = await api('/api/v1/transactions?status=unmatched&limit=200');
    grid.replaceChildren(
      head('#', 'Fecha', 'Cuenta', 'Importe', 'Descripción', 'Operación', 'Acciones'),
      ...data.items.map((t) => {
        const select = el('select', {}, el('option', { value: '' }, 'Clasificar…'), state.categories.map((c) => el('option', { value: c }, c)));
        const ids = el('input', { placeholder: 'IDs de partidas: 12, 15', size: '18' });
        return row(
          t.id, t.booking_date, t.account, `${t.currency} ${money(t.amount_cents)}`, t.description, t.operation_number ?? '',
          el('span', {}, select, act('Aplicar', () => api(`/api/v1/transactions/${t.id}/classify`, { method: 'POST', body: { category: select.value } })), ' ',
            ids, act('Conciliar', () => api(`/api/v1/transactions/${t.id}/match`, {
              method: 'POST', body: { open_item_ids: ids.value.split(/[\s,;]+/).filter(Boolean).map(Number) },
            }))),
        );
      }),
    );
  } else {
    const data = await api('/api/v1/open-items?status=open');
    grid.replaceChildren(
      head('ID', 'Tipo', 'Documento', 'Contraparte', 'RUC', 'Vencimiento', 'Pendiente', 'Origen'),
      ...data.items.map((i) => row(i.id, i.kind === 'receivable' ? 'por cobrar' : 'por pagar', i.document_number, i.counterparty ?? '',
        i.counterparty_tax_id ?? '', i.due_date ?? '', `${i.currency} ${money(i.open_amount_cents)}`, i.source)),
    );
  }
}

document.getElementById('tabs').addEventListener('click', (event) => {
  const button = event.target.closest('button[data-view]');
  if (!button) return;
  state.view = button.dataset.view;
  document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('active', b === button));
  load().catch((e) => toast(e.message));
});
document.getElementById('report-link').href = `/api/v1/reports/reconciliation?month=${new Date().toISOString().slice(0, 7)}`;
document.getElementById('match-button').addEventListener('click', async () => {
  try {
    const r = await api('/api/v1/match', { method: 'POST' });
    toast(`Confirmadas ${r.confirmed} · clasificadas ${r.classified} · propuestas ${r.proposed} · sin pareja ${r.unmatched}`);
    await load();
  } catch (error) { toast(error.message); }
});
document.getElementById('logout').addEventListener('click', async () => {
  await api('/api/v1/auth/logout', { method: 'POST' }).catch(() => {});
  window.location.assign('/login');
});
load().catch((e) => toast(e.message));
