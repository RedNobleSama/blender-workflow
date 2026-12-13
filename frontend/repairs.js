import * as THREE from 'three';

// Preview indices always refer to the original primitive, even with a part filter.
// Allocate just the boundary vertices and triangles, never a second copy of the model.
export function repairOverlay({ mesh, source }, holes, focused) {
  const group = new THREE.Group();
  const position = source.attributes.position;
  const frames = new Map();
  mesh.updateWorldMatrix(true, false);
  for (const item of holes) {
    const { id, selected, patch, reason, rim } = item;
    const color = reason ? 0xff776b : selected ? 0x34ffbd : 0xffb446;
    const active = !focused || focused === id;
    const points = rim.map((v) => new THREE.Vector3().fromBufferAttribute(position, v));
    const border = new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints(points),
      new THREE.LineBasicMaterial({
        color,
        transparent: true,
        depthWrite: false,
        depthTest: false,
        opacity: active ? 1 : 0.4,
        toneMapped: false,
      }),
    );
    border.renderOrder = 13;
    group.add(border);
    if (patch.length) {
      const shape = new THREE.BufferGeometry().setFromPoints(
        patch.flat().map((i) => new THREE.Vector3().fromBufferAttribute(position, i)),
      );
      const face = new THREE.Mesh(
        shape,
        new THREE.MeshBasicMaterial({
          side: THREE.DoubleSide,
          color,
          transparent: true,
          depthWrite: false,
          depthTest: false,
          opacity: !active ? 0.13 : selected ? 0.9 : 0.42,
          toneMapped: false,
        }),
      );
      face.renderOrder = 12;
      group.add(face);
    }
    const world = points.map((p) => p.clone().applyMatrix4(mesh.matrixWorld));
    const bounds = new THREE.Box3().setFromPoints(world);
    const center = bounds.getCenter(new THREE.Vector3());
    const direction = new THREE.Vector3();
    const edges = world.map((v) => v.sub(center));
    edges.forEach((v, i) =>
      direction.add(new THREE.Vector3().crossVectors(v, edges[(i + 1) % edges.length])),
    );
    if (!direction.lengthSq()) direction.set(0, 0.45, 1);
    direction.normalize();
    frames.set(id, { center, direction, diameter: bounds.getSize(new THREE.Vector3()).length() });
    // A ring and crosshairs keep small openings visible at the full-model scale.
    const label = new THREE.Group();
    const anchor = center.clone().applyMatrix4(mesh.matrixWorld.clone().invert());
    label.position.copy(anchor);
    const radius =
      Math.max(0.041, frames.get(id).diameter * 0.73) / mesh.matrixWorld.getMaxScaleOnAxis();
    if (frames.get(id).diameter < 0.38 && (active || holes.length <= 12)) {
      const mark = new THREE.Mesh(
        new THREE.RingGeometry(radius * 0.925, radius, 48),
        new THREE.MeshBasicMaterial({
          color,
          side: THREE.DoubleSide,
          transparent: true,
          opacity: active ? 0.94 : 0.35,
          depthWrite: false,
          depthTest: false,
          toneMapped: false,
        }),
      );
      mark.renderOrder = 14;
      label.add(mark);
      group.add(label);
      frames.get(id).marker = label;
    }
  }
  mesh.add(group);
  return {
    frames,
    faceCamera(camera) {
      for (const { marker } of frames.values()) marker?.lookAt(camera.position);
    },
    dispose() {
      group.removeFromParent();
      group.traverse((o) => {
        o.geometry?.dispose();
        o.material?.dispose();
      });
    },
  };
}
