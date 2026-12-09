const kinds = {
  light: 'Luz',
  cover: 'Persiana',
  tv: 'Televisor',
  speaker: 'Altavoz',
  sensor: 'Temperatura'
};

export function fixtureSource(fixture, entities) {
  if (fixture.panel_url) return undefined;
  if (fixture.linked_id)
    return entities.find(entity => entity.entity_id === fixture.linked_id &&
      entity.class_ === fixture.kind && !entity.fixture_id);
  return entities.find(entity => entity.fixture_id === fixture.entity_id && entity.simulated === true);
}

export function fixtureConnection(fixture, source, simulation) {
  if (fixture.panel_url) return 'panel';
  if (source?.simulated === true || (!fixture.linked_id && Object.hasOwn(simulation, fixture.entity_id)))
    return 'simulation';
  if (source?.simulated === false && fixture.linked_id) return 'device';
  return 'pending';
}

export function fixtureCard(entity, source, ctx, editing) {
  const { esc } = ctx,
    state = entity.state || {},
    sim = entity.simulated;
  const name = esc(entity.name),
    id = esc(entity.entity_id),
    kind = entity.kind;
  const can = ctx.me.role !== 'guest';
  const number = (key, low, high, step, unit, label) =>
    '<form data-sim-form="' +
    id +
    '" data-action="' +
    key +
    '"><label>' +
    label +
    ' (' +
    unit +
    ')<input type="number" min="' +
    low +
    '" max="' +
    high +
    '" step="' +
    step +
    '" value="' +
    Number(state[key] ?? 0) +
    '" required></label><button>Aplicar</button></form>';
  const button = (action, text, value) =>
    '<button type="button" data-sim="' +
    id +
    '" data-action="' +
    action +
    '" ' +
    (value === undefined ? '' : 'data-value="' + value + '"') +
    '>' +
    text +
    '</button>';
  let controls = '',
    reading = '';
  if (entity.panel_url)
    controls =
      '<a href="' +
      esc(entity.panel_url) +
      '" target="_blank" rel="noopener noreferrer">Abrir panel del equipo ↗</a>';
  else if (source && (kind === 'light' || kind === 'sensor')) {
    controls = ctx.entityCard({ ...source, name: entity.name, area: entity.area });
    if (!source.fixture_id || kind === 'light') reading = '';
    else if (can) controls += number('temperature', -40, 70, 0.1, '°C', 'Lectura de prueba');
  } else if (sim) {
    if (kind === 'cover') {
      reading =
        state.position === 0
          ? 'Cerrada'
          : state.position === 100
            ? 'Abierta'
            : state.position + ' % abierta';
      if (can)
        controls =
          button('position', 'Subir', 100) +
          button('position', 'Bajar', 0) +
          number('position', 0, 100, 1, '%', 'Apertura');
    }
    if (kind === 'tv') {
      reading = state.on ? 'Encendido' : 'Apagado';
      if (can)
        controls =
          button(state.on ? 'off' : 'on', state.on ? 'Apagar' : 'Encender') +
          number('volume', 0, 100, 1, '%', 'Volumen');
    }
    if (kind === 'speaker') {
      reading = state.playing ? 'Reproducción de prueba' : 'En pausa';
      if (can)
        controls =
          button(
            state.playing ? 'pause' : 'play',
            state.playing ? 'Pausar' : 'Probar reproducción'
          ) + number('volume', 0, 100, 1, '%', 'Volumen');
    }
  } else if (!source) reading = 'Pendiente de vincular';
  if (kind === 'speaker') controls += '<a href="#Música">Abrir Música y Spotify</a>';
  const bind =
    ctx.me.role === 'admin' && !editing
      ? '<button class="fixture-link" data-fixture-binding="' +
        id +
        '">' +
        (entity.panel_url || (source && !source.simulated)
          ? 'Cambiar conexión'
          : 'Conectar dispositivo') +
        '</button>'
      : '';
  return (
    '<article class="linked-panel fixture-card" data-fixture-card="' +
    id +
    '">' +
    (source && !entity.panel_url
      ? ''
      : '<small>' +
        esc(kinds[kind]) +
        (sim ? ' · Simulado' : '') +
        '</small><h3>' +
        name +
        '</h3>') +
    (reading ? '<output>' + esc(reading) + '</output>' : '') +
    '<div class="fixture-actions">' +
    controls +
    '</div>' +
    bind +
    (ctx.me.role === 'admin' && !editing
      ? '<button type="button" class="remove-fixture" data-remove-fixture="' + id + '">Eliminar equipo</button>'
      : '') +
    '</article>'
  );
}

