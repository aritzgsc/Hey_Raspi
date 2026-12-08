import { glyph } from './design.js';

const tools = [
  ['survey', 'sensor', 'Revisar estancia'],
  ['locate', 'search', 'Localizar dispositivo'],
  ['shopping', 'basket', 'Lista de la compra'],
  ['scenes', 'light', 'Ambientes de luz'],
  ['timer', 'timer', 'Temporizador']
];

export function companionKit(ctx, dialog, { plan, room = null, visit = null }) {
  const allRooms = plan.rooms;
  const placements = new Map(plan.placements.map((p) => [p.entity_id, p.room_id]));
  const entities = ctx.entities.map((e) => ({ ...e, room_id: placements.get(e.entity_id) }));
  const available = tools.filter(
    ([id]) =>
      (visit || id !== 'locate') && (ctx.me.role !== 'guest' || ['survey', 'locate'].includes(id))
  );
  const d = dialog('Mochila de Raspi', '<section class="kit"></section>');
  const kit = d.querySelector('.kit'),
    esc = ctx.esc;
  function menu() {
    kit.innerHTML =
      '<div class="kit-tools">' +
      available
        .map(
          ([id, icon, label]) =>
            '<button data-tool="' +
            id +
            '"><span>' +
            glyph(icon) +
            '</span><strong>' +
            label +
            '</strong>' +
            glyph('arrow') +
            '</button>'
        )
        .join('') +
      '</div>';
    for (const b of kit.querySelectorAll('[data-tool]')) b.onclick = () => open(b.dataset.tool);
  }
  function open(tool) {
    const [, icon, label] = available.find(([name]) => name === tool);
    kit.innerHTML =
      '<div class="kit-head"><button aria-label="Volver a la mochila">←</button>' +
      glyph(icon) +
      '<h3>' +
      label +
      '</h3></div><div class="kit-body"></div>';
    const back = kit.querySelector('button');
    back.onclick = () => {
      menu();
      kit.querySelector('[data-tool="' + tool + '"]').focus();
    };
    back.focus({ preventScroll: true });
    const body = kit.querySelector('.kit-body');
    const render = async () => {
      if (tool === 'locate') {
        const pins = entities.filter((e) => visit.can(e.entity_id));
        body.innerHTML =
          '<label>Buscar en la maqueta<input type="search" placeholder="Dispositivo o estancia"></label><div class="kit-inventory"></div>';
        const list = body.lastElementChild,
          input = body.querySelector('input');
        const filter = (text) =>
          text
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLowerCase();
        const paint = () => {
          list.replaceChildren();
          for (const e of pins.filter((e) =>
            filter(e.name + ' ' + e.area).includes(filter(input.value))
          )) {
            const b = document.createElement('button');
            b.textContent = e.name + ' · ' + e.area;
            b.onclick = () => {
              d.close();
              visit.go(e.entity_id);
            };
            list.append(b);
          }
          if (!list.children.length)
            list.textContent = pins.length
              ? 'No hay coincidencias.'
              : 'Coloca un dispositivo en el plano o en el escaneo para localizarlo.';
        };
        input.oninput = paint;
        paint();
        return;
      }
      if (tool === 'survey') {
        const live = await ctx.api('/entities');
        if (!body.isConnected) return;
        body.innerHTML =
          '<label>Zona<select><option value="">Toda la casa</option>' +
          allRooms
            .map((r) => '<option value="' + esc(r.id) + '">' + esc(r.name) + '</option>')
            .join('') +
          '</select></label><div class="kit-survey" aria-live="polite"></div>';
        const select = body.querySelector('select'),
          area = body.lastElementChild;
        if (allRooms.some((r) => r.id === room)) select.value = room;
        const paint = () => {
          const local = live.filter(
            (e) => !select.value || placements.get(e.entity_id) === select.value
          );
          area.innerHTML =
            local
              .map((e) => {
                const ok = e.availability === 'online',
                  s = e.state || {};
                const reading = !ok
                  ? 'Sin conexión'
                  : e.class_ === 'light'
                    ? s.on
                      ? 'Encendida'
                      : 'Apagada'
                    : [
                        Number.isFinite(s.temperature) ? s.temperature + ' °C' : '',
                        Number.isFinite(s.humidity) ? s.humidity + ' % humedad' : ''
                      ]
                        .filter(Boolean)
                        .join(' · ') || 'Sin lectura';
                return (
                  '<div>' +
                  glyph(e.class_ === 'light' ? 'light' : 'sensor') +
                  '<span>' +
                  esc(e.name) +
                  '</span><strong>' +
                  esc(reading) +
                  '</strong></div>'
                );
              })
              .join('') || '<p>No hay módulos registrados en esta zona.</p>';
        };
        select.onchange = paint;
        paint();
        return;
      }
      if (tool === 'scenes') {
        const live = ctx.me.role === 'admin' ? await ctx.api('/entities') : [];
        if (!body.isConnected) return;
        const lights = live.filter((e) => e.class_ === 'light' && e.availability === 'online');
        body.innerHTML =
          '<div class="kit-scenes"></div>' +
          (ctx.me.role === 'admin' && lights.length
            ? '<details><summary>Guardar las luces como ambiente</summary><form class="scene-record"><label>Nombre del ambiente<input name="name" required maxlength="48" placeholder="Por ejemplo, Cine"></label><fieldset><legend>Luces que se recordarán</legend>' +
              lights
                .map(
                  (e) =>
                    '<label class="check-row"><input type="checkbox" name="lights" value="' +
                    esc(e.entity_id) +
                    '" ' +
                    (!room || placements.get(e.entity_id) === room ? 'checked' : '') +
                    '>' +
                    esc(e.name) +
                    '</label>'
                )
                .join('') +
              '</fieldset><button class="primary">Guardar ambiente</button></form></details>'
            : '') +
          '<p role="status"></p>';
        const status = body.querySelector('[role=status]');
        async function paint() {
          const items = await ctx.api('/home/scenes');
          if (!body.isConnected) return;
          const list = body.querySelector('.kit-scenes');
          list.replaceChildren();
          for (const item of items) {
            const row = document.createElement('div'),
              title = document.createElement('strong'),
              hint = document.createElement('small'),
              play = document.createElement('button');
            title.textContent = item.name;
            hint.textContent =
              item.changes.length + (item.changes.length === 1 ? ' luz' : ' luces');
            play.textContent = 'Aplicar';
            play.ariaLabel = 'Aplicar ' + item.name;
            play.onclick = async () => {
              play.disabled = true;
              try {
                const r = await ctx.api('/home/scenes/' + item.id + '/apply', 'POST', {});
                if (r.state === 'AWAITING_CONFIRMATION') {
                  d.close();
                  ctx.showConfirmation(r);
                } else {
                  status.textContent = r.text;
                }
              } catch (e) {
                status.textContent = e.message;
              } finally {
                play.disabled = false;
              }
            };
            row.append(title, hint, play);
            if (ctx.me.role === 'admin') {
              const rm = document.createElement('button');
              rm.textContent = 'Quitar';
              rm.ariaLabel = 'Quitar ' + item.name;
              rm.onclick = () => {
                rm.textContent = 'Confirmar';
                rm.onclick = async () => {
                  rm.disabled = true;
                  try {
                    await ctx.api('/home/scenes/' + item.id, 'DELETE');
                    await paint();
                  } catch (e) {
                    status.textContent = e.message;
                    rm.disabled = false;
                  }
                };
              };
              row.append(rm);
            }
            list.append(row);
          }
          if (!items.length) list.textContent = 'Todavía no hay ambientes guardados.';
        }
        const form = body.querySelector('form');
        if (form)
          form.onsubmit = async (event) => {
            event.preventDefault();
            const data = new FormData(form),
              ids = data.getAll('lights');
            if (!ids.length) {
              status.textContent = 'Elige al menos una luz.';
              return;
            }
            const b = form.querySelector('button');
            b.disabled = true;
            try {
              const r = await ctx.api('/home/scenes', 'POST', {
                name: data.get('name'),
                lights: ids
              });
              await paint();
              form.closest('details').open = false;
              form.elements.name.value = '';
              status.textContent =
                'Ambiente guardado. Puedes decir «Activa el ambiente ' + r.name + '».';
            } catch (e) {
              status.textContent = e.message;
            } finally {
              b.disabled = false;
            }
          };
        await paint();
        return;
      }
      if (tool === 'shopping') {
        body.innerHTML =
          '<p>Compartida con la casa</p><form class="kit-compose"><label>Producto<input required maxlength="80" name="product" autocomplete="off" placeholder="Por ejemplo, café"></label><button class="primary">Apuntar</button></form><ul class="kit-list"></ul><p role="status"></p>';
        const form = body.querySelector('form'),
          list = body.querySelector('ul'),
          status = body.querySelector('[role=status]');
        let busy = false;
        const paint = (items) => {
          list.replaceChildren();
          for (const item of items) {
            const li = document.createElement('li'),
              b = document.createElement('button');
            b.setAttribute('aria-label', 'Tachar ' + item);
            b.textContent = item;
            li.append(b);
            list.append(li);
            b.onclick = () => change('/shopping/check', item);
          }
          if (!items.length) list.innerHTML = '<li>Todo comprado.</li>';
        };
        async function change(endpoint, item) {
          if (busy) return;
          busy = true;
          form.querySelector('button').disabled = true;
          try {
            const r = await ctx.api(endpoint, 'POST', { items: [item] });
            if (r.state !== 'APPLIED') throw Error(r.text);
            if (!body.isConnected) return;
            paint(r.items);
            status.textContent = r.text;
            if (endpoint === '/shopping') form.reset();
          } catch (e) {
            status.textContent = e.message;
          } finally {
            busy = false;
            form.querySelector('button').disabled = false;
          }
        }
        form.onsubmit = (e) => {
          e.preventDefault();
          const item = form.elements.product.value.trim();
          if (item) change('/shopping', item);
        };
        form.querySelector('button').disabled = true;
        const result = await ctx.api('/shopping');
        if (!body.isConnected) return;
        if (result.state !== 'APPLIED') throw Error(result.text);
        paint(result.items);
        form.querySelector('button').disabled = false;
        return;
      }
      body.innerHTML =
        '<form class="kit-compose"><label>Minutos<input type="number" name="minutes" min="1" max="1440" value="5" required></label><button class="primary">Iniciar</button></form><div class="kit-timers"></div><p role="status"></p>';
      const form = body.querySelector('form'),
        status = body.querySelector('[role=status]');
      async function refresh() {
        const entries = (await ctx.api('/timers')).filter((t) => t.state === 'pending');
        if (!body.isConnected) return;
        const list = body.querySelector('.kit-timers');
        list.innerHTML = '';
        for (const t of entries) {
          const row = document.createElement('div'),
            b = document.createElement('button');
          row.append(
            'Hasta las ' +
              new Date(t.due_at_utc * 1000).toLocaleTimeString('es-ES', {
                hour: '2-digit',
                minute: '2-digit'
              })
          );
          b.textContent = 'Cancelar';
          b.onclick = async () => {
            b.disabled = true;
            try {
              const r = await ctx.api('/timers/' + encodeURIComponent(t.id), 'DELETE');
              if (r.state !== 'APPLIED') throw Error(r.text);
              await refresh();
            } catch (e) {
              status.textContent = e.message;
              b.disabled = false;
            }
          };
          row.append(b);
          list.append(row);
        }
        if (!entries.length) list.textContent = 'Sin temporizadores activos.';
      }
      form.onsubmit = async (e) => {
        e.preventDefault();
        const b = form.querySelector('button');
        b.disabled = true;
        try {
          const r = await ctx.api('/timers', 'POST', {
            seconds: Number(form.elements.minutes.value) * 60
          });
          if (r.state !== 'APPLIED') throw Error(r.text);
          status.textContent = r.text;
          await refresh();
        } catch (err) {
          status.textContent = err.message;
        } finally {
          b.disabled = false;
        }
      };
      await refresh();
    };
    render().catch((error) => {
      if (body.isConnected) body.textContent = error.message;
    });
  }
  menu();
}
