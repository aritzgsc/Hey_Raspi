// The legacy room grid occupies 100 × 100 coordinates in a 1000 × 650 drawing.
export const meters = (plan) => (plan.width_m || 20) / 100;
export const depthMeters = (plan) => (plan.depth_m ?? (plan.width_m || 20) * 0.65) / 100;
export const round = (v) => Math.round(v * 10000) / 10000;
export const measure = (v) =>
  new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 }).format(v);
export const roomSize = (plan, r) => [
  round(r.width * meters(plan)),
  round(r.height * depthMeters(plan))
];
// label, width, depth, height in metres, material
export const pieces = {
  monitor: ['Monitor de escritorio', 0.57, 0.18, 0.44, '#515e62'],
  coatstand: ['Perchero de pie', 0.46, 0.46, 1.68, '#a58261'],
  mirror: ['Espejo de pared', 0.62, 0.05, 0.82, '#9fbdbd'],
  oven: ['Horno integrado', 0.6, 0.56, 0.6, '#545d61'],
  washer: ['Lavadora', 0.6, 0.6, 0.85, '#e1e4da'],
  floorlamp: ['Lámpara de pie', 0.38, 0.38, 1.48, '#bca06f'],
  shoeunit: ['Zapatero', 0.85, 0.26, 0.89, '#a28568'],
  taskchair: ['Silla de escritorio', 0.56, 0.57, 0.93, '#78918a'],
  sectional: ['Sofá rinconero', 3.1, 1.8, 0.85, '#688e83'],
  lounger: ['Tumbona', 0.76, 1.92, 0.62, '#c28759'],
  shower: ['Ducha', 0.95, 0.95, 2, '#9dc4c7'],
  toilet: ['Inodoro', 0.42, 0.7, 0.78, '#d8e2de'],
  soundbar: ['Barra de sonido', 1.15, 0.12, 0.09, '#344a51'],
  console: ['Mueble bajo TV', 1.85, 0.42, 0.48, '#a77953'],
  hob: ['Placa de cocina', 0.61, 0.53, 0.06, '#38484a'],
  planter: ['Jardinera', 1, 0.38, 0.62, '#66896a'],
  stool: ['Taburete', 0.42, 0.42, 0.72, '#bc8b62'],
  railing: ['Barandilla', 2, 0.09, 1.05, '#678e93'],
  custom: ['Volumen a medida', 1, 1, 1, '#ad9e81'],
  wall: ['Pared', 2, 0.12, 2.6, '#d9ccaf'],
  door: ['Paso de puerta', 1, 0.14, 2.6, '#ab7950'],
  window: ['Muro con ventana', 2, 0.16, 2.6, '#c5d5cf'],
  sofa: ['Sofá', 2.2, 0.92, 0.86, '#819887'],
  armchair: ['Butaca', 0.84, 0.83, 0.87, '#c09370'],
  bench: ['Banco', 1.4, 0.44, 0.46, '#bb936e'],
  bed: ['Cama doble', 1.6, 2, 0.92, '#9baeb5'],
  single: ['Cama individual', 0.9, 1.9, 0.85, '#aeb68e'],
  nightstand: ['Mesilla', 0.45, 0.38, 0.52, '#ba956e'],
  wardrobe: ['Armario', 1.6, 0.6, 2.1, '#ac967c'],
  shelf: ['Estantería', 0.9, 0.34, 1.8, '#977554'],
  desk: ['Escritorio', 1.4, 0.7, 0.75, '#ba9a74'],
  dining: ['Mesa de comedor', 1.8, 0.9, 0.76, '#9b7355'],
  coffee: ['Mesa de centro', 1.05, 0.6, 0.4, '#c4a180'],
  chair: ['Silla', 0.47, 0.52, 0.84, '#879a81'],
  island: ['Isla de cocina', 1.8, 0.9, 0.92, '#91a69a'],
  sink: ['Fregadero', 0.9, 0.62, 0.9, '#98a9ac'],
  fridge: ['Frigorífico', 0.7, 0.68, 1.82, '#a5b2b3'],
  bathtub: ['Bañera', 1.7, 0.75, 0.58, '#cfd9d2'],
  vanity: ['Lavabo', 0.8, 0.48, 0.85, '#bab7a3'],
  rug: ['Alfombra', 2.2, 1.55, 0.025, '#bda48c'],
  plant: ['Planta', 0.55, 0.55, 1.05, '#76916c'],
  tv: ['Televisor', 1.24, 0.28, 0.8, '#536563']
};
export const families = {
  'Salón y comedor': [
    'sectional',
    'sofa',
    'armchair',
    'coffee',
    'dining',
    'tv',
    'soundbar',
    'console',
    'chair'
  ],
  'Dormitorio y estudio': [
    'bed',
    'single',
    'nightstand',
    'wardrobe',
    'shelf',
    'desk',
    'monitor',
    'taskchair'
  ],
  Cocina: ['island', 'sink', 'fridge', 'hob', 'stool', 'washer', 'oven'],
  Baño: ['bathtub', 'vanity', 'shower', 'toilet', 'mirror'],
  Exterior: ['lounger', 'planter', 'bench', 'railing'],
  Decoración: ['plant', 'rug', 'custom', 'floorlamp', 'coatstand', 'shoeunit']
};
export function components(kind, width = pieces[kind][1], height = pieces[kind][3]) {
  const c = pieces[kind][4],
    wood = '#82634d',
    linen = '#e9ddc7',
    dark = '#455653',
    result = [];
  const box = (x, y, z, w, h, d, color = c) => result.push({ x, y, z, w, h, d, color });
  const legs = (h, spread = 0.38) => {
    for (const x of [-spread, spread])
      for (const z of [-0.35, 0.35]) box(x, h / 2, z, 0.065, h, 0.08, wood);
  };
  if (kind === 'monitor') {
    box(0, 0.04, 0, 0.49, 0.08, 1, dark);
    box(0, 0.28, -0.04, 0.09, 0.46, 0.15, dark);
    box(0, 0.65, -0.05, 1, 0.68, 0.14, dark);
    box(0, 0.65, 0.03, 0.95, 0.6, 0.03, '#95b5b7');
  } else if (kind === 'floorlamp' || kind === 'coatstand') {
    box(0, 0.035, 0, 0.8, 0.07, 0.8, wood);
    box(0, 0.49, 0, 0.085, 0.89, 0.085, wood);
    if (kind === 'floorlamp') box(0, 0.86, 0, 1, 0.27, 1, '#e6c996');
    else
      for (const [x, y, z] of [
        [0, 0.87, 0.22],
        [0.22, 0.93, 0],
        [-0.22, 0.78, 0]
      ])
        box(x, y, z, Math.abs(x) * 2 + 0.07, 0.045, Math.abs(z) * 2 + 0.07, wood);
  } else if (kind === 'mirror') {
    box(0, 0.5, 0, 1, 1, 0.88, wood);
    box(0, 0.5, 0.46, 0.92, 0.94, 0.08, '#b7d2d0');
  } else if (kind === 'washer' || kind === 'oven') {
    box(0, 0.5, 0, 1, 1, 0.94);
    box(0, 0.46, 0.48, 0.8, 0.55, 0.05, dark);
    box(0, 0.46, 0.51, 0.64, 0.42, 0.02, '#678084');
    box(0, 0.86, 0.49, 0.9, 0.12, 0.04, '#bfc7be');
  } else if (kind === 'shoeunit') {
    box(0, 0.5, 0, 1, 1, 0.94);
    for (const y of [0.27, 0.63]) box(0, y, 0.48, 0.86, 0.02, 0.06, wood);
  } else if (kind === 'taskchair') {
    box(0, 0.11, 0, 0.86, 0.055, 0.22, dark);
    box(0, 0.11, 0, 0.2, 0.055, 0.86, dark);
    box(0, 0.32, 0, 0.09, 0.42, 0.09, dark);
    box(0, 0.51, 0, 0.96, 0.12, 0.92);
    box(0, 0.77, -0.41, 0.83, 0.46, 0.15);
    for (const x of [-0.45, 0.45]) box(x, 0.64, 0.02, 0.08, 0.08, 0.6, dark);
  } else if (kind === 'railing') {
    for (const x of [-0.48, 0, 0.48]) box(x, 0.5, 0, 0.035, 1, 0.6);
    for (const y of [0.25, 0.58, 0.95]) box(0, y, 0, 1, 0.045, 0.65);
  } else if (kind === 'sectional') {
    box(0, 0.32, -0.22, 1, 0.53, 0.56);
    box(-0.32, 0.32, 0.24, 0.36, 0.53, 0.52);
    box(0, 0.72, -0.46, 1, 0.56, 0.08);
    box(-0.47, 0.65, 0, 0.06, 0.55, 1);
    for (const x of [-0.26, 0.05, 0.35]) box(x, 0.6, -0.2, 0.28, 0.1, 0.44, '#a5bcb0');
  } else if (kind === 'lounger' || kind === 'stool') {
    legs(0.46);
    box(0, 0.52, 0, 1, 0.16, 1);
    if (kind === 'lounger') box(0, 0.78, -0.32, 0.95, 0.4, 0.32, '#d8b98a');
  } else if (kind === 'shower') {
    box(0, 0.035, 0, 1, 0.07, 1, linen);
    box(0, 0.51, -0.48, 1, 0.98, 0.04);
    box(-0.48, 0.51, 0, 0.04, 0.98, 1);
  } else if (kind === 'toilet') {
    box(0, 0.26, 0.05, 0.62, 0.52, 0.64);
    box(0, 0.55, 0.08, 0.95, 0.21, 0.75, linen);
    box(0, 0.75, -0.38, 0.86, 0.5, 0.24);
  } else if (kind === 'soundbar' || kind === 'console') {
    box(0, 0.5, 0, 1, 1, 1);
    for (const x of [-0.3, 0.3]) box(x, 0.52, 0.502, 0.24, 0.47, 0.01, dark);
  } else if (kind === 'hob') {
    box(0, 0.4, 0, 1, 0.8, 1);
    for (const x of [-0.23, 0.23])
      for (const z of [-0.23, 0.23]) box(x, 0.88, z, 0.28, 0.12, 0.28, '#718486');
  } else if (kind === 'planter') {
    box(0, 0.3, 0, 1, 0.6, 1, wood);
    for (const x of [-0.34, 0, 0.34]) box(x, 0.72, 0, 0.31, 0.54, 0.75);
  } else if (kind === 'wall' || kind === 'custom') {
    box(0, 0.5, 0, 1, 1, 1);
  } else if (kind === 'door' || kind === 'window') {
    const jamb = Math.min(0.16, 0.065 / width),
      top = Math.min(0.91, 2.13 / height),
      sill = kind === 'window' ? Math.min(0.45, 0.76 / height) : 0;
    const opening = 1 - 2 * jamb,
      trim = '#988572',
      plaster = '#e2d8c7';
    for (const x of [-0.5 + jamb / 2, 0.5 - jamb / 2]) box(x, 0.5, 0, jamb, 1, 1, plaster);
    box(0, (1 + top) / 2, 0, opening, 1 - top, 1, plaster);
    box(0, top - 0.012, 0, opening, 0.024, 0.84, trim);
    for (const x of [-0.5 + jamb, 0.5 - jamb])
      box(x, (sill + top) / 2, 0, Math.min(0.03, 0.028 / width), top - sill, 0.84, trim);
    if (kind === 'window') {
      box(0, sill / 2, 0, opening, sill, 1, plaster);
      box(0, sill, 0, opening, 0.02, 1.12, trim);
      box(0, (sill + top) / 2, 0, Math.min(0.04, 0.03 / width), top - sill, 0.45, trim);
    }
  } else if (kind === 'sofa' || kind === 'armchair' || kind === 'chair') {
    legs(0.32);
    box(0, 0.4, 0, 1, 0.2, 0.88);
    box(0, 0.76, -0.41, 1, 0.48, 0.18);
    if (kind !== 'chair') {
      for (const x of [-0.45, 0.45]) box(x, 0.57, 0, 0.1, 0.41, 0.87);
      for (const x of [-0.19, 0.19]) box(x, 0.54, 0.045, 0.37, 0.14, 0.68, '#b9c5af');
    }
  } else if (kind === 'bed' || kind === 'single') {
    box(0, 0.23, 0, 1, 0.38, 1, wood);
    box(0, 0.47, 0, 0.97, 0.18, 0.96, linen);
    box(0, 0.6, 0.17, 0.96, 0.09, 0.62);
    box(0, 0.5, -0.48, 1, 1, 0.045, wood);
    box(0, 0.61, -0.31, 0.77, 0.15, 0.22, '#fbf0dd');
  } else if (['desk', 'dining', 'coffee', 'bench'].includes(kind)) {
    legs(0.9);
    box(0, 0.94, 0, 1, 0.12, 1);
    if (kind === 'desk') {
      box(-0.25, 0.71, 0.02, 0.37, 0.27, 0.85);
    }
  } else if (kind === 'shelf') {
    for (const x of [-0.46, 0.46]) box(x, 0.5, 0, 0.08, 1, 1);
    for (const y of [0.04, 0.34, 0.65, 0.97]) box(0, y, 0, 0.9, 0.055, 1);
    for (let i = 0; i < 5; i++)
      box(
        -0.32 + i * 0.105,
        0.49,
        0.03,
        0.075,
        0.24,
        0.7,
        ['#7f9586', '#c19970', '#a99a8d'][i % 3]
      );
  } else if (kind === 'plant') {
    box(0, 0.2, 0, 0.52, 0.4, 0.52, '#bf8866');
    box(0, 0.57, 0, 0.08, 0.54, 0.08, wood);
    box(-0.18, 0.63, 0.02, 0.45, 0.18, 0.31);
    box(0.16, 0.77, -0.08, 0.47, 0.2, 0.36);
    box(0, 0.91, 0, 0.32, 0.18, 0.32, '#93a77d');
  } else if (kind === 'tv') {
    box(0, 0.035, 0, 0.55, 0.07, 1, dark);
    box(0, 0.17, 0, 0.1, 0.25, 0.25, dark);
    box(0, 0.61, 0, 1, 0.78, 0.18);
    box(0, 0.62, 0.1, 0.94, 0.68, 0.03, '#263d43');
  } else if (kind === 'rug') {
    box(0, 0.4, 0, 1, 0.8, 1);
    box(0, 0.92, 0, 0.89, 0.15, 0.84, '#d9c6a5');
  } else if (kind === 'bathtub') {
    box(0, 0.48, 0, 1, 0.96, 1);
    box(0, 0.98, 0, 0.85, 0.03, 0.65, '#90aaa9');
  } else {
    box(0, 0.49, 0, 1, 0.98, 1);
    box(0, 0.98, 0, 1, 0.04, 1, ['island', 'sink', 'vanity'].includes(kind) ? linen : c);
    if (kind === 'sink' || kind === 'vanity') box(0, 1.01, 0, 0.65, 0.025, 0.57, dark);
    else if (kind === 'fridge') box(0, 0.69, 0.502, 0.94, 0.015, 0.02, dark);
    else {
      box(0, 0.48, 0.501, 0.012, 0.89, 0.016, wood);
      for (const x of [-0.06, 0.06]) box(x, 0.57, 0.52, 0.025, 0.07, 0.04, wood);
    }
  }
  return result;
}
export function thumbnail(kind) {
  const [, w, d, h] = pieces[kind],
    shapes = components(kind);
  const project = (x, y, z) => [(x - z) * 0.86, (x + z) * 0.37 - y];
  const pts = (p) => p.map(([x, y, z]) => project(x * w, y * h, z * d).join(',')).join(' ');
  const faces = shapes
    .toSorted((a, b) => (a.x - b.x) * w + (a.z - b.z) * d + (a.y - b.y) * h)
    .map(({ x, y, z, w: a, h: b, d: e, color }) => {
      const l = x - a / 2,
        r = x + a / 2,
        t = y + b / 2,
        g = y - b / 2,
        n = z - e / 2,
        f = z + e / 2;
      return (
        '<g fill="' +
        color +
        '"><polygon points="' +
        pts([
          [l, t, f],
          [r, t, f],
          [r, g, f],
          [l, g, f]
        ]) +
        '"/><polygon class="piece-shade" points="' +
        pts([
          [r, t, f],
          [r, t, n],
          [r, g, n],
          [r, g, f]
        ]) +
        '"/><polygon class="piece-highlight" points="' +
        pts([
          [l, t, n],
          [r, t, n],
          [r, t, f],
          [l, t, f]
        ]) +
        '"/></g>'
      );
    })
    .join('');
  const span = (w + d) * 0.86,
    vert = (w + d) * 0.37;
  return (
    '<svg aria-hidden="true" viewBox="' +
    [-span * 0.59, -h - vert * 0.53, span * 1.18, h + vert * 1.13].join(' ') +
    '">' +
    faces +
    '</svg>'
  );
}
