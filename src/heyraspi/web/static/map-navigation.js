// Handle camera gestures before nested room and equipment controls see them.
export function mapNavigation(surface, { zoom, start, move }) {
  surface.addEventListener(
    'wheel',
    (event) => {
      if (!event.deltaY) return;
      event.preventDefault();
      const pixels =
        event.deltaY *
        (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? surface.clientHeight : 1);
      zoom(Math.exp(-Math.max(-400, Math.min(400, pixels)) * 0.0018), event);
    },
    { passive: false, capture: true }
  );
  let pan = null;
  surface.addEventListener(
    'pointerdown',
    (e) => {
      if (e.button !== 1 || !e.isPrimary) return;
      e.preventDefault();
      e.stopPropagation();
      pan = { id: e.pointerId, x: e.clientX, y: e.clientY, initial: start() };
      surface.setPointerCapture(e.pointerId);
      surface.classList.add('map-panning');
    },
    true
  );
  surface.addEventListener(
    'pointermove',
    (e) => {
      if (pan?.id !== e.pointerId) return;
      e.stopPropagation();
      move(pan.initial, e.clientX - pan.x, e.clientY - pan.y);
    },
    true
  );
  function finish(e) {
    if (pan?.id !== e.pointerId) return;
    e.stopPropagation();
    pan = null;
    surface.classList.remove('map-panning');
    if (surface.hasPointerCapture(e.pointerId)) surface.releasePointerCapture(e.pointerId);
  }
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture'])
    surface.addEventListener(type, finish, true);
  surface.addEventListener('auxclick', (e) => {
    if (e.button === 1) e.preventDefault();
  });
}
