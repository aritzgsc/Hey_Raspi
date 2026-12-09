import {
  families,
  components,
  measure,
  pieces,
  round,
  roomSize,
  thumbnail
} from './plan-pieces.js';

export function footprints(room, w, d) {
  return (room.pieces || [])
    .toSorted((a, b) => (a.elevation || 0) + a.height - (b.elevation || 0) - b.height)
    .map((p) => {
      const [, , , , color] = pieces[p.kind];
      const footprint = components(p.kind, p.width, p.height)
        .sort((a, b) => a.y + a.h / 2 - b.y - b.h / 2)
        .map(
          (b) =>
            '<rect x="' +
            (b.x - b.w / 2) * p.width +
            '" y="' +
            (b.z - b.d / 2) * p.depth +
            '" width="' +
            b.w * p.width +
            '" height="' +
            b.d * p.depth +
            '" fill="' +
            b.color +
            '"/>'
        )
        .join('');
      return (
        '<g data-piece="' +
        p.id +
        '" transform="translate(' +
        (p.x * w) / 100 +
        ' ' +
        (p.y * d) / 100 +
        ') rotate(' +
        p.angle +
        ')"><title>' +
        pieces[p.kind][0] +
        '</title><rect x="' +
        -p.width / 2 +
        '" y="' +
        -p.depth / 2 +
        '" width="' +
        p.width +
        '" height="' +
        p.depth +
        '" fill="' +
        color +
        '" fill-opacity=".24"/>' +
        footprint +
        '</g>'
      );
    })
    .join('');
}

import { mapNavigation } from './map-navigation.js';
import { markerSymbol, markerColor } from './device-markers.js';
import { resizeHandles, tapeLine } from './room-measures.js';
import { directGesture, limit, objectMenu, turned } from './plan-interaction.js';

