import { directGesture, limit, objectMenu, turned } from './plan-interaction.js';
import { pieces, round } from './plan-pieces.js';

export function wirePlanObjects({
  svg,
  plan,
  selection,
  select,
  remember,
  redraw,
  edit,
  entities,
  scaleY,
  snap,
  notify
}) {
  const entityNames = new Map(entities.map((e) => [e.entity_id, e.name]));
  const groups = svg.querySelectorAll('[data-piece],[data-map-entity]');
  const at = (e) =>
    new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
  for (const group of groups) {
    const room = plan.rooms.find((r) => r.id === group.closest('[data-room]').dataset.room);
    const id = group.dataset.mapEntity || group.dataset.piece,
      isPin = !!group.dataset.mapEntity;
    const item = isPin
      ? plan.placements.find((p) => p.entity_id === id)
      : room.pieces.find((p) => p.id === id);
    if (!item) continue;
    const title = isPin ? entityNames.get(id) || id : pieces[item.kind][0];
    const picked = selection?.room === room.id && selection?.id === id;
    group.classList.toggle('studio-picked', picked);
    group.setAttribute('role', 'button');
    group.setAttribute('aria-label', title);
    group.setAttribute('tabindex', picked ? '0' : '-1');
    function pick() {
      select(room.id, id);
    }
    function change(fn) {
      remember();
      fn();
      redraw();
    }
    function menu(e) {
      pick();
      svg.querySelectorAll('.studio-picked').forEach((n) => n.classList.remove('studio-picked'));
      group.classList.add('studio-picked');
      objectMenu(group, e, title, [
        ['Girar 90°', () => change(() => (item.angle = turned(item.angle, 90)))],
        ['Girar −90°', () => change(() => (item.angle = turned(item.angle, -90)))],
        ['Editar en la estancia', () => edit(room.id, isPin ? '' : id, isPin ? id : '')],
        !isPin && [
          'Duplicar pieza',
          () => {
            if (room.pieces.length >= 100) {
              notify('La estancia ya tiene cien piezas.');
              return;
            }
            change(() => {
              const copy = {
                ...item,
                id: 'p_' + crypto.randomUUID().slice(0, 8),
                x: limit(item.x + 3, 0, 100),
                y: limit(item.y + 3, 0, 100)
              };
              room.pieces.push(copy);
              select(room.id, copy.id);
            });
          }
        ],
        !plan.controls?.some((c) => c.entity_id === id) && [
          isPin ? 'Quitar del plano' : 'Retirar pieza',
          () =>
            change(() => {
              if (isPin) plan.placements = plan.placements.filter((p) => p !== item);
              else room.pieces = room.pieces.filter((p) => p !== item);
              select(room.id, '');
            })
        ]
      ]);
    }
    group.oncontextmenu = (e) => {
      e.preventDefault();
      e.stopPropagation();
      menu(e);
    };
    group.onclick = (e) => e.stopPropagation();
    group.onkeydown = (e) => {
      if (e.ctrlKey || e.metaKey) return;
      e.stopPropagation();
      if (['Enter', 'ContextMenu', 'F10'].includes(e.key)) {
        e.preventDefault();
        menu();
        return;
      }
      if (e.key.toLowerCase() === 'r') {
        e.preventDefault();
        change(() => (item.angle = turned(item.angle, e.shiftKey ? -15 : 15)));
      }
    };
    group.onpointerdown = (e) => {
      if (e.button !== 0 || e.altKey) return;
      const origin = at(e),
        wx = room.x + (room.width * item.x) / 100,
        wy = room.y + (room.height * item.y) / 100;
      const transform = group.getAttribute('transform') || '';
      directGesture(e, svg, {
        select() {
          pick();
          const host = svg.parentElement;
          redraw();
          host.querySelector('.studio-picked')?.focus({ preventScroll: true });
        },
        menu,
        cancel: redraw,
        move(ev) {
          const pt = at(ev),
            dx = pt.x - origin.x,
            dy = pt.y - origin.y;
          const unit = isPin ? 1 : 1000 / (plan.width_m || 20);
          group.setAttribute(
            'transform',
            'translate(' + dx / unit + ' ' + dy / unit + ') ' + transform
          );
        },
        commit(ev) {
          const pt = at(ev),
            x = wx + (pt.x - origin.x) / 10,
            y = wy + (pt.y - origin.y) / scaleY;
          const dest = plan.rooms.findLast(
            (r) => x >= r.x && x <= r.x + r.width && y >= r.y && y <= r.y + r.height
          );
          if (!dest) {
            redraw();
            notify('Suelta el objeto dentro de una estancia.');
            return;
          }
          if (!isPin && dest !== room && dest.pieces.length >= 100) {
            redraw();
            notify('La estancia ya tiene cien piezas.');
            return;
          }
          change(() => {
            if (isPin) item.room_id = dest.id;
            else if (dest !== room) {
              room.pieces = room.pieces.filter((p) => p !== item);
              if (dest.pieces.some((p) => p.id === item.id))
                item.id = 'p_' + crypto.randomUUID().slice(0, 8);
              dest.pieces.push(item);
            }
            const grid = (n, span, metres) =>
              round(
                limit(
                  snap
                    ? ((Math.round(n * metres * 10) / (metres * 10)) * 100) / span
                    : (n * 100) / span,
                  0,
                  100
                )
              );
            item.x = grid(x - dest.x, dest.width, plan.width_m / 100);
            item.y = grid(y - dest.y, dest.height, (plan.depth_m ?? plan.width_m * 0.65) / 100);
            select(dest.id, isPin ? id : item.id);
          });
        }
      });
    };
  }
}
