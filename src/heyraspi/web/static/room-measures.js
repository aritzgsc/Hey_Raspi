import { measure, round } from './plan-pieces.js';
import { directGesture, limit } from './plan-interaction.js';

export function tapeLine(a, b, font) {
  if (!a) return '';
  if (!b)
    return '<circle cx="' + a.x + '" cy="' + a.y + '" r="' + font * 0.4 + '" fill="#9c542b"/>';
  return (
    '<g class="studio-tape" pointer-events="none"><path d="M' +
    a.x +
    ' ' +
    a.y +
    ' L' +
    b.x +
    ' ' +
    b.y +
    '"/><circle cx="' +
    a.x +
    '" cy="' +
    a.y +
    '" r="' +
    font * 0.24 +
    '"/><circle cx="' +
    b.x +
    '" cy="' +
    b.y +
    '" r="' +
    font * 0.24 +
    '"/><text x="' +
    (a.x + b.x) / 2 +
    '" y="' +
    ((a.y + b.y) / 2 - font * 0.6) +
    '" font-size="' +
    font +
    '">' +
    measure(Math.hypot(b.x - a.x, b.y - a.y)) +
    ' m</text></g>'
  );
}

export function resizeHandles(svg, p, w, d, { checkpoint, done, marks, footprint, status }) {
  const ns = 'http://www.w3.org/2000/svg';
  const layer = document.createElementNS(ns, 'g');
  layer.classList.add('dimension-handles');
  svg.append(layer);
  const r = Math.min(Math.max(w, d) * 0.044, 10 / (svg.getScreenCTM()?.a || 40));
  const cx = (p.x * w) / 100,
    cy = (p.y * d) / 100,
    rad = (p.angle * Math.PI) / 180;
  function draw(width, depth) {
    layer.setAttribute('transform', 'translate(' + cx + ' ' + cy + ') rotate(' + p.angle + ')');
    layer.innerHTML =
      '<rect class="measure-outline" x="' +
      -width / 2 +
      '" y="' +
      -depth / 2 +
      '" width="' +
      width +
      '" height="' +
      depth +
      '"/>' +
      [
        ['width', width / 2, 0, 'Ancho'],
        ['depth', 0, depth / 2, 'Fondo']
      ]
        .map(
          ([key, x, y, label]) =>
            '<g data-size="' +
            key +
            '" tabindex="0" role="slider" aria-label="' +
            label +
            ' de la pieza en metros" aria-valuenow="' +
            (key === 'width' ? width : depth) +
            '" aria-valuemin=".05" aria-valuemax="100" transform="translate(' +
            x +
            ' ' +
            y +
            ')"><title>' +
            label +
            ' · arrastrar para ajustar</title><circle r="' +
            r * 1.5 +
            '" fill="transparent"/><circle class="measure-grip" r="' +
            r +
            '"/><path d="M-' +
            r * 0.53 +
            ' 0h' +
            r * 1.06 +
            '" transform="rotate(' +
            (key === 'depth' ? 90 : 0) +
            ')" stroke="white" stroke-width="' +
            r * 0.21 +
            '"/></g>'
        )
        .join('');
  }
  draw(p.width, p.depth);
  const label = (width, depth) =>
    measure(width) + ' × ' + measure(depth) + ' m · alto ' + measure(p.height) + ' m';
  status(label(p.width, p.depth));
  layer.onkeydown = (e) => {
    const key = e.target.closest('[data-size]')?.dataset.size;
    if (!key || !['ArrowLeft', 'ArrowRight', 'ArrowDown', 'ArrowUp'].includes(e.key)) return;
    e.stopPropagation();
    e.preventDefault();
    const host = svg.closest('.direct-builder');
    checkpoint();
    p[key] = round(
      limit(p[key] + (['ArrowRight', 'ArrowUp'].includes(e.key) ? 0.05 : -0.05), 0.05, 100)
    );
    done();
    host.querySelector('[data-size="' + key + '"]')?.focus();
  };
  layer.onpointerdown = (e) => {
    const handle = e.target.closest('[data-size]');
    if (!handle || e.button !== 0 || !e.isPrimary) return;
    const key = handle.dataset.size,
      drawing = svg.querySelector('[data-piece="' + p.id + '"]'),
      original = drawing.innerHTML;
    const coord = (ev) => {
      const pt = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(svg.getScreenCTM().inverse());
      return key === 'width'
        ? (pt.x - cx) * Math.cos(rad) + (pt.y - cy) * Math.sin(rad)
        : -(pt.x - cx) * Math.sin(rad) + (pt.y - cy) * Math.cos(rad);
    };
    const initial = coord(e);
    let value = p[key];
    directGesture(e, svg, {
      select() {},
      menu() {},
      move(ev) {
        value = limit(round(marks(p[key] + 2 * (coord(ev) - initial))), 0.05, 100);
        const temp = { ...p, [key]: value };
        drawing.innerHTML = footprint(temp);
        draw(temp.width, temp.depth);
        status(label(temp.width, temp.depth));
      },
      commit() {
        if (value !== p[key]) {
          checkpoint();
          p[key] = value;
        }
        done();
      },
      cancel() {
        drawing.innerHTML = original;
        draw(p.width, p.depth);
        status(label(p.width, p.depth));
      }
    });
  };
}
