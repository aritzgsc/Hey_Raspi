import { glyph } from './design.js';
import * as T from './vendor/three-house.js';

function raspiFigure() {
  const root = new T.Group(),
    body = new T.Group();
  const ball = new T.SphereGeometry(1, 20, 12),
    shell = new T.RoundedBoxGeometry(1, 1, 1, 2, 0.24);
  const palette = new Map();
  function part(geo, color, x, y, z, w, h, d) {
    if (!palette.has(color))
      palette.set(color, new T.MeshStandardMaterial({ color, roughness: 0.52, metalness: 0.06 }));
    const mesh = new T.Mesh(geo, palette.get(color));
    mesh.position.set(x, y, z);
    mesh.scale.set(w, h, d);
    mesh.castShadow = true;
    body.add(mesh);
    return mesh;
  }
  part(shell, '#d9e4cd', 0, 0.26, 0, 0.55, 0.49, 0.43);
  part(shell, '#203f41', 0, 0.27, 0.209, 0.45, 0.27, 0.065);
  for (const side of [-1, 1]) {
    part(ball, '#aefcdd', side * 0.101, 0.278, 0.245, 0.028, 0.053, 0.018);
    part(shell, '#668b75', side * 0.29, 0.24, 0, 0.08, 0.19, 0.16);
    part(ball, '#bc9f73', side * 0.18, -0.09, 0.015, 0.09, 0.075, 0.089);
  }
  part(shell, '#799d86', 0, -0.015, 0, 0.29, 0.13, 0.24);
  part(ball, '#aac3a6', 0.12, 0.54, 0, 0.019, 0.11, 0.019);
  part(ball, '#f5bf70', 0.12, 0.64, 0, 0.055, 0.055, 0.055);
  const shadow = new T.Mesh(
    new T.CircleGeometry(0.29, 28),
    new T.MeshBasicMaterial({
      color: 0x314d40,
      opacity: 0.22,
      transparent: true,
      depthWrite: false
    })
  );
  shadow.rotation.x = -Math.PI / 2;
  root.add(body, shadow);
  return { root, body, shadow };
}

const directionKeys = {
  w: [0, -1],
  arrowup: [0, -1],
  s: [0, 1],
  arrowdown: [0, 1],
  a: [-1, 0],
  arrowleft: [-1, 0],
  d: [1, 0],
  arrowright: [1, 0]
};

