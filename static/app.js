import { createViewer } from './viewer.min.js?v=6';
import { createFlow } from './flow.js?v=6';
import { createFinish } from './finish.js?v=6';
const $ = (q) => document.querySelector(q);
const $$ = (q) => Array.from(document.querySelectorAll(q));
const token = $('meta[name="studio-token"]').content;
const labels = {
  source: '准备参考图',
  generate: 'Stable Diffusion 生图',
  cutout: '提取主体',
  reconstruct: 'TripoSR 重建',
  blender: 'Blender 导出',
  inspect: '网格检查',
  audit: '复核成品',
  print: '打印文件',
};
const names = {
  'source.png': '原始参考图',
  'mask.png': '原图蒙版',
  'cutout.png': '透明背景图',
  'preview.png': 'Blender 渲染图',
  'model.blend': 'Blender 工程',
  'model.glb': 'GLB 模型',
  'textured.glb': '贴图版模型',
  'basecolor.png': '基础色贴图',
  'original.glb': '修整前模型',
  'mesh-report.json': '网格检查报告',
  'recipe.json': '修整参数',
  'model.stl': '毫米网格',
  'model.3mf': '打印模型',
  'raw.ply': '原始三维网格',
  'forma-3d.zip': '网格与参考图',
  'job.json': '参数记录',
  'run.log': '任务日志',
};
const modeNames = {
  tripo: '三维重建',
  quick: '快速轮廓',
  image: '参考图',
  mesh: '导入网格',
  finish: '模型修整',
};
const examples = [
  '一只戴着绿色围巾的白色小熊，坐着，黏土玩具，黑色小眼睛',
  '一个橙色小机器人玩具，黑色面罩，圆形头部，短腿，全身',
  '复古的蓝色收音机，金属旋钮，圆角木质外壳',
  'A small red ceramic mushroom cottage with a round wooden door, isometric view',
  '一把淡黄色的现代扶手椅，弯曲的靠背，木腿',
];
let current = null,
  activeFile = '',
  kind = 'text',
  mode = 'tripo',
  parent = '',
  upload,
  uploadURL;
let viewer,
  loaded = '',
  pinned = false,
  compare = false,
  splitting = false,
  hasBambu = false,
  showTexture = true,
  busyBeforeReview = false,
  rawStats,
  loadVersion = 0,
  noWebGL = false,
  pollTimer,
  toastTimer,
  exampleIndex = 0;
const busy = (job) => ['queued', 'running'].includes(job?.status);
const fileURL = (job, name) => '/files/' + job.id + '/' + name;

