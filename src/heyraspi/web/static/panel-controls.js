export const folded = (text) =>
  String(text || '')
    .normalize('NFD')
    .replace(/\p{M}+/gu, '')
    .toLocaleLowerCase('es');
export function equipmentState(e) {
  const s = e.state || {};
  if (e.availability === 'offline') return 'Sin respuesta';
  if (e.availability === 'panel') return 'Abrir panel vinculado';
  if (e.class_ === 'light' && typeof s.on === 'boolean') return s.on ? 'Encendida' : 'Apagada';
  if (e.class_ === 'sensor' && Number.isFinite(s.temperature))
    return s.temperature.toLocaleString('es-ES') + ' °C';
  if (e.class_ === 'cover' && Number.isFinite(s.position)) return s.position + ' % abierta';
  if (e.class_ === 'tv' && typeof s.on === 'boolean') return s.on ? 'Encendido' : 'Apagado';
  if (e.class_ === 'speaker' && typeof s.playing === 'boolean')
    return s.playing ? 'Reproduciendo' : 'En pausa';
  return 'Sin lectura';
}
export function timerClocks(host) {
  const clocks = host.querySelectorAll('[data-due]');
  if (!clocks.length) return;
  function tick() {
    if (!host.isConnected || !clocks[0].isConnected) return;
    let running = false;
    for (const el of clocks) {
      const left = Math.max(0, Math.ceil(Number(el.dataset.due) - Date.now() / 1000));
      running ||= left > 0;
      el.textContent = left
        ? Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0')
        : 'Tiempo cumplido';
    }
    if (running) setTimeout(tick, 1000);
  }
  tick();
}
export function memoryControls(main, c) {
  const grid = main.querySelector('.memory-grid'),
    notes = [...main.querySelectorAll('.memory-note')];
  const panel = document.createElement('div');
  panel.className = 'note-controls';
  if (c.me.role !== 'guest') {
    panel.innerHTML =
      '<form data-new-note><label>Guardar una preferencia<input name="text" required maxlength="2000" placeholder="Por ejemplo, prefiero la luz cálida"></label><button class="primary">Guardar en mi memoria</button><span role="status"></span></form>';
    const form = panel.querySelector('form');
    form.onsubmit = async (event) => {
      event.preventDefault();
      const input = form.elements.text,
        button = form.querySelector('button'),
        status = form.querySelector('[role=status]');
      if (!input.value.trim()) return;
      button.disabled = true;
      try {
        const result = await c.api('/memory', 'POST', { text: input.value.trim() });
        if (result.state !== 'APPLIED') throw Error(result.text);
        await c.reload();
        c.toast('Preferencia guardada.');
      } catch (error) {
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    };
  }
  const form = panel.querySelector('form');
  if (form) {
    const header = main.querySelector('.view-hero');
    header.querySelector('.section-art')?.remove();
    header.append(form);
  }
  if (notes.length) {
    panel.insertAdjacentHTML(
      'beforeend',
      '<label>Buscar en mi memoria<input type="search" placeholder="Nombre, lugar o preferencia"></label><output></output>'
    );
    const search = panel.querySelector('[type=search]'),
      out = panel.querySelector('output');
    const order = document.createElement('select');
    order.setAttribute('aria-label', 'Orden de los recuerdos');
    order.add(new Option('Más recientes', 'recent'));
    order.add(new Option('Más antiguos', 'old'));
    out.before(order);
    order.onchange = () =>
      grid.append(...(order.value === 'recent' ? notes : [...notes].reverse()));
    search.oninput = () => {
      let count = 0;
      for (const note of notes) {
        note.hidden = !folded(note.querySelector('p').textContent).includes(
          folded(search.value.trim())
        );
        if (!note.hidden) count++;
      }
      out.textContent = count + ' de ' + notes.length;
    };
    search.oninput();
  }
  if (panel.childElementCount)
    (grid || main.querySelector('.privacy-note')).insertAdjacentElement(
      grid ? 'beforebegin' : 'afterend',
      panel
    );
}
export function settingControls(main, c) {
  const profile = main.querySelector('#personal-form');
  const saved = () =>
    Object.fromEntries(
      [...profile.elements]
        .filter((e) => e.name)
        .map((e) => [e.name, e.type === 'checkbox' ? e.checked : e.value])
    );
  let baseline = saved();
  const back = document.createElement('button');
  back.type = 'button';
  back.textContent = 'Deshacer vista previa';
  back.hidden = true;
  profile.querySelector('.settings-save').append(back);
  function compare() {
    back.hidden = JSON.stringify(saved()) === JSON.stringify(baseline);
  }
  profile.addEventListener('change', compare);
  profile.addEventListener('click', () => queueMicrotask(compare));
  back.onclick = () => {
    for (const [k, v] of Object.entries(baseline)) {
      const el = profile.elements[k];
      if (el.type === 'checkbox') el.checked = v;
      else el.value = v;
    }
    profile.dispatchEvent(new Event('change'));
  };
  profile.addEventListener('appearance-saved', () => {
    baseline = saved();
    compare();
  });
  if (c.me.role !== 'admin') return;
  const form = main.querySelector('#preferences-form'),
    home = main.querySelector('#settings-home');
  const clear = document.createElement('button');
  clear.type = 'button';
  clear.textContent = 'Usar solo la ciudad';
  home.querySelector('.button-row').append(clear);
  clear.onclick = () => {
    form.elements.latitude.value = form.elements.longitude.value = '';
    form.elements.city.focus();
    main.querySelector('#location-status').textContent =
      'Se usará la ciudad cuando guardes los cambios.';
  };
  const audio = main.querySelector('#settings-audio'),
    presets = document.createElement('div');
  presets.className = 'panel-segments';
  presets.setAttribute('aria-label', 'Velocidad de lectura');
  for (const [label, v] of [
    ['Pausada', 0.85],
    ['Natural', 1],
    ['Rápida', 1.2]
  ]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.onclick = () => {
      const speed = form.elements.speed;
      speed.value = v;
      speed.dispatchEvent(new Event('input', { bubbles: true }));
    };
    presets.append(b);
  }
  function rate() {
    for (const [i, b] of [...presets.children].entries())
      b.setAttribute(
        'aria-pressed',
        String(Number(form.elements.speed.value) === [0.85, 1, 1.2][i])
      );
  }
  form.elements.speed.addEventListener('input', rate);
  rate();
  audio.querySelector('.form-grid').after(presets);
  const people = main.querySelector('#settings-people .scope-head'),
    list = document.createElement('details');
  list.className = 'house-members';
  list.innerHTML = '<summary>Cuentas de esta casa</summary><ul></ul>';
  people.after(list);
  async function members() {
    if (!list.open) return;
    const ul = list.querySelector('ul');
    try {
      const rows = await c.api('/people');
      ul.replaceChildren(
        ...rows.map((row) => {
          const li = document.createElement('li');
          li.textContent =
            (row.display_name || row.username) +
            ' · ' +
            ({ admin: 'Administrador', member: 'Miembro', guest: 'Invitado' }[row.role] ||
              row.role);
          return li;
        })
      );
    } catch {
      ul.textContent = 'No se pudieron leer las cuentas. Cierra y vuelve a abrir la lista.';
    }
  }
  list.ontoggle = members;
  main.addEventListener('account-added', members);
}

export function sectionPicker(anchor, title, groups, onSelect) {
  const nav = document.createElement('div');
  nav.className = 'section-picker';
  nav.setAttribute('role', 'group');
  nav.setAttribute('aria-label', title);
  const choices = ['Todo', ...Object.keys(groups)];
  const buttons = choices.map((label) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.setAttribute('aria-pressed', String(label === 'Todo'));
    b.onclick = () => {
      for (const [key, nodes] of Object.entries(groups)) {
        for (const node of nodes)
          node.toggleAttribute('data-section-hidden', label !== 'Todo' && label !== key);
      }
      for (const other of buttons) other.setAttribute('aria-pressed', String(other === b));
      onSelect?.(label);
    };
    nav.append(b);
    return b;
  });
  anchor.after(nav);
}
