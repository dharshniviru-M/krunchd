// App-wide behaviour: mobile menu, toasts, sticky topbar shadow, Ctrl+K search.
(function () {
  const $ = s => document.querySelector(s);
  // mobile sidebar
  const side = $('#side'), scrim = $('#scrim');
  const toggle = on => { if (!side) return; side.classList.toggle('open', on); scrim.classList.toggle('on', on); };
  $('#hamb') && $('#hamb').addEventListener('click', () => toggle(true));
  scrim && scrim.addEventListener('click', () => toggle(false));
  // topbar border on scroll
  const tb = $('#topbar');
  tb && window.addEventListener('scroll', () => tb.classList.toggle('scrolled', window.scrollY > 4), {passive: true});
  // toasts: auto-dismiss success after 5 s, errors stay until closed
  document.querySelectorAll('.toast').forEach(t => {
    t.querySelector('button').addEventListener('click', () => t.remove());
    if (!t.classList.contains('error')) setTimeout(() => t.remove(), 5000);
  });

  // ---------- dark mode
  const tbtn = $('#themeBtn');
  tbtn && tbtn.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('krunchd_theme', next); } catch (e) {}
    window.dispatchEvent(new Event('themechange'));
  });

  // ---------- notifications bell
  const bell = $('#bell'), panel = $('#bellPanel');
  async function loadAlerts() {
    if (!bell) return;
    try {
      const r = await fetch('/api/alerts'); const a = (await r.json()).alerts || [];
      const cnt = $('#bellCount'), urgent = a.filter(x => x.level !== 'good').length;
      cnt.hidden = !a.length; cnt.textContent = a.length > 9 ? '9+' : a.length;
      if (urgent && !sessionStorage.getItem('rang')) { bell.classList.add('ring'); sessionStorage.setItem('rang', 1); }
      $('#bellSub').textContent = a.length ? a.length + ' item' + (a.length > 1 ? 's' : '') : '';
      const ul = $('#bellList'); ul.textContent = '';
      if (!a.length) { const li = document.createElement('li'); li.className = 'none'; li.textContent = '🎉 All clear — nothing needs you right now'; ul.appendChild(li); return; }
      a.forEach(x => {
        const li = document.createElement('li'); li.className = x.level;
        const link = document.createElement('a'); link.href = x.url;
        const ic = document.createElement('span'); ic.className = 'bi'; ic.textContent = x.icon;
        const t = document.createElement('div'); const b = document.createElement('b'); b.textContent = x.title;
        const sm = document.createElement('small'); sm.textContent = x.sub; t.appendChild(b); t.appendChild(sm);
        link.appendChild(ic); link.appendChild(t); li.appendChild(link); ul.appendChild(li);
      });
    } catch (e) {}
  }
  if (bell) {
    bell.addEventListener('click', e => { e.stopPropagation(); panel.hidden = !panel.hidden; bell.setAttribute('aria-expanded', !panel.hidden); });
    document.addEventListener('click', e => { if (!panel.hidden && !panel.contains(e.target)) { panel.hidden = true; bell.setAttribute('aria-expanded', false); } });
    loadAlerts(); setInterval(() => { if (!document.hidden) loadAlerts(); }, 60000);
  }

  // ---------- help drawer
  const hb = $('#helpBtn'), hd = $('#helpDrawer');
  if (hb && hd) {
    hb.addEventListener('click', e => { e.stopPropagation(); hd.hidden = !hd.hidden; });
    $('#helpClose').addEventListener('click', () => { hd.hidden = true; });
    document.addEventListener('keydown', e => { if (e.key === 'Escape') hd.hidden = true; });
  }

  // ---------- command palette
  const box = $('#cmdk'); if (!box) return;
  const q = $('#cmdq'), ul = $('#cmdres');
  let items = [], sel = 0, timer;
  function open() { box.classList.add('on'); q.value = ''; run(''); setTimeout(() => q.focus(), 20); }
  function close() { box.classList.remove('on'); }
  function draw() {
    ul.textContent = '';
    if (!items.length) { const li = document.createElement('li'); li.className = 'muted'; li.style.padding = '1rem'; li.textContent = 'No matches'; ul.appendChild(li); return; }
    items.forEach((it, i) => {
      const li = document.createElement('li'); if (i === sel) li.className = 'sel';
      const a = document.createElement('a'); a.href = it.url;
      const t = document.createElement('div'); const b = document.createElement('b'); b.textContent = it.title; t.appendChild(b);
      if (it.sub) { const s = document.createElement('div'); s.className = 's'; s.textContent = it.sub; t.appendChild(s); }
      const k = document.createElement('span'); k.className = 'k'; k.textContent = it.kind;
      a.appendChild(t); a.appendChild(k); li.appendChild(a); ul.appendChild(li);
    });
  }
  async function run(text) {
    try { const r = await fetch('/api/search?q=' + encodeURIComponent(text)); items = (await r.json()).results || []; }
    catch (e) { items = []; }
    sel = 0; draw();
  }
  $('#openSearch').addEventListener('click', open);
  box.addEventListener('click', e => { if (e.target === box) close(); });
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => run(q.value), 120); });
  q.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { sel = Math.min(items.length - 1, sel + 1); draw(); e.preventDefault(); }
    if (e.key === 'ArrowUp') { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); }
    if (e.key === 'Enter' && items[sel]) location.href = items[sel].url;
  });
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); box.classList.contains('on') ? close() : open(); }
    if (e.key === 'Escape') { close(); toggle(false); if (panel) panel.hidden = true; }
    if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); open(); }
  });
})();
