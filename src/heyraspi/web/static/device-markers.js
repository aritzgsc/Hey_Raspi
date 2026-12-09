// The inventory and the two map projections share the editor's marker vocabulary.
const markers = {
  light: ['☼', '#86612e'],
  sensor: ['°', '#397057'],
  cover: ['≋', '#426f6f'],
  tv: ['▣', '#505d78'],
  speaker: ['♫', '#715983']
};
export function markerSymbol(kind) {
  return (markers[kind] || ['◉'])[0];
}
export function markerColor(kind) {
  return (markers[kind] || ['', '#355e54'])[1];
}
export function markerBadge(kind) {
  return (
    '<span class="device-emblem" data-marker-kind="' +
    (Object.hasOwn(markers, kind) ? kind : 'other') +
    '" aria-hidden="true">' +
    markerSymbol(kind) +
    '</span>'
  );
}
export function deviceActive(entity) {
  if (!entity || entity.availability !== 'online') return false;
  const s = entity.state || {};
  switch (entity.class_) {
    case 'tv':
    case 'light':
      return s.on === true;
    case 'speaker':
      return s.playing === true;
    case 'cover':
      return Number.isFinite(s.position) && s.position > 0;
    default:
      return false;
  }
}
