// Perspective instrument markings in a single plane. Shader colours are display RGB,
// composed premultiplied so the same canvas exports correctly over transparent PNG.
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { PLYLoader } from 'three/examples/jsm/loaders/PLYLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

function makeStage() {
  const contact = new THREE.WebGLRenderTarget(512, 512, {
    generateMipmaps: true,
    minFilter: THREE.LinearMipmapLinearFilter,
  });
  const material = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    premultipliedAlpha: true,
    uniforms: { contact: { value: contact.texture }, dpi: { value: 1 } },
    vertexShader: `
      varying vec2 p;
      void main() {
        p = vec2(position.x, -position.y);
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.);
      }`,
    fragmentShader: `
      varying vec2 p;
      uniform sampler2D contact;
      uniform float dpi;
      const float TAU = 6.2831853;
      const vec3 CYAN = vec3(.22,.96,.97);
      const vec3 ICE = vec3(.71,1.,1.);
      const vec3 BLUE = vec3(.05,.57,.94);
      const vec3 VIOLET = vec3(.62,.49,1.);
      vec4 ink = vec4(0.);
      float r, pixel;
      void layer(vec3 color, float opacity) {
        float a = clamp(opacity, 0., 1.);
        ink = mix(ink, vec4(color, 1.), a);
      }
      float ring(float radius, float width) {
        return 1.-smoothstep(width*.5-.48, width*.5+.48, abs(r-radius)/pixel);
      }
      float glow(float radius, float width) {
        float x = (r-radius)/width;
        return exp(-x*x);
      }
      float band(float lo, float hi) {
        return smoothstep(lo-pixel,lo+pixel,r) * (1.-smoothstep(hi-pixel,hi+pixel,r));
      }
      float sector(float angle, float count, float length) {
        float dist = abs(fract(angle * count + .5)-.5)*TAU/count;
        float extent = .5*length*TAU/count;
        return 1.-smoothstep(extent-pixel*.5, extent+pixel*.5,dist);
      }
      void main() {
        r = length(p);
        pixel = max(1e-5, length(vec2(dFdx(r),dFdy(r))) * dpi);
        vec2 cell = p*5.;
        vec2 dist = abs(fract(cell+.5)-.5)/max(fwidth(cell)*dpi, vec2(.0001));
        float fade = (1.-smoothstep(1.08,4.5,r)) * (1.-smoothstep(.25,.8,fwidth(cell.y)*dpi));
        float grid = 1.-smoothstep(.0, .95, min(dist.x,dist.y));
        float points = 1.-smoothstep(.25,1.35, length(dist));
        layer(vec3(.12,.40,.66), fade*(grid*.23 + points*.24));
        layer(BLUE, glow(.83,.41)*.09);
        if (r>1.38) { gl_FragColor=ink; return; }

        // Quiet glass centre, with the contact pass projected back onto the floor.
        layer(vec3(.02,.15,.22),band(-1.,.81)*.61);
        layer(vec3(.025,.57,.71),glow(.77,.12)*.18);
        vec2 uv = .5*p+.5;
        float shade = .17*textureLod(contact,uv,1.75).a
                    + .33*textureLod(contact,uv,3.8).a
                    + .50*textureLod(contact,uv,5.1).a;
        layer(vec3(.005,.02,.04),exp(-4.*r*r)*.28 + shade*.87);
        layer(CYAN, .12*ring(.56,.75) + .28*ring(.69,.85));

        float angle = atan(p.x,p.y)/TAU + .5;
        float ticks = sector(angle, 120., .16)*band(.887,.908);
        float major = sector(angle, 24., .047)*band(.882,.932);
        float arc = sector(angle+.016, 6., .70);
        float tip = sector(angle+.067,6.,.074);
        float accent = sector(angle-.067, 3., .125);
        vec3 tint = mix(CYAN, VIOLET, accent);

        // Primary illuminated rail. Wide, faint halos below sharp arc cores.
        layer(BLUE, .18*glow(.806,.095));
        layer(tint, (.12+.23*arc)*glow(.817,.032));
        layer(CYAN, .58*ring(.764,.85));
        layer(tint, .20*band(.795,.836)*arc);
        layer(tint, .42*ring(.804,1.2) + .92*arc*ring(.818,2.2));
        layer(ICE, .93*tip*ring(.818,2.5));
        layer(CYAN, .60*ring(.847,.86));
        layer(CYAN,.25*ring(.876,.60) + .7*ticks + major);
        layer(BLUE, .52*ring(.954,.86));
        float outside = sector(angle+.05,4.,.83);
        layer(CYAN, .49*outside*ring(.988,.9));
        layer(tint, accent*(.36*glow(.988,.024)+ring(.988,1.8)));
        float keys = sector(angle+.004,8.,.012);
        layer(ICE, .94*keys*band(.964,1.008));
        gl_FragColor = ink;
      }`,
  });
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(11, 11), material);
  floor.rotation.x = -Math.PI / 2;

  // A one-shot render from below records the closest surface height. Mip levels
  // provide different penumbra widths without an extra pass on every orbit.
  const depth = new THREE.ShaderMaterial({
    side: THREE.DoubleSide,
    vertexShader: `
      varying float height;
      void main() {
        vec4 view = modelViewMatrix * vec4(position, 1.);
        height = -view.z;
        gl_Position = projectionMatrix * view;
      }`,
    fragmentShader: `
      varying float height;
      void main(){ gl_FragColor = vec4(0.,0.,0.,exp(-height*7.)); }`,
  });
  function fit(renderer, scene, radius, y) {
    const underside = new THREE.OrthographicCamera(-radius, radius, radius, -radius, 0.001, 6);
    underside.position.set(0, y - 0.003, 0);
    underside.up.set(0, 0, 1);
    underside.lookAt(0, y, 0);
    floor.scale.setScalar(radius);
    floor.position.y = y;
    material.uniforms.dpi.value = renderer.getPixelRatio();
    const visible = floor.visible;
    floor.visible = false;
    scene.overrideMaterial = depth;
    renderer.setRenderTarget(contact);
    renderer.render(scene, underside);
    renderer.setRenderTarget(null);
    scene.overrideMaterial = null;
    floor.visible = visible;
  }
  return { floor, fit };
}

