import * as T from './vendor/three-house.js';

// El terreno y la vegetación son el marco de la maqueta. No forman parte del plano guardado.
export function gardenFor(house) {
  const bounds = new T.Box3().setFromObject(house),
    size = bounds.getSize(new T.Vector3());
  const root = new T.Group(),
    rx = size.x * 0.5 + 1.35,
    rz = size.z * 0.5 + 1.2;
  const shape = new T.Shape();
  const k = 0.65;
  shape.moveTo(-rx + 0.82, -rz);
  shape.bezierCurveTo(-rx * 0.45, -rz - 0.08, rx * 0.56, -rz - 0.12, rx - 0.72, -rz);
  shape.quadraticCurveTo(rx + 0.18, -rz + 0.07, rx, -rz + k);
  shape.bezierCurveTo(rx + 0.08, -rz * 0.4, rx + 0.19, rz * 0.45, rx - 0.05, rz - k);
  shape.quadraticCurveTo(rx - 0.2, rz + 0.1, rx - 0.9, rz + 0.1);
  shape.lineTo(-rx + 0.95, rz + 0.1);
  shape.quadraticCurveTo(-rx - 0.08, rz, -rx, rz - 0.9);
  shape.lineTo(-rx, -rz + 0.8);
  shape.quadraticCurveTo(-rx, -rz, -rx + 0.82, -rz);
  const layer = (base, depth, bevel, color) => {
    const g = new T.ExtrudeGeometry(shape, {
      depth,
      bevelEnabled: true,
      bevelThickness: bevel,
      bevelSize: bevel,
      bevelSegments: 2,
      curveSegments: 12
    });
    g.rotateX(-Math.PI / 2);
    const mesh = new T.Mesh(g, new T.MeshStandardMaterial({ color, roughness: 1 }));
    mesh.position.y = base;
    mesh.receiveShadow = mesh.castShadow = true;
    root.add(mesh);
  };
  layer(-0.67, 0.27, 0.085, '#907f65');
  layer(-0.42, 0.081, 0.055, '#c1a981');
  layer(-0.34, 0.047, 0.082, '#9ba675');
  const sphere = new T.SphereGeometry(1, 12, 9),
    cylinder = new T.CylinderGeometry(0.65, 1, 1, 8);
  const batches = new Map(),
    dummy = new T.Object3D();
  function add(g, c, x, y, z, w, h, d, rz = 0) {
    const key = g.uuid + c;
    if (!batches.has(key)) batches.set(key, { g, c, transforms: [] });
    dummy.position.set(x, y, z);
    dummy.rotation.set(0, 0, rz);
    dummy.scale.set(w, h, d);
    dummy.updateMatrix();
    batches.get(key).transforms.push(dummy.matrix.clone());
  }
  function tree(x, z, scale, palette) {
    const leaf = ['#5b785f', '#799374', '#97ac7c', '#aeb990'];
    add(cylinder, '#786d56', x, 0.42 * scale, z, 0.063 * scale, 1.4 * scale, 0.063 * scale);
    add(
      cylinder,
      '#8a775a',
      x - 0.13 * scale,
      0.88 * scale,
      z,
      0.04 * scale,
      0.6 * scale,
      0.04 * scale,
      0.55
    );
    for (let i = 0; i < 8; i++) {
      const a = i * 2.4 + palette;
      add(
        sphere,
        leaf[(i + palette) % 4],
        x + Math.cos(a) * 0.27 * scale,
        (1.16 + (i % 3) * 0.18) * scale,
        z + Math.sin(a) * 0.27 * scale,
        (0.38 + (i % 2) * 0.06) * scale,
        (0.47 + (i % 3) * 0.05) * scale,
        0.42 * scale
      );
    }
  }
  tree(-rx + 0.46, -rz + 0.67, 1.18, 1);
  tree(-rx + 0.52, -rz + 1.75, 0.78, 2);
  tree(rx - 0.52, rz - 1.03, 0.75, 0);
  for (let i = 0; i < 23; i++) {
    const z = -rz + 0.65 + (i * (2 * rz - 1.3)) / 22;
    add(
      sphere,
      i % 3 === 0 ? '#929678' : i % 3 === 1 ? '#a2aa84' : '#778c6f',
      -rx + 0.33 + Math.sin(i * 5) * 0.1,
      -0.16,
      z,
      0.16 + (i % 3) * 0.055,
      0.1 + (i % 4) * 0.045,
      0.22
    );
  }
  for (let i = 0; i < 6; i++)
    add(sphere, '#d3c8ad', rx - 0.5 + i * 0.05, -0.23, -rz + 0.8 + i * 0.5, 0.24, 0.05, 0.17);
  for (const { g, c, transforms } of batches.values()) {
    const mesh = new T.InstancedMesh(
      g,
      new T.MeshStandardMaterial({ color: c, roughness: 1 }),
      transforms.length
    );
    transforms.forEach((m, i) => mesh.setMatrixAt(i, m));
    mesh.castShadow = mesh.receiveShadow = true;
    root.add(mesh);
  }
  return root;
}
