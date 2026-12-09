import { pieces } from './plan-pieces.js';

const format = 'raspi.plano';
const normal = (s) =>
  s
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[_-]/g, ' ')
    .trim();
const aliases = new Map(
  Object.keys(pieces).flatMap((k) => [
    [normal(k), k],
    [normal(pieces[k][0]), k]
  ])
);
for (const [key, kind] of Object.entries({
  couch: 'sofa',
  table: 'dining',
  closet: 'wardrobe',
  puerta: 'door',
  ventana: 'window',
  tabique: 'wall',
  television: 'tv',
  lavamanos: 'vanity'
}))
  aliases.set(key, kind);

// Some CAD files export the two skins of a partition as independent groups.
function mergeWall(room, piece, spanX, spanZ, singleFaces, isFace) {
  const radians = (piece.angle * Math.PI) / 180;
  for (const other of room.pieces) {
    if (
      other.kind !== 'wall' ||
      Math.abs(other.angle - piece.angle) % 180 > 0.01 ||
      Math.abs(other.width - piece.width) > 0.02 ||
      Math.abs(other.height - piece.height) > 0.02 ||
      Math.abs(other.elevation - piece.elevation) > 0.02
    )
      continue;
    const dx = ((piece.x - other.x) * spanX) / 100;
    const dz = ((piece.y - other.y) * spanZ) / 100;
    const along = Math.abs(dx * Math.cos(radians) + dz * Math.sin(radians));
    const across = Math.abs(dz * Math.cos(radians) - dx * Math.sin(radians));
    if (along > 0.02) continue;
    if (across < 0.008 && Math.abs(other.depth - piece.depth) < 0.008) return true;
    if (isFace && singleFaces.has(other) && across >= 0.05 && across <= 0.24) {
      other.x = (other.x + piece.x) / 2;
      other.y = (other.y + piece.y) / 2;
      other.depth = across;
      singleFaces.delete(other);
      return true;
    }
  }
  return false;
}