export function roomBuilder({
  room,
  plan,
  entities,
  dialog,
  esc,
  remember,
  refresh,
  initialDevice,
  initialPiece,
  selectedDevice,
  openCatalog,
  createDevice
}) {
  const [w, d] = roomSize(plan, room);
  const dlg = dialog('Construir en ' + room.name, '<div class="builder direct-builder"></div>');
  const root = dlg.querySelector('.builder');
  const past = [],
    future = [];
  room.pieces ??= [];
  const walls = ['wall', 'door', 'window'];
  let selected = initialPiece || '',
    device = initialDevice || selectedDevice || '',
    pending = initialDevice ? 'device' : '',
    kind = 'sofa';
  let catalogPage = 0,
    family = '',
    palette = !!openCatalog,
    tab = 'furniture',
    properties = false,
    volume = false,
    preview,
    start = null,
    layer = plan.placements.filter((p) => p.room_id === room.id).length > 5 ? 'quiet' : 'all';
  let roomView = null;
  let ruler = false,
    tape = [],
    magnet = true;
  const quantize = (n) => (magnet ? round(Math.round(n * 20) / 20) : round(n));
  const pins = () => plan.placements.filter((p) => p.room_id === room.id);
  const lookup = (id) => entities.find((e) => e.entity_id === id);
  const name = (id) => lookup(id)?.name || id;
  const piece = () => room.pieces.find((p) => p.id === selected);
  const pin = () => pins().find((p) => p.entity_id === device);
  const target = () => piece() || pin();
  const snapshot = () => structuredClone({ pieces: room.pieces, placements: plan.placements });
  const uid = () => 'p_' + crypto.randomUUID().slice(0, 8);
  function checkpoint() {
    past.push(snapshot());
    if (past.length > 30) past.shift();
    future.length = 0;
    remember();
  }
  function changed() {
    refresh();
    render();
  }
  function restore(from, to) {
    if (!from.length) return;
    remember();
    to.push(snapshot());
    const state = from.pop();
    room.pieces = state.pieces;
    plan.placements = state.placements;
    reset();
    changed();
  }
  function reset() {
    selected = device = pending = '';
    start = null;
    ruler = false;
    tape = [];
    properties = palette = false;
  }
  function choose(p) {
    reset();
    if (p?.entity_id) device = p.entity_id;
    else selected = p?.id || '';
  }
  function act(delta) {
    if (!target()) return;
    checkpoint();
    target().angle = turned(target().angle, delta);
    changed();
  }
  function copy() {
    if (!piece() || room.pieces.length >= 100) return;
    checkpoint();
    const orig = piece(),
      p = {
        ...orig,
        id: uid(),
        x: limit(orig.x + 25 / w, 0, 100),
        y: limit(orig.y + 25 / d, 0, 100)
      };
    room.pieces.push(p);
    choose(p);
    changed();
  }
  function remove() {
    if (!target() || plan.controls?.some((c) => c.entity_id === device)) return;
    checkpoint();
    if (piece()) room.pieces = room.pieces.filter((p) => p !== piece());
    else plan.placements = plan.placements.filter((p) => p !== pin());
    reset();
    changed();
  }
  function actions(anchor, event) {
    if (!target()) return;
    objectMenu(anchor, event, piece() ? pieces[piece().kind][0] : name(device), [
      ['Girar 90°', () => act(90)],
      ['Girar −90°', () => act(-90)],
      [
        'Medidas y posición',
        () => {
          properties = true;
          render();
          root.querySelector('.builder-controls input')?.focus();
        }
      ],
      piece() && room.pieces.length < 100 && ['Duplicar pieza', copy],
      !plan.controls?.some((c) => c.entity_id === device) && [
        piece() ? 'Retirar pieza' : 'Quitar del plano',
        remove
      ]
    ]);
  }
  function plant(x, z, dims = {}) {
    if (pending === 'device') {
      if (!device) return;
      if (!plan.placements.some((p) => p.entity_id === device) && plan.placements.length >= 100) {
        message('El plano admite cien dispositivos.');
        return;
      }
      checkpoint();
      const p = plan.placements.find((p) => p.entity_id === device) || { entity_id: device };
      if (!plan.placements.includes(p)) plan.placements.push(p);
      Object.assign(p, {
        room_id: room.id,
        x: round((x / w) * 100),
        y: round((z / d) * 100),
        angle: dims.angle ?? p.angle ?? 0
      });
      choose(p);
    } else {
      if (room.pieces.length >= 100) {
        message('La estancia admite cien piezas.');
        return;
      }
      const [, width, depth, height] = pieces[kind];
      const p = {
        id: uid(),
        kind,
        width,
        depth,
        height,
        elevation: 0,
        angle: 0,
        ...dims,
        x: round((x / w) * 100),
        y: round((z / d) * 100)
      };
      checkpoint();
      room.pieces.push(p);
      choose(p);
    }
    changed();
  }
  function message(text) {
    root.querySelector('[role=status]').textContent = text;
  }
  const button = (attr, label) => '<button type="button" ' + attr + '>' + label + '</button>';
  const field = (label, key, value, min, max) =>
    '<label>' +
    label +
    '<input type="number" name="' +
    key +
    '" value="' +
    round(value) +
    '" min="' +
    min +
    '" max="' +
    max +
    '" required step="any"></label>';
  const floorFocus = () => root.querySelector('.draft-floor')?.focus({ preventScroll: true });
  function render() {
    preview?.dispose();
    preview = null;
    const p = piece(),
      v = pin(),
      current = target(),
      title = p ? pieces[p.kind][0] : v ? name(device) : '';
    const info = ruler
      ? tape.length === 1
        ? 'Toca el otro extremo.'
        : tape.length === 2
          ? 'Distancia: ' +
            measure(Math.hypot(tape[0].x - tape[1].x, tape[0].y - tape[1].y)) +
            ' m · Toca para medir otra vez.'
          : 'Toca dos puntos para medir la distancia.'
      : volume
        ? 'Arrastra para girar la maqueta.'
        : pending === 'device'
          ? 'Toca el suelo para colocar ' + name(device) + '.'
          : pending === 'piece'
            ? walls.includes(kind)
              ? start
                ? 'Marca el final del tramo.'
                : 'Marca el inicio y el final del tramo.'
              : 'Toca el suelo para colocar ' + pieces[kind][0] + '.'
            : title
              ? 'Arrastra para mover. Clic derecho o pulsación larga para ver acciones.'
              : 'Selecciona una pieza o arrástrala para moverla.';
    const display = p || {
      width: pieces[kind][1],
      depth: pieces[kind][2],
      height: pieces[kind][3],
      elevation: 0,
      angle: v?.angle || 0
    };
    const numeric = properties && (current || pending);
    const margin = Math.max(w, d) * 0.045;
    const choices = Object.keys(pieces).filter(
      (k) =>
        walls.includes(k) === (tab === 'walls') &&
        (tab !== 'furniture' || !family || families[family].includes(k))
    );
    const pinRadius = Math.max(w, d) * 0.024;
    root.innerHTML =
      '<div class="studio-ribbon">' +
      button('class="studio-add" data-add aria-expanded="' + palette + '"', '＋ Añadir') +
      (!volume
        ? button(
            'data-ruler aria-pressed="' + ruler + '" title="Medir entre dos puntos (M)"',
            'Medir'
          ) +
          button(
            'data-magnet aria-pressed="' + magnet + '" title="Ajustar a pasos de 5 cm (G)"',
            'Imán'
          )
        : '') +
      '<span class="studio-size">' +
      measure(w) +
      ' × ' +
      measure(d) +
      ' m</span><div class="builder-view">' +
      button('data-draft-view="flat" aria-pressed="' + !volume + '"', 'Dibujar') +
      button('data-draft-view="volume" aria-pressed="' + volume + '"', 'Vista 3D') +
      '</div></div>' +
      (palette
        ? '<section class="studio-catalog"><div class="builder-tabs">' +
          [
            ['furniture', 'Muebles'],
            ['walls', 'Paredes'],
            ['devices', 'Dispositivos']
          ]
            .map(([k, n]) => button('data-mode="' + k + '" aria-pressed="' + (k === tab) + '"', n))
            .join('') +
          '</div>' +
          (tab === 'devices'
            ? '<label>Dispositivo para colocar<select data-dev><option value="">Elige un dispositivo</option>' +
              entities
                .map((e) => '<option value="' + esc(e.entity_id) + '">' + esc(e.name) + '</option>')
                .join('') +
              '</select></label>' +
              (createDevice ? button('data-new-device', 'Crear dispositivo simulado') : '')
            : (tab === 'furniture'
                ? '<label>Tipo de mueble<select data-family><option value="">Todos los tipos</option>' +
                  Object.keys(families)
                    .map(
                      (f) => '<option ' + (family === f ? 'selected' : '') + '>' + f + '</option>'
                    )
                    .join('') +
                  '</select></label>'
                : '') +
              '<div class="piece-library">' +
              choices
                .slice(catalogPage * 6, catalogPage * 6 + 6)
                .map((k) =>
                  button(
                    'data-kind="' + k + '"',
                    thumbnail(k) + '<span>' + pieces[k][0] + '</span>'
                  )
                )
                .join('') +
              '</div>' +
              (choices.length > 6
                ? '<div class="catalog-pages">' +
                  button('data-prev ' + (catalogPage ? '' : 'disabled'), 'Anterior') +
                  '<span>' +
                  (catalogPage + 1) +
                  ' / ' +
                  Math.ceil(choices.length / 6) +
                  '</span>' +
                  button(
                    'data-next ' + ((catalogPage + 1) * 6 >= choices.length ? 'disabled' : ''),
                    'Siguiente'
                  ) +
                  '</div>'
                : '')) +
          '</section>'
        : '') +
      '<section class="drawing"><div class="builder-preview model-viewport" ' +
      (volume ? '' : 'hidden') +
      '></div><svg class="draft-floor" tabindex="0" role="group" aria-label="Suelo de ' +
      esc(room.name) +
      '" ' +
      (volume ? 'hidden' : '') +
      ' viewBox="' +
      [-margin, -margin, w + 2 * margin, d + 2 * margin].join(' ') +
      '">' +
      '<defs><pattern id="meter-grid" width="1" height="1" patternUnits="userSpaceOnUse"><path d="M1 0H0V1" fill="none" stroke="#909d8d" stroke-width=".018"/></pattern></defs><rect width="' +
      w +
      '" height="' +
      d +
      '" rx=".04" fill="#eeeadd" stroke="#566c60" stroke-width=".045"/><rect width="' +
      w +
      '" height="' +
      d +
      '" fill="url(#meter-grid)"/>' +
      footprints(room, w, d) +
      pins()
        .filter(
          (n) =>
            layer === 'all' ||
            n === v ||
            layer === lookup(n.entity_id)?.class_ ||
            (layer === 'quiet' && lookup(n.entity_id)?.class_ === 'sensor')
        )
        .map(
          (n) =>
            '<g data-device="' +
            esc(n.entity_id) +
            '" transform="translate(' +
            (n.x * w) / 100 +
            ' ' +
            (n.y * d) / 100 +
            ') rotate(' +
            (n.angle || 0) +
            ')"><title>' +
            esc(name(n.entity_id)) +
            '</title><g transform="scale(' +
            pinRadius +
            ')"><circle r="1" fill="' +
            markerColor(lookup(n.entity_id)?.class_) +
            '" stroke="#fff9e7" stroke-width=".13"/><path d="M-.22 -.94 L0 -1.25 .22 -.94" fill="#2e473f"/><text text-anchor="middle" y=".37" fill="#fff9e7" font-size="1.2" transform="rotate(' +
            -(n.angle || 0) +
            ')">' +
            markerSymbol(lookup(n.entity_id)?.class_) +
            '</text></g></g>'
        )
        .join('') +
      (start ? '<circle cx="' + start.x + '" cy="' + start.z + '" r=".08" fill="#be542f"/>' : '') +
      tapeLine(tape[0], tape[1], Math.max(w, d) * 0.037) +
      '</svg></section>' +
      '<div class="studio-selection"><label>Seleccionar objeto<select data-pick><option value="">Suelo de la estancia</option>' +
      room.pieces
        .map(
          (n) =>
            '<option value="' +
            n.id +
            '" ' +
            (selected === n.id ? 'selected' : '') +
            '>' +
            pieces[n.kind][0] +
            ' · ' +
            measure((n.x * w) / 100) +
            ', ' +
            measure((n.y * d) / 100) +
            ' m</option>'
        )
        .join('') +
      pins()
        .map(
          (n) =>
            '<option value="' +
            esc(n.entity_id) +
            '" ' +
            (n.entity_id === device ? 'selected' : '') +
            '>' +
            esc(name(n.entity_id)) +
            '</option>'
        )
        .join('') +
      '</select></label>' +
      (pins().length
        ? '<label>Ver dispositivos<select data-layer>' +
          [
            ['all', 'Todos'],
            ['quiet', 'Solo lecturas'],
            ['none', 'Solo muebles'],
            ...Object.entries({
              light: 'Luces',
              sensor: 'Sensores',
              tv: 'Televisores',
              cover: 'Persianas',
              speaker: 'Altavoces'
            }).filter(([k]) => pins().some((n) => lookup(n.entity_id)?.class_ === k))
          ]
            .map(
              ([k, s]) =>
                '<option value="' +
                k +
                '" ' +
                (k === layer ? 'selected' : '') +
                '>' +
                s +
                '</option>'
            )
            .join('') +
          '</select></label>'
        : '') +
      (current && !pending
        ? button('data-actions', 'Acciones')
        : pending
          ? button('data-cancel', 'Cancelar colocación')
          : '') +
      (pending ? button('data-precise', 'Colocar con medidas') : '') +
      '</div>' +
      (numeric
        ? '<form class="builder-controls">' +
          field('Desde la izquierda (m)', 'x', current ? (current.x * w) / 100 : w / 2, 0, w) +
          field('Desde arriba (m)', 'z', current ? (current.y * d) / 100 : d / 2, 0, d) +
          (!device
            ? field('Largo (m)', 'width', display.width, 0.05, 100) +
              field('Fondo (m)', 'depth', display.depth, 0.05, 100) +
              field('Altura (m)', 'height', display.height, 0.01, 10) +
              field('Sobre el suelo (m)', 'elevation', display.elevation || 0, 0, 10)
            : '') +
          field('Giro (°)', 'angle', display.angle, -360, 360) +
          '<button class="primary">Aplicar medidas</button></form>'
        : '') +
      '<p role="status" aria-live="polite">' +
      esc(info) +
      '</p><div class="builder-footer">' +
      button('data-back ' + (!past.length ? 'disabled' : ''), 'Deshacer') +
      button('data-forward ' + (!future.length ? 'disabled' : ''), 'Rehacer') +
      button('data-done', 'Volver al plano') +
      '</div>';
    const q = (s) => root.querySelector(s);
    const click = (s, fn) => {
      const b = q(s);
      if (b) b.onclick = fn;
    };
    const svg = q('.draft-floor');
    const initialBox = [-margin, -margin, w + 2 * margin, d + 2 * margin];
    const setBox = (x, y, width, height) => {
      roomView = [
        limit(x, -width * 0.88, w - width * 0.12),
        limit(y, -height * 0.88, d - height * 0.12),
        width,
        height
      ];
      svg.setAttribute('viewBox', roomView.join(' '));
    };
    if (roomView) svg.setAttribute('viewBox', roomView.join(' '));
    mapNavigation(svg, {
      start: () => [...(roomView || initialBox), svg.getScreenCTM().a],
      move: ([x, y, width, height, scale], dx, dy) =>
        setBox(x - dx / scale, y - dy / scale, width, height),
      zoom: (factor, e) => {
        const [x, y, width, height] = roomView || initialBox;
        const k = limit(width / factor, initialBox[2] / 6, initialBox[2]) / width;
        const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
        setBox(p.x + (x - p.x) * k, p.y + (y - p.y) * k, width * k, height * k);
      }
    });

    const find = (id) =>
      room.pieces.find((o) => o.id === id) || pins().find((o) => o.entity_id === id);
    const nodeFor = (o) =>
      o &&
      svg.querySelector(
        o.id ? '[data-piece="' + o.id + '"]' : '[data-device="' + CSS.escape(o.entity_id) + '"]'
      );
    const marked = nodeFor(current);
    if (marked) {
      marked.classList.add('studio-picked');
      if (v) svg.append(marked);
    }
    if (p && !pending && !ruler && !volume && !palette && !properties) {
      resizeHandles(svg, p, w, d, {
        checkpoint,
        done: changed,
        marks: quantize,
        status: message,
        footprint(temp) {
          const sample = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
          sample.innerHTML = footprints({ pieces: [temp] }, w, d);
          return sample.firstElementChild.innerHTML;
        }
      });
    }
    click('[data-ruler]', () => {
      const next = !ruler;
      reset();
      ruler = next;
      render();
      floorFocus();
    });
    click('[data-magnet]', () => {
      magnet = !magnet;
      render();
      floorFocus();
    });
    click('[data-add]', () => {
      ruler = false;
      tape = [];
      palette = !palette;
      pending = '';
      start = null;
      volume = false;
      render();
    });
    for (const b of root.querySelectorAll('[data-mode]'))
      b.onclick = () => {
        catalogPage = 0;
        tab = b.dataset.mode;
        render();
      };
    for (const b of root.querySelectorAll('[data-kind]'))
      b.onclick = () => {
        reset();
        kind = b.dataset.kind;
        pending = 'piece';
        render();
        floorFocus();
      };
    if (q('[data-dev]'))
      q('[data-dev]').onchange = (e) => {
        const id = e.target.value;
        if (id) {
          reset();
          device = id;
          pending = 'device';
          render();
          floorFocus();
        }
      };
    click('[data-new-device]', () => {
      dlg.close();
      createDevice();
    });
    if (q('[data-family]'))
      q('[data-family]').onchange = (e) => {
        catalogPage = 0;
        family = e.target.value;
        render();
      };
    if (q('[data-layer]'))
      q('[data-layer]').onchange = (e) => {
        layer = e.target.value;
        render();
      };
    q('[data-pick]').onchange = (e) => {
      choose(find(e.target.value));
      volume = false;
      render();
      floorFocus();
    };
    click('[data-actions]', (e) => actions(e.currentTarget));
    click('[data-prev]', () => {
      catalogPage--;
      render();
    });
    click('[data-next]', () => {
      catalogPage++;
      render();
    });
    click('[data-cancel]', () => {
      reset();
      render();
    });
    click('[data-precise]', () => {
      properties = !properties;
      render();
    });
    click('[data-back]', () => restore(past, future));
    click('[data-forward]', () => restore(future, past));
    click('[data-done]', () => dlg.close());
    for (const b of root.querySelectorAll('[data-draft-view]'))
      b.onclick = () => {
        volume = b.dataset.draftView === 'volume';
        palette = false;
        render();
      };
    if (volume) {
      const host = q('.builder-preview');
      import('./house-view.js')
        .then(({ houseView }) => {
          if (dlg.open && host.isConnected)
            preview = houseView(host, {
              full: true,
              interior: true,
              plan: { ...plan, rooms: [room], placements: pins() },
              entities,
              onOpen() {},
              onRoom() {},
              onEntity(e) {
                choose(find(e.entity_id));
                volume = false;
                render();
              },
              onError: message
            });
        })
        .catch(() => {
          if (host.isConnected) {
            volume = false;
            render();
            message('La vista 3D no está disponible.');
          }
        });
    }
    const form = q('form');
    if (form)
      form.onsubmit = (e) => {
        e.preventDefault();
        const { x, z, ...dims } = Object.fromEntries(
          [...new FormData(form)].map(([k, value]) => [k, Number(value)])
        );
        if (pending) {
          plant(x, z, dims);
          return;
        }
        checkpoint();
        Object.assign(target(), dims, { x: round((x / w) * 100), y: round((z / d) * 100) });
        changed();
      };
    const point = (e) =>
      new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const origin = start ? { x: start.x, y: start.z } : ruler && tape.length === 1 ? tape[0] : null;
    if (origin) {
      const guide = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      guide.setAttribute('pointer-events', 'none');
      svg.append(guide);
      svg.onpointermove = (e) => {
        if (e.pointerType === 'touch') return;
        const p = point(e);
        guide.innerHTML = tapeLine(
          origin,
          { x: limit(quantize(p.x), 0, w), y: limit(quantize(p.y), 0, d) },
          Math.max(w, d) * 0.037
        );
      };
      svg.onpointerleave = () => guide.replaceChildren();
    }
    const hit = (e) => e.target.closest('[data-piece],[data-device]');
    svg.oncontextmenu = (e) => {
      e.preventDefault();
      const el = hit(e);
      if (!el) return;
      choose(find(el.dataset.piece || el.dataset.device));
      render();
      actions(nodeForNew(), e);
    };
    const nodeForNew = () =>
      root.querySelector('.studio-picked') || root.querySelector('.draft-floor');
    svg.onpointerdown = (e) => {
      if (e.button !== 0 || !e.isPrimary) return;
      const el = hit(e),
        o = el && find(el.dataset.piece || el.dataset.device);
      if (ruler || pending || !o) {
        const pos = point(e),
          x = limit(quantize(pos.x), 0, w),
          z = limit(quantize(pos.y), 0, d);
        directGesture(e, svg, {
          move() {},
          cancel() {},
          commit() {},
          menu() {},
          select() {
            if (ruler) {
              if (tape.length === 2) tape = [];
              tape.push({ x, y: z });
              render();
              floorFocus();
              return;
            }
            if (!pending) {
              reset();
              render();
              floorFocus();
              return;
            }
            if (pending === 'piece' && walls.includes(kind)) {
              if (!start) {
                start = { x, z };
                render();
                return;
              }
              const dx = x - start.x,
                dz = z - start.z,
                len = Math.hypot(dx, dz);
              if (len < 0.05) return;
              plant((x + start.x) / 2, (z + start.z) / 2, {
                width: round(len),
                angle: round((Math.atan2(dz, dx) * 180) / Math.PI)
              });
            } else plant(x, z);
          }
        });
        return;
      }
      const origin = point(e),
        before = [o.x, o.y];
      let dest = before;
      directGesture(e, svg, {
        select() {
          choose(o);
          render();
          floorFocus();
        },
        menu(ev) {
          choose(o);
          render();
          actions(nodeForNew(), ev);
        },
        move(ev) {
          const at = point(ev);
          dest = [
            round(limit((quantize((before[0] * w) / 100 + at.x - origin.x) * 100) / w, 0, 100)),
            round(limit((quantize((before[1] * d) / 100 + at.y - origin.y) * 100) / d, 0, 100))
          ];
          el.setAttribute(
            'transform',
            'translate(' +
              (dest[0] * w) / 100 +
              ' ' +
              (dest[1] * d) / 100 +
              ') rotate(' +
              (o.angle || 0) +
              ')'
          );
        },
        commit() {
          checkpoint();
          [o.x, o.y] = dest;
          choose(o);
          changed();
          floorFocus();
        },
        cancel: render
      });
    };
    svg.onkeydown = (e) => {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || !current) return;
      const moves = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
      if (moves[e.key]) {
        checkpoint();
        const [dx, dz] = moves[e.key],
          step = e.shiftKey ? 0.5 : 0.05;
        current.x = round(limit(current.x + (dx * 100 * step) / w, 0, 100));
        current.y = round(limit(current.y + (dz * 100 * step) / d, 0, 100));
        changed();
      } else if (e.key.toLowerCase() === 'r') act(e.shiftKey ? -15 : 15);
      else if (e.key.toLowerCase() === 'd') copy();
      else if (e.key === 'Delete') remove();
      else if (['ContextMenu', 'Enter', 'F10'].includes(e.key)) {
        actions(svg);
        e.preventDefault();
        return;
      } else return;
      e.preventDefault();
      floorFocus();
    };
  }
  function keys(e) {
    if (
      e.defaultPrevented ||
      e.target.matches('input,textarea,select') ||
      dlg.querySelector(':popover-open')
    )
      return;
    if (!e.altKey && !e.ctrlKey && !e.metaKey) {
      const control = {
        m: '[data-ruler]',
        g: '[data-magnet]',
        a: '[data-add]',
        z: '[data-back]',
        y: '[data-forward]'
      }[e.key.toLowerCase()];
      if (control) {
        const el = root.querySelector(control);
        if (el) {
          e.preventDefault();
          if (!e.repeat) el.click();
        }
        return;
      }
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      restore(e.shiftKey ? future : past, e.shiftKey ? past : future);
    }
    if (
      e.key === 'Escape' &&
      (pending || palette || properties || ruler) &&
      !dlg.querySelector(':popover-open')
    ) {
      e.preventDefault();
      reset();
      render();
    }
  }
  dlg.addEventListener('keydown', keys);
  dlg.addEventListener(
    'close',
    () => {
      preview?.dispose();
      dlg.removeEventListener('keydown', keys);
    },
    { once: true }
  );
  render();
}
