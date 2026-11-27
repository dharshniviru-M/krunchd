// Salesman order screen. Works offline: orders are queued in localStorage with a
// client UUID and re-posted when the network returns. The server de-duplicates by UUID,
// so a re-send after a lost response can never create a second order.
(function () {
  const Q = 'ota_pending_orders';
  const $ = s => document.querySelector(s);
  const fmt = p => '₹' + (p / 100).toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now() + '-' + Math.random().toString(16).slice(2));
  const load = () => { try { return JSON.parse(localStorage.getItem(Q) || '[]'); } catch (e) { return []; } };
  const save = q => { try { localStorage.setItem(Q, JSON.stringify(q)); } catch (e) {} };

  function priceFor(pid) {
    const c = $('#customer').value;
    const table = (window.PRICES[c] || Object.values(window.PRICES)[0] || {});
    return table[pid] || 0;
  }
  function recalc() {
    let t = 0, n = 0;
    document.querySelectorAll('.prod').forEach(r => {
      const q = parseInt(r.querySelector('.qty').value || '0', 10) || 0;
      const p = priceFor(r.dataset.id);
      r.querySelector('.price').textContent = fmt(p) + '/pkt';
      t += q * p; n += q;
    });
    $('#total').textContent = fmt(t); $('#pkts').textContent = n;
    document.querySelectorAll('.prod').forEach(r => r.classList.toggle('has', (parseInt(r.querySelector('.qty').value || '0', 10) || 0) > 0));
  }
  function showLast() {
    const box = $('#lastord'); if (!box) return;
    const L = (window.LAST || {})[$('#customer').value];
    if (!L) { box.hidden = true; return; }
    box.hidden = false;
    $('#lastinfo').textContent = L.number + ' · ' + L.date + ' · ' + L.lines.map(l => l.qty + ' × ' + l.name).join(', ');
  }
  $('#repeat') && $('#repeat').addEventListener('click', () => {
    const L = (window.LAST || {})[$('#customer').value]; if (!L) return;
    document.querySelectorAll('.prod').forEach(r => {
      const m = L.lines.find(l => String(l.item_id) === r.dataset.id);
      r.querySelector('.qty').value = m ? m.qty : 0;
    });
    recalc(); msg('Filled from ' + L.number + ' — change anything, then submit.');
  });
  function showQueue() {
    const q = load();
    $('#queue').innerHTML = q.length ? q.map(o => `${o.customer_name}: ${o.lines.reduce((a, l) => a + l.qty, 0)} pkt (saved ${o.saved_at})`).join('<br>') : 'None';
  }
  function msg(text, err) { $('#msg').innerHTML = `<div class="flash ${err ? 'error' : ''}">${text}</div>`; }
  function net() { const on = navigator.onLine; $('#net').textContent = on ? 'online' : 'offline'; $('#net').className = on ? 'on' : 'off'; }

  async function send(order) {
    const r = await fetch('/api/orders', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(order), credentials: 'same-origin'});
    if (r.status >= 500 || r.status === 0) throw new Error('server');
    const body = await r.json().catch(() => ({}));
    if (!r.ok) return {error: body.error || ('HTTP ' + r.status)};
    return body;
  }
  async function flush() {
    let q = load(); if (!q.length || !navigator.onLine) return;
    const keep = [];
    for (const o of q) {
      try { const res = await send(o); if (res.error) { msg('Order for ' + o.customer_name + ' rejected: ' + res.error, true); } else { msg('Synced offline order ' + res.number); } }
      catch (e) { keep.push(o); }
    }
    save(keep); showQueue();
  }

  document.querySelectorAll('.prod').forEach(r => {
    const inp = r.querySelector('.qty');
    r.querySelector('.plus').onclick = () => { inp.value = (+inp.value || 0) + 1; recalc(); };
    r.querySelector('.minus').onclick = () => { inp.value = Math.max(0, (+inp.value || 0) - 1); recalc(); };
    const c = r.querySelector('.addctn'); if (c) c.onclick = e => { e.preventDefault(); inp.value = (+inp.value || 0) + (+r.dataset.carton); recalc(); };
    inp.oninput = recalc;
  });
  $('#customer').onchange = () => { recalc(); showLast(); };

  $('#submit').onclick = async () => {
    const sel = $('#customer');
    if (!sel.value) return msg('Choose a customer', true);
    const lines = [...document.querySelectorAll('.prod')].map(r => ({item_id: +r.dataset.id, qty: parseInt(r.querySelector('.qty').value || '0', 10)})).filter(l => l.qty > 0);
    if (!lines.length) return msg('Enter at least one quantity', true);
    const order = {client_uuid: uuid(), customer_id: +sel.value, customer_name: sel.options[sel.selectedIndex].text.split(' · ')[0],
      lines, remarks: $('#remarks').value, date: new Date().toISOString().slice(0, 10), saved_at: new Date().toLocaleTimeString()};
    $('#submit').disabled = true;
    try {
      if (!navigator.onLine) throw new Error('offline');
      const res = await send(order);
      if (res.error) msg(res.error, true); else msg('🎉 Order ' + res.number + ' sent to the factory');
    } catch (e) {
      const q = load(); q.push(order); save(q); showQueue();
      msg('No network - order saved on this phone and will be sent automatically.');
    }
    document.querySelectorAll('.qty').forEach(i => i.value = 0); $('#remarks').value = ''; recalc();
    $('#submit').disabled = false;
  };

  window.addEventListener('online', () => { net(); flush(); });
  window.addEventListener('offline', net);
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  net(); recalc(); showLast(); showQueue(); flush();
  setInterval(flush, 30000);
})();
