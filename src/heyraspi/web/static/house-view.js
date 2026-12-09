import * as T from './vendor/three-house.js';
import { markerBadge, deviceActive } from './device-markers.js';
import { mapNavigation } from './map-navigation.js';
import { buildHouse } from './dollhouse.js';
import { houseTour } from './house-tour.js';
import { gardenFor } from './garden.js';

export const categories = {
  light: ['Luces', 'light'],
  sensor: ['Sensores', 'sensor'],
  cover: ['Persianas', 'plan'],
  tv: ['Televisores', 'devices'],
  speaker: ['Altavoces', 'music']
};
export function category(entity) {
  const raw = entity.class_;
  return { blind: 'cover', shutter: 'cover', television: 'tv', audio: 'speaker' }[raw] || raw;
}
function release(object) {
  const materials = new Set(),
    textures = new Set(),
    geometry = new Set();
  object.traverse((o) => {
    if (o.isInstancedMesh) o.dispose();
    if (o.geometry) geometry.add(o.geometry);
    for (const m of Array.isArray(o.material) ? o.material : o.material ? [o.material] : [])
      materials.add(m);
  });
  for (const m of materials) {
    for (const v of Object.values(m)) if (v?.isTexture) textures.add(v);
    m.dispose();
  }
  for (const g of geometry) g.dispose();
  for (const t of textures) {
    t.source?.data?.close?.();
    t.dispose();
  }
}

