import { createGraph } from './graph.js?v=16';
import { defaults as graphDefaults } from './graph-model.mjs?v=16';
import { createViewer } from './viewer.min.js?v=15';
import { createSheet } from './sheet.js?v=14';
import { createHull } from './hull.js?v=16';
import { createFlow } from './flow.js?v=16';
import { createCandidates } from './candidates.js?v=14';
import { createTrials } from './trials.js?v=18';
import { createFinish } from './finish.js?v=19';
import { createLibrary, versionTitle } from './library.js?v=18';
const $ = (q) => document.querySelector(q);
const $$ = (q) => Array.from(document.querySelectorAll(q));
const token = $('meta[name="studio-token"]').content;
const remoteClient = document.body.hasAttribute('data-remote');
const labels = {
  views: '三视图输入',
  hull: '轮廓重建',
  source: '准备参考图',
  generate: 'Stable Diffusion 生图',
  cutout: '提取主体',
  reconstruct: 'TripoSR 重建',
  blender: 'Blender 导出',
  inspect: '网格检查',
  repair: '修复网格',
  audit: '复核成品',
  print: '打印文件',
};
const names = {
  'right.png': '右侧抠图',
  'top.png': '俯视抠图',
  'source.png': '原始参考图',
  'candidate-2.png': '候选图 2',
  'candidate-3.png': '候选图 3',
  'candidate-4.png': '候选图 4',
  'mask.png': '原图蒙版',
  'cutout.png': '透明背景图',
  'preview.png': 'Blender 渲染图',
  'model.blend': 'Blender 工程',
  'model.glb': 'GLB 模型',
  'textured.glb': '贴图版模型',
  'basecolor.png': '基础色贴图',
  'original.glb': '修整前模型',
  'repaired.glb': '修复后模型（原比例）',
  'repair-report.json': '修复报告',
  'mesh-report.json': '网格检查报告',
  'recipe.json': '修整参数',
  'model.stl': '毫米网格',
  'model.3mf': '打印模型',
  'raw.ply': '原始三维网格',
  'forma-3d.zip': '网格与参考图',
  'design.zip': '设计包',
  'job.json': '参数记录',
  'run.log': '任务日志',
};
const modeNames = {
  hull: '三视图建模',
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
  parentChoice = null,
  referenceJob = null,
  viewInput = null,
  upload,
  uploadURL;
let viewer,
  loaded = '',
  pinned = false,
  compare = false,
  splitting = false,
  hasBambu = false,
  localTools = {},
  viewsReady = false,
  viewsOnly = false,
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
  if (response.ok && response.headers.get('Content-Type') === 'image/png') {
    return { blob: await response.blob(), method: response.headers.get('X-Forma-Mask') };
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || '请求失败，请刷新后再试。');
  return result;
}
const hull = createHull({ request, select, fileURL, toast });
const { openTrials } = createTrials({ request, fileURL, toast });
const finish = createFinish({ request, select, fileURL, toast, makeLink, openTrials });
const gallery = createCandidates({
  request,
  textOptions,
  select,
  fillForm,
  fileURL,
  busy,
  toast,
  current: () => current,
  scrollToSection,
  onPick: (job, choice) => {
    if (parent === job.id && parentChoice) reference(null, job, choice);
    flow.render(job, activeFile);
  },
});
const flow = createFlow({
  hull,
  picked: () => gallery.picked(),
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
    if (current?.candidates && file === 'source.png') return gallery.overview();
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
  $('#textInput').hidden =
    $('#advanced').hidden =
    $('#imageOnly').hidden =
    $('#imageChoices').hidden =
      kind === 'upload';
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
  const editingViews = kind === 'upload' && !!viewInput;
  $('.editor').classList.toggle('isHull', editingViews);
  if (editingViews) $('#generate span').textContent = '调整三视图';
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
function reference(file, job, choice = null) {
  parentChoice = choice;
  referenceJob = job;
  viewInput = job?.hull ? job : null;
  hull.describe(viewInput);
  if (uploadURL) URL.revokeObjectURL(uploadURL);
  upload = file;
  parent = job?.id || '';
  uploadURL = file ? URL.createObjectURL(file) : '';
  $('#file').value = '';
  $('#thumb').hidden = !upload && !parent;
  $('#uploadHint').hidden = !$('#thumb').hidden;
  if (upload || parent) $('#thumb').src = uploadURL || fileURL(job, choice?.file || 'source.png');
  else $('#thumb').removeAttribute('src');
  $('#fileHint').textContent = choice
    ? '已选第 ' + choice.index + ' 张 · 种子 ' + choice.seed
    : file?.name || job?.title || '自动移除背景，也支持已抠图的透明 PNG。';
  updateCompute();
}
$('#singleFromViews').onclick = () => {
  reference(null);
  switchMode(viewsOnly ? 'quick' : 'tripo');
  $('#drop').focus();
};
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
  switchMode(o.mode === 'quick' || (viewsOnly && !o.mode) ? 'quick' : 'tripo');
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
  if (kind === 'upload' && viewInput) return hull.open(viewInput);
  let data = new FormData(),
    endpoint = '/api/jobs';
  if (kind !== 'upload') {
    try {
      data = textOptions();
    } catch (e) {
      return toast(e.message);
    }
  } else if (upload) data.set('image', upload);
  else if (parent && parentChoice) {
    endpoint = '/api/jobs/' + parent + '/continue';
    data.set('candidate', String(parentChoice.index));
    data.set('start', 'cutout');
  } else if (parent) data.set('parent', parent);
  else return toast('请选择一张参考图。');
  data.set('mode', imageOnly ? 'image' : mode);
  data.set('resolution', $('#res').value);
  if (!imageOnly && $('#review').checked) data.set('review', '1');
  else if (!imageOnly && mode === 'tripo') data.set('reconstruction', $('#reconstruction').value);
  $('#generate').disabled = $('#imageOnly').disabled = $('#newCandidates').disabled = true;
  try {
    const job = await request(endpoint, data);
    select(job, false);
    if (innerWidth <= 800) scrollToSection('article');
  } catch (e) {
    toast(e.message);
  } finally {
    $('#generate').disabled = $('#imageOnly').disabled = $('#newCandidates').disabled = false;
  }
}
$('#generate').onclick = () => submit();
$('#imageOnly').onclick = () => submit(true);
$('#reuse').onclick = () => {
  if (current?.options.mode === 'hull') return hull.open(current);
  const choice = gallery.picked();
  if (current?.candidates && !choice) return;
  reference(null, current, choice);
  switchInput('upload');
  if (innerWidth <= 800) scrollToSection('aside');
  toast('已选用这张参考图，选择建模方式后点击生成模型。');
};
let selectedMesh,
  meshChoice = 0,
  importingMesh = false;
function chooseMesh(file) {
  if (importingMesh) return;
  meshChoice++;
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
$('#loadRepairExample').onclick = async () => {
  if (importingMesh) return;
  const choice = ++meshChoice;
  try {
    const response = await fetch('/api/repair/example');
    if (!response.ok) throw new Error('无法载入修复示例。');
    const blob = await response.blob();
    if (choice !== meshChoice || !$('#meshDialog').open) return;
    chooseMesh(new File([blob], '修复示例-圆环.ply'));
    $('#meshHint').textContent = '导入后点击「修整与打印」查看两个缺口';
  } catch (e) {
    if (choice !== meshChoice) return;
    $('#meshError').hidden = false;
    $('#meshError').textContent = e.message;
  }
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
  const title =
    job.hull && name === 'source.png'
      ? '正面抠图'
      : name === 'model.glb' && job.files.includes('textured.glb')
        ? '顶点色模型'
        : names[name];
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
  $('#sheetView').hidden = !ready || splitting || activeFile !== 'model.glb';
  const raw = activeFile === 'raw.ply';
  const original = activeFile === 'original.glb';
  const repaired = activeFile === 'repaired.glb';
  const canSwitch = activeFile === 'model.glb' && current?.files.includes('textured.glb');
  $('#useTexture').hidden = !canSwitch;
  setTool('useTexture', !!canSwitch && showTexture);
  const stats = raw || original || repaired || (canSwitch && showTexture) ? rawStats : current?.stats;
  $('#viewKind').textContent = raw
    ? '原始网格'
    : repaired
      ? '修复后 · 原比例'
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
  $('#sheetView').hidden = on || activeFile !== 'model.glb' || $('#tools').hidden;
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
  const model = ['model.glb', 'raw.ply', 'original.glb', 'repaired.glb'].includes(name);
  const url = name ? previewURL(job, name) : '';
  const version = ++loadVersion;
  flow.highlight(name);
  syncCompare();
  const onRaw = name === 'raw.ply';
  $('#workspace').classList.toggle('showRaw', onRaw);
  const showViews = !!job?.hull && ['source.png', 'right.png', 'top.png'].includes(name);
  $('#hullSwitch').hidden = !showViews;
  for (const button of $$('#hullSwitch button')) {
    const selected = showViews && name === button.dataset.input;
    button.classList.toggle('active', selected);
    button.setAttribute('aria-pressed', String(selected));
  }
  $$('#tabs [data-file]').forEach((b) => {
    const chosen = b.dataset.file === (showViews ? 'source.png' : name);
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
    $('#still').classList.toggle('alpha', name === 'cutout.png' || (job.hull && name !== 'preview.png'));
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
      ['original.glb', 'repaired.glb'].includes(name) ? job.finish?.pose : undefined,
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
const sheet = createSheet({ toast, request, fileURL });
$('#sheetView').onclick = () => {
  if (
    !viewer ||
    !current ||
    activeFile !== 'model.glb' ||
    splitting ||
    loaded !== previewURL(current, activeFile)
  )
    return;
  stopSpin();
  sheet.open(viewer, current);
};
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
$('#saveImage').onclick = () => makeLink(current, gallery.picked()?.file || activeFile).click();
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
$$('#tabs [data-file], #hullSwitch button').forEach(
  (b) =>
    (b.onclick = () => {
      pinned = true;
      display(b.dataset.file || b.dataset.input);
    }),
);
$('#finish').onclick = () => finish.open(current);
$('#bambu').onclick = () => finish.handoff(current, hasBambu);
$('#open').onclick = async () => {
  if (remoteClient) return makeLink(current, 'model.blend').click();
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
    $('dialog[open]') ||
    e.target.closest('input,textarea,select,[contenteditable],dialog')
  )
    return;
  const key = e.key.toLowerCase();
  if (key === 'l' && !document.fullscreenElement) return $('#openShelf').click();
  if (key === 'e' && !document.fullscreenElement) return graph.open();
  if (key === '?' && !document.fullscreenElement) return $('#keys').click();
  if (innerWidth <= 800 && $('#workspace').getBoundingClientRect().bottom < 0) return;
  if (key === 'f') return $('#full').click();
  if (key === 'v' && !$('#sheetView').hidden) return $('#sheetView').click();
  const action = { r: 'spin', w: 'wire', g: 'grid', 0: 'focus' }[key];
  if (action && !$('#tools').hidden) $('#' + action).click();
});
function sourceName(job) {
  if (!job.options.prompt) return '参考图';
  if (job.options.provider === 'colab')
    return job.options.engine === 'sd15' ? 'Colab SD 1.5' : 'Colab SDXL';
  return '本地 CPU';
}
function renderTitle(job) {
  $('#title').textContent = versionTitle(job);
  $('#title').title = job.annotation?.name ? job.annotation.name + '\n' + job.title : job.title;
}
function render(job) {
  const hasModel = job.files.includes('model.glb');
  const hasSource = job.files.includes('source.png');
  renderTitle(job);
  $('#resultThumb').hidden = !hasSource && !job.files.includes('preview.png');
  if (!$('#resultThumb').hidden && !job.candidates)
    $('#resultPhoto').src = fileURL(job, hasSource ? 'source.png' : 'preview.png');

  const info = [job.candidates ? '多张选图' : modeNames[job.options.mode]];
  if (job.retrieval) info.push(job.retrieval.kind === 'image' ? '取回参考图' : '取回网格');
  if (job.candidates) info.push(job.files.length + ' / ' + job.candidates.length + ' 张');
  if (job.choice) info.push('来自第 ' + job.choice.index + ' 张 · 种子 ' + job.choice.seed);
  if (job.result) {
    info.push(job.result.dimensions_mm.map((x) => x.toFixed(2)).join(' × ') + ' mm');
    if (job.repair)
      info.push(
        '修复 · 开放边 ' + job.repair.before.boundary_edges + ' → ' + job.repair.after.boundary_edges,
      );
    if (job.finish?.base_mm) info.push('切平 ' + job.finish.base_mm + ' mm');
    if (job.result.fits === false) info.push('超出可用空间');
    if (job.result.floating) info.push(job.result.floating + ' 个部件悬空');
    if (job.result.bake) info.push(job.result.bake.resolution / 1024 + 'K 贴图');
  }
  if (job.options.prompt) info.push(sourceName(job));
  if (job.options.reconstruction === 'colab') info.push('Colab 重建');
  if (job.hull) info.push(job.hull.grid.join(' × ') + ' 格');
  if (['tripo', 'mesh'].includes(job.options.mode) && job.options.resolution)
    info.push(job.options.resolution + '³');
  if (job.stats && (!job.options.prompt || noWebGL))
    info.push(job.stats.triangles.toLocaleString() + ' 三角面');
  if (job.options.prompt && !job.choice)
    info.push((job.candidates ? '起始种子 ' : '种子 ') + job.options.seed);
  if (job.elapsed) info.push(job.elapsed.toFixed(1) + ' 秒');
  $('#stats').textContent = info.join('   ·   ');
  $('#stats').title = [info.join(' · '), job.sd_prompt].filter(Boolean).join('\n');
  const isFinish = job.options.mode === 'finish';
  $('#tabs [data-file="source.png"] span').textContent = job.hull ? '三视图' : '参考图';
  for (const b of $$('#tabs [data-file]')) {
    const file = b.dataset.file;
    b.hidden = ['basecolor.png', 'repaired.glb'].includes(file)
      ? !job.files.includes(file)
      : file === 'original.glb'
        ? !isFinish
        : (isFinish && ['source.png', 'cutout.png'].includes(file)) ||
          (!!job.hull && file === 'cutout.png');
    b.disabled = !job.files.includes(file) || (noWebGL && file.endsWith('.glb'));
  }
  $('#compareVersion').hidden = !hasModel || !job.files.includes('original.glb');
  $('#compareVersion').disabled = noWebGL || busy(job);
  $('#finish').hidden = !hasModel;
  $('#bambu').hidden = !job.files.includes('model.3mf');
  $('.actions').hidden = busy(job);
  $('#open').hidden = !hasModel || (remoteClient && !job.files.includes('model.blend'));
  $('#reuse').hidden = !hasSource || job.status === 'review';
  $('#reuse span').textContent = job.hull ? '套用三视图' : '用此图建模';
  $('#reuse').title = job.hull ? '重新核对三视图并生成新版本' : '用这张参考图重新建模';
  const files = [
    'model.blend',
    'model.glb',
    'textured.glb',
    'basecolor.png',
    'model.3mf',
    'model.stl',
    'mesh-report.json',
    'repair-report.json',
    'repaired.glb',
    'recipe.json',
    'original.glb',
    'source.png',
    'right.png',
    'top.png',
    'candidate-2.png',
    'candidate-3.png',
    'candidate-4.png',
    'cutout.png',
    'preview.png',
    'raw.ply',
  ].filter((f) => job.files.includes(f));
  if (job.status === 'done' && hasModel && job.files.includes('model.blend'))
    files.unshift('design.zip');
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
  gallery.render(job);
  graph.follow(job);
}
function select(job, fill = true) {
  clearTimeout(pollTimer);
  current = job;
  showTexture = true;
  pinned = false;
  compare = job.status === 'review';
  busyBeforeReview = false;
  if (fill) fillForm(library.inputs(job));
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
  const {
    jobs,
    installed,
    bambu,
    skipped = [],
  } = await request('/api/jobs' + (full ? '?scope=history' : ''));
  const unread = $('#historySkipped');
  unread.hidden = !skipped.length;
  if (skipped.length) {
    unread.querySelector('summary').textContent =
      skipped.length + ' 条任务记录无法读取，已跳过。查看编号';
    unread.querySelector('code').textContent = skipped.join(' · ');
    if (!full) toast('已跳过 ' + skipped.length + ' 条异常记录。请在模型库查看编号。');
  } else unread.open = false;
  hasBambu = !!bambu;
  localTools = installed;
  const complete = Object.values(installed).every(Boolean);
  viewsReady = installed['三视图'] && installed.Blender && installed['IS-Net'];
  viewsOnly = viewsReady && !installed.TripoSR && !installed['Stable Diffusion'];
  $('#health span').textContent = complete
    ? remoteClient
      ? '主机就绪'
      : '本地就绪'
    : viewsReady
      ? '三视图就绪'
      : '环境不完整';
  $('#health').classList.toggle('warn', !complete && !viewsOnly);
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
const library = createLibrary({
  openTrials,
  request,
  token,
  names,
  historyList,
  select,
  busy,
  labels,
  modeNames,
  sourceName,
  fileURL,
  toast,
  finish,
  current: () => current,
  refreshTitle: renderTitle,
  apply: (job) => {
    if (job?.options.mode === 'hull') return hull.open(job);
    fillForm(job);
    if (innerWidth <= 800) scrollToSection('aside');
    if (kind !== 'upload') $('#prompt').focus();
    toast('已套用输入和生成参数。重建默认在本机执行，确认后再生成。');
  },
});
function mainDraft() {
  const fromFile = kind === 'upload';
  const views = fromFile && !!viewInput;
  const input = views ? 'views' : fromFile ? (parent ? 'reference' : 'image') : 'text';
  const config = {
    ...graphDefaults,
    input,
    mode: views ? 'hull' : mode,
    resolution: views ? viewInput.options.resolution : Number($('#res').value),
    review: !views && $('#review').checked,
    reconstruction:
      !views && mode === 'tripo' && !$('#review').checked ? $('#reconstruction').value : 'local',
  };
  if (!fromFile)
    Object.assign(config, {
      provider: kind === 'colab' ? 'colab' : 'local',
      prompt: $('#prompt').value,
      negative: $('#negative').value,
      steps: Number($('#steps').value),
      seed: $('#seed').value,
      style: $('#style').checked,
      engine: $('#engine').value,
      cfg: Number($('#cfg').value) || 7,
    });
  const binding = fromFile ? { job: referenceJob, file: upload, choice: parentChoice } : {};
  return { config, binding, positions: {}, name: '' };
}
const graph = createGraph({
  current: () => current,
  readMain: mainDraft,
  availability: () => localTools,
  select,
  flow,
  finish,
  hull,
  request,
  makeLink,
  fileURL,
  toast,
  pick: () => gallery.picked(),
  view: (file) => {
    if (current?.candidates && file === 'source.png') return gallery.overview();
    pinned = true;
    display(file);
  },
  example: (last) => {
    let text = examples[exampleIndex++ % examples.length];
    if (last === text) text = examples[exampleIndex++ % examples.length];
    return text;
  },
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
  library.remember(jobs);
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
  if (chosen && jobs.length >= 60 && !library.inputs(chosen)) {
    try {
      library.remember(await historyList(true));
    } catch {
      toast('未能读取较早的生成参数，仍可查看当前模型。');
    }
  }
  const viewRequested = new URLSearchParams(location.search).get('views') === '1';
  const colabRequested = new URLSearchParams(location.search).get('provider') === 'colab';
  if (chosen) select(chosen);
  else {
    flow.draft(kind, mode, false);
    display('');
    $$('#tabs button').forEach((b) => (b.disabled = true));
  }
  if (new URLSearchParams(location.search).get('trial') === '1') {
    const url = new URL(location.href);
    url.searchParams.delete('trial');
    history.replaceState(null, '', url);
    if (chosen?.status === 'done' && (!key || key === chosen.id) && chosen.files.includes('model.stl'))
      openTrials(chosen);
    else {
      toast('请先从模型库选择一个已导出打印文件的版本。');
      $('#openShelf').click();
    }
    return;
  }
  if (new URLSearchParams(location.search).get('assets') === '1') {
    const url = new URL(location.href);
    url.searchParams.delete('assets');
    history.replaceState(null, '', url);
    $('#openShelf').click();
    return;
  }
  const graphPreset = new URLSearchParams(location.search).get('graph');
  if (graphPreset === '1' || graphPreset === 'penguin') {
    const url = new URL(location.href);
    url.searchParams.delete('graph');
    history.replaceState(null, '', url);
    graph.open('draft', graphPreset);
    return;
  }
  if (new URLSearchParams(location.search).get('repair') === '1') {
    const url = new URL(location.href);
    url.searchParams.delete('repair');
    history.replaceState(null, '', url);
    $('#importMesh').click();
    $('#loadRepairExample').click();
    return;
  }
  if (viewRequested || (viewsOnly && !chosen && !colabRequested)) {
    const url = new URL(location.href);
    url.searchParams.delete('views');
    history.replaceState(null, '', url);
    reference(null);
    if (viewsOnly) switchMode('quick');
    switchInput('upload');
    hull.open();
    return;
  }
  if (colabRequested) switchInput('colab');
  if (colabRequested && new URLSearchParams(location.search).get('notebook') === '3d')
    $('#showNotebook').click();
}
start().catch((e) => toast(e.message));
