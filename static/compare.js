import { createViewer } from './viewer.min.js?v=15';

const $ = (q) => document.querySelector(q);
const both = (q) => Array.from(document.querySelectorAll(q));
const fmt = (value) => value?.toLocaleString('en-US') || '—';
const triangles = (job) => job.result?.triangles ?? job.stats?.triangles;
const isScaled = (job) => job.result?.dimensions_mm?.length === 3;
const at = (job) => job.id.slice(9, 11) + ':' + job.id.slice(11, 13) + ':' + job.id.slice(13, 15);
const description = (j) => {
  const f = j.finish;
  if (!f) return { tripo: '三维重建', quick: '快速轮廓', mesh: '导入网格' }[j.options.mode] || '原版';
  return (
    (f.axis !== 'max' ? f.axis.toUpperCase() + ' ' : '') +
    f.mm +
    ' mm · ' +
    (f.ratio === 100 ? '原面数' : '主体 ' + f.ratio + '%') +
    (f.base_mm ? ' · 切平 ' + f.base_mm + ' mm' : '') +
    (f.texture ? ' · ' + f.texture / 1024 + 'K' : '')
  );
};

export function createComparison({ request, fileURL, openRecord, versionTitle }) {
  const dialog = $('#duo'),
    left = $('#leftVersion'),
    right = $('#rightVersion'),
    slider = $('#duoSplit');
  const scale = $('#trueScale'),
    wire = $('#duoWire'),
    curtain = $('#duoCurtain'),
    host = $('#duoCanvas'),
    loading = $('#duoLoading');
  const panels = both('#duoFacts section');
  let viewer,
    sequence = 0,
    physical = false,
    sideBySide = false,
    preferredLayout = null,
    ready = false;
  function fillPanel(job, index) {
    const panel = panels[index],
      r = job.result;
    panel.hidden = false;
    const label = panel.querySelector('strong');
    label.textContent = job.annotation?.name || description(job);
    label.title = versionTitle(job) + ' · ' + job.id;
    const cells = [
      ['三角面', fmt(triangles(job))],
      ['尺寸 mm', isScaled(job) ? r.dimensions_mm.map((n) => n.toFixed(2)).join(' × ') : '未标定'],
      ['部件', fmt(r?.parts ?? job.stats?.quality?.components)],
      [
        '表面',
        r?.bake
          ? r.bake.resolution / 1024 + 'K 贴图'
          : job.stats?.quality?.uv
            ? '原始贴图'
            : job.stats?.quality?.vertex_colors || ['tripo', 'mesh'].includes(job.options.mode)
              ? '顶点色'
              : '—',
      ],
      ['体积', r?.volume_cm3 != null ? r.volume_cm3.toFixed(2) + ' cm³' : '—'],
      ['底面面积', r?.base ? r.base.area_mm2.toFixed(2) + ' mm²' : '未检查'],
      ['悬垂面积', r?.overhang ? r.overhang.percent.toFixed(2) + '%' : '未检查'],
      [
        '薄处命中',
        r?.audit?.sampled_faces
          ? fmt(r.audit.thin_faces) + ' 面 / ' + r.audit.wall_mm + ' mm'
          : '未检查',
      ],
    ];
    const nodes = cells.map(([name, value]) => {
      const k = document.createElement('dt'),
        v = document.createElement('dd');
      k.textContent = name;
      v.textContent = value;
      return [k, v];
    });
    panel.querySelector('dl').replaceChildren(...nodes.flat());
    panel.querySelector('.viewChoice').onclick = () => {
      dialog.close();
      openRecord(job.id);
    };
    both('#duoTags span span')[index].textContent = fmt(triangles(job)) + ' 面';
  }
  function position() {
    if (!ready) return;
    const paired = preferredLayout ?? sideBySide;
    $('#pairLayout').setAttribute('aria-pressed', String(paired));
    $('#pairLayout').title = paired ? '切换到滑动分界线' : '并排查看完整模型';
    slider.hidden = paired;
    curtain.style.setProperty('--cut', paired ? '50%' : slider.value + '%');
    viewer.curtain(Number(slider.value) / 100, paired);
    $('#duoHint').textContent =
      (physical
        ? '按毫米同比例显示，底面对齐。'
        : scale.disabled
          ? '含未标定版本，按各自最长边等大显示。'
          : '按各自最长边等大显示。') + (paired ? '拖动可同步旋转两版。' : '拖动分界线查看两侧。');
  }
  slider.oninput = position;
  $('#pairLayout').onclick = () => {
    if (!ready) return;
    preferredLayout = !(preferredLayout ?? sideBySide);
    position();
  };
  function align(reset = false) {
    viewer.pairScale(physical, reset);
    scale.setAttribute('aria-pressed', String(physical));
    if (ready) position();
  }
  scale.onclick = () => {
    if (!ready || scale.disabled) return;
    physical = !physical;
    align();
  };
  wire.onclick = () => {
    if (!ready) return;
    const on = wire.getAttribute('aria-pressed') !== 'true';
    wire.setAttribute('aria-pressed', String(on));
    viewer.wire(on);
  };
  $('#duoHome').onclick = () => {
    if (!ready) return;
    slider.value = 50;
    position();
    viewer.home();
  };
  function updateOptions() {
    for (const [a, b] of [
      [left, right],
      [right, left],
    ]) {
      for (const option of a.options) option.disabled = option.value === b.value;
      a.title = a.selectedOptions[0]?.textContent || '';
    }
  }
  async function refresh() {
    const key = ++sequence;
    ready = false;
    updateOptions();
    viewer?.clear();
    for (const panel of panels) panel.hidden = true;
    loading.hidden = false;
    loading.textContent = '正在载入两个版本…';
    $('#duoHint').textContent = $('#faceDelta').textContent = '';
    $('#duoPictures').hidden = $('#duoTags').hidden = $('#duoTools').hidden = curtain.hidden = true;
    host.hidden = false;
    slider.value = 50;
    wire.setAttribute('aria-pressed', 'false');
    let a, b;
    try {
      [a, b] = await Promise.all([left.value, right.value].map((id) => request('/api/jobs/' + id)));
      if (!dialog.open || key !== sequence) return;
      fillPanel(a, 0);
      fillPanel(b, 1);
      const t = triangles(a),
        u = triangles(b);
      if (t && u)
        $('#faceDelta').textContent =
          'B 相对 A  ·  ' +
          (u === t
            ? '面数相同'
            : (u < t ? '减少 ' : '增加 ') +
              fmt(Math.abs(u - t)) +
              ' 面 (' +
              (Math.abs(u / t - 1) * 100).toFixed(1) +
              '%)');
      scale.disabled = !(isScaled(a) && isScaled(b));
      physical = !scale.disabled;
      // A split silhouette is hard to read at very different scales.
      sideBySide =
        physical &&
        Math.abs(Math.log(Math.max(...a.result.dimensions_mm) / Math.max(...b.result.dimensions_mm))) >
          Math.log(1.08);
      scale.title = scale.disabled ? '两个版本都需有毫米尺寸' : '切换按毫米同比例显示';
      // Prefer baked colour when present. The original vertex-colour GLB stays available.
      viewer ??= createViewer(host);
      async function show(job, load) {
        if (job.files.includes('textured.glb')) {
          try {
            return await load(fileURL(job, 'textured.glb'));
          } catch (e) {
            if (key !== sequence) return;
          }
        }
        return load(fileURL(job, 'model.glb'));
      }
      if (!(await show(b, viewer.load)) || key !== sequence) return;
      if (!(await show(a, viewer.compare)) || key !== sequence) return;
      align(true);
      ready = true;
      $('#duoTags').hidden = $('#duoTools').hidden = curtain.hidden = false;
      loading.hidden = true;
      position();
    } catch (e) {
      if (key !== sequence || !dialog.open) return;
      viewer?.clear();
      ready = false;
      host.hidden = true;
      if (!a || !b) {
        loading.textContent = '版本读取失败，请重新选择或刷新生成记录。';
        return;
      }
      loading.hidden = true;
      const photos = both('#duoPictures img');
      for (const [i, job] of [a, b].entries()) {
        photos[i].src = job.files.includes('preview.png')
          ? fileURL(job, 'preview.png')
          : '/static/mark.svg';
      }
      $('#duoPictures').hidden = false;
      $('#duoHint').textContent = '无法载入三维视图，已显示两版渲染图。图片未按相同尺寸缩放。';
    }
  }
  left.onchange = right.onchange = refresh;
  $('#swapVersions').onclick = () => {
    const previous = left.value;
    for (const el of [left, right]) for (const option of el.options) option.disabled = false;
    left.value = right.value;
    right.value = previous;
    refresh();
  };
  function open(records, id) {
    if (records.length < 2) return;
    const ref = records.find((j) => j.id === id) || records[0];
    const candidate = records.find((j) => j.id === ref.parent) || records.find((j) => j.id !== ref.id);
    for (const select of [left, right]) {
      select.replaceChildren(
        ...records.map((j) => {
          const name = j.annotation?.name || description(j);
          return new Option(name + ' · ' + at(j) + ' · ' + j.id.slice(-6), j.id);
        }),
      );
    }
    left.value = candidate.id;
    right.value = ref.id;
    $('#duoTotal').textContent = records.length + ' 个模型';
    preferredLayout = null;
    dialog.showModal();
    dialog.scrollTop = 0;
    refresh();
  }
  dialog.addEventListener('close', () => {
    sequence++;
    ready = false;
    viewer?.clear();
    for (const img of both('#duoPictures img')) img.removeAttribute('src');
  });
  return { open };
}