// Barycentric edge coverage gives thin antialiased lines even on dense TripoSR
// meshes. Keep the exact GLB materials and vertex colours for switching back.
function blueprint() {
  return new THREE.ShaderMaterial({
    side: THREE.DoubleSide,
    vertexShader: `
      varying vec3 bary, n, eye;
      void main() {
        vec4 pos = modelViewMatrix * vec4(position,1.);
        n = normalMatrix * normal;
        eye = -pos.xyz;
        bary = vec3(0.);
        bary[gl_VertexID % 3] = 1.;
        gl_Position = projectionMatrix * pos;
      }`,
    fragmentShader: `
      varying vec3 bary, n, eye;
      void main() {
        vec3 width = max(fwidth(bary),vec3(.00001));
        vec3 d = bary/width;
        float edge = 1.-smoothstep(.10,.65,min(d.x,min(d.y,d.z)));
        float rim = pow(1.-abs(dot(normalize(n), normalize(eye))),2.);
        float light = max(0.,dot(normalize(n),normalize(vec3(-.45,.72,.62))));
        vec3 fill = vec3(.014,.063,.15) + vec3(.018,.17,.23)*light;
        vec3 lines = mix(vec3(.085,.57,.84),vec3(.27,.98,1.),light);
        float opacity = mix(.95,.44,smoothstep(.25,1.5,length(width)));
        gl_FragColor = vec4(mix(fill,lines,edge*opacity) + rim*vec3(.14,.44,.46),1.);
      }`,
  });
}