export function houseView(host, options) {
  const { plan, entities, full, onOpen, onEntity, onRoom } = options;
  let renderer;
  try {
    renderer = new T.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'low-power' });
  } catch {
    throw Error(
      'El navegador no dispone de aceleración 3D. Puedes utilizar la planta y sus controles.'
    );
  }
  const scene = new T.Scene(),
    camera = new T.OrthographicCamera(-8, 8, 5, -5, 0.1, 120);
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.7));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  const canvas = renderer.domElement;
  canvas.tabIndex = 0;
  canvas.setAttribute('role', 'button');
  canvas.setAttribute(
    'aria-label',
    full ? 'Girar la maqueta con las flechas y acercar con +' : 'Ver las estancias en mi plano'
  );
  const overlay = document.createElement('div');
  overlay.className = 'model-overlay';
  host.replaceChildren(canvas, overlay);
  scene.add(new T.HemisphereLight(0xfffbf0, 0xb3c2bc, 2.05));
  const sun = new T.DirectionalLight(0xfff1de, 2.55);
  sun.position.set(-6, 13, 9);
  sun.castShadow = true;
  Object.assign(sun.shadow.camera, {
    left: -11,
    right: 11,
    top: 11,
    bottom: -11,
    near: 0.1,
    far: 45
  });
  sun.shadow.mapSize.set(1024, 1024);
  sun.shadow.normalBias = 0.022;
  scene.add(sun);
  const ground = new T.Mesh(new T.PlaneGeometry(80, 80), new T.ShadowMaterial({ opacity: 0.16 }));
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.82;
  ground.receiveShadow = true;
  scene.add(ground);
  const model = buildHouse(plan);
  scene.add(model.root);
  const panOffset = new T.Vector3(),
    target = new T.Vector3();
  let activeOnly = false;
  const garden = options.interior || plan.dwelling === 'apartment' || !plan.rooms.length ? null : gardenFor(model.root);
  if (garden) scene.add(garden);
  const size = new T.Vector3();
  let dead = false,
    frame = 0,
    frameZoom = 1,
    angle = 0.62,
    pitch = 0.74,
    zoom = 1,
    center = new T.Vector3(),
    look = new T.Vector3(),
    focusPoint = null,
    drag = null,
    pinTarget = '',
    hidden = new Set(),
    placeBusy = false;
  const roomLabels = new Map();
  let labelLayoutWidth = 0,
    labelLayoutHeight = 0;
  const guides = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  guides.setAttribute('aria-hidden', 'true');
  guides.classList.add('room-guides');
  const pinElements = new Map(),
    hit = new T.Raycaster();
  const motion = () =>
    document.body.dataset.motion !== 'off' &&
    !matchMedia('(prefers-reduced-motion: reduce)').matches;
  let previousView;
  const cutaway = new T.Plane(),
    clipPoint = new T.Vector3();
  const fullHeight = Math.max(2.7, new T.Box3().setFromObject(model.root).max.y + 0.1);
  let sectionHeight,
    targetHeight,
    targetPitch = null;
  let lowWalls = plan.dwelling === 'apartment';
  function displayWalls(touring = false) {
    targetHeight = lowWalls && !touring ? 0.92 : fullHeight;
    if (sectionHeight === undefined) {
      sectionHeight = targetHeight;
      model.cutHeight(sectionHeight);
    }
    const planes = touring ? [cutaway] : null;
    renderer.localClippingEnabled = !!planes;
    for (const material of model.wallMaterials) {
      material.clippingPlanes = planes;
      material.clipShadows = true;
      material.needsUpdate = true;
    }
  }
  displayWalls();
  const tour = full || !plan.rooms.length
    ? null
    : houseTour(host, scene, {
        model,
        rooms: plan.rooms,
        scan: false,
        outside: plan.dwelling === 'apartment' ? 'Fuera de estancia' : 'Jardín',
        canvas,
        markers: pinElements,
        onKit: options.onKit,
        onEntity,
        motion,
        queue,
        mode(point) {
          panOffset.set(0, 0, 0);
          labelLayoutWidth = 0;
          displayWalls(!!point);
          update();
          if (point) {
            previousView = { angle, pitch, zoom };
            focusPoint = point;
            pitch = 0.77;
            zoom = Math.max(1.3, Math.hypot(size.x, size.z) / 6.5);
          } else {
            focusPoint = null;
            ({ angle, pitch, zoom } = previousView);
          }
          queue();
        }
      });
  function makePins() {
    overlay.replaceChildren();
    pinElements.clear();
    roomLabels.clear();
    labelLayoutWidth = 0;
    if (!full) {
      guides.replaceChildren();
      overlay.append(guides);
      for (const room of plan.rooms) {
        const point = model.rooms.get(room.id);
        if (!point) continue;
        const label = document.createElement('button');
        label.className = 'world-room';
        label.type = 'button';
        label.textContent = label.title = room.name;
        label.onclick = () => (tour?.active ? tour.go(point) : onRoom(room.id));
        overlay.append(label);
        const line = document.createElementNS(guides.namespaceURI, 'line');
        guides.append(line);
        roomLabels.set(label, { point, line });
      }
    }
    for (const e of entities) {
      const point = model.pins.get(e.entity_id);
      if (!point) continue;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'model-pin';
      b.innerHTML = markerBadge(category(e));
      b.title = b.ariaLabel = e.name + ' · ' + e.area;
      b.onclick = () => (tour?.active ? tour.go(point, e) : onEntity(e));
      overlay.append(b);
      pinElements.set(e.entity_id, { b, point, e });
    }
    update();
  }
  function update() {
    for (const [key, { b, e }] of pinElements) {
      const active = deviceActive(e);
      b.hidden = hidden.has(category(e)) || !!pinTarget || (activeOnly && !tour?.active && !active);
      b.classList.toggle('is-lit', active);
      const online = e.availability === 'online';
      const panel = e.url || e.panel_url;
      b.classList.toggle('offline-pin', !online && !panel);
      const temp = e.state?.temperature;
      const reading =
        category(e) === 'sensor' && online && Number.isFinite(temp)
          ? new Intl.NumberFormat('es-ES', { maximumFractionDigits: 1 }).format(temp) + '°'
          : '';
      if (reading) b.dataset.reading = reading;
      else delete b.dataset.reading;
      const descriptive =
        category(e) === 'cover' && Number.isFinite(e.state?.position)
          ? e.state.position + ' % abierta'
          : category(e) === 'tv' && e.state
            ? e.state.on
              ? 'Encendido'
              : 'Apagado'
            : category(e) === 'speaker' && e.state
              ? e.state.playing
                ? 'Reproduciendo'
                : 'En pausa'
              : '';
      const state = panel
        ? 'Panel del equipo'
        : !online
          ? e.planned
            ? 'Pendiente de vincular'
            : 'Sin conexión'
          : descriptive ||
            reading ||
            (category(e) === 'light' ? (e.state?.on ? 'Encendida' : 'Apagada') : '');
      b.title = b.ariaLabel = [e.name, e.area, state].filter(Boolean).join(' · ');
    }
    queue();
  }
  function fitObject(object) {
    const box = new T.Box3().setFromObject(object);
    box.getCenter(center);
    box.getSize(size);
  }
  function draw() {
    frame = 0;
    if (dead || !host.isConnected) return;
    const w = host.clientWidth,
      h = host.clientHeight;
    if (!w || !h) return;
    const moving = tour?.step(performance.now(), angle);
    if (sectionHeight !== targetHeight) {
      sectionHeight =
        motion() && Math.abs(targetHeight - sectionHeight) > 0.015
          ? sectionHeight + (targetHeight - sectionHeight) * 0.24
          : targetHeight;
      model.cutHeight(sectionHeight);
    }

    if (targetPitch !== null) {
      if (motion() && Math.abs(targetPitch - pitch) > 0.008) pitch += (targetPitch - pitch) * 0.23;
      else {
        pitch = targetPitch;
        targetPitch = null;
      }
    }
    if (
      canvas.clientWidth &&
      (canvas.width !== Math.floor(w * renderer.getPixelRatio()) ||
        canvas.height !== Math.floor(h * renderer.getPixelRatio()))
    )
      renderer.setSize(w, h, false);
    if (motion() && Math.abs(zoom - frameZoom) > 0.004) frameZoom += (zoom - frameZoom) * 0.24;
    else frameZoom = zoom;
    const aspect = w / h,
      diagonal = Math.hypot(size.x, size.z);
    const apartment = plan.dwelling === 'apartment';
    const width = apartment
      ? size.x * Math.abs(Math.cos(angle)) + size.z * Math.abs(Math.sin(angle))
      : diagonal;
    const depth = apartment
      ? size.x * Math.abs(Math.sin(angle)) + size.z * Math.abs(Math.cos(angle))
      : diagonal;
    const half =
      (Math.max(width / aspect, depth * Math.sin(pitch) + size.y * Math.cos(pitch)) *
        (full ? 0.57 : 0.56)) /
      frameZoom;
    camera.left = -half * aspect;
    camera.right = half * aspect;
    camera.top = half;
    camera.bottom = -half;
    target.copy(focusPoint || center).add(panOffset);
    if (motion()) look.lerp(target, 0.22);
    else look.copy(target);
    const distance = Math.max(25, size.length() * 1.5);
    camera.far = distance * 3;
    camera.position.set(
      look.x + distance * Math.sin(angle) * Math.cos(pitch),
      look.y + distance * Math.sin(pitch),
      look.z + distance * Math.cos(angle) * Math.cos(pitch)
    );
    if (tour?.active) {
      cutaway.normal.set(-Math.sin(angle), 0, -Math.cos(angle));
      clipPoint.copy(focusPoint).addScaledVector(cutaway.normal, 0.3);
      cutaway.constant = -clipPoint.dot(cutaway.normal);
    }
    camera.lookAt(look);
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
    tour?.project(camera);
    const occupied = [];
    const entryButton = tour && !tour.active && host.querySelector('.tour-entry:not([hidden])');
    if (entryButton) {
      const entry = entryButton.getBoundingClientRect(),
        bounds = host.getBoundingClientRect();
      occupied.push({
        x: entry.left - bounds.left + entry.width / 2,
        width: entry.width + 4,
        top: entry.top - bounds.top - 2,
        bottom: entry.bottom - bounds.top + 2
      });
    }
    for (const { b, point } of pinElements.values()) {
      if (b.hidden) continue;
      const p = point.clone().project(camera),
        x = ((p.x + 1) * w) / 2,
        y = ((1 - p.y) * h) / 2;
      b.style.left = x + 'px';
      b.style.top = y + 'px';
      occupied.push({ x, width: 32, top: y - 16, bottom: y + 16 });
    }
    if (!tour?.active && (labelLayoutWidth !== w || labelLayoutHeight !== h)) {
      for (const [label, entry] of roomLabels) {
        entry.width = label.offsetWidth;
        entry.height = label.offsetHeight;
      }
      labelLayoutWidth = w;
      labelLayoutHeight = h;
    }
    if (!tour?.active)
      for (const [label, { point, line, width, height }] of roomLabels) {
        const p = point.clone().project(camera),
          anchorX = ((p.x + 1) * w) / 2,
          anchorY = ((1 - p.y) * h) / 2;
        const visible = Math.abs(p.x) <= 1 && Math.abs(p.y) <= 1;
        let x = anchorX,
          top = anchorY;
        if (visible && width && height) {
          let found = false;
          for (let level = 0; level <= roomLabels.size + 3 && !found; level++) {
            for (const sign of level ? [-1, 1] : [0]) {
              const y = anchorY + sign * level * (height + 3);
              if (y < 2 || y + height > h - 2) continue;
              for (const dx of [0, -width * 0.5, width * 0.5, -width, width]) {
                const cx = T.MathUtils.clamp(anchorX + dx, width / 2 + 3, w - width / 2 - 3);
                if (
                  occupied.every(
                    (r) =>
                      Math.abs(r.x - cx) > (r.width + width) / 2 + 2 ||
                      y >= r.bottom + 2 ||
                      y + height <= r.top - 2
                  )
                ) {
                  x = cx;
                  top = y;
                  found = true;
                  break;
                }
              }
              if (found) break;
            }
          }
          occupied.push({ x, width, top, bottom: top + height });
        }
        label.style.left = x + 'px';
        label.style.top = top + 'px';
        const drawLine = visible && Math.hypot(x - anchorX, top - anchorY) > 12;
        line.style.display = drawLine ? '' : 'none';
        if (drawLine) {
          line.setAttribute('x1', anchorX);
          line.setAttribute('y1', anchorY);
          line.setAttribute('x2', x);
          line.setAttribute('y2', top + height / 2);
        }
      }
    if (
      moving ||
      sectionHeight !== targetHeight ||
      targetPitch !== null ||
      Math.abs(frameZoom - zoom) > 0.004 ||
      look.distanceToSquared(target) > 0.0002
    )
      queue();
  }
  function queue() {
    if (!dead && !frame) frame = requestAnimationFrame(draw);
  }
  function stepZoom(scale) {
    zoom = T.MathUtils.clamp(zoom * scale, 0.65, 2.4);
    queue();
  }
  const resize = new ResizeObserver(queue);
  resize.observe(host);
  function pick(event) {
    const bounds = canvas.getBoundingClientRect();
    hit.setFromCamera(
      new T.Vector2(
        ((event.clientX - bounds.left) / bounds.width) * 2 - 1,
        1 - ((event.clientY - bounds.top) / bounds.height) * 2
      ),
      camera
    );
    if (tour?.active) {
      const item =
        hit.intersectObjects(model.hitFloors)[0] ||
        (garden && hit.intersectObjects(garden.children.slice(0, 3))[0]);
      if (item) tour.go(item.point);
      return;
    }
    const item = hit.intersectObjects(model.hitFloors)[0];
    if (pinTarget) {
      if (!item || placeBusy) return;
      const id = pinTarget,
        floor = item.object;
      const relative = (pos, center, span) =>
        T.MathUtils.clamp((0.5 + (pos - center) / span) * 100, 0, 100);
      const x = relative(item.point.x, floor.position.x, floor.scale.x),
        y = relative(item.point.z, floor.position.z, floor.scale.z);
      placeBusy = true;
      Promise.resolve(options.onPlacement(id, floor.userData.room, x, y))
        .then(() => {
          if (dead) return;
          model.pins.set(
            id,
            new T.Vector3(
              item.point.x,
              (plan.rooms.find((r) => r.id === floor.userData.room)?.ceiling_m || 2.6) * 0.72,
              item.point.z
            )
          );
          pinTarget = '';
          makePins();
        })
        .catch(options.onError)
        .finally(() => {
          placeBusy = false;
        });
      return;
    }
    if (item) onRoom(item.object.userData.room);
  }
  const fingers = new Map();
  let pinch = 0;
  const distance = () => {
    const [a, b] = fingers.values();
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  mapNavigation(host, {
    zoom: stepZoom,
    start: () => panOffset.clone(),
    move(origin, dx, dy) {
      const units = (camera.top - camera.bottom) / Math.max(1, host.clientHeight);
      const right = -dx * units,
        forward = (dy * units) / Math.max(0.25, Math.sin(pitch));
      panOffset.set(
        origin.x + right * Math.cos(angle) - forward * Math.sin(angle),
        0,
        origin.z - right * Math.sin(angle) - forward * Math.cos(angle)
      );
      queue();
    }
  });
  canvas.onpointerdown = (e) => {
    targetPitch = null;
    if (e.button !== 0) return;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    canvas.setPointerCapture(e.pointerId);
    if (fingers.size === 2) {
      pinch = distance();
      drag = null;
      return;
    }
    if (e.isPrimary) drag = { x: e.clientX, y: e.clientY, angle, pitch, moved: false };
  };
  canvas.onpointermove = (e) => {
    if (fingers.has(e.pointerId)) fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (fingers.size === 2) {
      const span = distance();
      if (pinch > 0 && span > 0) stepZoom(span / pinch);
      pinch = span;
      return;
    }
    if (!drag || !e.isPrimary) return;
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    if (Math.hypot(dx, dy) > 5) drag.moved = true;
    if (drag.moved) {
      angle = drag.angle - dx * 0.009;
      pitch = T.MathUtils.clamp(drag.pitch + dy * 0.006, 0.18, 1.52);
      queue();
    }
  };
  canvas.onpointerup = (e) => {
    fingers.delete(e.pointerId);
    pinch = 0;
    if (!drag || !e.isPrimary) return;
    const tap = !drag.moved;
    drag = null;
    if (tap) pick(e);
  };
  canvas.onpointercancel = (e) => {
    fingers.delete(e.pointerId);
    pinch = 0;
    drag = null;
  };
  canvas.onkeyup = (e) => {
    if (tour?.key(e, false)) e.preventDefault();
  };
  canvas.onkeydown = (e) => {
    if (tour?.key(e, true)) {
      e.preventDefault();
      return;
    }
    if (
      !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', '+', '=', '-', 'Enter', ' '].includes(
        e.key
      )
    )
      return;
    e.preventDefault();
    if (e.key === 'Enter' || e.key === ' ') {
      if (!full) {
        onOpen();
        return;
      }
      if (pinTarget) {
        const r = canvas.getBoundingClientRect();
        pick({ clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 });
      }
      return;
    }
    if (e.key === 'ArrowLeft') angle -= 0.18;
    if (e.key === 'ArrowRight') angle += 0.18;
    if (e.key === 'ArrowUp') pitch = Math.min(1.52, pitch + 0.12);
    if (e.key === 'ArrowDown') pitch = Math.max(0.18, pitch - 0.12);
    if (e.key === '+' || e.key === '=') stepZoom(1.2);
    if (e.key === '-') stepZoom(1 / 1.2);
    queue();
  };
  fitObject(garden || model.root);
  if (!plan.rooms.length) {
    center.set(0, 0, 0);
    size.set(8, 0.2, 8);
  }
  if (garden) center.y = 0.42;
  look.copy(center);
  tour?.configure(garden || model.root);
  makePins();
  return {
    update,
    zoom: stepZoom,
    walls(low) {
      lowWalls = low;
      targetPitch = low ? 0.74 : 1.06;
      displayWalls(!!tour?.active);
      queue();
    },
    snapshot() {
      if (dead || full || !canvas.width || !canvas.height) return '';
      renderer.render(scene, camera);
      const copy = document.createElement('canvas'),
        scale = Math.min(1, 640 / canvas.width);
      copy.width = Math.round(canvas.width * scale);
      copy.height = Math.max(1, Math.round(canvas.height * scale));
      copy.getContext('2d').drawImage(canvas, 0, 0, copy.width, copy.height);
      return copy.toDataURL('image/webp', 0.7);
    },
    activeOnly(value) {
      activeOnly = value;
      update();
    },
    filter(types) {
      hidden = new Set(types);
      update();
    },
    mark(id) {
      pinTarget = id;
      update();
    },
    focus(id) {
      if (!full) return;
      const floor = model.hitFloors.find((f) => f.userData.room === id);
      if (!floor) return;
      panOffset.set(0, 0, 0);
      update();
      focusPoint = floor.position.clone();
      focusPoint.y = 0.45;
      zoom = T.MathUtils.clamp(
        Math.min(size.x / floor.scale.x, size.z / floor.scale.z) * 0.87,
        1,
        2.35
      );
      queue();
    },
    reset() {
      panOffset.set(0, 0, 0);
      update();
      focusPoint = null;
      angle = 0.62;
      pitch = 0.74;
      zoom = 1;
      queue();
    },
    dispose() {
      dead = true;
      resize.disconnect();
      cancelAnimationFrame(frame);
      tour?.dispose();
      release(scene);
      renderer.dispose();
      renderer.forceContextLoss();
      host.replaceChildren();
    }
  };
}
