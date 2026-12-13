const $ = (q) => document.querySelector(q);
const loadImage = async (url) => {
  const img = new Image();
  img.src = url;
  await img.decode();
  return img;
};

// All edits stay in the source coordinate system. Undo stores paths, not full-size bitmaps.
export function createMaskEditor({ fileURL, submit }) {
  const modal = $('#maskEditor'),
    canvas = $('#paint'),
    surface = $('#paintSurface');
  const context = canvas.getContext('2d', { willReadFrequently: true });
  const initial = document.createElement('canvas');
  const origin = initial.getContext('2d', { willReadFrequently: true });
  const cursor = $('#brushCursor');
  let job,
    source,
    pattern,
    stroke,
    strokes = [],
    redo = [],
    mode = 'erase',
    compare = false,
    ready = false,
    working = false;
  function error(text = '') {
    $('#maskError').textContent = text;
    $('#maskError').hidden = !text;
  }
  function values() {
    $('#brushValue').textContent = $('#brushSize').value + ' px';
    $('#fillValue').textContent = $('#maskFill').value + '%';
    $('#undo').disabled = !strokes.length || compare || working;
    $('#redo').disabled = !redo.length || compare || working;
    $('#saveMask').disabled = !ready || working || compare;
    $('#resetMask').disabled = working || !ready;
    $('#showOriginal').disabled = working || !ready;
    $('#showOriginal').setAttribute('aria-pressed', String(compare));
    $('#showOriginal').lastChild.textContent = compare ? '返回编辑' : '对比原图';
    $('#erase').setAttribute('aria-pressed', String(mode === 'erase'));
    $('#restore').setAttribute('aria-pressed', String(mode === 'restore'));
    canvas.classList.toggle('comparing', compare);
    cursor.classList.toggle('positive', mode === 'restore');
    if (compare) cursor.hidden = true;
  }
  function trace(path, offset = 0) {
    context.save();
    context.strokeStyle = context.fillStyle = path.mode === 'restore' ? pattern : '#fff';
    context.globalCompositeOperation = path.mode === 'restore' ? 'source-over' : 'destination-out';
    context.lineWidth = path.size;
    context.lineJoin = context.lineCap = 'round';
    const [x, y] = path.points[offset];
    context.beginPath();
    if (path.points.length === 1) {
      context.arc(x, y, path.size / 2, 0, Math.PI * 2);
      context.fill();
    } else {
      context.moveTo(x, y);
      for (let i = offset + 1; i < path.points.length; i++) context.lineTo(...path.points[i]);
      context.stroke();
    }
    context.restore();
  }
  function redraw() {
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.drawImage(compare ? source : initial, 0, 0);
    if (!compare) for (const path of strokes) trace(path);
    values();
  }
  function pointer(e) {
    const rect = canvas.getBoundingClientRect();
    const scale = canvas.width / rect.width;
    const diameter = Number($('#brushSize').value) / scale;
    const host = surface.getBoundingClientRect();
    cursor.hidden = compare || working || !ready || e.pointerType === 'touch';
    cursor.style.width = cursor.style.height = diameter + 'px';
    cursor.style.left = e.clientX - host.left + surface.scrollLeft - 1 + 'px';
    cursor.style.top = e.clientY - host.top + surface.scrollTop - 1 + 'px';
    return [(e.clientX - rect.left) * scale, ((e.clientY - rect.top) * canvas.height) / rect.height];
  }
  canvas.onpointerdown = (e) => {
    if (working || !ready || compare || e.button !== 0 || stroke) return;
    e.preventDefault();
    error();
    canvas.setPointerCapture(e.pointerId);
    stroke = { id: e.pointerId, mode, size: Number($('#brushSize').value), points: [pointer(e)] };
    trace(stroke);
  };
  canvas.onpointermove = (e) => {
    if (!ready || compare || working) return;
    const point = pointer(e);
    if (!stroke || stroke.id !== e.pointerId) return;
    stroke.points.push(point);
    trace(stroke, stroke.points.length - 2);
  };
  canvas.onpointerup =
    canvas.onpointercancel =
    canvas.onlostpointercapture =
      (e) => {
        if (!stroke || stroke.id !== e.pointerId) return;
        strokes.push(stroke);
        stroke = null;
        redo = [];
        values();
        if (e.pointerType === 'touch' || !canvas.matches(':hover')) cursor.hidden = true;
      };
  canvas.onpointerleave = () => {
    cursor.hidden = true;
  };
  $('#undo').onclick = () => {
    if (!stroke && strokes.length) {
      redo.push(strokes.pop());
      redraw();
    }
  };
  $('#redo').onclick = () => {
    if (!stroke && redo.length) {
      strokes.push(redo.pop());
      redraw();
    }
  };
  $('#showOriginal').onclick = () => {
    if (!stroke) {
      compare = !compare;
      redraw();
    }
  };
  $('#maskBackground').onclick = () => {
    surface.dataset.background =
      { light: 'dark', dark: 'grid', grid: 'light' }[surface.dataset.background] || 'light';
  };
  $('#brushSize').oninput = $('#maskFill').oninput = values;
  for (const tool of ['erase', 'restore'])
    $('#' + tool).onclick = () => {
      if (working || !ready || stroke) return;
      mode = tool;
      compare = false;
      redraw();
    };
  $('#resetMask').onclick = () => {
    if (stroke) return;
    $('#maskFill').value = job.fill || 85;
    strokes = [];
    redo = [];
    compare = false;
    redraw();
    error();
  };
  modal.addEventListener('keydown', (e) => {
    if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'z' || working) return;
    e.preventDefault();
    $(e.shiftKey ? '#redo' : '#undo').click();
  });
  modal.addEventListener('cancel', (e) => {
    if (working) e.preventDefault();
  });
  modal.addEventListener('close', () => {
    job = source = pattern = stroke = null;
    strokes = [];
    redo = [];
    ready = false;
    canvas.width = initial.width = 1;
  });
  function mattePng() {
    const { width: w, height: h } = canvas;
    const rgb = context.getImageData(0, 0, w, h);
    const out = document.createElement('canvas');
    out.width = w;
    out.height = h;
    const c = out.getContext('2d');
    c.drawImage(source, 0, 0);
    const data = c.getImageData(0, 0, w, h).data;
    for (let i = 0; i < rgb.data.length; i += 4) {
      const a = Math.min(data[i + 3], rgb.data[i + 3]);
      rgb.data[i] = rgb.data[i + 1] = rgb.data[i + 2] = a;
      rgb.data[i + 3] = 255;
    }
    c.putImageData(rgb, 0, 0);
    return new Promise((resolve) => out.toBlob(resolve, 'image/png'));
  }
  $('#saveMask').onclick = async () => {
    if (!ready || working || stroke || compare) return;
    working = true;
    const original = job;
    values();
    error();
    for (const button of modal.querySelectorAll('.close')) button.disabled = true;
    try {
      const png = await mattePng();
      if (!png) throw new Error('无法生成蒙版，请稍后重试。');
      const next = await submit(
        original.id,
        {
          start: 'cutout',
          mode: original.options.mode === 'quick' ? 'quick' : 'tripo',
          review: 1,
          fill: $('#maskFill').value,
        },
        png,
      );
      if (next) modal.close();
    } catch (e) {
      error(e.message);
    } finally {
      working = false;
      values();
      for (const button of modal.querySelectorAll('.close')) button.disabled = false;
    }
  };
  async function open(j) {
    if (working || modal.open) return;
    job = j;
    mode = 'erase';
    ready = compare = false;
    strokes = [];
    redo = [];
    stroke = null;
    cursor.hidden = true;
    canvas.hidden = true;
    surface.dataset.background = 'grid';
    $('#maskSize').textContent = '载入原图…';
    $('#maskFill').value = j.fill || 85;
    values();
    error();
    modal.showModal();
    try {
      const [image, matte] = await Promise.all(
        ['source.png', 'mask.png'].map((f) => loadImage(fileURL(j, f))),
      );
      if (!modal.open || job !== j) return;
      const w = image.naturalWidth,
        h = image.naturalHeight;
      if (w !== matte.naturalWidth || h !== matte.naturalHeight) throw new Error();
      source = image;
      initial.width = canvas.width = w;
      initial.height = canvas.height = h;
      origin.drawImage(matte, 0, 0);
      const alpha = origin.getImageData(0, 0, w, h).data;
      origin.clearRect(0, 0, w, h);
      origin.drawImage(image, 0, 0);
      const rgb = origin.getImageData(0, 0, w, h);
      for (let i = 0; i < alpha.length; i += 4) rgb.data[i + 3] = Math.min(rgb.data[i + 3], alpha[i]);
      origin.putImageData(rgb, 0, 0);
      pattern = context.createPattern(image, 'no-repeat');
      $('#maskSize').textContent = w + ' × ' + h + ' px';
      $('#brushSize').value = Math.max(3, Math.round(Math.min(w, h) * 0.055));
      canvas.style.setProperty('--ratio', w / h);
      canvas.hidden = false;
      ready = true;
      redraw();
    } catch {
      if (job === j) {
        $('#maskSize').textContent = '';
        error('无法载入原图与蒙版，请重新抠图后再试。');
      }
    }
  }
  return { open };
}