function previewURL(job, file) {
  const useAtlas = showTexture && file === 'model.glb' && job.files.includes('textured.glb');
  return fileURL(job, useAtlas ? 'textured.glb' : file);
}
function toast(message) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  $('#toast').hidden = false;
  toastTimer = setTimeout(() => ($('#toast').hidden = true), 4500);
}
async function request(url, data) {
  const options = data ? { method: 'POST', headers: { 'X-Studio': token }, body: data } : {};
  if (data && !(data instanceof FormData)) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(data);
  }
  const response = await fetch(url, options);
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || '请求失败，请刷新后再试。');
  return result;
}
const finish = createFinish({ request, select, fileURL, toast, makeLink });
const flow = createFlow({
  finish,
  handoff: (job) => finish.handoff(job, hasBambu),
  request,
  select,
  fileURL,
  labels,
  busy,
  toast,
  makeLink,
  sourceName,
  preview: (file) => {
    pinned = true;
    display(file);
  },
  adjust: () => {
    if (innerWidth <= 800) scrollToSection('aside');
    if (kind !== 'upload') $('#prompt').focus();
  },
  refresh: (job) => {
    if (job.id === current?.id) {
      current = job;
      render(job);
    }
  },
});
let stepsByProvider = { text: 6, colab: 25 };
function switchInput(value) {
  if (kind !== 'upload') stepsByProvider[kind] = $('#steps').value;
  kind = value;
  const cloud = value === 'colab';
  $$('#inputs button').forEach((b) => {
    const selected = b.dataset.kind === value;
    b.classList.toggle('active', selected);
    b.setAttribute('aria-pressed', String(selected));
  });
  $('.editor').classList.toggle('cloud', cloud);
  $('#textInput').hidden = $('#advanced').hidden = $('#imageOnly').hidden = kind === 'upload';
  $('#fileInput').hidden = kind !== 'upload';
  $('#colabPanel').hidden = $('#cfgRow').hidden = !cloud;
  $('#localHint').hidden = cloud;
  $('#steps').max = cloud ? 100 : 20;
  if (value !== 'upload') $('#steps').value = stepsByProvider[value];
  updateCompute(true);
  $('#imageOnly').lastChild.textContent = cloud ? '仅用 Colab 生图' : '仅生成参考图';
}
function updateCompute(reset = false) {
  if (reset) {
    $('#reconstruction').value = 'local';
    meshStatus('');
  }
  const review = $('#review').checked;
  $('#reconstruction').disabled = review;
  $('#reconstruction').title = review ? '确认抠图时再选择重建位置' : '';
  const remote = !review && mode === 'tripo' && $('#reconstruction').value === 'colab';
  $('#meshPanel').hidden = !remote;
  $('#generate span').textContent = remote
    ? kind === 'colab'
      ? 'Colab 生图与重建'
      : '上传抠图并在 Colab 重建'
    : kind === 'colab'
      ? 'Colab 生图并建模'
      : '生成模型';
  if (review)
    $('#generate span').textContent = kind === 'colab' ? 'Colab 生图并检查抠图' : '生成并检查抠图';
  if (!current) flow.draft(kind, mode, review);
}
$('#review').onchange = () => updateCompute(true);
$('#reconstruction').onchange = () => {
  updateCompute();
  if (!$('#meshPanel').hidden) $('#meshPanel').scrollIntoView({ block: 'nearest' });
};
function meshStatus(text, status = '') {
  $('#meshStatus').textContent = text;
  $('#meshStatus').className = status;
  if (!$('#meshPanel').hidden && status) $('#meshPanel').scrollIntoView({ block: 'nearest' });
}
function remoteStatus(text, status = '') {
  $('#remoteStatus').textContent = text;
  $('#remoteStatus').className = status;
}
$('#checkMesh').onclick = $('#checkColab').onclick = async () => {
  $('#checkMesh').disabled = $('#checkColab').disabled = true;
  meshStatus('正在检查 TripoSR 节点…');
  remoteStatus('正在检测 H3 保存的 Colab 连接和模型…');
  try {
    const result = await request('/api/colab/check', new FormData());
    const available = ['sdxl', 'sd15']
      .filter((e) => result.engines[e])
      .map((e) => (e === 'sdxl' ? 'SDXL' : 'SD 1.5'));
    if (result.tripo) available.push('TripoSR');
    meshStatus(
      result.tripo ? 'TripoSR 已就绪。' : '请运行 H3 重建笔记本，并在 H3 保存地址和令牌。',
      result.tripo ? 'success' : 'error',
    );
    const ready = result.engines[$('#engine').value];
    const extra = result.vram_gb ? ' · ' + result.vram_gb + ' GB 显存' : '';
    const summary = available.length
      ? '已连接' + extra + ' · 可用 ' + available.join('、')
      : '已连接，未检测到 SD 模型。';
    remoteStatus(
      summary + (ready ? '' : ' 请在 H3 中安装所选模型或切换模型。'),
      ready ? 'success' : 'error',
    );
  } catch (e) {
    remoteStatus(e.message, 'error');
    meshStatus(e.message, 'error');
  } finally {
    $('#checkMesh').disabled = $('#checkColab').disabled = false;
  }
};
$('#engine').onchange = () => remoteStatus('通过 H3 发送提示词和参数，图片自动回传。');
$('#showNotebook').onclick = () => {
  $('#recipeStatus').textContent = '参数只包含英文提示词、模型、种子、步数和 CFG。';
  $('#notebook').showModal();
};
$('#goUpload').onclick = () => {
  $('#notebook').close();
  reference(null);
  switchInput('upload');
  $('.editor').scrollTop = 0;
};
$('#downloadRecipe').onclick = async () => {
  const button = $('#downloadRecipe');
  button.disabled = true;
  $('#recipeStatus').textContent = '正在本地整理提示词…';
  try {
    const data = textOptions();
    const result = await request('/api/colab/recipe', data);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }),
    );
    link.download = 'forma-recipe.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    $('#recipeStatus').textContent = '已导出参数 · 种子 ' + result.seed;
  } catch (e) {
    $('#recipeStatus').textContent = e.message;
  } finally {
    button.disabled = false;
  }
};
function switchMode(value) {
  mode = value;
  $$('.modes button').forEach((b) => {
    const selected = b.dataset.mode === mode;
    b.classList.toggle('selected', selected);
    b.setAttribute('aria-pressed', String(selected));
  });
  $('#resRow').hidden = value === 'quick';
  updateCompute(value === 'quick');
}
function reference(file, job) {
  if (uploadURL) URL.revokeObjectURL(uploadURL);
  upload = file;
  parent = job?.id || '';
  uploadURL = file ? URL.createObjectURL(file) : '';
  $('#file').value = '';
  $('#thumb').hidden = !upload && !parent;
  $('#uploadHint').hidden = !$('#thumb').hidden;
  if (upload || parent) $('#thumb').src = uploadURL || fileURL(job, 'source.png');
  else $('#thumb').removeAttribute('src');
  $('#fileHint').textContent = file?.name || job?.title || '自动移除背景，也支持已抠图的透明 PNG。';
}
function readUpload(file) {
  if (!file) return;
  if (!['image/webp', 'image/jpeg', 'image/png'].includes(file.type) || file.size >= 18 * 1024 ** 2) {
    toast('请使用 18 MB 以下的 PNG、JPG 或 WebP。');
    return;
  }
  reference(file);
  updateCompute(true);
}
function count() {
  $('#counter').textContent = $('#prompt').value.length + ' / 400';
}
function fillForm(job) {
  const o = job?.options || {};
  $('#review').checked = !!o.review;
  $('#prompt').value = o.prompt || '';
  $('#style').checked = o.style ?? true;
  $('#seed').value = o.prompt ? o.seed : '';
  $('#negative').value = o.negative || '';
  $('#engine').value = o.engine || 'sdxl';
  $('#cfg').value = o.cfg ?? 7;
  remoteStatus('通过 H3 发送提示词和参数，图片自动回传。');
  $('#res').value = o.resolution || 128;
  switchMode(o.mode === 'quick' ? 'quick' : 'tripo');
  const asFile = job && !o.prompt && job.files.includes('source.png');
  const active = o.provider === 'colab' ? 'colab' : 'text';
  stepsByProvider = { text: 6, colab: 25 };
  if (o.steps) stepsByProvider[active] = o.steps;
  kind = 'upload';
  switchInput(asFile ? 'upload' : active);
  reference(null, asFile ? job : null);
  count();
  $('#advanced').open = false;
  $('.editor').scrollTop = 0;
}
$('#prompt').oninput = count;
$('#example').onclick = () => {
  let p = examples[exampleIndex++ % examples.length];
  if (p === $('#prompt').value) p = examples[exampleIndex++ % examples.length];
  $('#prompt').value = p;
  $('#seed').value = p === examples[0] ? 83 : '';
  count();
};
$('#reset').onclick = () => {
  const resetKind = kind;
  fillForm(null);
  switchInput(resetKind);
  if (kind !== 'upload') $('#prompt').focus();
};
$$('#inputs button').forEach((b) => (b.onclick = () => switchInput(b.dataset.kind)));
$$('.modes button').forEach((b) => (b.onclick = () => switchMode(b.dataset.mode)));
$('#file').onchange = (e) => readUpload(e.target.files[0]);
$('#drop').onkeydown = (e) => {
  if (['Enter', ' '].includes(e.key)) {
    e.preventDefault();
    $('#file').click();
  }
};
$('#drop').ondragover = (e) => {
  e.preventDefault();
  $('#drop').classList.add('hover');
};
$('#drop').ondragleave = () => $('#drop').classList.remove('hover');
$('#drop').ondrop = (e) => {
  e.preventDefault();
  $('#drop').classList.remove('hover');
  readUpload(e.dataTransfer.files[0]);
};
$('#steps').required = true;
$('#advanced').ontoggle = () => {
  if ($('#advanced').open) $('.editor').scrollTop = $('.editor').scrollHeight;
};
function textOptions() {
  if (!$('#prompt').value.trim()) throw new Error('请先描述想生成的物体。');
  const data = new FormData();
  const cloud = kind === 'colab';
  const fields = ['prompt', 'negative', 'seed', 'steps'];
  if (cloud) fields.push('engine', 'cfg');
  for (const id of fields) {
    const control = $('#' + id);
    if (!control.checkValidity()) {
      if (!$('#notebook').open) {
        $('#advanced').open = true;
        control.reportValidity();
      }
      throw new Error('请检查生图参数中的种子、步数和引导强度。');
    }
    data.set(id, control.value);
  }
  data.set('provider', cloud ? 'colab' : 'local');
  data.set('style', $('#style').checked ? '1' : '0');
  return data;
}
async function submit(imageOnly = false) {
  let data = new FormData();
  if (kind !== 'upload') {
    try {
      data = textOptions();
    } catch (e) {
      return toast(e.message);
    }
  } else if (upload) data.set('image', upload);
  else if (parent) data.set('parent', parent);
  else return toast('请选择一张参考图。');
  data.set('mode', imageOnly ? 'image' : mode);
  data.set('resolution', $('#res').value);
  if (!imageOnly && $('#review').checked) data.set('review', '1');
  else if (!imageOnly && mode === 'tripo') data.set('reconstruction', $('#reconstruction').value);
  $('#generate').disabled = $('#imageOnly').disabled = true;
  try {
    const job = await request('/api/jobs', data);
    select(job, false);
    if (innerWidth <= 800) scrollToSection('article');
  } catch (e) {
    toast(e.message);
  } finally {
    $('#generate').disabled = $('#imageOnly').disabled = false;
  }
}
$('#generate').onclick = () => submit();
$('#imageOnly').onclick = () => submit(true);
$('#reuse').onclick = () => {
  reference(null, current);
  switchInput('upload');
  if (innerWidth <= 800) scrollToSection('aside');
  toast('已选用这张参考图，选择建模方式后点击生成模型。');
};
let selectedMesh,
  importingMesh = false;
