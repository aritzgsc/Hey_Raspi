// A click selects. A drag only commits when the pointer is released.
export function directGesture(event, element, { select, move, commit, cancel, menu }) {
  if (!event.isPrimary || event.button !== 0) return;
  event.preventDefault();
  event.stopPropagation();
  const { pointerId: id, clientX: x, clientY: y } = event;
  let dragging = false,
    held = false;
  const timer =
    event.pointerType === 'touch' &&
    setTimeout(() => {
      held = true;
      cleanup();
      menu(event);
    }, 500);
  function cleanup() {
    clearTimeout(timer);
    element.removeEventListener('pointermove', onMove);
    element.removeEventListener('pointerup', finish);
    element.removeEventListener('pointercancel', finish);
    element.removeEventListener('lostpointercapture', finish);
    if (element.hasPointerCapture(id)) element.releasePointerCapture(id);
  }
  function onMove(e) {
    if (e.pointerId !== id || held) return;
    if (!dragging && Math.hypot(e.clientX - x, e.clientY - y) < 5) return;
    clearTimeout(timer);
    dragging = true;
    move(e);
  }
  function finish(e) {
    if (e.pointerId !== id) return;
    cleanup();
    if (held) return;
    if (e.type !== 'pointerup') {
      if (dragging) cancel();
      return;
    }
    if (dragging) commit(e);
    else select(e);
  }
  element.setPointerCapture(id);
  element.addEventListener('pointermove', onMove);
  element.addEventListener('pointerup', finish);
  element.addEventListener('pointercancel', finish);
  element.addEventListener('lostpointercapture', finish);
}

// A native popover keeps actions within the viewport, above either editor or its dialog.
export function objectMenu(anchor, point, title, actions) {
  document.querySelectorAll('.plan-object-menu').forEach((el) => el.remove());
  const menu = document.createElement('div');
  menu.className = 'plan-object-menu';
  menu.popover = 'auto';
  menu.setAttribute('role', 'group');
  menu.setAttribute('aria-label', title);
  const heading = document.createElement('strong');
  heading.textContent = title;
  menu.append(heading);
  for (const [label, fn] of actions.filter(Boolean)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.onclick = () => {
      menu.hidePopover();
      fn();
    };
    menu.append(b);
  }
  (anchor.closest('dialog[open]') || document.body).append(menu);
  menu.addEventListener('toggle', (e) => {
    if (e.newState === 'closed') menu.remove();
  });
  menu.addEventListener('keydown', (e) => {
    if (!['ArrowDown', 'ArrowUp'].includes(e.key)) return;
    e.preventDefault();
    const buttons = [...menu.querySelectorAll('button')];
    buttons[
      (buttons.indexOf(document.activeElement) +
        (e.key === 'ArrowDown' ? 1 : -1) +
        buttons.length) %
        buttons.length
    ].focus();
  });
  menu.showPopover();
  const rect = anchor.getBoundingClientRect(),
    box = menu.getBoundingClientRect();
  menu.style.left =
    Math.max(6, Math.min(point?.clientX ?? rect.left, innerWidth - box.width - 6)) + 'px';
  menu.style.top =
    Math.max(6, Math.min(point?.clientY ?? rect.bottom, innerHeight - box.height - 6)) + 'px';
  menu.querySelector('button')?.focus({ preventScroll: true });
}

export const turned = (angle, delta) => ((angle || 0) + delta + 360) % 360;
export const limit = (n, min, max) => Math.max(min, Math.min(max, n));
