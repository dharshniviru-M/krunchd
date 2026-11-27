// Interactive owner dashboard. Plain JS + SVG, no libraries, works without internet.
// Data comes from /api/dashboard?range=... (ota/dashboard.py).
(function () {
  'use strict';
  const $ = s => document.querySelector(s);
  const NS = 'http://www.w3.org/2000/svg';
  const css = n => getComputedStyle($('#dash')).getPropertyValue(n).trim();
  const SERIES = ['--s1', '--s2', '--s3', '--s4', '--s5', '--s6', '--s7', '--s8'];
  const AGE = ['--a1', '--a2', '--a3', '--a4'];
  const AGE_LBL = ['0–30 days', '31–60 days', '61–90 days', '90+ days'];
  const state = {range: localStorage.getItem('dash_range') || '30d', run: 0, kind: 'ALL', data: null};

  // ---------- formatting
  const inr = p => '₹' + (p / 100).toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const inr0 = p => '₹' + Math.round(p / 100).toLocaleString('en-IN');
  function inrShort(p) {
    const r = p / 100, a = Math.abs(r);
    if (a >= 1e7) return '₹' + (r / 1e7).toFixed(1) + 'Cr';
    if (a >= 1e5) return '₹' + (r / 1e5).toFixed(a >= 1e6 ? 0 : 1) + 'L';
    if (a >= 1e3) return '₹' + (r / 1e3).toFixed(a >= 1e4 ? 0 : 1) + 'k';
    return '₹' + Math.round(r);
  }
  const pct = (bp, signed = true) => (signed && bp > 0 ? '+' : '') + (bp / 100).toFixed(2) + '%';
  const d8 = s => new Date(s + 'T00:00:00');
  const dShort = s => d8(s).toLocaleDateString('en-IN', {day: 'numeric', month: 'short'});
  const dLong = s => d8(s).toLocaleDateString('en-IN', {weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'});
  function ago(ts) {
    const m = Math.round((Date.now() - new Date(ts)) / 60000);
    if (m < 1) return 'just now'; if (m < 60) return m + ' min ago';
    const h = Math.round(m / 60); if (h < 24) return h + ' h ago';
    return Math.round(h / 24) + ' d ago';
  }
  function niceMax(v) {
    if (v <= 0) return 1;
    const e = Math.pow(10, Math.floor(Math.log10(v))), f = v / e;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * e;
  }

  // ---------- tiny DOM helpers (all text goes in via textContent)
  function el(tag, attrs, parent, text) {
    const svg = ['svg', 'g', 'rect', 'line', 'path', 'circle', 'text', 'polyline', 'pattern', 'defs', 'title'].includes(tag);
    const n = svg ? document.createElementNS(NS, tag) : document.createElement(tag);
    for (const k in (attrs || {})) {
      if (k === 'class' && !svg) n.className = attrs[k];
      else if (k === 'style' && typeof attrs[k] === 'object') Object.assign(n.style, attrs[k]);
      else n.setAttribute(k, attrs[k]);
    }
    if (text !== undefined) n.textContent = text;
    if (parent) parent.appendChild(n);
    return n;
  }
  const clear = n => { while (n.firstChild) n.removeChild(n.firstChild); return n; };

  // ---------- one shared tooltip
  const tip = $('#tip');
  function showTip(evt, title, rows) {
    clear(tip);
    el('div', {class: 't'}, tip, title);
    rows.forEach(r => {
      const row = el('div', {class: 'r'}, tip);
      const k = el('span', {class: 'k'}, row);
      if (r.color) el('i', {class: 'sw', style: {background: r.color}}, k);
      k.appendChild(document.createTextNode(r.k));
      el('b', {}, row, r.v);
    });
    tip.classList.add('on');
    let x, y;
    if (evt && evt.clientX !== undefined && evt.type !== 'focus') { x = evt.clientX; y = evt.clientY; }
    else { const b = (evt.target || evt).getBoundingClientRect(); x = b.left + b.width / 2; y = b.top; }
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let left = x + 14, top = y - h - 12;
    if (left + w > window.innerWidth - 8) left = x - w - 14;
    if (top < 8) top = y + 16;
    tip.style.left = left + 'px'; tip.style.top = top + 'px';
  }
  const hideTip = () => tip.classList.remove('on');
  function hover(node, fn) {
    node.setAttribute('tabindex', '0');
    node.addEventListener('pointermove', e => fn(e));
    node.addEventListener('focus', e => fn(e));
    node.addEventListener('pointerleave', hideTip);
    node.addEventListener('blur', hideTip);
  }

  // ---------- table views (accessibility + exact numbers)
  function tableView(panel, cols, rows) {
    const box = clear(panel.querySelector('.tblview'));
    const t = el('table', {}, box), hr = el('tr', {}, t);
    cols.forEach(c => el('th', {class: c.n ? 'n' : ''}, hr, c.t));
    rows.forEach(r => { const tr = el('tr', {}, t); r.forEach((v, i) => el('td', {class: cols[i].n ? 'n' : ''}, tr, v)); });
  }
  document.querySelectorAll('.panel .tbl').forEach(b => b.addEventListener('click', () => {
    const p = b.closest('.panel'); p.classList.toggle('show-table');
    b.setAttribute('aria-pressed', p.classList.contains('show-table')); b.textContent = p.classList.contains('show-table') ? 'Chart' : 'Table';
  }));

  // =====================================================================
  // KPI tiles
  function delta(cur, prev, betterUp = true) {
    if (prev === null || prev === undefined) return {t: '', c: 'flat'};
    if (!prev) return cur ? {t: 'new this period', c: 'flat'} : {t: '', c: 'flat'};
    const ch = (cur - prev) / Math.abs(prev) * 100;
    if (Math.abs(ch) < 0.5) return {t: '→ same as before', c: 'flat'};
    const good = (ch > 0) === betterUp;
    return {t: (ch > 0 ? '▲ ' : '▼ ') + Math.abs(ch).toFixed(ch > 99 ? 0 : 1) + '% vs previous', c: good ? 'up' : 'down'};
  }
  function spark(parent, vals, color) {
    if (vals.length < 2 || !vals.some(v => v)) return;
    const w = 92, h = 30, mx = Math.max(...vals) || 1;
    const svg = el('svg', {class: 'spark', viewBox: `0 0 ${w} ${h}`, preserveAspectRatio: 'none', 'aria-hidden': 'true'}, parent);
    const pts = vals.map((v, i) => [i * (w - 4) / (vals.length - 1) + 2, h - 3 - v / mx * (h - 6)]);
    el('path', {d: 'M' + pts.map(p => p.join(',')).join('L') + `L${pts[pts.length - 1][0]},${h}L2,${h}Z`, fill: color, opacity: .12}, svg);
    el('polyline', {points: pts.map(p => p.join(',')).join(' '), fill: 'none', stroke: color, 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke', 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}, svg);
  }
  function countUp(node, target, fmt) {
    const t0 = performance.now(), dur = 650;
    const step = now => { const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3); node.textContent = fmt(target * e); if (k < 1) requestAnimationFrame(step); };
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) node.textContent = fmt(target); else requestAnimationFrame(step);
  }
  function kpis(D) {
    const k = D.kpi, box = clear($('#kpis'));
    const tiles = [
      {ico: '₹', lbl: 'Sales (ex-GST)', v: k.sales, f: inr0, d: delta(k.sales, k.sales_prev), href: '/reports/sales_register?from=' + D.range.from + '&to=' + D.range.to, spark: D.daily.map(x => x.sales), color: css('--s1')},
      {ico: '⇣', lbl: 'Collected', v: k.collections, f: inr0, d: delta(k.collections, k.collections_prev), href: '/payments', spark: D.daily.map(x => x.collections), color: css('--s2')},
      {ico: '🧾', lbl: 'Orders', v: k.orders, f: v => Math.round(v).toString(), d: {t: k.pending ? k.pending + ' waiting for approval' : 'none waiting', c: k.pending ? 'down' : 'up'}, href: '/orders'},
      {ico: '⏳', lbl: 'Outstanding dues', v: k.outstanding, f: inr0, d: {t: k.overdue ? inr0(k.overdue) + ' older than 30 days' : 'nothing overdue', c: k.overdue ? 'down' : 'up'}, href: '/reports/outstanding'},
      {ico: '🥨', lbl: 'Cost per packet', v: k.cpp, f: inr, d: k.cpp ? {t: 'margin ' + pct(k.margin_bp, false) + ' · ' + k.cpp_run, c: k.margin_bp > 0 ? 'up' : 'down'} : {t: 'no runs yet', c: 'flat'}, href: '/reports/cost_per_packet'},
      {ico: '⚠', lbl: 'Variance alerts', v: k.alerts, f: v => Math.round(v).toString(), d: {t: k.packets + ' packets made in period', c: 'flat'}, href: '/reports/production?from=' + D.range.from + '&to=' + D.range.to, alert: k.alerts > 0},
    ];
    tiles.forEach(t => {
      const a = el('a', {class: 'kpi', href: t.href}, box);
      const l = el('div', {class: 'lbl'}, a); el('span', {class: 'ico', 'aria-hidden': 'true', style: {}}, l, t.ico); l.appendChild(document.createTextNode(t.lbl));
      const v = el('div', {class: 'val', style: t.alert ? {color: css('--crit-ink')} : {}}, a, t.f(0));
      countUp(v, t.v, t.f);
      el('div', {class: 'meta delta ' + t.d.c}, a, t.d.t);
      if (t.spark) spark(a, t.spark, t.color);
    });
  }

  // =====================================================================
  // Sales vs collections (line chart, crosshair + tooltip, keyboard)
  function salesChart(D) {
    const box = clear($('#salesChart')), data = D.daily, n = data.length;
    if (!data.some(d => d.sales || d.collections)) {
      el('div', {class: 'empty', style: {padding: '4rem 0'}}, box, 'No invoices or payments in this period yet. Try a longer range.');
      tableView($('#p-sales'), [{t: 'Date'}], []); return;
    }
    const W = Math.max(box.clientWidth, 320), H = 270, m = {l: 58, r: 92, t: 14, b: 30};
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Daily sales and collections'}, box);
    const ymax = niceMax(Math.max(1, ...data.map(d => Math.max(d.sales, d.collections))));
    const x = i => m.l + (n === 1 ? iw / 2 : i * iw / (n - 1)), y = v => m.t + ih - v / ymax * ih;
    const ax = el('g', {class: 'axis'}, svg);
    for (let i = 0; i <= 4; i++) {
      const v = ymax * i / 4;
      el('line', {class: 'gridl', x1: m.l, x2: m.l + iw, y1: y(v), y2: y(v)}, ax);
      el('text', {x: m.l - 8, y: y(v) + 4, 'text-anchor': 'end'}, ax, inrShort(v));
    }
    const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(iw / 62))));
    data.forEach((d, i) => { if ((i % every === 0 && (n - 1 - i >= every * 0.6 || i === n - 1)) || i === n - 1) el('text', {x: x(i), y: H - 8, 'text-anchor': 'middle'}, ax, dShort(d.date)); });
    const series = [{key: 'sales', name: 'Sales', color: css('--s1')}, {key: 'collections', name: 'Collections', color: css('--s2')}];
    const path = k => data.map((d, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ',' + y(d[k]).toFixed(1)).join('');
    el('path', {d: path('sales') + `L${x(n - 1)},${y(0)}L${x(0)},${y(0)}Z`, fill: series[0].color, opacity: .08}, svg);
    series.forEach(s => {
      const p = el('path', {d: path(s.key), fill: 'none', stroke: s.color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}, svg);
      const len = p.getTotalLength ? p.getTotalLength() : 0;
      if (len && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        p.style.strokeDasharray = len; p.style.strokeDashoffset = len; p.getBoundingClientRect();
        p.style.transition = 'stroke-dashoffset .9s ease'; p.style.strokeDashoffset = 0;
      }
      if (n <= 14) data.forEach((d, i) => el('circle', {cx: x(i), cy: y(d[s.key]), r: 4, fill: s.color, stroke: css('--surface'), 'stroke-width': 2}, svg));
    });
    // direct labels at the line ends, nudged apart
    const ends = series.map(s => ({s, y: y(data[n - 1][s.key])})).sort((a, b) => a.y - b.y);
    if (ends.length === 2 && ends[1].y - ends[0].y < 16) { const mid = (ends[0].y + ends[1].y) / 2; ends[0].y = mid - 8; ends[1].y = mid + 8; }
    ends.forEach(e => el('text', {x: x(n - 1) + 10, y: e.y + 4, 'font-size': 12, fill: css('--ink')}, svg, e.s.name + ' ' + inrShort(data[n - 1][e.s.key])));
    // totals note
    const tot = k => data.reduce((a, d) => a + d[k], 0);
    // crosshair
    const ch = el('g', {style: 'display:none'}, svg);
    const vl = el('line', {y1: m.t, y2: m.t + ih, stroke: css('--ink'), 'stroke-width': 1, opacity: .35}, ch);
    const dots = series.map(s => el('circle', {r: 5, fill: s.color, stroke: css('--surface'), 'stroke-width': 2}, ch));
    const ov = el('rect', {x: m.l - 10, y: m.t, width: iw + 20, height: ih, fill: 'transparent', tabindex: 0, 'aria-label': 'Chart: use left and right arrow keys to read each day'}, svg);
    let idx = n - 1;
    function at(i, evt) {
      idx = Math.max(0, Math.min(n - 1, i)); const d = data[idx];
      ch.style.display = ''; vl.setAttribute('x1', x(idx)); vl.setAttribute('x2', x(idx));
      series.forEach((s, j) => { dots[j].setAttribute('cx', x(idx)); dots[j].setAttribute('cy', y(d[s.key])); });
      const b = svg.getBoundingClientRect(), sc = b.width / W;
      showTip(evt && evt.clientX !== undefined ? evt : {clientX: b.left + x(idx) * sc, clientY: b.top + y(Math.max(d.sales, d.collections)) * sc},
        dLong(d.date), [{k: 'Sales', v: inr(d.sales), color: series[0].color}, {k: 'Collections', v: inr(d.collections), color: series[1].color},
          {k: 'Orders taken', v: String(d.orders)}, {k: 'Packets made', v: String(d.packets)}]);
    }
    ov.addEventListener('pointermove', e => { const b = svg.getBoundingClientRect(), px = (e.clientX - b.left) * W / b.width; at(n === 1 ? 0 : Math.round((px - m.l) / iw * (n - 1)), e); });
    ov.addEventListener('pointerleave', () => { ch.style.display = 'none'; hideTip(); });
    ov.addEventListener('focus', () => at(idx));
    ov.addEventListener('blur', () => { ch.style.display = 'none'; hideTip(); });
    ov.addEventListener('keydown', e => { if (e.key === 'ArrowLeft') { at(idx - 1); e.preventDefault(); } if (e.key === 'ArrowRight') { at(idx + 1); e.preventDefault(); } });
    tableView($('#p-sales'), [{t: 'Date'}, {t: 'Sales', n: 1}, {t: 'Collections', n: 1}, {t: 'Orders', n: 1}, {t: 'Packets made', n: 1}],
      data.slice().reverse().map(d => [dShort(d.date), inr(d.sales), inr(d.collections), d.orders, d.packets]).concat([['Total', inr(tot('sales')), inr(tot('collections')), tot('orders'), tot('packets')]]));
  }

  // =====================================================================
  // Order pipeline
  function pipeline(D) {
    const box = clear($('#pipeline')), mx = Math.max(1, ...D.pipeline.map(p => p.count));
    D.pipeline.forEach((p, i) => {
      if (i) el('div', {class: 'arrow', 'aria-hidden': 'true'}, box, '▼');
      const a = el('a', {class: 'stage', href: '/orders?status=' + p.status}, box);
      el('div', {class: 'n'}, a, String(p.count));
      const nm = el('div', {class: 'nm'}, a, p.label);
      el('small', {}, nm, p.count ? inr0(p.value) : (p.status === 'DISPATCHED' ? 'none in period' : 'nothing here'));
      if (p.status === 'ON_HOLD' && p.count) el('span', {class: 'pill warning'}, nm, '⏸ needs stock');
      if (p.status === 'SUBMITTED' && p.count) el('span', {class: 'pill warning'}, nm, '● approve');
      const tr = el('div', {class: 'track', 'aria-hidden': 'true'}, a); el('i', {style: {width: (p.count / mx * 100) + '%'}}, tr);
    });
  }

  // =====================================================================
  // Run explorer: cost build-up, cost per packet by run, planned vs actual
  function runExplorer(D) {
    const sel = clear($('#runSel'));
    document.querySelector('#p-run .runbar').style.display = D.runs.length ? '' : 'none';
    document.querySelector('#p-run .dgrid .c6:last-child').style.display = D.runs.length ? '' : 'none';
    $('#cppHead').style.display = D.runs.length ? '' : 'none';
    if (!D.runs.length) {
      clear($('#runBig')); clear($('#costList')); clear($('#cppChart')); clear($('#varChart'));
      el('div', {class: 'empty'}, clear($('#costBar')), 'No production runs yet. Post a run under Production to see cost per packet and variance here.');
      return;
    }
    state.run = Math.min(state.run, D.runs.length - 1);
    D.runs.forEach((r, i) => el('option', {value: i}, sel, `${r.number} · ${dShort(r.date)} · ${r.product}`));
    sel.value = state.run;
    const r = D.runs[state.run];
    $('#runLink').href = '/production/' + r.id;
    $('#runPrev').disabled = state.run >= D.runs.length - 1; $('#runNext').disabled = state.run <= 0;

    const big = clear($('#runBig'));
    [['Cost per packet', inr(r.per_packet)], ['Selling price', inr(r.sale_price)], ['Margin', inr(r.margin) + ' · ' + pct(r.margin_bp, false)],
      ['Good packets', `${r.actual} of ${r.planned}`]].forEach(([k, v], i) => {
      const d = el('div', {}, big, k); el('b', {style: i === 2 ? {color: r.margin > 0 ? css('--good-ink') : css('--crit-ink')} : {}}, d, v);
    });

    // stacked bar: cost parts per packet + margin up to selling price
    const box = clear($('#costBar'));
    const W = Math.max(box.clientWidth, 300), H = 64, gap = 2;
    const svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Cost build-up of one packet'}, box);
    const defs = el('defs', {}, svg);
    const pat = el('pattern', {id: 'hatch', width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)'}, defs);
    el('rect', {width: 6, height: 6, fill: document.documentElement.dataset.theme === 'dark' ? '#0f2a16' : '#e3f6e6'}, pat); el('line', {x1: 0, y1: 0, x2: 0, y2: 6, stroke: css('--good'), 'stroke-width': 2}, pat);
    const total = Math.max(r.sale_price, r.per_packet) || 1, sx = v => v / total * W;
    let x = 0;
    const parts = r.parts.filter(p => p.per_pkt > 0);
    parts.forEach((p, i) => {
      const w = Math.max(1, sx(p.per_pkt) - gap);
      const color = css(SERIES[r.parts.indexOf(p)]);
      const rect = el('rect', {x, y: 8, width: w, height: 34, fill: color, rx: i === 0 ? 4 : 0}, svg);
      hover(rect, e => showTip(e, p.name, [{k: 'Per packet', v: inr(Math.round(p.per_pkt)), color}, {k: 'Whole run', v: inr(p.total)}, {k: 'Share of cost', v: (p.total / r.total * 100).toFixed(1) + '%'}]));
      if (w > 44) el('text', {x: x + w / 2, y: 30, 'text-anchor': 'middle', 'font-size': 11, fill: ['--s4'].includes(SERIES[r.parts.indexOf(p)]) ? '#0b0b0b' : '#fff', 'pointer-events': 'none'}, svg, '₹' + (p.per_pkt / 100).toFixed(2));
      x += sx(p.per_pkt);
    });
    if (r.margin > 0) {
      const w = sx(r.margin) - 1;
      const rect = el('rect', {x, y: 8, width: w, height: 34, fill: 'url(#hatch)', rx: 4, stroke: css('--good'), 'stroke-width': 1}, svg);
      hover(rect, e => showTip(e, 'Margin', [{k: 'Per packet', v: inr(r.margin)}, {k: 'Margin %', v: pct(r.margin_bp, false)}]));
      if (w > 60) el('text', {x: x + w / 2, y: 30, 'text-anchor': 'middle', 'font-size': 12, 'font-weight': 600, fill: css('--good-ink'), 'pointer-events': 'none'}, svg, 'Margin ' + inr(r.margin));
    }
    el('text', {x: 0, y: 58, 'font-size': 11, fill: css('--ink2')}, svg, '₹0');
    el('text', {x: sx(r.per_packet), y: 58, 'font-size': 11, fill: css('--ink'), 'text-anchor': sx(r.per_packet) > W - 80 ? 'end' : 'middle'}, svg, 'cost ' + inr(r.per_packet));
    if (r.sale_price > r.per_packet) el('text', {x: W, y: 58, 'font-size': 11, fill: css('--ink2'), 'text-anchor': 'end'}, svg, 'price ' + inr(r.sale_price));

    const list = clear($('#costList'));
    r.parts.forEach((p, i) => {
      const d = el('div', {}, list); el('i', {class: 'sw', style: {background: css(SERIES[i])}}, d);
      d.appendChild(document.createTextNode(p.name)); el('span', {class: 'v'}, d, inr(Math.round(p.per_pkt)));
      el('span', {class: 'p'}, d, r.total ? (p.total / r.total * 100).toFixed(0) + '%' : '');
    });

    cppChart(D); varChart(r);
  }

  function cppChart(D) {
    const box = clear($('#cppChart')), runs = D.runs.slice().reverse(), n = runs.length;
    const W = Math.max(box.clientWidth, 300), H = 120, m = {l: 44, r: 6, t: 14, b: 20};
    const svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Cost per packet by run'}, box);
    const vals = runs.map(r => r.per_packet), mn = Math.min(...vals), mx = Math.max(...vals);
    const lo = Math.max(0, Math.floor((mn - (mx - mn || 100) * 0.6) / 100) * 100), hi = Math.ceil((mx + (mx - mn || 100) * 0.2) / 100) * 100;
    const y = v => m.t + (H - m.t - m.b) * (1 - (v - lo) / (hi - lo || 1));
    const ax = el('g', {class: 'axis'}, svg);
    [lo, (lo + hi) / 2, hi].forEach(v => { el('line', {class: 'gridl', x1: m.l, x2: W - m.r, y1: y(v), y2: y(v)}, ax); el('text', {x: m.l - 6, y: y(v) + 4, 'text-anchor': 'end'}, ax, '₹' + (v / 100).toFixed(0)); });
    const bw = Math.min(34, (W - m.l - m.r) / n - 4);
    runs.forEach((r, i) => {
      const cx = m.l + (i + .5) * (W - m.l - m.r) / n, sel = D.runs.indexOf(r) === state.run;
      const g = el('g', {style: 'cursor:pointer', 'aria-label': `${r.number} cost per packet ${inr(r.per_packet)}`}, svg);
      el('rect', {x: cx - bw / 2 - 3, y: m.t, width: bw + 6, height: H - m.t - m.b, fill: 'transparent'}, g);
      el('rect', {x: cx - bw / 2, y: y(r.per_packet), width: bw, height: y(lo) - y(r.per_packet), rx: 4, fill: css('--s1'), opacity: sel ? 1 : .35}, g);
      if (sel || n <= 6) el('text', {x: cx, y: y(r.per_packet) - 4, 'text-anchor': 'middle', 'font-size': 10.5, fill: css('--ink')}, g, (r.per_packet / 100).toFixed(2));
      if (n <= 8 || i % Math.ceil(n / 8) === 0) el('text', {x: cx, y: H - 5, 'text-anchor': 'middle', 'font-size': 10, fill: css('--ink2')}, g, dShort(r.date));
      hover(g, e => showTip(e, r.number + ' · ' + dShort(r.date), [{k: 'Cost / packet', v: inr(r.per_packet), color: css('--s1')}, {k: 'Yield', v: `${r.actual}/${r.planned} (${pct(r.yield_bp)})`}, {k: 'Margin', v: pct(r.margin_bp, false)}]));
      g.addEventListener('click', () => { state.run = D.runs.indexOf(r); runExplorer(D); });
      g.addEventListener('keydown', e => { if (e.key === 'Enter') { state.run = D.runs.indexOf(r); runExplorer(D); } });
    });
  }

  function varChart(r) {
    const box = clear($('#varChart')), rows = r.variance, tol = r.tolerance_bp;
    const W = Math.max(box.clientWidth, 300), rh = 40, m = {l: 150, r: 120, t: 22, b: 10}, H = m.t + rows.length * rh + m.b;
    const svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Planned versus actual variance per material'}, box);
    const lim = Math.max(tol * 3, ...rows.map(v => Math.abs(v.bp))) * 1.1;
    const iw = W - m.l - m.r, cx = m.l + iw / 2, sx = bp => bp / lim * (iw / 2);
    el('rect', {x: cx - sx(tol), y: m.t - 6, width: sx(tol) * 2, height: rows.length * rh + 2, fill: css('--band'), rx: 4}, svg);
    [-tol, tol].forEach(t => el('line', {x1: cx + sx(t), x2: cx + sx(t), y1: m.t - 6, y2: m.t + rows.length * rh - 4, stroke: css('--bandline'), 'stroke-dasharray': '3 3'}, svg));
    el('text', {x: cx, y: 12, 'text-anchor': 'middle', 'font-size': 11, fill: css('--ink2')}, svg, `±${(tol / 100).toFixed(0)}% tolerance`);
    el('line', {x1: cx, x2: cx, y1: m.t - 6, y2: m.t + rows.length * rh - 4, stroke: css('--ink'), opacity: .5}, svg);
    rows.forEach((v, i) => {
      const yy = m.t + i * rh, g = el('g', {class: 'vrow', 'aria-label': `${v.name} ${pct(v.bp)}`}, svg);
      el('rect', {x: 0, y: yy - 4, width: W, height: rh - 2, fill: 'transparent'}, g);
      el('text', {x: m.l - 10, y: yy + 16, 'text-anchor': 'end', fill: css('--ink'), 'font-weight': i === 0 ? 600 : 400}, g, v.name);
      const w = Math.abs(sx(v.bp)), color = v.bp < 0 ? css('--neg') : css('--pos');
      if (v.bp !== 0) el('rect', {x: v.bp < 0 ? cx - w : cx, y: yy + 4, width: Math.max(w, 2), height: 18, rx: 4, fill: color}, g);
      else el('circle', {cx, cy: yy + 13, r: 4, fill: css('--ink2')}, g);
      el('text', {x: W - m.r + 8, y: yy + 12, fill: css('--ink'), 'font-weight': 600}, g, pct(v.bp));
      el('text', {x: W - m.r + 8, y: yy + 27, 'font-size': 11, fill: v.flag ? css('--crit-ink') : css('--good-ink')}, g, v.flag ? '⚠ beyond tolerance' : '✓ within tolerance');
      hover(g, e => showTip(e, v.name, [{k: 'Planned', v: v.planned}, {k: 'Actual', v: v.actual}, {k: 'Variance', v: pct(v.bp), color}, {k: 'Status', v: v.flag ? '⚠ flagged' : '✓ ok'}]));
    });
  }
  $('#runSel').addEventListener('change', e => { state.run = +e.target.value; runExplorer(state.data); });
  $('#runPrev').addEventListener('click', () => { state.run++; runExplorer(state.data); });
  $('#runNext').addEventListener('click', () => { state.run--; runExplorer(state.data); });

  // =====================================================================
  // Stock health
  const STATUS = {
    good: ['✓', 'Healthy'], warning: ['!', 'Getting low'], critical: ['✕', 'Reorder now'],
    fg_good: ['✓', 'Covers orders'], fg_warning: ['!', 'Tight'], fg_critical: ['✕', 'Short for orders'],
  };
  function stock(D) {
    const box = clear($('#stock'));
    const rows = D.stock.filter(s => state.kind === 'ALL' || s.kind === state.kind);
    if (!rows.length) { el('div', {class: 'empty'}, box, 'No items'); return; }
    const KIND = {FG: 'Finished goods', RAW: 'Raw material', PACK: 'Packaging'};
    rows.forEach(s => {
      const a = el('a', {class: 'srow', href: `/reports/stock_ledger?item_id=${s.id}&from=2000-01-01&to=${D.range.to}`}, box);
      const nm = el('div', {class: 'nm'}, a, s.name); el('small', {}, nm, KIND[s.kind]);
      const scale = Math.max(s.qty, s.ref * 2, 1);
      const tr = el('div', {class: 'strack'}, a);
      const fill = el('i', {style: {width: '0%', background: css(s.status === 'good' ? '--good' : s.status === 'warning' ? '--warn' : '--crit'), transition: 'width .7s ease'}}, tr);
      requestAnimationFrame(() => { fill.style.width = Math.max(1.5, s.qty / scale * 100) + '%'; });
      if (s.ref) el('b', {style: {left: `calc(${s.ref / scale * 100}% - 1px)`}, title: s.ref_label}, tr);
      const st = STATUS[(s.kind === 'FG' ? 'fg_' : '') + s.status];
      const right = el('div', {class: 'sval'}, a); el('div', {}, right, s.qty_label);
      el('span', {class: 'pill ' + s.status}, right, st[0] + ' ' + st[1]);
      hover(a, e => showTip(e, s.name, [{k: 'On hand', v: s.qty_label}, {k: 'Stock value', v: inr(s.value)}, {k: 'Avg rate', v: inr(s.avg_rate) + '/' + s.unit},
        {k: s.kind === 'FG' ? 'Pending orders' : 'Reorder level', v: s.ref_label.replace(/^(pending orders|reorder at) /, '')}].concat(s.reserved ? [{k: 'Reserved', v: s.reserved + ' pkt'}] : [])));
    });
  }
  document.querySelectorAll('#stockFilter .chip').forEach(b => b.addEventListener('click', () => {
    state.kind = b.dataset.k; document.querySelectorAll('#stockFilter .chip').forEach(x => x.setAttribute('aria-pressed', x === b)); stock(state.data);
  }));

  // =====================================================================
  // Receivables ageing (stacked bars)
  function ageing(D) {
    const box = clear($('#ageChart')), rows = D.ageing.slice().sort((a, b) => b.total - a.total);
    tableView($('#p-age'), [{t: 'Customer'}].concat(AGE_LBL.map(t => ({t, n: 1}))).concat([{t: 'Total', n: 1}]),
      rows.map(r => [r.customer].concat(r.buckets.map(inr)).concat([inr(r.total)])));
    if (!rows.length) { el('div', {class: 'empty'}, box, '🎉 Nobody owes anything right now'); return; }
    const W = Math.max(box.clientWidth, 300), rh = 36, m = {l: 150, r: 86, t: 4}, H = m.t + rows.length * rh;
    const svg = el('svg', {viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', 'aria-label': 'Outstanding by customer and age'}, box);
    const mx = Math.max(...rows.map(r => r.total)), iw = W - m.l - m.r, sx = v => v / mx * iw;
    rows.forEach((r, i) => {
      const yy = m.t + i * rh;
      const g = el('g', {style: 'cursor:pointer'}, svg);
      el('text', {x: m.l - 10, y: yy + 19, 'text-anchor': 'end', 'font-size': 12.5, fill: css('--ink')}, g, r.customer.length > 22 ? r.customer.slice(0, 21) + '…' : r.customer);
      let x = m.l;
      const segs = r.buckets.map((v, j) => ({v, j})).filter(s => s.v > 0);
      segs.forEach((s, k) => {
        const w = Math.max(2, sx(s.v) - (k < segs.length - 1 ? 2 : 0));
        const last = k === segs.length - 1;
        const rect = el('rect', {x, y: yy + 6, width: w, height: 20, fill: css(AGE[s.j]), rx: last ? 4 : 0}, g);
        hover(rect, e => showTip(e, r.customer, [{k: AGE_LBL[s.j], v: inr(s.v), color: css(AGE[s.j])}, {k: 'Total due', v: inr(r.total)}]));
        x += sx(s.v);
      });
      el('text', {x: x + 8, y: yy + 20, 'font-size': 12, 'font-weight': 600, fill: css('--ink')}, g, inrShort(r.total));
      g.addEventListener('click', () => { location.href = '/payments'; });
    });
  }

  // =====================================================================
  function plan(D) {
    const box = clear($('#plan'));
    if (!D.plan.length) { el('div', {class: 'empty'}, box, 'No pending orders'); return; }
    D.plan.forEach(p => {
      const d = el('div', {class: 'plan'}, box);
      el('div', {class: 'bn', style: {color: p.short ? css('--crit-ink') : css('--good-ink')}}, d, p.short ? String(p.batches ?? '?') : '✓');
      const t = el('div', {}, d);
      el('b', {}, t, p.item);
      el('div', {class: 'muted'}, t, p.short ? `make ${p.batches} batch${p.batches > 1 ? 'es' : ''} · short ${p.short} pkt (pending ${p.pending}, in stock ${p.on_hand})`
        : `stock ${p.on_hand} pkt covers ${p.pending} pending`);
    });
    if (D.plan.some(p => p.short)) { const a = el('a', {class: 'btn', href: '/production', style: {marginTop: '.3rem'}}, box, 'Go to production →'); }
  }
  const ACT_ICON = {order: '🧾', invoice: '₹', production_run: '🏭', payment: '⇣', purchase: '🚚', overhead: '⚙', bom: '📋', item: '📦', order_line: '✎'};
  function activity(D) {
    const ul = clear($('#activity'));
    if (!D.activity.length) { el('li', {class: 'empty'}, ul, 'Nothing yet'); return; }
    D.activity.forEach(a => {
      const li = el('li', {}, ul);
      el('span', {class: 'dot', 'aria-hidden': 'true'}, li, ACT_ICON[a.entity] || '•');
      const body = el('div', {}, li);
      el('b', {}, body, a.who + ' ');
      if (a.link) el('a', {href: a.link}, body, a.text); else body.appendChild(document.createTextNode(a.text));
      el('time', {datetime: a.ts, title: a.ts}, body, ago(a.ts));
    });
  }

  // =====================================================================
  function leaderboard(D) {
    const ul = clear($('#board')), L = D.leaderboard;
    $('#lbHint').textContent = 'Invoiced in ' + new Date(L.month + '-01T00:00:00').toLocaleDateString('en-IN', {month: 'long', year: 'numeric'}) + ' vs target';
    if (!L.rows.length) { el('li', {class: 'empty'}, ul, 'No salesmen'); return; }
    const medal = ['🥇', '🥈', '🥉'];
    L.rows.forEach((r, i) => {
      const li = el('li', {}, ul);
      el('span', {class: 'rk'}, li, medal[i] || String(i + 1));
      const nm = el('div', {}, li); el('b', {}, nm, r.name); el('div', {class: 'muted'}, nm, `${r.invoices} invoices · ${r.shops} shops · ${r.orders} orders`);
      const v = el('div', {style: {textAlign: 'right'}}, li); el('b', {}, v, inr0(r.sales));
      el('div', {class: 'muted'}, v, r.target ? `${r.pct}% of ${inrShort(r.target)}` : 'no target');
      const pr = el('div', {class: 'prog'}, li); const fill = el('i', {style: {width: '0%'}}, pr);
      requestAnimationFrame(() => { fill.style.width = Math.min(100, r.pct || 0) + '%'; });
    });
  }
  function render() {
    const D = state.data; if (!D) return;
    const h = new Date().getHours();
    $('#hello').textContent = (h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening') + ', ' + (window.DASH_USER || '');
    $('#subtitle').textContent = `${dLong(D.range.from)}${D.range.from !== D.range.to ? ' – ' + dLong(D.range.to) : ''}`;
    kpis(D); salesChart(D); pipeline(D); runExplorer(D); stock(D); ageing(D); leaderboard(D); plan(D); activity(D);
  }
  async function load() {
    document.querySelectorAll('#range button').forEach(b => b.setAttribute('aria-pressed', b.dataset.r === state.range));
    try {
      const r = await fetch('/api/dashboard?range=' + state.range, {credentials: 'same-origin'});
      if (r.redirected || r.status === 401 || r.status === 302) { location.href = '/login'; return; }
      state.data = await r.json();
      render();
      $('#updated').textContent = 'Updated ' + new Date().toLocaleTimeString('en-IN', {hour: '2-digit', minute: '2-digit'});
    } catch (e) { $('#updated').textContent = '⚠ Could not refresh (offline?)'; }
  }
  document.querySelectorAll('#range button').forEach(b => b.addEventListener('click', () => {
    state.range = b.dataset.r; try { localStorage.setItem('dash_range', state.range); } catch (e) {} load();
  }));
  $('#refresh').addEventListener('click', load);
  setInterval(() => { if ($('#auto').checked && !document.hidden) load(); }, 60000);
  window.addEventListener('themechange', render);
  let rt; window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(render, 150); });
  load();
})();
