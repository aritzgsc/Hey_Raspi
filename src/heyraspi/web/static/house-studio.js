import { companionKit } from './companion-kit.js';
import { glyph } from './design.js';
import { markerBadge } from './device-markers.js';

export function stageMarkup(full, admin) {
  if (!full)
    return '<div class="house-stage world-stage"><div class="model-viewport" data-viewport></div><div class="world-provenance"><span class="stage-source">Maqueta</span><span class="world-tip">Arrastra para girar · Rueda para acercar</span></div><p class="stage-message" role="status" hidden></p></div>';
  return `<div class="house-stage" aria-label="Maqueta de la casa">
    <div class="stage-top"><span class="stage-source">Maqueta del plano</span><div class="model-buttons">
    <button data-model="minus" aria-label="Alejar maqueta">−</button><button data-model="plus" aria-label="Acercar maqueta">+</button>
    <span class="wall-modes" role="group" aria-label="Altura de las paredes"><button data-model="cut" aria-pressed="false">Corte bajo</button><button data-model="height" aria-pressed="false">Altura real</button></span><button data-model="reset" aria-label="Restablecer vista">↺</button></div></div>
    <div class="model-viewport" data-viewport></div>
    <div class="stage-bottom"><span class="orbit-hint">Arrastra para girar · Clic central para desplazar · Rueda para acercar</span>
    ${full ? '<button data-model="layers">' + glyph('devices') + ' Capas</button>' : '<button data-model="open">Explorar plano ' + glyph('arrow') + '</button>'}</div>
    <p class="stage-message" role="status" hidden></p></div>
    ${full ? '<div class="model-actions"><button data-model="devices">' + glyph('devices') + ' Dispositivos</button><button data-model="connect">' + glyph('connections') + ' Conexiones</button>' + (admin ? '<button data-model="pin" hidden>Ubicar en maqueta</button>' : '') + '</div>' : ''}`;
}

let active;
export function scenePortrait() {
  try {
    return active?.view?.snapshot() || '';
  } catch {
    return '';
  }
}
export function closeStudio() {
  active?.dispose();
  active = null;
}
export function focusStudio(id) {
  active?.focus?.(id);
}
export function updateStudio() {
  active?.view?.update();
}

