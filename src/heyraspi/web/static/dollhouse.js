// Las coordenadas de la maqueta proceden del mismo plano porcentual que edita la planta.
import { components, meters, depthMeters } from './plan-pieces.js';
import * as T from './vendor/three-house.js';

function parquet() {
  const tile = document.createElement('canvas');
  tile.width = 512;
  tile.height = 256;
  const g = tile.getContext('2d');
  let seed = 47;
  const random = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  for (let row = 0; row < 16; row++) {
    const offset = (row % 3) * 45;
    for (let col = -1; col < 5; col++) {
      const x = col * 144 + offset,
        y = row * 16;
      g.fillStyle = 'hsl(32 44% ' + (62 + random() * 10) + '%)';
      g.fillRect(x, y, 144, 16);
      g.fillStyle = '#68462360';
      g.fillRect(x, y, 144, 1);
      g.fillRect(x, y, 1, 16);
      for (let i = 0; i < 9; i++) {
        g.fillStyle = random() > 0.5 ? '#ffebc923' : '#6946261b';
        g.fillRect(x + random() * 65, y + 2 + random() * 12, 8 + random() * 65, 0.7);
      }
    }
  }
  const texture = new T.CanvasTexture(tile);
  texture.colorSpace = T.SRGBColorSpace;
  return texture;
}

