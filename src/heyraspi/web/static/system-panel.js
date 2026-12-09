import { viewHeader, emptyView } from './design.js';

const n = (value, digits = 0) =>
  new Intl.NumberFormat('es-ES', { maximumFractionDigits: digits }).format(value);
const clock = (ts) =>
  new Date(ts * 1000).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' });
const gb = (bytes) => n(bytes / 1073741824, 1) + ' GiB';

function trend(samples, key, seconds) {
  const isCPU = key === 'cpu',
    value = (s) =>
      isCPU
        ? s.cpu_percent
        : s.ram_total_mb > 0 && s.ram_used_mb != null
          ? (100 * s.ram_used_mb) / s.ram_total_mb
          : null;
  const tail = samples.at(-1),
    latest = tail && value(tail);
  if (!tail) return '<p>Esperando la primera lectura del equipo.</p>';
  const start = tail.ts - seconds,
    x = (ts) => 5 + ((ts - start) * 590) / seconds,
    y = (v) => 81 - v * 0.75;
  let previous,
    lines = '',
    dots = '';
  const values = [];
  for (const s of samples) {
    if (s.ts < start) continue;
    const v = value(s);
    if (!Number.isFinite(v)) {
      previous = null;
      continue;
    }
    values.push(v);
    const px = x(s.ts),
      py = y(v);
    if (previous && s.ts - previous.ts <= 18)
      lines += 'M' + x(previous.ts) + ' ' + y(value(previous)) + ' L' + px + ' ' + py + ' ';
    dots +=
      '<circle cx="' +
      px +
      '" cy="' +
      py +
      '" r="2.4"><title>' +
      clock(s.ts) +
      ' · ' +
      n(v, 1) +
      ' %</title></circle>';
    previous = s;
  }
  return (
    '<div class="resource-dial"><svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="32" cy="32" r="26"/><circle class="dial-level" cx="32" cy="32" r="26" pathLength="100" stroke-dasharray="' +
    (Number.isFinite(latest) ? latest : 0) +
    ' 100"/></svg><strong class="monitor-value">' +
    (Number.isFinite(latest) ? n(latest, 1) + '<small> %</small>' : 'Sin lectura') +
    '</strong></div>' +
    '<span class="monitor-meta">' +
    (isCPU
      ? Number.isFinite(latest)
        ? 'Uso de los procesadores'
        : 'Esperando dos lecturas próximas del procesador'
      : tail.ram_used_mb != null
        ? n(tail.ram_used_mb / 1024, 1) + ' de ' + n(tail.ram_total_mb / 1024, 1) + ' GiB en uso'
        : 'Memoria del equipo') +
    '</span>' +
    '<svg class="host-plot" viewBox="0 0 600 88" role="img" aria-label="Uso de ' +
    (isCPU ? 'CPU' : 'memoria') +
    ' en porcentaje durante ' +
    (seconds === 60 ? 'el último minuto' : 'los últimos diez minutos') +
    '"><path class="plot-grid" d="M0 6h600 M0 43.5h600 M0 81h600"/><path class="plot-line" d="' +
    lines +
    '"/>' +
    dots +
    '</svg>' +
    '<div class="plot-axis"><span>' +
    clock(start) +
    '</span><span>0–100 %</span><span>' +
    clock(tail.ts) +
    '</span></div>' +
    (values.length
      ? '<p class="range-reading">Mínimo <b>' +
        n(Math.min(...values), 1) +
        ' %</b> · Máximo <b>' +
        n(Math.max(...values), 1) +
        ' %</b></p>'
      : '')
  );
}