export function objPlan(text) {
  const vertices = [],
    groups = [];
  let group;
  const fresh = (name) => ({
    name,
    min: [Infinity, Infinity, Infinity],
    max: [-Infinity, -Infinity, -Infinity],
    count: 0,
    points: new Set()
  });
  for (const line of text.split(/\r?\n/)) {
    const [type, ...args] = line.split('#')[0].trim().split(/\s+/);
    if (type === 'o' || type === 'g') {
      group = fresh(args.join(' '));
      groups.push(group);
      continue;
    }
    if (type === 'v') {
      const v = args.slice(0, 3).map(Number);
      if (v.length !== 3 || v.some((n) => !Number.isFinite(n)))
        throw Error('Hay un vértice sin coordenadas válidas.');
      vertices.push(v);
      continue;
    }
    if (type !== 'f') continue;
    if (!group) {
      group = fresh('Volumen');
      groups.push(group);
    }
    for (const face of args) {
      const i = Number(face.split('/')[0]),
        index = i < 0 ? vertices.length + i : i - 1,
        v = vertices[index];
      if (!v) throw Error('Una cara apunta a un vértice inexistente.');
      group.count++;
      for (let j = 0; j < 3; j++) {
        group.min[j] = Math.min(group.min[j], v[j]);
        group.max[j] = Math.max(group.max[j], v[j]);
      }
      if (group.points.size < 12000) group.points.add(index);
    }
  }
  const solids = groups.filter((g) => g.count);
  if (!solids.length || solids.length > 3000)
    throw Error('Se necesitan entre 1 y 3000 objetos con caras.');
  const lo = [0, 1, 2].map((j) => Math.min(...solids.map((g) => g.min[j]))),
    hi = [0, 1, 2].map((j) => Math.max(...solids.map((g) => g.max[j])));
  const width = Math.max(5, hi[0] - lo[0]),
    depth = Math.max(1, hi[2] - lo[2]);
  if (width > 100 || depth > 100 || hi[1] - lo[1] > 10)
    throw Error('Exporta en metros, con Y hacia arriba y una planta por archivo.');
  const roomRe = /^(?:room|floor|suelo|estancia|habitacion)[ :._-]+/i;
  const zones = solids.filter(
    (g) => roomRe.test(normal(g.name)) && g.max[0] - g.min[0] > 0.1 && g.max[2] - g.min[2] > 0.1
  );
  // CAD exporters sometimes replace room names with numeric mesh identifiers.
  // Only use floor plates when their footprints are separate and cover the objects.
  let detectedFloors = false;
  if (!zones.length) {
    const flat = solids.filter(
      (g) =>
        g.min[1] <= lo[1] + 0.12 &&
        g.max[1] <= lo[1] + 0.18 &&
        g.max[0] - g.min[0] >= 1 &&
        g.max[2] - g.min[2] >= 1
    );
    const separate =
      flat.length > 1 &&
      flat.length <= 30 &&
      flat.every((a, i) =>
        flat
          .slice(i + 1)
          .every(
            (b) =>
              Math.min(a.max[0], b.max[0]) - Math.max(a.min[0], b.min[0]) < 0.08 ||
              Math.min(a.max[2], b.max[2]) - Math.max(a.min[2], b.min[2]) < 0.08
          )
      );
    if (
      separate &&
      solids.every((g) =>
        flat.some((r) =>
          [0, 2].every((j) => {
            const mid = (g.min[j] + g.max[j]) / 2;
            return mid >= r.min[j] - 0.01 && mid <= r.max[j] + 0.01;
          })
        )
      )
    ) {
      zones.push(...flat);
      detectedFloors = true;
    } else zones.push({ name: 'Estancia importada', min: lo, max: hi });
  }
  if (zones.length > 30) throw Error('El plano supera el máximo de 30 estancias.');
  const colors = ['mint', 'amber', 'blue', 'rose'];
  const rooms = zones.map((g, i) => ({
    id: 'zona_' + i,
    name: detectedFloors
      ? 'Estancia ' + (i + 1)
      : g.name.replace(roomRe, '').slice(0, 50) || 'Estancia',
    color: colors[i % 4],
    x: (100 * (g.min[0] - lo[0])) / width,
    y: (100 * (g.min[2] - lo[2])) / depth,
    width: (100 * (g.max[0] - g.min[0])) / width,
    height: (100 * (g.max[2] - g.min[2])) / depth,
    perimeter: false,
    furnished: false,
    pieces: []
  }));
  const singleFaces = new WeakSet();
  for (const g of solids.filter((g) => !zones.includes(g))) {
    const x = (g.min[0] + g.max[0]) / 2,
      z = (g.min[2] + g.max[2]) / 2;
    const fits = zones
      .map((r, i) => ({ r, i }))
      .filter(
        ({ r }) =>
          x >= r.min[0] - 0.01 &&
          x <= r.max[0] + 0.01 &&
          z >= r.min[2] - 0.01 &&
          z <= r.max[2] + 0.01
      )
      .sort((a, b) => rooms[a.i].width * rooms[a.i].height - rooms[b.i].width * rooms[b.i].height);
    if (!fits.length)
      throw Error('El objeto «' + g.name + '» está fuera de las estancias. Añade un suelo debajo.');
    const { r, i } = fits[0],
      room = rooms[i],
      name = normal(g.name)
        .replace(/[. ]*\d+$/, '')
        .trim();
    const kind =
      aliases.get(name) ||
      [...aliases]
        .sort((a, b) => b[0].length - a[0].length)
        .find(([s]) => name.startsWith(s + ' '))?.[1] ||
      'custom';
    // Search footprint orientations around the vertical axis, retaining slanted furniture and partitions.
    let best = { area: Infinity };
    const pts = [...g.points].map((i) => vertices[i]);
    for (let angle = 0; angle < 90; angle++) {
      const a = (angle * Math.PI) / 180,
        c = Math.cos(a),
        s = Math.sin(a);
      let xmin = Infinity,
        xmax = -Infinity,
        zmin = Infinity,
        zmax = -Infinity;
      for (const [px, , pz] of pts) {
        const u = px * c + pz * s,
          v = -px * s + pz * c;
        xmin = Math.min(xmin, u);
        xmax = Math.max(xmax, u);
        zmin = Math.min(zmin, v);
        zmax = Math.max(zmax, v);
      }
      const w = xmax - xmin,
        d = zmax - zmin,
        area = w * d;
      if (area < best.area - 1e-8) best = { area, w, d, angle };
    }
    if (kind === 'wall' && best.d > best.w) {
      [best.w, best.d] = [best.d, best.w];
      best.angle += 90;
    }
    const piece = {
      id: 'pieza_' + room.pieces.length,
      kind,
      x: Math.min(100, Math.max(0, ((x - r.min[0]) * 100) / (r.max[0] - r.min[0]))),
      y: Math.min(100, Math.max(0, ((z - r.min[2]) * 100) / (r.max[2] - r.min[2]))),
      width: Math.max(0.05, best.w),
      depth: Math.max(0.05, best.d),
      height: Math.max(0.01, g.max[1] - g.min[1]),
      elevation: Math.max(0, g.min[1] - lo[1]),
      angle: best.angle
    };
    if (kind === 'wall') {
      const isFace = best.d < 0.008;
      if (mergeWall(room, piece, r.max[0] - r.min[0], r.max[2] - r.min[2], singleFaces, isFace))
        continue;
      if (isFace) singleFaces.add(piece);
    }
    if (room.pieces.length >= 100)
      throw Error(
        'Una estancia supera las cien piezas. Agrupa sus componentes antes de exportarla.'
      );
    room.pieces.push(piece);
  }
  if (detectedFloors) {
    const names = new Map();
    for (const room of rooms) {
      const types = new Set(room.pieces.map((p) => p.kind));
      const use = [
        ['Baño', ['shower', 'bathtub', 'toilet']],
        ['Dormitorio', ['bed', 'single']],
        ['Cocina', ['hob', 'fridge']],
        ['Salón', ['sofa', 'sectional']],
        ['Terraza', ['lounger']],
        ['Comedor', ['dining']],
        ['Estudio', ['desk']]
      ].find(([, items]) => items.some((k) => types.has(k)))?.[0];
      if (use) {
        const count = (names.get(use) || 0) + 1;
        names.set(use, count);
        room.name = count === 1 ? use : use + ' ' + count;
      }
    }
  }
  return {
    dwelling: 'apartment',
    view: 'builder',
    width_m: width,
    depth_m: depth,
    rooms,
    placements: [],
    controls: [],
    fixtures: []
  };
}