export function buildHouse(plan) {
  const root = new T.Group(),
    pins = new Map(),
    rooms = new Map(),
    hitFloors = [],
    wallMaterials = new Set(),
    furnishings = new Map();
  let furniture;
  let structural = false;
  const extent = (fn) => plan.rooms.map(fn);
  const x0 = Math.min(...extent((r) => r.x)),
    x1 = Math.max(...extent((r) => r.x + r.width));
  const z0 = Math.min(...extent((r) => r.y)),
    z1 = Math.max(...extent((r) => r.y + r.height));
  const scale = meters(plan);
  const cube = new T.BoxGeometry(1, 1, 1),
    round = new T.CylinderGeometry(0.5, 0.5, 1, 20),
    leaf = new T.SphereGeometry(0.5, 10, 7);
  const timber = parquet(),
    materials = new Map(),
    batches = new Map(),
    pose = new T.Object3D();
  function material(color) {
    const key = (structural ? 'wall:' : '') + color;
    if (!materials.has(key))
      materials.set(
        key,
        new T.MeshStandardMaterial(
          color === 'oak' ? { map: timber, roughness: 0.82 } : { color, roughness: 0.8 }
        )
      );
    const result = materials.get(key);
    if (structural) wallMaterials.add(result);
    return result;
  }
  let group, room;
  const softBox = new T.RoundedBoxGeometry(1, 1, 1, 1, 0.055);
  function part(x, y, z, w, h, d, color, geometry = cube, yaw = 0, tilt = 0) {
    if (furniture && y + h / 2 > 0.09)
      furniture.push([
        group.x + x,
        group.z + z,
        (Math.abs(w * Math.cos(yaw)) + Math.abs(d * Math.sin(yaw))) / 2,
        (Math.abs(d * Math.cos(yaw)) + Math.abs(w * Math.sin(yaw))) / 2,
        y + h / 2
      ]);
    const key = geometry.uuid + (structural ? 'wall:' : '') + color;
    if (!batches.has(key)) batches.set(key, { geometry, mat: material(color), transforms: [] });
    pose.position.set(x + group.x, y, z + group.z);
    pose.scale.set(w, h, d);
    pose.rotation.set(0, yaw, tilt);
    pose.updateMatrix();
    batches.get(key).transforms.push(pose.matrix.clone());
  }
  for (const r of plan.rooms) {
    furniture = null;
    room = r.id;
    const w = r.width * scale,
      d = r.height * depthMeters(plan);
    group = {
      x: (r.x + r.width / 2 - (x0 + x1) / 2) * scale,
      z: (r.y + r.height / 2 - (z0 + z1) / 2) * depthMeters(plan)
    };
    const size = Math.min(w, d),
      wall = r.ceiling_m || 2.6,
      t = Math.min(0.105, size * 0.045);
    const floorTone = { mint: '#bdcfaf', blue: '#abc8d0', rose: '#d9bab2', amber: '#dfc3a1' }[
      r.color
    ];
    const floor = new T.Mesh(
      cube,
      material(plan.dwelling === 'apartment' && floorTone ? floorTone : 'oak')
    );
    floor.position.set(group.x, -0.045, group.z);
    floor.scale.set(w, 0.13, d);
    floor.userData.room = room;
    floor.receiveShadow = true;
    root.add(floor);
    hitFloors.push(floor);
    const plaster =
      { mint: '#c8d2b6', amber: '#e3cbb1', rose: '#d8c0b4', blue: '#c2cfcf' }[r.color] || '#e3d7c5';
    // Muro con hueco real, carpintería, vierteaguas y parteluz.
    if (r.perimeter !== false) {
      structural = true;
      const win = w * 0.48,
        side = (w - win) / 2,
        back = -d / 2 + t / 2;
      part(0, wall * 0.16, back, w, wall * 0.32, t, plaster);
      for (const sign of [-1, 1])
        part((sign * (w - side)) / 2, wall * 0.66, back, side, wall * 0.68, t, plaster);
      part(0, wall * 0.94, back, win, wall * 0.12, t, plaster);
      for (const x of [-win / 2, 0, win / 2])
        part(x, wall * 0.59, back, t * 0.48, wall * 0.55, t * 0.8, '#866041');
      part(0, wall * 0.34, back, win + t, t * 0.57, t * 2, '#b3885f');
      part(0, wall * 0.89, back, win, t * 0.44, t, '#b3885f');
      part(-w / 2 + t / 2, wall * 0.5, 0, t, wall, d, plaster);
      part(-w / 2 + t / 2, wall, 0, t * 1.18, 0.045, d, '#c09a71');
      part(0, wall, back, w, 0.045, t * 1.18, '#c09a71');
      structural = false;
      part(w / 2 - t / 2, 0.12, 0, t, 0.24, d, '#e0cfb5');
      part(0, 0.12, d / 2 - t / 2, w, 0.24, t, '#eadbc6');
    }
    part(0, -0.16, 0, w + 0.04, 0.16, d + 0.04, '#9b7153');
    furniture = [];
    furnishings.set(r.id, furniture);
    for (const piece of r.pieces || []) {
      const angle = (piece.angle * Math.PI) / 180;
      const cos = Math.cos(angle),
        sin = Math.sin(angle);
      structural = ['wall', 'window', 'door'].includes(piece.kind);
      for (const block of components(piece.kind, piece.width, piece.height)) {
        const dx = block.x * piece.width,
          dz = block.z * piece.depth;
        part(
          (piece.x / 100 - 0.5) * w + dx * cos - dz * sin,
          block.y * piece.height + (piece.elevation || 0),
          (piece.y / 100 - 0.5) * d + dx * sin + dz * cos,
          block.w * piece.width,
          block.h * piece.height,
          block.d * piece.depth,
          block.color,
          structural ? cube : softBox,
          -angle
        );
      }
      structural = false;
    }
    rooms.set(room, new T.Vector3(group.x, 0.56, group.z + d * 0.07));
    for (const p of plan.placements.filter((p) => p.room_id === r.id)) {
      pins.set(
        p.entity_id,
        new T.Vector3(group.x + (p.x / 100 - 0.5) * w, wall * 0.72, group.z + (p.y / 100 - 0.5) * d)
      );
    }
  }
  const wallBatches = [];
  for (const { geometry, mat, transforms } of batches.values()) {
    const mesh = new T.InstancedMesh(geometry, mat, transforms.length);
    transforms.forEach((m, i) => mesh.setMatrixAt(i, m));
    mesh.castShadow = mesh.receiveShadow = true;
    root.add(mesh);
    if (wallMaterials.has(mat)) wallBatches.push({ mesh, transforms });
  }
  function heightAt(x, z) {
    let height = 0;
    for (const floor of hitFloors) {
      if (
        Math.abs(floor.position.x - x) > floor.scale.x / 2 + 0.22 ||
        Math.abs(floor.position.z - z) > floor.scale.z / 2 + 0.22
      )
        continue;
      for (const [cx, cz, halfWidth, halfDepth, top] of furnishings.get(floor.userData.room)) {
        if (
          top > height &&
          Math.abs(x - cx) < halfWidth + 0.22 &&
          Math.abs(z - cz) < halfDepth + 0.22
        )
          height = top;
      }
    }
    return height;
  }
  // Shorten the solid boxes themselves so their cut surfaces remain closed and cast shadows.
  const clipped = pose.matrix.clone();
  function cutHeight(metres) {
    for (const { mesh, transforms } of wallBatches) {
      transforms.forEach((source, i) => {
        const m = source.elements,
          height = m[5],
          bottom = m[13] - height / 2;
        const h = Math.min(height, Math.max(0, metres - bottom));
        clipped.copy(source);
        if (h === 0) clipped.makeScale(0, 0, 0);
        else {
          clipped.elements[5] = h;
          clipped.elements[13] = bottom + h / 2;
        }
        mesh.setMatrixAt(i, clipped);
      });
      mesh.instanceMatrix.needsUpdate = true;
      mesh.computeBoundingSphere();
    }
  }
  return { root, pins, rooms, hitFloors, wallMaterials, heightAt, cutHeight };
}
