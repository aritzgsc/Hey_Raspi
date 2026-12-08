import { glyph, emptyView } from './design.js';
import { folded } from './panel-controls.js';

const problems = new Set(['FAILED', 'UNKNOWN', 'PARTIAL', 'UNAVAILABLE', 'EXPIRED', 'DENIED']);
const time = (ts) =>
  new Date(ts).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' });
const day = (ts) => new Date(ts).toLocaleDateString('es-ES', { day: 'numeric', month: 'short' });
const categories = { all: 'Todo', ok: 'Aplicadas', issue: 'Incidencias', other: 'Otros sucesos' };

export function activityFeed(main, entries, c, events, states) {
  const { esc } = c,
    commands = new Map(),
    groups = [];
  for (const row of entries) {
    let info = {};
    try {
      info = JSON.parse(row.detail) || {};
    } catch {}
    const id = row.event === 'command.state' && info.cmd_id;
    if (id && commands.has(id)) {
      commands.get(id).steps.push({ row, info });
      continue;
    }
    const category = problems.has(info.state) ? 'issue' : info.state === 'APPLIED' ? 'ok' : 'other';
    const item = { row, info, category, steps: [{ row, info }] };
    groups.push(item);
    if (id) commands.set(id, item);
  }
  main.insertAdjacentHTML(
    'beforeend',
    '<section class="audit-workbench"><div class="audit-lenses" role="group" aria-label="Resultado de la actividad"></div><div class="collection-toolbar"><label class="search-field">' +
      glyph('search') +
      '<input type="search" aria-label="Buscar actividad" placeholder="Persona, canal o suceso"></label><select aria-label="Filtrar canal"><option value="">Todos los canales</option>' +
      [...new Set(entries.map((e) => e.channel))]
        .map((v) => '<option>' + esc(v) + '</option>')
        .join('') +
      '</select></div><div id="integrity-status" role="status"></div><div class="activity-list"></div><div class="audit-pages"><button type="button" data-prev>Anterior</button><output aria-live="polite"></output><button type="button" data-next>Siguiente</button></div></section>'
  );
  const q = (s) => main.querySelector(s),
    results = q('.activity-list'),
    search = q('[aria-label="Buscar actividad"]'),
    channel = q('[aria-label="Filtrar canal"]');
  let selected = 'all',
    page = 0;
  const name = (e) => events[e.row.event] || e.row.event;
  const state = (e) =>
    states[e.info.state] ||
    { PARTIAL: 'Parcial', UNAVAILABLE: 'Sin respuesta' }[e.info.state] ||
    'Registrado';
  function draw() {
    const query = folded(search.value.trim());
    const matching = groups.filter(
      (g) =>
        (!channel.value || channel.value === g.row.channel) &&
        folded([name(g), g.row.actor, g.row.channel, state(g), g.info.name].join(' ')).includes(
          query
        )
    );
    const filtered = matching.filter((g) => selected === 'all' || g.category === selected);
    for (const b of main.querySelectorAll('[data-lens]')) {
      const key = b.dataset.lens;
      b.setAttribute('aria-pressed', String(key === selected));
      b.querySelector('strong').textContent =
        key === 'all' ? matching.length : matching.filter((g) => g.category === key).length;
    }
    const pages = Math.max(1, Math.ceil(filtered.length / 6));
    page = Math.min(page, pages - 1);
    results.innerHTML = filtered.length
      ? filtered
          .slice(page * 6, page * 6 + 6)
          .map((g) => {
            const label = name(g) + (g.info.name ? ' · ' + g.info.name : '');
            return (
              '<details class="audit-entry" data-result="' +
              g.category +
              '"><summary><i aria-hidden="true"></i><span><strong>' +
              esc(label) +
              '</strong><small>' +
              esc(g.row.actor) +
              ' · ' +
              esc(g.row.channel) +
              '</small></span><b>' +
              esc(state(g)) +
              '</b><time>' +
              day(g.row.ts) +
              ' · ' +
              time(g.row.ts) +
              '</time></summary><ol>' +
              [...g.steps]
                .reverse()
                .map(
                  (e) =>
                    '<li><time>' +
                    time(e.row.ts) +
                    '</time> ' +
                    esc(e.info.state ? state(e) : name(e)) +
                    '</li>'
                )
                .join('') +
              '</ol></details>'
            );
          })
          .join('')
      : emptyView('activity', 'Sin actividad coincidente', 'Prueba otro filtro.');
    q('.audit-pages output').textContent = filtered.length
      ? 'Página ' + (page + 1) + ' de ' + pages
      : '';
    q('[data-prev]').disabled = page === 0;
    q('[data-next]').disabled = page === pages - 1;
    q('.audit-pages').hidden = pages <= 1;
  }
  for (const [key, text] of Object.entries(categories)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.lens = key;
    b.innerHTML = '<strong></strong><span>' + text + '</span>';
    q('.audit-lenses').append(b);
    b.onclick = () => {
      selected = key;
      page = 0;
      draw();
    };
  }
  search.oninput = channel.onchange = () => {
    page = 0;
    draw();
  };
  q('[data-prev]').onclick = () => {
    page--;
    draw();
  };
  q('[data-next]').onclick = () => {
    page++;
    draw();
  };
  draw();
}