function chooseMesh(file) {
  if (importingMesh) return;
  const valid = file && /\.(ply|zip)$/i.test(file.name) && file.size > 0 && file.size <= 32 * 1024 ** 2;
  selectedMesh = valid ? file : null;
  $('#meshName').textContent = valid ? file.name : '点击选择或拖入文件';
  $('#meshHint').textContent = valid
    ? (file.size / 1024 ** 2).toFixed(2) + ' MiB · 点击更换'
    : 'Forma ZIP 或彩色 PLY · 最大 32 MiB';
  $('#meshError').hidden = !file || valid;
  $('#meshError').textContent = '请选择 32 MiB 以内的 Forma ZIP 或彩色 PLY 文件。';
  $('#submitMesh').disabled = !valid;
  $('#meshFile').value = '';
}
$('#goMesh').onclick = $('#importMesh').onclick = () => {
  $('#notebook').close();
  chooseMesh(null);
  $('#meshDialog').showModal();
};
$('#meshFile').onchange = (e) => chooseMesh(e.target.files[0]);
$('#meshDrop').onkeydown = (e) => {
  if (['Enter', ' '].includes(e.key)) {
    e.preventDefault();
    $('#meshFile').click();
  }
};
$('#meshDrop').ondragover = (e) => {
  e.preventDefault();
  $('#meshDrop').classList.add('hover');
};
$('#meshDrop').ondragleave = () => $('#meshDrop').classList.remove('hover');
$('#meshDrop').ondrop = (e) => {
  e.preventDefault();
  $('#meshDrop').classList.remove('hover');
  chooseMesh(e.dataTransfer.files[0]);
};
$('#submitMesh').onclick = async () => {
  if (!selectedMesh || importingMesh) return;
  importingMesh = true;
  $('#importMesh').disabled = $('#goMesh').disabled = true;
  const data = new FormData();
  data.set('mode', 'mesh');
  data.set('mesh', selectedMesh);
  $('#submitMesh').disabled = true;
  $('#meshError').hidden = true;
  try {
    const job = await request('/api/jobs', data);
    $('#meshDialog').close();
    selectedMesh = null;
    select(job);
    if (innerWidth <= 800) scrollToSection('article');
  } catch (e) {
    $('#meshError').textContent = e.message;
    $('#meshError').hidden = false;
    $('#submitMesh').disabled = false;
    if (!$('#meshDialog').open) toast(e.message);
  } finally {
    importingMesh = false;
    $('#importMesh').disabled = $('#goMesh').disabled = false;
  }
};
function makeLink(job, name) {
  const a = document.createElement('a');
  a.href = fileURL(job, name) + '?save=1';
  a.download = name;
  const title = name === 'model.glb' && job.files.includes('textured.glb') ? '顶点色模型' : names[name];
  a.textContent = title + '   ·   .' + name.split('.').pop();
  return a;
}
function scrollToSection(selector) {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  $(selector).scrollIntoView({ behavior: reduce ? 'instant' : 'smooth' });
}
function setTool(id, enabled) {
  const button = $('#' + id);
  button.classList.toggle('active', enabled);
  button.setAttribute('aria-pressed', String(enabled));
  return enabled;
}
function stopSpin() {
  viewer?.spin(false);
  setTool('spin', false);
}
function syncZoom() {
  const zoom = $('#canvas').dataset.zoom || '100';
  $('#scale').textContent = zoom + '%';
}
new MutationObserver(syncZoom).observe($('#canvas'), {
  attributes: true,
  attributeFilter: ['data-zoom'],
});
function showViewerTools(ready) {
  for (const item of $$('#zoom, #capture, #tools, .axis')) item.hidden = !ready;
  const raw = activeFile === 'raw.ply';
  const original = activeFile === 'original.glb';
  const canSwitch = activeFile === 'model.glb' && current?.files.includes('textured.glb');
  $('#useTexture').hidden = !canSwitch;
  setTool('useTexture', !!canSwitch && showTexture);
  const stats = raw || original || (canSwitch && showTexture) ? rawStats : current?.stats;
  $('#viewKind').textContent = raw
    ? '原始网格'
    : original
      ? '修整前'
      : canSwitch
        ? showTexture
          ? '贴图模型'
          : '顶点色模型'
        : '透视视图';
  $('.telemetry').title = canSwitch && showTexture ? 'UV 接缝处的顶点会被拆分，三角面位置不变。' : '';
  $('#vertices').textContent = stats?.vertices?.toLocaleString('en-US') || '—';
  $('#triangles').textContent = stats?.triangles?.toLocaleString('en-US') || '—';
  $('.telemetry').hidden = !ready || !stats;
}
function syncCompare() {
  const shown =
    compare && activeFile === 'cutout.png' && current?.files.includes('source.png') && !busy(current);
  $('#still').classList.toggle('paired', !!shown);
  $('#pairedSource').hidden = $('#shownImage figcaption').hidden = !shown;
  if (shown) $('#sourcePhoto').src = fileURL(current, 'source.png');
  $('#compareCutout').setAttribute('aria-pressed', String(!!shown));
  $('#compareCutout span').textContent = shown ? '只看抠图' : '并排对比';
}
$('#compareCutout').onclick = () => {
  compare = !compare;
  syncCompare();
};
function setCurtain(on) {
  splitting = on;
  $('#curtain').hidden = !on;
  $('#compareVersion').setAttribute('aria-pressed', String(on));
  $('#compareVersion').classList.toggle('active', on);
  $('#workspace').classList.toggle('comparing', on);
  $('#tabs [data-file="model.glb"]').classList.toggle('active', !on && activeFile === 'model.glb');
  $('#tabs [data-file="model.glb"]').setAttribute(
    'aria-pressed',
    String(!on && activeFile === 'model.glb'),
  );
  const x = Number($('#split').value);
  $('#curtain').style.setProperty('--cut', x + '%');
  viewer?.curtain(on ? x / 100 : null);
}
$('#split').oninput = () => setCurtain(true);
$('#compareVersion').onclick = async () => {
  if (splitting) {
    setCurtain(false);
    return;
  }
  const job = current;
  pinned = true;
  const button = $('#compareVersion');
  button.disabled = true;
  try {
    if (activeFile !== 'model.glb') await display('model.glb');
    if (job !== current || loaded !== previewURL(job, 'model.glb')) return;
    const ok = await viewer.compare(
      fileURL(job, 'original.glb'),
      job.finish.pose,
      job.input_report?.selection_bounds,
    );
    if (ok && job === current && activeFile === 'model.glb') {
      $('#split').value = '50';
      setCurtain(true);
    }
  } catch {
    toast('暂时无法对比，请检查修整前的模型。');
  } finally {
    button.disabled = noWebGL;
  }
};
$('#useTexture').onclick = () => {
  if (!current?.files.includes('textured.glb') || activeFile !== 'model.glb') return;
  showTexture = !showTexture;
  display('model.glb', true);
};
async function display(name, keepAngle = false) {
  const job = current;
  activeFile = name;
  stopSpin();
  if (splitting) setCurtain(false);
  const model = name === 'model.glb' || name === 'raw.ply' || name === 'original.glb';
  const url = name ? previewURL(job, name) : '';
  const version = ++loadVersion;
  flow.highlight(name);
  syncCompare();
  const onRaw = name === 'raw.ply';
  $('#workspace').classList.toggle('showRaw', onRaw);
  $$('#tabs [data-file]').forEach((b) => {
    const chosen = b.dataset.file === name;
    b.classList.toggle('active', chosen);
    b.setAttribute('aria-pressed', String(chosen));
  });
  $('#canvas').hidden = !model;
  $('#workspace').classList.toggle('showModel', model);
  showViewerTools(model && loaded === url);
  $('#saveImage').hidden = model || !name || busy(job);
  $('#still').hidden = model || !name;
  $('#placeholder').hidden = !!name || !!job;
  if (!name) return;
  if (!model) {
    $('#still').classList.toggle('alpha', name === 'cutout.png');
    $('#photo').src = fileURL(job, name);
    $('#photo').alt = names[name];
    return;
  }
  if (loaded === url) return;
  const restoreWire = keepAngle && $('#wire').classList.contains('active');
  setTool('wire', restoreWire);
  try {
    viewer ??= createViewer($('#canvas'));
    loaded = '';
    const stats = await viewer.load(
      url,
      name === 'original.glb' ? job.finish?.pose : undefined,
      keepAngle,
    );
    if (loadVersion === version && stats) {
      rawStats = stats;
      if (restoreWire) viewer.wire(true);
      loaded = url;
      viewer.grid($('#grid').classList.contains('active'));
      showViewerTools(activeFile === name);
      syncZoom();
    }
  } catch (error) {
    console.warn(error);
    if (!viewer) noWebGL = true;
    if (loadVersion === version) {
      if (url.endsWith('/textured.glb') && viewer) {
        showTexture = false;
        toast('无法载入贴图模型，已切换到顶点色版。');
        return display('model.glb', true);
      }
      if (noWebGL) for (const b of $$('#tabs [data-file$=".glb"],#compareVersion')) b.disabled = true;
      const fallback = ['preview.png', 'cutout.png', 'source.png'].find((f) => job.files.includes(f));
      pinned = true;
      display(fallback || '');
      toast(
        fallback
          ? '浏览器无法显示三维视图，已切换到图片。'
          : '浏览器无法显示三维网格，可在导出后查看渲染图。',
      );
    }
  }
}
for (const name of ['spin', 'wire', 'grid']) {
  const tool = $('#' + name);
  tool.onclick = () => viewer?.[name](setTool(name, !tool.classList.contains('active')));
}
$('#zoomIn').onclick = () => viewer?.zoom(1.2);
$('#zoomOut').onclick = () => viewer?.zoom(1 / 1.2);
$('#capture').onclick = () => {
  if (!viewer || !current || previewURL(current, activeFile) !== loaded) return;
  try {
    const save = document.createElement('a');
    save.href = viewer.capture();
    save.download = 'forma-' + current.id + '.png';
    save.click();
  } catch {
    toast('未能保存当前视图，请重新加载模型后再试。');
  }
};
$('#keys').onclick = () => $('#keyGuide').showModal();
$('#focus').onclick = () => {
  stopSpin();
  viewer?.home();
};
$('#saveImage').onclick = () => makeLink(current, activeFile).click();
$('#full').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await $('#workspace').requestFullscreen();
  } catch {
    toast('当前浏览器不支持全屏。');
  }
};
document.onfullscreenchange = () =>
  $('#full use').setAttribute(
    'href',
    '/static/icons.svg#' + (document.fullscreenElement ? 'minimize-2' : 'maximize-2'),
  );