export function houseTour(
  host,
  scene,
  { model, rooms, scan, outside, canvas, markers, onEntity, onKit, surface, queue, mode, motion }
) {
  const guide = raspiFigure();
  guide.body.scale.setScalar(0.55);
  scene.add(guide.root);
  const destination = new T.Mesh(
    new T.CircleGeometry(0.19, 32),
    new T.MeshBasicMaterial({
      color: 0x96d5ae,
      opacity: 0.75,
      transparent: true,
      depthWrite: false
    })
  );
  destination.rotation.x = -Math.PI / 2;
  destination.visible = false;
  scene.add(destination);
  const trail = new T.InstancedMesh(
    new T.SphereGeometry(0.043, 8, 6),
    new T.MeshBasicMaterial({ color: 0xe6f8c6 }),
    14
  );
  const breadcrumb = new T.Object3D();
  trail.visible = false;
  trail.frustumCulled = false;
  scene.add(trail);
  const trigger = document.createElement('button');
  trigger.className = 'tour-entry';
  trigger.type = 'button';
  trigger.textContent = 'Recorrer';
  trigger.setAttribute('aria-label', 'Recorrer con Raspi');
  const hud = document.createElement('div');
  hud.className = 'tour-hud';
  hud.hidden = true;
  hud.innerHTML =
    '<div class="tour-info"><button class="tour-exit" aria-label="Salir del recorrido">← Mapa</button><strong data-tour-location aria-live="polite"></strong><button data-nearby hidden></button></div><div class="tour-map" role="group" aria-label="Estancias del recorrido"></div><small>Toca el suelo para moverte <span>· WASD o flechas</span></small>';
  const equipment = document.createElement('button');
  equipment.className = 'tour-kit';
  equipment.type = 'button';
  equipment.title = 'Mochila de Raspi (Q)';
  equipment.innerHTML = glyph('bag') + '<span>Mochila</span>';
  hud.querySelector('.tour-info').append(equipment);
  equipment.onclick = () => {
    clearKeys();
    onKit(current, {
      can: (id) => markers.has(id),
      go: (id) => {
        const pin = markers.get(id);
        if (pin) go(pin.point, pin.e);
      }
    });
  };
  host.append(trigger, hud);
  const mini = hud.querySelector('.tour-map'),
    name = hud.querySelector('[data-tour-location]'),
    action = hud.querySelector('[data-nearby]');
  const buttons = new Map(),
    keys = new Set(),
    position = new T.Vector3(),
    follow = new T.Vector3(),
    delta = new T.Vector3();
  const stick = document.createElement('div');
  stick.className = 'tour-stick';
  stick.setAttribute('aria-hidden', 'true');
  stick.innerHTML = '<i></i>';
  host.append(stick);
  const axes = { x: 0, z: 0 },
    velocity = new T.Vector3(),
    desired = new T.Vector3();
  let stickPointer = null,
    journey = 0,
    flightDuration = 1;
  function releaseStick() {
    stickPointer = null;
    axes.x = axes.z = 0;
    stick.style.removeProperty('--sx');
    stick.style.removeProperty('--sz');
    queue();
  }
  function steer(e) {
    if (e.pointerId !== stickPointer) return;
    const r = stick.getBoundingClientRect(),
      radius = r.width * 0.33;
    const x = (e.clientX - r.left - r.width / 2) / radius,
      z = (e.clientY - r.top - r.height / 2) / radius;
    const scale = Math.max(1, Math.hypot(x, z));
    axes.x = x / scale;
    axes.z = z / scale;
    stick.style.setProperty('--sx', axes.x * radius + 'px');
    stick.style.setProperty('--sz', axes.z * radius + 'px');
    queue();
  }
  stick.onpointerdown = (e) => {
    if (stickPointer !== null) return;
    e.preventDefault();
    canvas.focus({ preventScroll: true });
    stickPointer = e.pointerId;
    stick.setPointerCapture(e.pointerId);
    steer(e);
  };
  stick.onpointermove = steer;
  stick.onlostpointercapture = releaseStick;
  const goal = new T.Vector3(),
    start = new T.Vector3(),
    down = new T.Vector3();
  const first = model.hitFloors[0];
  let arrival = null;
  let active = false,
    travelling = false,
    ready = false,
    current = '',
    nearest = null,
    travelLength = 1,
    last = 0;
  const limits = new T.Box3();
  if (!scan) {
    for (const r of rooms) {
      const b = document.createElement('button');
      b.type = 'button';
      b.style.left = r.x + '%';
      b.style.top = r.y + '%';
      b.style.width = r.width + '%';
      b.style.height = r.height + '%';
      b.title = b.ariaLabel = r.name;
      b.onclick = () => {
        const p = model.rooms.get(r.id);
        if (p) go(p);
      };
      buttons.set(r.id, b);
      mini.append(b);
    }
  } else mini.hidden = true;
  if (buttons.size === 0) mini.hidden = true;
  const dot = document.createElement('i');
  mini.append(dot);
  function locate() {
    if (scan) {
      if (name.textContent !== 'Tu escaneo') name.textContent = 'Tu escaneo';
    } else {
      const room = model.hitFloors.find(
        (f) =>
          Math.abs(position.x - f.position.x) <= f.scale.x / 2 &&
          Math.abs(position.z - f.position.z) <= f.scale.z / 2
      );
      const id = room?.userData.room || '';
      if (id !== current || !name.textContent) {
        current = id;
        const record = rooms.find((r) => r.id === id);
        name.textContent = record?.name || outside;
        for (const [key, b] of buttons) b.setAttribute('aria-pressed', String(key === id));
      }
      if (first && rooms[0]) {
        const r = rooms[0],
          fx = r.width / first.scale.x,
          fz = r.height / first.scale.z;
        dot.style.left = r.x + (position.x - first.position.x + first.scale.x / 2) * fx + '%';
        dot.style.top = r.y + (position.z - first.position.z + first.scale.z / 2) * fz + '%';
      }
    }
    let min = 2.1;
    nearest = null;
    for (const pin of markers.values()) {
      if (pin.b.hidden) continue;
      const dist = Math.hypot(
        pin.point.x - position.x,
        pin.point.z - position.z,
        scan ? pin.point.y - position.y : 0
      );
      if (dist < min) {
        min = dist;
        nearest = pin.e;
      }
    }
    action.hidden = !nearest;
    if (nearest && action.textContent !== nearest.name) {
      action.textContent = nearest.name;
      action.title = 'Abrir ' + nearest.name + ' (E)';
    }
  }
  function go(p, entity = null) {
    if (!active) return;
    arrival = entity;
    canvas.focus({ preventScroll: true });
    start.copy(position);
    goal.copy(p);
    goal.y = scan ? p.y : 0.045;
    travelLength = Math.max(0.02, goal.distanceTo(start));
    journey = 0;
    flightDuration = Math.max(0.32, Math.min(2.5, 0.27 + travelLength / 5.8));
    velocity.set(0, 0, 0);
    travelling = true;
    destination.position.copy(goal);
    destination.position.y += 0.085;
    destination.visible = true;
    trail.count = Math.min(14, Math.floor(travelLength / 0.34));
    for (let i = 0; i < trail.count; i++) {
      const t = (i + 1) / (trail.count + 1);
      breadcrumb.position.lerpVectors(start, goal, t);
      breadcrumb.position.y += 0.61 + Math.sin(Math.PI * t) * 0.65;
      breadcrumb.updateMatrix();
      trail.setMatrixAt(i, breadcrumb.matrix);
    }
    trail.instanceMatrix.needsUpdate = true;
    trail.visible = motion();
    queue();
  }
  function settle() {
    travelling = false;
    destination.visible = false;
    trail.visible = false;
    guide.body.rotation.z = 0;
    guide.body.position.y = 0.5;
  }
  function stop() {
    if (!active) return;
    active = false;
    arrival = null;
    clearKeys();
    settle();
    hud.hidden = true;
    trigger.hidden = false;
    host.dataset.tour = 'off';
    mode(null);
    trigger.focus({ preventScroll: true });
    queue();
  }
  function enter() {
    if (!ready) return;
    active = true;
    host.dataset.tour = 'on';
    trigger.hidden = true;
    hud.hidden = false;
    canvas.focus({ preventScroll: true });
    last = performance.now();
    locate();
    follow.copy(position);
    follow.y += 0.48;
    mode(follow);
    queue();
  }
  trigger.onclick = enter;
  hud.querySelector('.tour-exit').onclick = stop;
  action.onclick = () => {
    if (nearest) {
      keys.clear();
      onEntity(nearest);
    }
  };
  function clearKeys() {
    keys.clear();
    velocity.set(0, 0, 0);
    releaseStick();
  }
  canvas.addEventListener('blur', clearKeys);
  function configure(object) {
    limits.setFromObject(object);
    if (scan) {
      const mid = limits.getCenter(new T.Vector3());
      const p = surface(mid.x, mid.z);
      if (p) position.copy(p);
      else {
        position.copy(mid);
        position.y = limits.max.y;
      }
    } else {
      position.set(limits.max.x - 0.78, -0.18, limits.max.z - 0.68);
    }
    ready = true;
    guide.root.position.copy(position);
    guide.body.position.y = 0.5;
    guide.body.rotation.y = 0.4;
    guide.shadow.position.y = 0.018;
    trigger.hidden = false;
    guide.root.visible = true;
    queue();
  }
  function step(time, angle) {
    if (!active) return false;
    const dt = Math.min(0.06, Math.max(0, (time - last) / 1000));
    last = time;
    const animated = motion(),
      blend = 1 - Math.exp(-dt * 12);
    let x = axes.x,
      z = axes.z;
    for (const key of keys) {
      x += directionKeys[key][0];
      z += directionKeys[key][1];
    }
    const input = Math.hypot(x, z);
    if (input > 0.03 && travelling) {
      arrival = null;
      settle();
    }
    if (travelling) {
      const before = journey;
      journey = animated ? Math.min(1, journey + dt / flightDuration) : 1;
      const t = journey * journey * (3 - 2 * journey);
      position.lerpVectors(start, goal, t);
      delta.subVectors(goal, start);
      const speed = animated ? (6 * journey * (1 - journey)) / flightDuration : 0;
      velocity.copy(delta).multiplyScalar(speed);
      if (journey === 1 && before < 1) {
        settle();
        if (arrival) {
          const entity = arrival;
          arrival = null;
          onEntity(entity);
        }
      }
    } else {
      const scale = 3.8 / Math.max(1, input);
      desired.set(
        (x * Math.cos(angle) + z * Math.sin(angle)) * scale,
        0,
        (-x * Math.sin(angle) + z * Math.cos(angle)) * scale
      );
      velocity.lerp(desired, animated ? 1 - Math.exp(-dt * (input ? 10 : 16)) : 1);
      if (!input && velocity.lengthSq() < 0.0009) velocity.set(0, 0, 0);
      if (velocity.lengthSq()) {
        const nx = T.MathUtils.clamp(position.x + velocity.x * dt, limits.min.x, limits.max.x);
        const nz = T.MathUtils.clamp(position.z + velocity.z * dt, limits.min.z, limits.max.z);
        const p = scan ? surface(nx, nz) : down.set(nx, 0.045, nz);
        if (p) position.copy(p);
        else velocity.set(0, 0, 0);
      }
    }
    const speed = Math.hypot(velocity.x, velocity.z);
    const heading = speed > 0.12 ? Math.atan2(velocity.x, velocity.z) : angle;
    const turn = Math.atan2(
      Math.sin(heading - guide.body.rotation.y),
      Math.cos(heading - guide.body.rotation.y)
    );
    guide.body.rotation.y += turn * (animated ? blend : 1);
    const bank = animated ? T.MathUtils.clamp(-turn * 0.22, -0.23, 0.23) * Math.min(1, speed) : 0;
    guide.body.rotation.z += (bank - guide.body.rotation.z) * (animated ? blend : 1);
    const rise = animated && travelling ? Math.sin(Math.PI * journey) * 0.4 : 0;
    guide.body.position.y =
      0.52 + rise + (animated ? Math.sin(time * 0.009) * Math.min(0.035, speed * 0.006) : 0);
    const ahead = scan
      ? position.y
      : model.heightAt(position.x + velocity.x * 0.14, position.z + velocity.z * 0.14);
    const altitude = scan
      ? position.y
      : Math.max(position.y, model.heightAt(position.x, position.z));
    const previous = guide.root.position.y,
      target = Math.max(altitude, ahead);
    guide.root.position.copy(position);
    guide.root.position.y = animated
      ? Math.max(altitude, previous + (target - previous) * (1 - Math.exp(-dt * 9)))
      : altitude;
    guide.shadow.scale.setScalar(1 + rise * 0.45);
    guide.shadow.material.opacity = 0.22 - rise * 0.14;
    follow.copy(guide.root.position);
    follow.y += 0.5;
    locate();
    return (
      travelling ||
      input > 0.03 ||
      speed > 0.025 ||
      Math.abs(turn) > 0.015 ||
      Math.abs(guide.body.rotation.z) > 0.006 ||
      Math.abs(guide.root.position.y - target) > 0.01
    );
  }
  function project(camera) {
    if (!ready || active) return;
    const p = down.copy(position);
    p.y += 1.22;
    p.project(camera);
    trigger.style.left = (p.x + 1) * 50 + '%';
    trigger.style.top = (1 - p.y) * 50 + '%';
  }
  trigger.hidden = true;
  guide.root.visible = false;
  return {
    configure,
    step,
    go,
    project,
    get active() {
      return active;
    },

    key(e, pressed) {
      const key = e.key.toLowerCase();
      if (!active) return false;
      if (key in directionKeys) {
        if (pressed) {
          if (!keys.size) last = performance.now() - 16;
          keys.add(key);
        } else keys.delete(key);
        queue();
        return true;
      }
      if (pressed && key === 'q' && !e.repeat) {
        equipment.click();
        return true;
      }
      if (pressed && key === 'escape') {
        stop();
        return true;
      }
      if (pressed && (key === 'e' || key === 'enter')) {
        action.click();
        return true;
      }
      return false;
    },
    dispose() {
      canvas.removeEventListener('blur', clearKeys);
      trigger.remove();
      hud.remove();
      stick.remove();
    }
  };
}