export async function readPlanFile(file) {
  const obj = /\.obj$/i.test(file.name);
  if (file.size > (obj ? 24_000_000 : 2_000_000))
    throw Error(obj ? 'El OBJ supera 24 MB.' : 'El plano supera 2 MB.');
  const text = await file.text();
  if (obj) {
    const worker = new Worker(new URL('./plan-obj-worker.js', import.meta.url), { type: 'module' });
    try {
      return await new Promise((resolve, reject) => {
        worker.onmessage = (e) =>
          e.data.error ? reject(Error(e.data.error)) : resolve(e.data.plan);
        worker.onerror = () => reject(Error('No se ha podido convertir el archivo OBJ.'));
        worker.postMessage(text);
      });
    } finally {
      worker.terminate();
    }
  }
  const packet = JSON.parse(text);
  if (packet.format !== format || packet.version !== 1 || !Array.isArray(packet.plan?.rooms))
    throw Error('Elige un plano Raspi de versión 1 o un OBJ.');
  return { ...packet.plan, view: 'builder' };
}

export function planFiles({ plan, ctx, dialog, replace }) {
  const d = dialog(
    'Archivos del plano',
    '<section class="plan-file-tools"><button data-export>Descargar plano editable</button><label>Abrir plano Raspi u OBJ<input type="file" accept=".json,.obj"></label><p>El archivo Raspi conserva estancias, muebles y equipamiento. En OBJ, usa metros, Y vertical y grupos «Suelo Cocina», «Sofá», «Pared»…</p><output aria-live="polite"></output><button class="primary" data-confirm hidden>Sustituir plano guardado</button></section>'
  );
  const confirm = d.querySelector('[data-confirm]'),
    status = d.querySelector('output');
  let draft,
    revision = 0;
  d.querySelector('[data-export]').onclick = () => {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify({ format, version: 1, plan }, null, 2)], {
        type: 'application/json'
      })
    );
    const a = document.createElement('a');
    a.href = url;
    a.download = 'Mi ' + (plan.dwelling === 'apartment' ? 'piso' : 'casa') + '.raspi.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  };
  d.querySelector('input').onchange = async (e) => {
    const file = e.target.files[0],
      ticket = ++revision;
    draft = null;
    confirm.hidden = true;
    if (!file) return;
    try {
      status.textContent = 'Leyendo el plano…';
      const candidate = await readPlanFile(file);
      const known = new Set(ctx.entities.map((e) => e.entity_id));
      let missing = 0;
      for (const f of candidate.fixtures || [])
        if (f.linked_id && !known.has(f.linked_id)) {
          f.linked_id = null;
          missing++;
        }
      const valid = await ctx.api('/home/plan/preview', 'POST', candidate);
      if (ticket !== revision) return;
      draft = valid;
      status.textContent =
        valid.rooms.length +
        ' estancias · ' +
        valid.rooms.reduce((n, r) => n + r.pieces.length, 0) +
        ' piezas · ' +
        valid.placements.length +
        ' dispositivos. ' +
        (missing ? missing + ' vínculos requieren un módulo de este hogar. ' : '') +
        'Al confirmar se sustituirá el plano actual.';
      confirm.hidden = false;
    } catch (error) {
      if (ticket === revision) status.textContent = error.message;
    }
  };
  confirm.onclick = async () => {
    if (!draft) return;
    confirm.disabled = true;
    try {
      await replace(draft);
      d.close();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      confirm.disabled = false;
    }
  };
}