$$('#tabs [data-file]').forEach(
  (b) =>
    (b.onclick = () => {
      pinned = true;
      display(b.dataset.file);
    }),
);
$('#finish').onclick = () => finish.open(current);
$('#bambu').onclick = () => finish.handoff(current, hasBambu);
$('#open').onclick = async () => {
  try {
    await request('/api/jobs/' + current.id + '/open', new FormData());
    toast('正在启动 Blender…');
  } catch (e) {
    toast(e.message);
  }
};
function exportMenu(show) {
  $('#files').hidden = !show;
  $('#export').setAttribute('aria-expanded', String(show));
}
$('#export').onclick = () => exportMenu($('#files').hidden);
document.addEventListener('click', (e) => {
  if (!e.target.closest('#export')) exportMenu(false);
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') exportMenu(false);
  if (
    e.ctrlKey ||
    e.metaKey ||
    e.altKey ||
    e.repeat ||
    e.isComposing ||
    e.target.closest('input,textarea,select,[contenteditable],dialog')
  )
    return;
  const key = e.key.toLowerCase();
  if (key === '?' && !document.fullscreenElement) return $('#keys').click();
  if (innerWidth <= 800 && $('#workspace').getBoundingClientRect().bottom < 0) return;
  if (key === 'f') return $('#full').click();
  const action = { r: 'spin', w: 'wire', g: 'grid', 0: 'focus' }[key];
  if (action && !$('#tools').hidden) $('#' + action).click();
});
function sourceName(job) {
  if (!job.options.prompt) return '参考图';
  if (job.options.provider === 'colab')
    return job.options.engine === 'sd15' ? 'Colab SD 1.5' : 'Colab SDXL';
  return '本地 CPU';
}
function render(job) {
  const hasModel = job.files.includes('model.glb');
  const hasSource = job.files.includes('source.png');
  $('#title').textContent = job.title;
  $('#title').title = job.title;
  $('#resultThumb').hidden = !hasSource && !job.files.includes('preview.png');
  if (!$('#resultThumb').hidden)
    $('#resultPhoto').src = fileURL(job, hasSource ? 'source.png' : 'preview.png');

  const info = [modeNames[job.options.mode]];
  if (job.result) {
    info.push(job.result.dimensions_mm.map((x) => x.toFixed(2)).join(' × ') + ' mm');
    if (job.result.fits === false) info.push('超出可用空间');
    if (job.result.floating) info.push(job.result.floating + ' 个部件悬空');
    if (job.result.bake) info.push(job.result.bake.resolution / 1024 + 'K 贴图');
  }
  if (job.options.prompt) info.push(sourceName(job));
  if (job.options.reconstruction === 'colab') info.push('Colab 重建');
  if (['tripo', 'mesh'].includes(job.options.mode) && job.options.resolution)
    info.push(job.options.resolution + '³');
  if (job.stats && (!job.options.prompt || noWebGL))
    info.push(job.stats.triangles.toLocaleString() + ' 三角面');
  if (job.options.prompt) info.push('种子 ' + job.options.seed);
  if (job.elapsed) info.push(job.elapsed.toFixed(1) + ' 秒');
  $('#stats').textContent = info.join('   ·   ');
  $('#stats').title = [info.join(' · '), job.sd_prompt].filter(Boolean).join('\n');
  const isFinish = job.options.mode === 'finish';
  for (const b of $$('#tabs [data-file]')) {
    const file = b.dataset.file;
    b.hidden =
      file === 'basecolor.png'
        ? !job.files.includes(file)
        : file === 'original.glb'
          ? !isFinish
          : isFinish && ['source.png', 'cutout.png'].includes(file);
    b.disabled = !job.files.includes(file) || (noWebGL && file.endsWith('.glb'));
  }
  $('#compareVersion').hidden = !hasModel || !job.files.includes('original.glb');
  $('#compareVersion').disabled = noWebGL || busy(job);
  $('#finish').hidden = !hasModel;
  $('#bambu').hidden = !job.files.includes('model.3mf');
  $('.actions').hidden = busy(job);
  $('#open').hidden = !hasModel;
  $('#reuse').hidden = !hasSource || job.status === 'review';
  const files = [
    'model.blend',
    'model.glb',
    'textured.glb',
    'basecolor.png',
    'model.3mf',
    'model.stl',
    'mesh-report.json',
    'recipe.json',
    'original.glb',
    'source.png',
    'cutout.png',
    'preview.png',
    'raw.ply',
  ].filter((f) => job.files.includes(f));
  if (job.mask_ready) files.push('mask.png');
  if (hasSource && job.options.resolution && files.includes('cutout.png') && files.includes('raw.ply'))
    files.push('forma-3d.zip');
  $('#files').replaceChildren(...[...files, 'job.json', 'run.log'].map((f) => makeLink(job, f)));
  flow.render(job, activeFile);
  if (job.status === 'review' && busyBeforeReview) {
    compare = true;
    syncCompare();
  }
  busyBeforeReview = busy(job);
  const preferred = hasModel
    ? noWebGL
      ? 'preview.png'
      : 'model.glb'
    : !noWebGL && job.files.includes('original.glb')
      ? 'original.glb'
      : !noWebGL && job.files.includes('raw.ply')
        ? 'raw.ply'
        : job.files.includes('cutout.png')
          ? 'cutout.png'
          : hasSource
            ? 'source.png'
            : '';
  if (activeFile !== preferred && (!pinned || !activeFile || !job.files.includes(activeFile)))
    display(preferred);
}
function generationInputs(job) {
  if (job.options.mode !== 'finish') return job;
  const records = new Map(historyJobs.map((j) => [j.id, j]));
  const seen = new Set();
  while (job?.options.mode === 'finish' && !seen.has(job.id)) {
    seen.add(job.id);
    job = records.get(job.parent);
  }
  return job && !seen.has(job.id) ? job : null;
}
function select(job, fill = true) {
  clearTimeout(pollTimer);
  current = job;
  showTexture = true;
  pinned = false;
  compare = job.status === 'review';
  busyBeforeReview = false;
  if (fill) fillForm(generationInputs(job));
  activeFile = null;
  history.replaceState(null, '', '#' + job.id);
  render(job);
  if (busy(job)) pollTimer = setTimeout(() => poll(job.id), 430);
}
async function poll(id) {
  if (id !== current?.id) return;
  try {
    const job = await request('/api/jobs/' + id);
    if (id !== current?.id) return;
    current = job;
    render(job);
    if (!busy(job)) return;
  } catch {
    toast('暂时无法获取进度，正在重试。');
  }
  pollTimer = setTimeout(() => poll(id), document.hidden ? 2400 : 520);
}
async function historyList(full = false) {
  const { jobs, installed, bambu } = await request('/api/jobs' + (full ? '?scope=history' : ''));
  hasBambu = !!bambu;
  const complete = Object.values(installed).every(Boolean);
  $('#health span').textContent = complete ? '本地就绪' : '环境不完整';
  $('#health').classList.toggle('warn', !complete);
  $('#deps').replaceChildren();
  for (const [label, ok] of Object.entries(installed)) {
    const row = document.createElement('div'),
      state = document.createElement('small');
    row.textContent = label;
    state.textContent = ok ? '已安装' : '未就绪';
    state.className = ok ? 'success' : 'error';
    row.append(state);
    $('#deps').append(row);
  }
  const row = document.createElement('div'),
    status = document.createElement('small');
  row.textContent = 'Bambu Studio（可选）';
  status.textContent = hasBambu ? '已检测到' : '可手动导入';
  if (hasBambu) status.className = 'success';
  row.append(status);
  $('#deps').append(row);
  return jobs;
}
$('#health').onclick = () => $('#system').showModal();
let historyJobs = [];
function filterHistory() {
  const query = $('#historySearch').value.trim().toLowerCase(),
    mode = $('#historyMode').value;
  const parents = new Map(historyJobs.map((j) => [j.id, j.parent]));
  function root(id) {
    const seen = new Set();
    while (parents.get(id) && !seen.has(id)) {
      seen.add(id);
      id = parents.get(id);
    }
    return id;
  }
  const origin = root(current?.id);
  return historyJobs.filter((j) => {
    if (
      ![j.title, j.options.prompt, j.id, modeNames[j.options.mode]]
        .join(' ')
        .toLowerCase()
        .includes(query)
    )
      return false;
    if (mode === 'family') return origin === root(j.id);
    if (mode === 'open') return j.status !== 'done';
    if (mode === 'finish') return !!j.finish;
    if (mode === 'texture') return j.files.includes('basecolor.png');
    if (mode === 'mesh') return j.files.includes('model.glb');
    if (mode === 'print') return j.files.includes('model.3mf');
    return true;
  });
}
$('#historySearch').oninput = $('#historyMode').onchange = () => renderHistory(filterHistory());
let historyRefresh,
  historySession = 0;