export async function mountStudio(
  main,
  ctx,
  { plan, full, dialog, selectRoom, suggested, initialRoom }
) {
  closeStudio();
  const stage = main.querySelector('.house-stage'),
    host = stage.querySelector('[data-viewport]');
  const status = stage.querySelector('.stage-message'),
    label = stage.querySelector('.stage-source');
  const control = (id) => main.querySelector('[data-model="' + id + '"]');
  const show = (message) => {
    status.hidden = !message;
    status.textContent = message;
  };
  let scene,
    placing = '';
  const session = {
    dispose() {
      scene?.dispose();
    },
    view: null
  };
  active = session;
  const html = ctx.esc;
  function entityCard(entity) {
    const d = dialog(entity.name, ctx.entityCard(entity));
    ctx.wireEntities();
    const action = d.querySelector('[data-light]');
    if (action) {
      const send = action.onclick;
      action.onclick = (event) => {
        d.close();
        send.call(action, event);
      };
    }
  }
  label.textContent = plan.rooms.length
    ? suggested
      ? 'Distribución sugerida'
      : 'Maqueta del plano'
    : 'Plano vacío';
  const show3D = async () => {
    const { houseView, categories, category } = await import('./house-view.js');
    if (!host.isConnected || active !== session) return;
    const hidden = new Set();
    let activeOnly = false;
    scene = houseView(host, {
      plan,
      entities: ctx.entities,
      full,
      onOpen: () => ctx.goto('Plano'),
      onRoom: selectRoom,
      onEntity: entityCard,
      onKit: (room, visit) => companionKit(ctx, dialog, { plan, room, visit }),
      onError: (e) => show(e.message),
      onPlacement: async (id, room_id, x, y) => {
        const placed = await ctx.api('/home/plan/placement', 'PUT', {
          entity_id: id,
          room_id,
          angle: plan.placements.find((p) => p.entity_id === id)?.angle || 0,
          x,
          y
        });
        plan.placements = plan.placements.filter((p) => p.entity_id !== id).concat(placed);
        placing = '';
        show('Dispositivo ubicado.');
        selectRoom(room_id);
      }
    });
    scene.filter(hidden);
    session.view = scene;
    session.focus = (id) => scene.focus(id);
    const selectHeight = (low) => {
      control('cut').setAttribute('aria-pressed', String(low));
      control('height').setAttribute('aria-pressed', String(!low));
    };
    if (control('cut')) {
      selectHeight(plan.dwelling === 'apartment');
      for (const [id, low] of [
        ['cut', true],
        ['height', false]
      ])
        control(id).onclick = () => {
          selectHeight(low);
          scene.walls(low);
        };
    }
    if (control('pin') && !suggested && plan.rooms.length) {
      control('pin').textContent = 'Ubicar en maqueta';
      control('pin').hidden = false;
    }
    if (initialRoom) session.focus(initialRoom);
    if (control('layers'))
      control('layers').onclick = () => {
        const d = dialog(
          'Capas de dispositivos',
          '<label class="layer-choice"><input type="checkbox" data-active-only ' +
            (activeOnly ? 'checked' : '') +
            '>Solo equipos activos</label><button data-all-layers>Mostrar todo</button><button data-no-layers>Solo plano</button>' +
            Object.entries(categories)
              .map(([key, [name]]) => {
                const count = ctx.entities.filter((e) => category(e) === key).length;
                return (
                  '<label class="layer-choice">' +
                  markerBadge(key) +
                  '<span>' +
                  name +
                  '</span><small>' +
                  count +
                  '</small><input type="checkbox" data-layer="' +
                  key +
                  '" ' +
                  (hidden.has(key) ? '' : 'checked') +
                  (count ? '' : ' disabled') +
                  '></label>'
                );
              })
              .join('')
        );
        const activeToggle = d.querySelector('[data-active-only]');
        activeToggle.onchange = () => {
          activeOnly = activeToggle.checked;
          scene.activeOnly(activeOnly);
        };
        for (const [selector, checked] of [
          ['[data-all-layers]', true],
          ['[data-no-layers]', false]
        ])
          d.querySelector(selector).onclick = () => {
            activeToggle.checked = activeOnly = false;
            scene.activeOnly(false);
            for (const box of d.querySelectorAll('[data-layer]')) {
              box.checked = checked;
              if (checked) hidden.delete(box.dataset.layer);
              else hidden.add(box.dataset.layer);
            }
            scene.filter(hidden);
          };
        for (const input of d.querySelectorAll('[data-layer]'))
          input.onchange = () => {
            if (input.checked) hidden.delete(input.dataset.layer);
            else hidden.add(input.dataset.layer);
            scene.filter(hidden);
          };
      };
    for (const [id, fn] of [
      ['plus', () => scene.zoom(1.18)],
      ['minus', () => scene.zoom(1 / 1.18)],
      [
        'reset',
        () => {
          scene.reset();
        }
      ]
    ]) {
      const b = control(id);
      if (b) b.onclick = fn;
    }
  };
  if (control('open')) control('open').onclick = () => ctx.goto('Plano');
  if (control('devices')) control('devices').onclick = () => ctx.goto('Dispositivos');
  if (control('connect')) control('connect').onclick = () => ctx.goto('Conexiones');
  if (control('pin'))
    control('pin').onclick = () => {
      const d = dialog(
        'Ubicar en la maqueta',
        '<p>Elige un dispositivo y toca su posición sobre la malla.</p>' +
          ctx.entities
            .map(
              (e) =>
                '<button data-pin-id="' +
                html(e.entity_id) +
                '">' +
                html(e.name) +
                ' · ' +
                html(e.area) +
                '</button>'
            )
            .join('') +
          (!ctx.entities.length
            ? '<p>Añade primero un dispositivo en la sección Dispositivos.</p>'
            : '') +
          (placing ? '<button data-cancel-pin>Cancelar colocación</button>' : '')
      );
      for (const b of d.querySelectorAll('[data-pin-id]'))
        b.onclick = () => {
          placing = b.dataset.pinId;
          scene.mark(placing);
          show('Toca la malla o pulsa Intro en su centro para ubicar ' + b.textContent + '.');
          d.close();
          host.querySelector('canvas')?.focus({ preventScroll: true });
        };
      d.querySelector('[data-cancel-pin]')?.addEventListener('click', () => {
        placing = '';
        scene.mark('');
        show('');
        d.close();
      });
    };
  try {
    await show3D();
  } catch (error) {
    if (!host.isConnected) return;
    show(error.message);
    host.classList.add('model-fallback');
    host.innerHTML = '<button class="fallback-plan">Abrir planta</button>';
    host.querySelector('button').onclick = () =>
      full ? main.querySelector('[data-angle="flat"]').click() : ctx.goto('Plano', 'flat');
  }
}
