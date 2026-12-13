import * as THREE from 'three';

// Cameras use Blender's axes after conversion to glTF (X, Z, -Y). Top and
// bottom maintain X to the right. The prompt never determines the front.
const faces = [
  ['front', '正面', '−Y', [0, 0, 1], [0, 1, 0], [0, 2]],
  ['right', '右侧', '+X', [1, 0, 0], [0, 1, 0], [1, 2]],
  ['back', '背面', '+Y', [0, 0, -1], [0, 1, 0], [0, 2]],
  ['left', '左侧', '−X', [-1, 0, 0], [0, 1, 0], [1, 2]],
  ['top', '俯视', '+Z', [0, 1, 0], [0, 0, -1], [0, 1]],
  ['bottom', '仰视', '−Z', [0, -1, 0], [0, 0, 1], [0, 1]],
];
const size = 1024;

export function projections(renderer, asset, meshes, mm, plain) {
  if (!asset || !meshes.length) throw new Error('请等待模型加载完成。');
  const scene = new THREE.Scene();
  const material = new THREE.MeshStandardMaterial({
    color: 0xbac5d6,
    roughness: 0.76,
    metalness: 0,
    side: THREE.DoubleSide,
  });
  // Borrow vertex and texture buffers without changing the orbit preview.
  // Use each mesh's saved material, even if the main viewer shows a wireframe.
  asset.updateMatrixWorld(true);
  for (const part of meshes) {
    const copy = new THREE.Mesh(part.source, plain ? material : part.material);
    copy.matrixAutoUpdate = false;
    copy.matrix.copy(part.mesh.matrixWorld);
    scene.add(copy);
  }
  const bounds = new THREE.Box3().setFromObject(scene, true);
  const center = bounds.getCenter(new THREE.Vector3());
  const { x, y, z } = bounds.getSize(new THREE.Vector3());
  const dimensions = [x, z, y],
    longest = Math.max(...dimensions);
  if (!Number.isFinite(longest) || longest <= 0) throw new Error('网格范围无效。');
  const span = longest * 1.14;
  const measured = dimensions.map((v) => (v * 1000) / asset.scale.x);
  const calibrated =
    Array.isArray(mm) &&
    mm.length === 3 &&
    mm.every((v, i) => Number.isFinite(v) && v >= 0 && Math.abs(v - measured[i]) <= 0.002);
  const views = faces.map(([id, label, axis, eye, up, axes]) => ({
    id,
    label,
    axis,
    eye,
    up,
    axes,
    extents: axes.map((i) => dimensions[i] / span),
    lengths: calibrated ? axes.map((i) => mm[i]) : null,
  }));
  const camera = new THREE.OrthographicCamera(
    -span / 2,
    span / 2,
    span / 2,
    -span / 2,
    0.001 * longest,
    6 * longest,
  );
  scene.add(new THREE.HemisphereLight(0xfffefa, 0xc2d3ea, plain ? 1.08 : 1.55));
  // Studio light rig stays relative to each view, including the underside.
  const lights = [
    [0xfff4e8, plain ? 2.72 : 2.45, -4, 5, 5],
    [0xeff8ff, plain ? 0.66 : 1.1, 6, 1, 3],
    [0xdcefff, plain ? 1.6 : 1.95, 3, 4, -5],
  ].map(([color, intensity, ...position]) => {
    const source = new THREE.DirectionalLight(color, intensity);
    scene.add(source);
    return { source, position: new THREE.Vector3(...position) };
  });
  const target = new THREE.WebGLRenderTarget(size, size, {
    colorSpace: THREE.SRGBColorSpace,
    samples: 4,
    generateMipmaps: false,
  });
  const buffer = new Uint8Array(size * size * 4);
  let disposed = false;
  function render(i) {
    if (disposed || renderer.getContext().isContextLost())
      throw new Error('三维视图已中断，请重新打开。');
    const view = views[i];
    camera.up.fromArray(view.up);
    camera.position
      .fromArray(view.eye)
      .multiplyScalar(longest * 3)
      .add(center);
    camera.lookAt(center);
    for (const { source, position } of lights)
      source.position.copy(position).applyQuaternion(camera.quaternion);
    const previous = renderer.getRenderTarget();
    try {
      renderer.setRenderTarget(target);
      renderer.render(scene, camera);
      renderer.readRenderTargetPixels(target, 0, 0, size, size, buffer);
    } finally {
      renderer.setRenderTarget(previous);
    }
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext('2d');
    const image = ctx.createImageData(size, size);
    const stride = size * 4;
    for (let row = 0; row < size; row++) {
      image.data.set(buffer.subarray(row * stride, (row + 1) * stride), (size - 1 - row) * stride);
    }
    ctx.putImageData(image, 0, 0);
    canvas.setAttribute('aria-label', view.label + '正交投影');
    return canvas;
  }
  function dispose() {
    disposed = true;
    material.dispose();
    target.dispose();
    scene.clear();
  }
  return { views, dimensions: calibrated ? mm : null, render, dispose };
}