export function bindFixture(fixture, entities, ctx, dialog, onSaved) {
  const { esc } = ctx;
  const choices = entities.filter((e) => !e.fixture_id && e.class_ === fixture.kind);
  const d = dialog(
    'Conectar ' + fixture.name,
    '<form class="fixture-binding"><p>El punto del plano conserva su nombre y su posición.</p><label>Modo<select name="mode" aria-label="Modo"><option value="simulation">Prueba simulada</option><option value="module">Módulo registrado</option><option value="panel">Panel web del equipo</option></select></label><label data-module>Módulo<select name="module" aria-label="Módulo"><option value="">Seleccionar módulo</option>' +
      choices
        .map(
          (e) =>
            '<option value="' +
            esc(e.entity_id) +
            '">' +
            esc(e.name) +
            ' · ' +
            esc(e.area || '') +
            (e.simulated ? ' · simulado' : '') +
            '</option>'
        )
        .join('') +
      '</select></label><p data-empty>Registra el equipo en Dispositivos o indica la dirección de su panel.</p><label data-panel>Dirección del panel<input type="url" name="url" placeholder="http://equipo.local"></label><output role="status"></output><button class="primary">Guardar conexión</button></form>'
  );
  const form = d.querySelector('form'),
    f = form.elements,
    out = form.querySelector('output');
  f.mode.value = fixture.linked_id ? 'module' : fixture.panel_url ? 'panel' : 'simulation';
  f.module.value = fixture.linked_id || '';
  f.url.value = fixture.panel_url || '';
  function update() {
    const mod = f.mode.value === 'module',
      panel = f.mode.value === 'panel';
    d.querySelector('[data-module]').hidden = !mod;
    d.querySelector('[data-panel]').hidden = !panel;
    d.querySelector('[data-empty]').hidden = !mod || choices.length > 0;
    f.module.disabled = !mod;
    f.url.disabled = !panel;
    f.module.required = mod;
    f.url.required = panel;
  }
  f.mode.onchange = update;
  update();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      await ctx.api('/home/fixtures/' + encodeURIComponent(fixture.entity_id) + '/binding', 'PUT', {
        mode: f.mode.value,
        target:
          f.mode.value === 'module' ? f.module.value : f.mode.value === 'panel' ? f.url.value : null
      });
      d.close();
      await onSaved();
    } catch (error) {
      out.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
}

export function confirmFixtureRemoval(fixture, ctx, onRemoved) {
  const prompt = document.createElement('dialog');
  prompt.className = 'fixture-removal';
  prompt.setAttribute('aria-labelledby', 'fixture-removal-title');
  prompt.setAttribute('aria-describedby', 'fixture-removal-info');
  const name = ctx.esc(fixture.name);
  prompt.innerHTML = '<h2 id="fixture-removal-title">¿Eliminar «' + name + '»?</h2>' +
    '<p id="fixture-removal-info">Desaparecerá de Dispositivos y del plano de esta casa.' +
    (fixture.linked_id ? ' El módulo vinculado seguirá dado de alta.' : '') +
    (fixture.kind === 'light' ? ' Se quitarán sus acciones simuladas de los ambientes de luz.' : '') +
    '</p><p role="alert"></p><div class="dialog-actions"><button type="button" data-cancel autofocus>Cancelar</button>' +
    '<button type="button" data-confirm>Eliminar equipo</button></div>';
  document.body.append(prompt);
  const cancel = prompt.querySelector('[data-cancel]'), confirm = prompt.querySelector('[data-confirm]');
  prompt.addEventListener('close', () => prompt.remove(), {once:true});
  prompt.oncancel = event => { if (confirm.disabled) event.preventDefault(); };
  cancel.onclick = () => prompt.close();
  confirm.onclick = async () => {
    confirm.disabled = cancel.disabled = true;
    try {
      await ctx.api('/home/fixtures/' + encodeURIComponent(fixture.entity_id), 'DELETE');
    } catch (error) {
      prompt.querySelector('[role=alert]').textContent = error.message;
      confirm.disabled = cancel.disabled = false;
      return;
    }
    prompt.close();
    ctx.toast('Equipo eliminado: ' + fixture.name);
    try { await onRemoved(); } catch (error) { ctx.fail(error); }
  };
  prompt.showModal();
}