function renderHistory(jobs) {
  const list = $('#jobs'),
    activeCount = jobs.filter(busy).length;
  $('#queueSummary').textContent = activeCount ? activeCount + ' 个任务待完成' : '';
  if (!jobs.length) {
    list.textContent = historyJobs.length ? '没有符合条件的记录。' : '还没有生成记录。';
    return;
  }
  const items = new Map(Array.from(list.querySelectorAll('button'), (r) => [r.dataset.job, r]));
  for (const [i, j] of jobs.entries()) {
    const row = items.get(j.id) || document.createElement('button');
    items.delete(j.id);
    row.dataset.job = j.id;
    row.dataset.status = j.status;
    row.className = 'record' + (j.id === current?.id ? ' current' : '');
    if (!row.childElementCount) {
      const img = document.createElement('img');
      img.alt = '';
      img.loading = 'lazy';
      const body = document.createElement('span');
      for (const tag of ['b', 'small', 'em', 'progress']) body.append(document.createElement(tag));
      row.append(img, body);
    }
    const image = row.querySelector('img');
    const url = ['preview.png', 'source.png'].find((f) => j.files.includes(f));
    const src = url ? fileURL(j, url) : '/static/mark.svg';
    if (image.getAttribute('src') !== src) image.src = src;
    row.querySelector('b').textContent = j.title;
    const version = j.resume_from
      ? {
          cutout: j.mask === 'manual' ? '手绘蒙版' : '重新抠图',
          reconstruct: '复用抠图',
          blender: '重新导出',
          finish: j.finish?.mm + ' mm' + (j.finish?.package ? ' · 打印文件' : ''),
        }[j.resume_from]
      : null;
    row.querySelector('small').textContent = [
      version || (j.options.prompt ? sourceName(j) : ''),
      modeNames[j.options.mode] +
        (j.options.resolution && ['tripo', 'mesh'].includes(j.options.mode)
          ? ' ' + j.options.resolution + '³'
          : ''),
      new Date(j.created * 1000).toLocaleString('zh-CN', { hour12: false }),
    ]
      .filter(Boolean)
      .join(' · ');
    const state = row.querySelector('em'),
      bar = row.querySelector('progress');
    const p = j.progress?.percent ?? 0;
    state.textContent = j.stopping
      ? '正在停止'
      : {
          queued: j.ahead ? '排队中 · 前面 ' + j.ahead + ' 个任务' : '等待启动',
          running: (j.activity?.label || labels[j.stage] || '进行中') + ' · ' + p + '%',
          failed: '执行失败',
          cancelled: '已取消',
          review: '待检查抠图',
        }[j.status] || '';
    state.hidden = !state.textContent;
    bar.hidden = !busy(j);
    bar.max = 100;
    bar.setAttribute('aria-label', '任务进度');
    if (j.progress?.indeterminate && !p) bar.removeAttribute('value');
    else bar.value = p;
    row.onclick = async () => {
      const session = historySession;
      try {
        const complete = await request('/api/jobs/' + j.id);
        if (session !== historySession) return;
        $('#drawer').close();
        select(complete);
      } catch (e) {
        $('#queueSummary').textContent = e.message;
      }
    };
    if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null);
  }
  for (const stale of items.values()) stale.remove();
}
async function showHistory(session, show = false) {
  try {
    const jobs = await historyList(true);
    if (session !== historySession) return;
    historyJobs = jobs;
    if (show) {
      $('#jobs').replaceChildren();
      $('#historySearch').value = '';
      $('#historyMode').value = 'all';
      $('#historyMode [value="family"]').disabled = !current;
    }
    renderHistory(filterHistory());
    if (show) {
      $('#drawer').showModal();
      $('#jobs').scrollTop = 0;
    }
    if (jobs.some(busy) && $('#drawer').open)
      historyRefresh = setTimeout(() => showHistory(session), document.hidden ? 3500 : 1100);
  } catch (e) {
    if (show) toast(e.message);
    else if (session === historySession && $('#drawer').open)
      historyRefresh = setTimeout(() => showHistory(session), 3500);
  }
}
$('#history').onclick = () => showHistory(++historySession, true);
$('#drawer').addEventListener('close', () => {
  historySession++;
  clearTimeout(historyRefresh);
});
$$('.close').forEach((b) => (b.onclick = () => b.closest('dialog').close()));
$$('dialog').forEach(
  (d) =>
    (d.onclick = (e) => {
      if (
        e.target === d &&
        (e.clientX < d.getBoundingClientRect().left || e.clientX > d.getBoundingClientRect().right)
      )
        if (!d.querySelector('.close:disabled')) d.close();
    }),
);
async function start() {
  const jobs = await historyList();
  historyJobs = jobs;
  const key = location.hash.slice(1);
  let chosen = jobs.find((j) => j.id === key);
  if (!chosen && /^\d{8}-\d{6}-[a-f0-9]{6}$/.test(key)) {
    try {
      chosen = await request('/api/jobs/' + key);
    } catch (e) {
      toast(e.message);
    }
  }
  chosen ||= jobs[0];
  // A bookmarked edit can refer to an input outside the most recent 60 jobs.
  if (chosen && jobs.length >= 60 && !generationInputs(chosen)) {
    try {
      historyJobs = await historyList(true);
    } catch {
      toast('未能读取较早的生成参数，仍可查看当前模型。');
    }
  }
  const colabRequested = new URLSearchParams(location.search).get('provider') === 'colab';
  if (chosen) select(chosen);
  else {
    flow.draft(kind, mode, false);
    display('');
    $$('#tabs button').forEach((b) => (b.disabled = true));
  }
  if (colabRequested) switchInput('colab');
  if (colabRequested && new URLSearchParams(location.search).get('notebook') === '3d')
    $('#showNotebook').click();
}
start().catch((e) => toast(e.message));