export async function systemPanel(main, c) {
  const { api, esc } = c;
  main.innerHTML = viewHeader(
    'system',
    'Sistema',
    'Recursos del equipo y resultado de las órdenes de la casa.'
  );
  if (c.me.role !== 'admin') {
    main.insertAdjacentHTML(
      'beforeend',
      emptyView(
        'shield',
        'Estado reservado',
        'Una persona administradora puede consultar este equipo.'
      )
    );
    return;
  }
  const [metrics, report, activity, bench, voice] = await Promise.all([
    api('/system/metrics'),
    api('/system/monitor'),
    api('/system/commands?hours=24'),
    api('/bench/results').catch(() => ({ items: [], failed: true })),
    api('/system/voice-timings').catch(() => ({ turns: null }))
  ]);
  if (!main.isConnected) return;
  const stamp = document.createElement('div');
  stamp.className = 'system-stamp';
  main.querySelector('.view-hero .section-art')?.replaceWith(stamp);
  const options = (choices, attr, active) =>
    choices
      .map(
        ([id, label]) =>
          '<button type="button" ' +
          attr +
          '="' +
          id +
          '" aria-pressed="' +
          (id === active) +
          '">' +
          label +
          '</button>'
      )
      .join('');
  main.insertAdjacentHTML(
    'beforeend',
    '<div class="system-console"><section class="monitor-card host-meter"><header><div><small>Equipo de Raspi</small><h2>' +
      esc(metrics.machine) +
      '</h2></div><div class="panel-segments">' +
      options(
        [
          ['cpu', 'CPU'],
          ['ram', 'RAM']
        ],
        'data-resource',
        'cpu'
      ) +
      '</div></header><div data-trend></div><div class="panel-segments monitor-window" role="group" aria-label="Intervalo de las lecturas">' +
      options(
        [
          ['60', '1 min'],
          ['600', '10 min']
        ],
        'data-window',
        '600'
      ) +
      '</div><div class="monitor-foot"><div class="disk-stats"><span data-disk></span><meter data-capacity min="0" max="100" aria-label="Espacio ocupado del disco"></meter></div><button type="button" data-pause aria-pressed="false">Pausar lecturas</button></div><small data-sample-status role="status"></small></section>' +
      '<section class="monitor-card"><header><div><small>Control de la casa</small><h2>Resultado de las órdenes</h2></div><div class="panel-segments">' +
      options(
        [
          ['6', '6 h'],
          ['24', '24 h']
        ],
        'data-period',
        '24'
      ) +
      '</div></header><div data-orders></div><button type="button" data-activity-link>Ver actividad</button></section></div>' +
      '<section class="voice-turns"><header><div><small>Del micrófono al final de la respuesta</small><h2>Tiempo de voz</h2></div><button type="button" data-voice-refresh>Actualizar</button></header><div data-voice-times></div></section><section class="monitor-services"><h2>Servicios</h2><div>' +
      [
        ['Voz', metrics.voice_label, 'audio'],
        ['Decisiones', metrics.selector, 'audio'],
        ['Conversación', metrics.model, 'audio'],
        ['Telegram', metrics.telegram, 'people']
      ]
        .map(
          ([label, status, tab]) =>
            '<button type="button" data-setting="' +
            tab +
            '"><strong>' +
            label +
            '</strong><span>' +
            esc(status) +
            '</span><b aria-hidden="true">↗</b></button>'
        )
        .join('') +
      '</div></section>' +
      '<details class="monitor-bench"><summary>Mediciones de laboratorio</summary>' +
      (bench.items.length
        ? '<p>' +
          esc(bench.target) +
          '</p><div class="table-wrap"><table><thead><tr><th>Experimento</th><th>Variante</th><th>Mediana</th></tr></thead><tbody>' +
          bench.items
            .map(
              (r) =>
                '<tr><td>' +
                esc(r.experiment) +
                '</td><td>' +
                esc(r.variant || r.reason || '') +
                '</td><td>' +
                (Number.isFinite(r.median_s) ? n(r.median_s, 3) + ' s' : 'Sin medida') +
                '</td></tr>'
            )
            .join('') +
          '</tbody></table></div>'
        : bench.failed
          ? '<p>No se pudieron leer los ensayos.</p>'
          : '<p>Todavía no hay ensayos guardados.</p>') +
      '</details>'
  );
  const root = main.querySelector('.system-console'),
    q = (s) => root.querySelector(s);
  let data = report,
    key = 'cpu',
    seconds = 600,
    paused = false,
    period = 24,
    timer,
    revision = 0,
    selected = null,
    buckets = activity.hours;
  const paint = () => {
    q('[data-trend]').innerHTML = trend(data.samples, key, seconds);
    const ts = data.samples.at(-1)?.ts;
    stamp.textContent =
      (paused ? 'En pausa' : 'Última lectura') +
      (ts ? ' · ' + new Date(ts * 1000).toLocaleTimeString('es-ES') : '');
    q('[data-disk]').textContent = data.disk
      ? 'Disco · ' + gb(data.disk.free) + ' libres de ' + gb(data.disk.total)
      : 'Disco sin lectura';
    const capacity = q('[data-capacity]');
    capacity.hidden = !data.disk?.total;
    if (!capacity.hidden) capacity.value = 100 * (1 - data.disk.free / data.disk.total);
    const temp = data.samples.at(-1)?.temperature_c;
    if (Number.isFinite(temp)) q('[data-disk]').textContent += ' · ' + n(temp, 1) + ' °C';
  };
  function showOrders() {
    const total = (b) => b.applied + b.issues + b.other;
    const count = buckets.reduce((s, b) => s + total(b), 0),
      peak = Math.max(1, ...buckets.map(total));
    const issues = buckets.reduce((s, b) => s + b.issues, 0),
      ok = buckets.reduce((s, b) => s + b.applied, 0);
    q('[data-orders]').innerHTML =
      '<strong class="monitor-value">' +
      n(ok) +
      '<small> / ' +
      n(count) +
      '</small></strong><span class="monitor-meta">Órdenes aplicadas · ' +
      issues +
      ' con incidencias</span><div class="command-columns">' +
      buckets
        .map(
          (b) =>
            '<button type="button" data-hour="' +
            b.ts +
            '" aria-pressed="' +
            (b.ts === selected) +
            '" aria-label="' +
            clock(b.ts) +
            ' · ' +
            total(b) +
            ' órdenes"><i></i><i></i><i></i></button>'
        )
        .join('') +
      '</div><div class="plot-axis"><span>' +
      clock(buckets[0].ts) +
      '</span><span>' +
      clock(buckets.at(-1).ts) +
      '</span></div><div class="order-legend"><span>Aplicadas</span><span>Incidencias</span><span>Otros estados</span></div><p data-hour-detail aria-live="polite"></p>';
    for (const [index, column] of root.querySelectorAll('[data-hour]').entries()) {
      const b = buckets[index];
      [b.other, b.issues, b.applied].forEach((count, i) => {
        column.children[i].style.height = (100 * count) / peak + '%';
      });
    }
    const detail = () => {
      const b = buckets.find((item) => item.ts === selected);
      q('[data-hour-detail]').textContent = b
        ? clock(b.ts) +
          ' · ' +
          b.applied +
          ' aplicadas, ' +
          b.issues +
          ' con incidencias y ' +
          b.other +
          ' en otros estados.'
        : count
          ? 'Toca una hora para ver el desglose.'
          : 'Todavía no hay órdenes registradas en este periodo.';
    };
    detail();
    for (const b of root.querySelectorAll('[data-hour]'))
      b.onclick = () => {
        selected = Number(b.dataset.hour);
        for (const el of root.querySelectorAll('[data-hour]'))
          el.setAttribute('aria-pressed', String(el === b));
        detail();
      };
  }
  function showVoice(turns) {
    const host = main.querySelector('[data-voice-times]');
    if (!turns) {
      host.textContent =
        'No se pudieron leer los tiempos de voz. Pulsa Actualizar para volver a intentarlo.';
      return;
    }
    if (!turns.length) {
      host.innerHTML =
        '<p>Aún no hay peticiones manuales de voz con duración registrada.</p><button type="button" data-voice-settings>Abrir voz y audio</button>';
      host.querySelector('button').onclick = () => c.goto('Ajustes', 'audio');
      return;
    }
    const sorted = turns.map((t) => t.seconds).sort((a, b) => a - b),
      i = Math.floor(sorted.length / 2);
    const median = sorted.length % 2 ? sorted[i] : (sorted[i - 1] + sorted[i]) / 2,
      max = Math.max(0.01, ...sorted);
    host.innerHTML =
      '<p><strong>' +
      n(median, 1) +
      ' s de mediana</strong> · ' +
      turns.length +
      ' peticiones manuales</p><div class="voice-bars">' +
      turns
        .map(
          (t, index) =>
            '<button type="button" data-turn="' +
            index +
            '" aria-label="' +
            esc(new Date(t.ts).toLocaleString('es-ES')) +
            ' · ' +
            n(t.seconds, 1) +
            ' segundos"><i></i></button>'
        )
        .join('') +
      '</div><output></output>';
    const pick = (b) => {
      const t = turns[Number(b.dataset.turn)];
      host.querySelector('output').textContent =
        new Date(t.ts).toLocaleString('es-ES') + ' · ' + n(t.seconds, 1) + ' s';
      for (const el of host.querySelectorAll('[data-turn]'))
        el.setAttribute('aria-pressed', String(b === el));
    };
    const bars = host.querySelectorAll('[data-turn]');
    for (const [index, b] of bars.entries()) {
      b.firstElementChild.style.height = Math.max(2, (turns[index].seconds / max) * 100) + '%';
      b.onclick = () => pick(b);
    }
    pick(bars[bars.length - 1]);
  }
  showVoice(voice.turns);
  main.querySelector('[data-voice-refresh]').onclick = async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    try {
      const res = await api('/system/voice-timings');
      if (b.isConnected) showVoice(res.turns);
    } catch (err) {
      if (b.isConnected) c.fail(err);
    } finally {
      b.disabled = false;
    }
  };
  paint();
  showOrders();
  for (const b of root.querySelectorAll('[data-resource]'))
    b.onclick = () => {
      key = b.dataset.resource;
      for (const el of root.querySelectorAll('[data-resource]'))
        el.setAttribute('aria-pressed', String(el === b));
      paint();
    };
  for (const b of root.querySelectorAll('[data-window]'))
    b.onclick = () => {
      seconds = Number(b.dataset.window);
      for (const el of root.querySelectorAll('[data-window]'))
        el.setAttribute('aria-pressed', String(el === b));
      paint();
    };
  async function orders(next) {
    period = next;
    const ticket = ++revision;
    try {
      const res = await api('/system/commands?hours=' + next);
      if (!root.isConnected || ticket !== revision) return;
      buckets = res.hours;
      for (const el of root.querySelectorAll('[data-period]'))
        el.setAttribute('aria-pressed', String(Number(el.dataset.period) === period));
      showOrders();
    } catch (error) {
      if (root.isConnected && ticket === revision) c.fail(error);
    }
  }
  for (const b of root.querySelectorAll('[data-period]'))
    b.onclick = () => orders(Number(b.dataset.period));
  for (const b of main.querySelectorAll('[data-setting]'))
    b.onclick = () => c.goto('Ajustes', b.dataset.setting);
  q('[data-activity-link]').onclick = () => c.goto('Actividad');
  let lastOrders = Date.now(),
    busy = false;
  const schedule = () => {
    clearTimeout(timer);
    if (root.isConnected && !paused) timer = setTimeout(poll, 5000);
  };
  async function poll() {
    if (!root.isConnected || paused || busy) return;
    if (document.hidden) {
      schedule();
      return;
    }
    busy = true;
    try {
      const next = await api('/system/monitor');
      if (!root.isConnected || paused) return;
      data = next;
      paint();
      q('[data-sample-status]').textContent = '';
      if (Date.now() - lastOrders >= 60000) {
        lastOrders = Date.now();
        await orders(period);
      }
    } catch {
      if (root.isConnected)
        q('[data-sample-status]').textContent =
          'Lectura interrumpida. Se conserva la última muestra.';
    } finally {
      busy = false;
      schedule();
    }
  }
  q('[data-pause]').onclick = (e) => {
    paused = !paused;
    paint();
    e.currentTarget.setAttribute('aria-pressed', String(paused));
    e.currentTarget.textContent = paused ? 'Reanudar lecturas' : 'Pausar lecturas';
    clearTimeout(timer);
    if (!paused) poll();
  };
  schedule();
}
