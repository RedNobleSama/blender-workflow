import * as THREE from 'three';

// Hits are keyed by the original GLB primitive's triangle order. Group adjacent
// hits only, so a tiny disconnected cluster can be framed independently.
export function highlightFaces(mesh, source, flags, kind) {
  if (!source.index || source.index.count !== flags.length * 3)
    throw new Error('三角面索引与模型不一致。');
  const vertices = source.attributes.position;
  const corners = [],
    roots = new Int32Array(vertices.count).fill(-1);
  function root(i) {
    if (roots[i] < 0) roots[i] = i;
    while (i !== roots[i]) {
      roots[i] = roots[roots[i]];
      i = roots[i];
    }
    return i;
  }
  const index = source.index;
  for (let i = 0; i < flags.length; i++) {
    if (!(flags[i] & kind)) continue;
    const a = index.getX(i * 3),
      b = index.getX(i * 3 + 1),
      c = index.getX(i * 3 + 2);
    corners.push(a, b, c);
    const ra = root(a),
      rb = root(b),
      rc = root(c);
    roots[ra] = roots[rb] = roots[rc] = Math.min(ra, rb, rc);
  }
  const regions = new Map();
  for (let i = 0; i < corners.length; i += 3) {
    const key = root(corners[i]);
    if (!regions.has(key)) regions.set(key, []);
    regions.get(key).push(i);
  }
  const clusters = [...regions.values()].sort((a, b) => b.length - a.length);
  const shape = new THREE.BufferGeometry();
  shape.setAttribute('position', vertices.clone());
  shape.setIndex(corners);
  const material = new THREE.MeshBasicMaterial({
    color: 0xff4574,
    transparent: true,
    opacity: 0.88,
    depthTest: false,
    depthWrite: false,
    side: THREE.DoubleSide,
  });
  const marker = new THREE.Mesh(shape, material);
  marker.renderOrder = 6;
  mesh.add(marker);
  function frame(region) {
    const box = new THREE.Box3(),
      direction = new THREE.Vector3(),
      first = new THREE.Vector3();
    const a = new THREE.Vector3(),
      b = new THREE.Vector3(),
      c = new THREE.Vector3();
    let magnitude = 0;
    for (const i of clusters[region]) {
      a.fromBufferAttribute(vertices, corners[i]);
      b.fromBufferAttribute(vertices, corners[i + 1]);
      c.fromBufferAttribute(vertices, corners[i + 2]);
      box.expandByPoint(a).expandByPoint(b).expandByPoint(c);
      const normal = b.sub(a).cross(c.sub(a));
      magnitude += normal.length();
      if (normal.lengthSq() > first.lengthSq()) first.copy(normal);
      direction.add(normal);
    }
    if (direction.length() < magnitude * 0.25) direction.copy(first);
    if (!direction.lengthSq()) direction.set(0.3, 0.4, 1);
    direction.transformDirection(mesh.matrixWorld);
    box.applyMatrix4(mesh.matrixWorld);
    const center = box.getCenter(new THREE.Vector3());
    if (center.dot(direction) < 0) direction.negate();
    const diameter = box.getSize(new THREE.Vector3()).length();
    return { center, direction, diameter };
  }
  function dispose() {
    marker.removeFromParent();
    shape.dispose();
    material.dispose();
  }
  return { count: clusters.length, frame, dispose };
}
