import * as THREE from 'three';

// One XY outline is drawn twice: the physical footprint on the settings card
// and a transparent, top-facing texture on the cut plane in the 3D viewport.
export function paintSection(canvas, rings, aspect = null) {
  const ctx = canvas.getContext('2d'),
    w = canvas.width,
    h = canvas.height;
  const width = aspect ? Math.min(w - 24, (h - 24) * aspect) : w;
  const height = aspect ? width / aspect : h;
  ctx.clearRect(0, 0, w, h);
  ctx.save();
  ctx.translate((w - width) * 0.5, (h - height) * 0.5);
  if (aspect) {
    ctx.strokeStyle = '#46828c';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 6]);
    ctx.strokeRect(0, 0, width, height);
    ctx.setLineDash([]);
  }
  ctx.beginPath();
  for (const ring of rings) {
    ring.forEach(([x, y], i) => {
      const u = x * width,
        v = (1 - y) * height;
      if (!i) ctx.moveTo(u, v);
      else ctx.lineTo(u, v);
    });
    ctx.closePath();
  }
  ctx.fillStyle = aspect ? '#24c7bc85' : '#28d3c8';
  ctx.fill('evenodd');
  ctx.lineWidth = aspect ? 3 : 5;
  ctx.lineJoin = 'round';
  ctx.strokeStyle = '#82fff4';
  ctx.stroke();
  ctx.restore();
}

export function sectionPreview(scene, renderer, part, data, portion) {
  const mesh = part.mesh;
  if (!part.geometry.boundingBox) part.geometry.computeBoundingBox();
  const box = part.geometry.boundingBox.clone().applyMatrix4(mesh.matrixWorld);
  const size = box.getSize(new THREE.Vector3());
  const level = box.min.y + size.y * portion;
  const original = part.material;
  const saved = original.clippingPlanes;
  const active = renderer.localClippingEnabled;
  renderer.localClippingEnabled = true;
  original.clippingPlanes = [new THREE.Plane(new THREE.Vector3(0, 1, 0), -level)];
  original.needsUpdate = true;
  const removed = new THREE.Mesh(
    part.geometry,
    new THREE.MeshBasicMaterial({
      color: 0xff8848,
      transparent: true,
      opacity: 0.24,
      depthWrite: false,
      clippingPlanes: [new THREE.Plane(new THREE.Vector3(0, -1, 0), level)],
    }),
  );
  mesh.add(removed);
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1024;
  paintSection(canvas, data.rings);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const face = new THREE.Mesh(
    new THREE.PlaneGeometry(size.x, size.z),
    new THREE.MeshBasicMaterial({
      map: texture,
      side: THREE.DoubleSide,
      alphaTest: 0.32,
    }),
  );
  face.rotation.x = -Math.PI / 2;
  box.getCenter(face.position);
  face.position.y = level;
  scene.add(face);
  return () => {
    original.clippingPlanes = saved;
    original.needsUpdate = true;
    renderer.localClippingEnabled = active;
    removed.removeFromParent();
    removed.material.dispose();
    face.removeFromParent();
    face.geometry.dispose();
    face.material.dispose();
    texture.dispose();
  };
}
