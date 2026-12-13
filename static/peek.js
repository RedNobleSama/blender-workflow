import { createViewer } from './viewer.min.js?v=15';
import { available, label, dimensions } from './assets-model.mjs?v=17';

const $ = (q) => document.querySelector(q);
const media = [
  'textured.glb',
  'model.glb',
  'raw.ply',
  'original.glb',
  'repaired.glb',
  'preview.png',
  'source.png',
  'candidate-2.png',
  'candidate-3.png',
  'candidate-4.png',
  'right.png',
  'top.png',
  'cutout.png',
  'basecolor.png',
];
const geometry = (file) => file.endsWith('.glb') || file.endsWith('.ply');
const formats = (j) => media.filter((f) => available(j, f));

export function createQuickView({ fileURL, names, openRecord, select }) {
  const dialog = $('#shelfQuick'),
    host = $('#peekHost'),
    picture = $('#peekPicture'),
    hint = $('#peekHint'),
    version = $('#peekVersion'),
    picker = $('#peekFile'),
    prev = $('#peekPrev'),
    next = $('#peekNext'),
    download = $('#peekDownload'),
    stats = $('#peekStats'),
    bar = $('#peekBar');
  const controls = { spin: $('#peekSpin'), wire: $('#peekWire'), grid: $('#peekGrid') };
  let renderer,
    request = 0,
    records = [],
    active;
  const set = (key, value) => controls[key].setAttribute('aria-pressed', String(value));
  for (const [key, button] of Object.entries(controls)) {
    button.onclick = () => {
      if (bar.hidden || !renderer) return;
      const on = button.getAttribute('aria-pressed') !== 'true';
      renderer[key](on);
      set(key, on);
    };
  }
  $('#peekReset').onclick = () => {
    renderer?.spin(false);
    set('spin', false);
    renderer?.home();
  };
  function clear() {
    ++request;
    renderer?.clear();
    picture.removeAttribute('src');
    picture.hidden = host.hidden = bar.hidden = stats.hidden = hint.hidden = true;
    delete dialog.dataset.view;
  }
  function notice(message) {
    hint.textContent = message;
    hint.hidden = false;
  }
  async function show(file, warning = '') {
    clear();
    const key = request;
    const current = () => dialog.open && key === request;
    picker.value = file;
    const j = active;
    download.href = fileURL(j, file) + '?save=1';
    download.download = file;
    const model = geometry(file);
    notice(model ? '正在读取网格…' : '正在读取图像…');
    try {
      if (model) {
        host.hidden = false;
        renderer ??= createViewer(host);
        const counts = await renderer.load(fileURL(j, file));
        if (!current() || !counts) return;
        renderer.grid(true);
        set('spin', false);
        set('wire', false);
        set('grid', true);
        stats.textContent = [
          (['textured.glb', 'model.glb'].includes(file) && dimensions(j)) || '未标定尺寸',
          counts.triangles.toLocaleString('zh-CN') + ' 个三角面',
        ].join(' · ');
        bar.hidden = false;
      } else {
        picture.src = fileURL(j, file);
        picture.alt = names[file];
        await picture.decode();
        if (!current()) return;
        picture.hidden = false;
        stats.textContent = [warning, picture.naturalWidth + ' × ' + picture.naturalHeight + ' px']
          .filter(Boolean)
          .join(' · ');
      }
      stats.hidden = false;
      hint.hidden = true;
      dialog.dataset.view = model ? '3d' : 'image';
    } catch {
      if (!current()) return;
      const snapshot = formats(j).find((f) => !geometry(f));
      if (model && snapshot) return show(snapshot, '三维预览不可用，已切换到图片');
      clear();
      notice('暂时无法预览，请切换文件或刷新模型库。');
      dialog.dataset.view = 'error';
    }
  }
  function changeVersion() {
    const index = version.selectedIndex;
    active = records[index];
    select(active.id);
    prev.disabled = index === 0;
    next.disabled = index === records.length - 1;
    const choices = formats(active);
    picker.replaceChildren(
      ...choices.map((f) => {
        let title = names[f];
        if (f === 'source.png' && active.hull) title = '正面抠图';
        else if (f === 'model.glb' && available(active, 'textured.glb')) title = '顶点色模型';
        return new Option(title + ' · ' + f.split('.').pop().toUpperCase(), f);
      }),
    );
    show(choices[0]);
  }
  function prepare(group, j) {
    const files = formats(j);
    const trigger = $('#shelfPeek');
    trigger.hidden = $('#shelfPeekImage').disabled = !files.length;
    trigger.querySelector('span').textContent = files.some(geometry) ? '三维预览' : '查看大图';
    trigger.onclick = $('#shelfPeekImage').onclick = () => {
      if (!files.length || dialog.open) return;
      const ordered = [...group.versions].reverse();
      records = ordered.filter((v) => formats(v).length);
      version.replaceChildren(
        ...ordered.flatMap((v, i) => {
          if (!formats(v).length) return [];
          const title = String(i + 1).padStart(2, '0') + ' · ' + label(v, group.root);
          return [new Option(title, v.id)];
        }),
      );
      version.value = j.id;
      dialog.showModal();
      changeVersion();
    };
  }
  prev.onclick = () => {
    version.selectedIndex--;
    changeVersion();
  };
  next.onclick = () => {
    version.selectedIndex++;
    changeVersion();
  };
  version.onchange = changeVersion;
  picker.onchange = () => show(picker.value);
  $('#peekOpen').onclick = () => {
    const id = active.id;
    dialog.close();
    openRecord(id);
  };
  dialog.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.target.closest('select') || e.repeat) return;
    const control = {
      ArrowLeft: prev,
      ArrowRight: next,
      w: controls.wire,
      r: controls.spin,
      g: controls.grid,
      0: $('#peekReset'),
    }[e.key.length === 1 ? e.key.toLowerCase() : e.key];
    if (!control || control.closest('[hidden]')) return;
    e.preventDefault();
    control.click();
  });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    clear();
    records = [];
    active = null;
  });
  return { prepare };
}
