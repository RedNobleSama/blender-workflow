// Orthographic image comparison only. No scale inference, mirroring or nonuniform stretch.
const size = 768;
const span = 672;

export function normalize(source) {
  const { width, height } = source;
  const data = source.getContext('2d').getImageData(0, 0, width, height).data;
  let x0 = width,
    y0 = height,
    x1 = -1,
    y1 = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (data[(y * width + x) * 4 + 3] < 128) continue;
      x0 = Math.min(x0, x);
      y0 = Math.min(y0, y);
      x1 = Math.max(x1, x);
      y1 = Math.max(y1, y);
    }
  }
  const w = x1 - x0 + 1,
    h = y1 - y0 + 1;
  if (Math.min(w, h) < 2) throw new Error('这个方向的轮廓太薄或为空，请更换参考或方向。');
  const k = span / Math.max(w, h);
  const frame = document.createElement('canvas');
  frame.width = frame.height = size;
  const g = frame.getContext('2d', { willReadFrequently: true });
  g.imageSmoothingQuality = 'high';
  g.drawImage(source, x0, y0, w, h, (size - w * k) / 2, (size - h * k) / 2, w * k, h * k);
  return frame;
}

// Count each foreground pixel exactly once. Interior holes remain background.
export function difference(model, photo) {
  const a = model.getContext('2d').getImageData(0, 0, size, size).data;
  const b = photo.getContext('2d').getImageData(0, 0, size, size).data;
  const result = document.createElement('canvas');
  result.width = result.height = size;
  const ctx = result.getContext('2d');
  const out = ctx.createImageData(size, size),
    pixels = out.data;
  const areas = [0, 0, 0];
  for (let i = 0; i < a.length; i += 4) {
    const inModel = a[i + 3] >= 128,
      inPhoto = b[i + 3] >= 128;
    if (!inModel && !inPhoto) continue;
    if (inModel && inPhoto) {
      areas[0]++;
      const light = 0.28 * a[i] + 0.58 * a[i + 1] + 0.14 * a[i + 2];
      pixels[i] = 28 + 0.47 * light;
      pixels[i + 1] = 50 + 0.5 * light;
      pixels[i + 2] = 79 + 0.52 * light;
    } else if (inModel) {
      areas[1]++;
      pixels[i] = 46;
      pixels[i + 1] = 239;
      pixels[i + 2] = 222;
    } else {
      areas[2]++;
      pixels[i] = 255;
      pixels[i + 1] = 153;
      pixels[i + 2] = 82;
    }
    pixels[i + 3] = 255;
  }
  const union = areas[0] + areas[1] + areas[2];
  if (areas[0] + areas[1] === 0 || areas[0] + areas[2] === 0)
    throw new Error('轮廓有效像素不足。请检查透明背景或更换方向。');
  ctx.putImageData(out, 0, 0);
  return { delta: result, areas, fractions: areas.map((n) => n / union) };
}

export function pct(value) {
  if (value > 0 && value < 0.00005) return '<0.01%';
  if (value < 1 && value > 0.99995) return '>99.99%';
  return (100 * value).toFixed(2) + '%';
}

export function outlineSheet(key, items) {
  const cols = Math.min(3, items.length);
  const rows = Math.ceil(items.length / cols);
  const sheet = document.createElement('canvas');
  sheet.width = 96 + 928 * cols;
  sheet.height = 246 + 950 * rows;
  const g = sheet.getContext('2d');
  function label(value, x, y, size, color, align = 'left', weight = 500) {
    g.fillStyle = color;
    g.font = weight + ' ' + size + 'px Arial, "Noto Sans CJK SC", "Microsoft YaHei", sans-serif';
    g.textAlign = align;
    g.fillText(value, x, y);
  }
  g.fillStyle = '#0b1424';
  g.fillRect(0, 0, sheet.width, sheet.height);
  g.fillStyle = '#3de8d5';
  g.fillRect(62, 45, 9, 76);
  label('FORMA   /   轮廓校对', 96, 78, 40, '#f0f7ff', 'left', 700);
  label(key + '    ·    正交投影    /    长边对齐', 96, 120, 23, '#b3c5dd');
  label(
    '交并比 IoU    /    ' + items.length + ' 面',
    sheet.width - 62,
    84,
    29,
    '#74f1e4',
    'right',
    600,
  );
  items.forEach(({ view, match }, i) => {
    g.save();
    g.translate(62 + (i % cols) * 928, 155 + Math.floor(i / cols) * 950);
    g.fillStyle = '#111f33';
    g.fillRect(0, 0, 900, 924);
    g.lineWidth = 2;
    g.strokeStyle = '#2c405c';
    g.strokeRect(0, 0, 900, 924);
    label(view.label + '    /    ' + view.axis, 40, 60, 31, '#f3f8ff', 'left', 700);
    label(match.source, 40, 101, 23, '#adc1da');
    label(pct(match.fractions[0]), 860, 84, 54, '#70f6e9', 'right', 700);
    g.drawImage(match.delta, 92, 119, 716, 716);
    const colors = ['#90acc9', '#2eefde', '#ff9952'];
    ['重合', '仅模型有', '仅参考图有'].forEach((name, j) => {
      const x = 42 + j * 267;
      g.fillStyle = colors[j];
      g.fillRect(x, 856, 16, 16);
      label(name + '   ' + pct(match.fractions[j]), x + 29, 874, 23, '#dfecff');
    });
    g.restore();
  });
  label(
    '各项占两轮廓并集的比例。拍摄角度、透视与抠图会影响结果。',
    62,
    sheet.height - 45,
    24,
    '#b2c8e5',
  );
  if (cols > 1)
    label(
      '仅作外形校对，未测量真实尺寸或三维精度。',
      sheet.width - 62,
      sheet.height - 45,
      24,
      '#b2c8e5',
      'right',
    );
  return sheet;
}