export function createViewer(host) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(THREE.MathUtils.clamp(devicePixelRatio, 1.35, 2));
  renderer.domElement.setAttribute('aria-label', '三维模型，拖动旋转，滚轮缩放');
  host.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(27, 1, 0.01, 100);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enablePan = false;
  controls.autoRotateSpeed = 1.8;
  const loader = new GLTFLoader();
  const stage = makeStage();
  const lines = blueprint();
  scene.add(stage.floor, new THREE.HemisphereLight(0xfffaf2, 0xc5d1eb, 1.68));
  function softbox(color, intensity, x, y, z) {
    const light = new THREE.DirectionalLight(color, intensity);
    light.position.set(x, y, z);
    scene.add(light);
  }
  softbox(0xfff3de, 2.02, -4, 6, 5);
  softbox(0xeaf6ff, 1.08, 5, 2, 3);
  softbox(0x4defff, 2.35, 3, 4, -6);
  softbox(0xb198ff, 1.18, -6, 2, -5);

  let asset,
    frame,
    request = 0,
    baseline = 7,
    samples = [],
    pendingHome = false;
  const meshes = [];
  const direction = new THREE.Vector3(0.1, 0.168, 1).normalize();
  const right = new THREE.Vector3().crossVectors(camera.up, direction).normalize();
  const up = new THREE.Vector3().crossVectors(direction, right);
  // Blender Z-up corresponds to GLB Y-up.
  const axes = [new THREE.Vector3(0, 1, 0), new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 0, -1)];
  const paths = document.querySelectorAll('.axis path');
  const labels = document.querySelectorAll('.axis text');
  function draw() {
    if (!asset) return;
    renderer.render(scene, camera);
    const value = String(Math.round((100 * baseline) / controls.getDistance()));
    if (host.dataset.zoom !== value) host.dataset.zoom = value;
    const inverse = camera.quaternion.clone().invert();
    const projected = axes.map((axis) => {
      const { x, y } = axis.clone().applyQuaternion(inverse);
      const length = Math.hypot(x, y);
      return { dir: new THREE.Vector2(x, -y).normalize(), length };
    });
    projected.forEach(({ dir, length }, i) => {
      // Keep foreshortened axes readable. Fade the shorter arrow when two
      // axes line up during orbit, instead of drawing a letter over its neighbour.
      const reach = Math.max(13, length * 23);
      const label = reach + 7;
      let opacity = THREE.MathUtils.smoothstep(length, 0.015, 0.13);
      projected.forEach((other, j) => {
        if (length > other.length || (length === other.length && i <= j)) return;
        if (dir.dot(other.dir) <= 0) return;
        const clearance = Math.abs(dir.cross(other.dir)) * label;
        opacity *= THREE.MathUtils.smoothstep(clearance, 4, 10);
      });
      paths[i]?.setAttribute('d', 'M37 36l' + dir.x * reach + ' ' + dir.y * reach);
      paths[i]?.setAttribute('opacity', opacity);
      labels[i]?.setAttribute('x', 37 + label * dir.x);
      labels[i]?.setAttribute('y', 40 + label * dir.y);
      labels[i]?.setAttribute('opacity', opacity);
      labels[i]?.setAttribute('text-anchor', 'middle');
    });
  }
  controls.addEventListener('change', draw);
  function spin(value) {
    cancelAnimationFrame(frame);
    controls.autoRotate = Boolean(value);
    if (!value) return;
    let previous = performance.now();
    function tick(now) {
      if (!controls.autoRotate) return;
      controls.update(Math.min((now - previous) / 1000, 0.1));
      previous = now;
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
  }
  function zoom(factor) {
    if (!asset || !Number.isFinite(factor) || factor <= 0) return;
    camera.position.divideScalar(factor);
    controls.update(0);
  }

  // Find the closest framing that fits the silhouette and the full projected
  // platform in the space between the top and bottom toolbars.
  function measure(radius, y) {
    samples = [];
    const point = new THREE.Vector3();
    const add = (floor) => samples.push([point.dot(right), point.dot(up), point.dot(direction), floor]);
    for (const { mesh, geometry } of meshes) {
      const positions = geometry.attributes.position;
      const stride = Math.max(1, Math.floor(positions.count / 3500));
      for (let i = 0; i < positions.count; i += stride) {
        point.fromBufferAttribute(positions, i).applyMatrix4(mesh.matrixWorld);
        add(false);
      }
    }
    for (let i = 0; i < 64; i++) {
      const a = (i * Math.PI) / 32;
      point.set(radius * Math.cos(a), y, radius * Math.sin(a));
      add(true);
    }
  }
  function resize(reset = false) {
    const w = host.clientWidth,
      h = host.clientHeight;
    if (!asset) return;
    if (!w || !h) {
      pendingHome ||= reset;
      return;
    }
    reset ||= pendingHome;
    pendingHome = false;
    const ratio = reset ? 1 : controls.getDistance() / baseline;
    renderer.setSize(w, h, false);
    const k = 0.5 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    const top = THREE.MathUtils.clamp(82 / h, 0.115, 0.19);
    const bottom = THREE.MathUtils.clamp(93 / h, 0.125, 0.23);
    let lo = 1.5,
      hi = 25,
      offset = 0;
    for (let i = 0; i < 15; i++) {
      const distance = (lo + hi) * 0.5;
      let maxY = -Infinity,
        minY = Infinity,
        foot = Infinity,
        width = 0;
      for (const [x, y, z, floor] of samples) {
        const scale = k / (distance - z);
        width = Math.max(width, Math.abs(x) * scale);
        maxY = Math.max(maxY, y * scale);
        minY = Math.min(minY, y * scale);
        if (!floor) foot = Math.min(foot, y * scale);
      }
      if (maxY - foot > 0.61 || maxY - minY > 1 - top - bottom || width > (0.45 * w) / h) {
        lo = distance;
      } else {
        hi = distance;
        offset = (bottom - top - maxY - minY) * 0.5;
      }
    }
    baseline = hi;
    camera.setViewOffset(w, h, 0, h * offset, w, h);
    controls.minDistance = Math.max(1.3, baseline / 4);
    controls.maxDistance = baseline * 3;
    if (reset) camera.position.copy(direction);
    camera.position.setLength(baseline * ratio);
    if (!controls.update(0)) draw();
  }
  new ResizeObserver(() => resize()).observe(host);
  function home() {
    resize(true);
  }
  function dispose(item) {
    item?.traverse((p) => {
      if (!p.isMesh) return;
      p.material.map?.dispose();
      p.material.dispose();
      p.geometry.dispose();
    });
  }
  // A restrained studio rim reflection on glancing surfaces, added after
  // material lighting. Base colour, texture and original geometry stay intact.
  function reflection(shader) {
    shader.fragmentShader = shader.fragmentShader.replace(
      '#include <opaque_fragment>',
      `float fresnel = pow(1.-clamp(dot(normal,normalize(vViewPosition)),0.,1.), 3.6);
       vec3 strip = mix(vec3(.057,.036,.132), vec3(.02,.43,.67),
                        smoothstep(-.28,1.,normal.x + .28*normal.y));
       outgoingLight += fresnel * strip;
       #include <opaque_fragment>`,
    );
  }
  async function readAsset(url) {
    if (!url.endsWith('/raw.ply')) return (await loader.loadAsync(url)).scene;
    // PLY is Z-up in the pipeline. Fit a display copy without altering the stored mesh.
    const geometry = await new PLYLoader().loadAsync(url);
    geometry.rotateX(-Math.PI / 2);
    geometry.center();
    geometry.computeBoundingBox();
    const extent = geometry.boundingBox.getSize(new THREE.Vector3());
    const longest = Math.max(extent.x, extent.y, extent.z);
    if (!Number.isFinite(longest) || !longest) {
      geometry.dispose();
      throw new Error('无效的三维网格');
    }
    const factor = 2 / longest;
    geometry.scale(factor, factor, factor);
    geometry.computeVertexNormals();
    const material = new THREE.MeshStandardMaterial({
      vertexColors: geometry.hasAttribute('color'),
      side: THREE.DoubleSide,
      roughness: 0.64,
    });
    const root = new THREE.Group();
    root.add(new THREE.Mesh(geometry, material));
    return root;
  }
  async function load(url) {
    const current = ++request;
    spin(false);
    const next = await readAsset(url);
    if (request !== current) {
      dispose(next);
      return;
    }
    if (asset) {
      scene.remove(asset);
      for (const part of meshes) {
        part.mesh.material = part.material;
        part.mesh.geometry = part.geometry;
        part.wire?.dispose();
      }
      meshes.length = 0;
      dispose(asset);
    }
    asset = next;
    scene.add(asset);
    const box = new THREE.Box3().setFromObject(asset);
    const size = box.getSize(new THREE.Vector3());
    asset.position.sub(box.getCenter(new THREE.Vector3()));
    asset.updateMatrixWorld(true);
    asset.traverse((mesh) => {
      if (!mesh.isMesh) return;
      if (mesh.material.isMeshStandardMaterial) mesh.material.onBeforeCompile = reflection;
      meshes.push({ mesh, material: mesh.material, geometry: mesh.geometry });
    });
    const y = -size.y * 0.5 - 0.005;
    const radius = Math.max(size.x, size.z, 1.48) * 0.79;
    stage.fit(renderer, scene, radius, y);
    measure(radius, y);
    home();
    return meshes.reduce(
      (counts, { geometry }) => {
        counts.vertices += geometry.attributes.position.count;
        counts.triangles += (geometry.index?.count || geometry.attributes.position.count) / 3;
        return counts;
      },
      { vertices: 0, triangles: 0 },
    );
  }
  function wire(value) {
    for (const part of meshes) {
      if (value && !part.wire) {
        // Only expand position and normal, not textures or dense vertex colours.
        const triangles = new THREE.BufferGeometry();
        for (const name of ['position', 'normal']) {
          triangles.setAttribute(name, part.geometry.getAttribute(name));
        }
        triangles.setIndex(part.geometry.index);
        part.wire = triangles.index ? triangles.toNonIndexed() : triangles;
      }
      part.mesh.geometry = value ? part.wire : part.geometry;
      part.mesh.material = value ? lines : part.material;
    }
    draw();
  }
  function grid(visible) {
    stage.floor.visible = Boolean(visible);
    draw();
  }
  function capture() {
    draw();
    return renderer.domElement.toDataURL('image/png');
  }
  return { load, wire, spin, home, zoom, grid, capture };
}
