import { createMaskEditor } from './mask.js?v=3';

const $ = (q) => document.querySelector(q);
const create = (tag, cls, text) => {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text !== undefined) item.textContent = text;
  return item;
};
const pictogram = (name) => {
  const ns = 'http://www.w3.org/2000/svg';
  const icon = document.createElementNS(ns, 'svg'),
    use = document.createElementNS(ns, 'use');
  icon.classList.add('icon');
  icon.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '/static/icons.svg#' + name);
  icon.append(use);
  return icon;
};
const titles = {
  views: '三视图',
  hull: '轮廓重建',
  generate: '生成参考图',
  source: '导入参考图',
  cutout: '提取主体',
  reconstruct: '三维重建',
  mesh: '导入网格',
  blender: 'Blender 导出',
  inspect: '网格检查',
  repair: '修复网格',
  audit: '复核成品',
  print: '打印文件',
};
const icons = {
  views: 'axis-3d',
  hull: 'cuboid',
  generate: 'image',
  source: 'image-up',
  cutout: 'scan-line',
  reconstruct: 'cuboid',
  mesh: 'file-box',
  blender: 'box',
  inspect: 'scan-search',
  repair: 'wand-sparkles',
  audit: 'shield-check',
  print: 'printer',
};
const output = {
  views: 'source.png',
  hull: 'raw.ply',
  generate: 'source.png',
  source: 'source.png',
  cutout: 'cutout.png',
  reconstruct: 'raw.ply',
  mesh: 'raw.ply',
  blender: 'model.glb',
  inspect: 'original.glb',
  repair: 'repaired.glb',
  audit: 'mesh-report.json',
  print: 'model.3mf',
};
const descriptions = {
  views: '正面、右侧和俯视抠图。相容面积表示该视图中能被另两面支持的前景比例。',
  hull: '用三面轮廓的共同体积生成网格，按表面朝向混合颜色。不可见的凹陷和背面配色可能与实物不同。',
  repair: '按已确认的边界修复选中网格。该步保留原比例，后续 Blender 节点再设置成品尺寸、切平或减面。',
  inspect: '复核修整前的网格，检查保留部件、拓扑和输入文件。',
  audit: '使用已导出模型的真实尺寸检测相交面和疑似薄处。可在「修整与打印」中重新检查并定位。',
  print:
    '从已复核的模型写出毫米单位的 3MF 与 STL，只包含几何。请在 Bambu Studio 中确认机型、支撑和切片。',
  source: '读取参考图，校正方向并保存为 PNG。',
  generate: '将提示词交给 Stable Diffusion，生成单个物体的参考图。',
  cutout: '提取主体，移除背景，再将主体居中放在透明方形画布上。',
  mesh: '校验 PLY 的顶点、颜色和三角面，然后交给本机 Blender。',
  reconstruct: 'TripoSR 根据抠图推断物体形状与顶点颜色，得到原始 PLY 网格。',
  blender: '在本机整理网格、设置材质和灯光，导出工程和 GLB，再渲染预览图。',
};
const states = {
  ready: '待开始',
  queued: '排队中',
  running: '进行中',
  done: '已完成',
  failed: '执行失败',
  review: '待检查',
  cancelled: '已取消',
};
const duration = (seconds) =>
  seconds < 0.05
    ? '< 0.1 s'
    : seconds < 60
      ? seconds.toFixed(1) + ' s'
      : Math.floor(seconds / 60) + ' 分 ' + Math.floor(seconds % 60) + ' 秒';
const elapsed = (timestamp) => Math.max(0, Math.floor(Date.now() / 1000 - timestamp));
const fmt = (value) => value?.toLocaleString('zh-CN') ?? '—';
const valid = (j) => j && j.status !== 'ready';
const has = (j, f) => j?.files.includes(f);
const reused = (j, s) => j.reused?.includes(s);
const done = (j, s) => j.status === 'done' || Object.hasOwn(j.seconds || {}, s);
const playing = (j, s) => j.stage === s && j.status === 'running' && !done(j, s);
function counter(activity) {
  if (!activity?.total) return '';
  if (activity.unit === '字节') {
    const size = (value) => (value / 1048576).toFixed(2);
    return size(activity.current) + ' / ' + size(activity.total) + ' MiB';
  }
  return activity.current + ' / ' + activity.total + ' ' + activity.unit;
}
const route = (j) => [...(j.reused || (j.options.mode === 'mesh' ? ['mesh'] : [])), ...j.stages];
function retrievalName(j, s) {
  if (j.retrieval?.kind === 'image' && s === 'generate') return '取回参考图';
  if (j.retrieval?.kind === 'mesh' && s === 'reconstruct') return '取回网格';
}
const stageName = (j, s) =>
  retrievalName(j, s) || (s === 'source' && reused(j, s) ? '参考图' : titles[s]);
function nodeState(j, s) {
  if (reused(j, s)) return 'reused';
  if (done(j, s)) return 'done';
  if (j.stage === s && ['running', 'failed', 'cancelled'].includes(j.status)) return j.status;
  if (j.status === 'queued' && j.stages[0] === s) return 'queued';
  if (j.status === 'review' && j.stages[j.progress.completed] === s) return 'paused';
  return 'pending';
}
function timing(j, s) {
  const state = nodeState(j, s);
  if (state === 'reused') return j.resume_from ? '复用' : '已导入';
  if (state === 'done') return j.seconds?.[s] != null ? duration(j.seconds[s]) : '已完成';
  if (state === 'running') return j.stage_started ? elapsed(j.stage_started) + ' s · 处理中' : '处理中';
  return {
    failed: '失败',
    queued: '排队中',
    paused: '待确认',
    cancelled: '已取消',
    pending: '待执行',
  }[state];
}
function setMeter(selector, j) {
  const elem = $(selector),
    p = j.progress;
  elem.setAttribute('aria-valuenow', p.percent);
  elem.setAttribute('aria-valuetext', p.percent + '%，已完成 ' + p.completed + ' / ' + p.total + ' 步');
  elem.title = '本次进度按步骤等权计算，复用步骤不计入。';
  elem.style.setProperty('--pct', p.percent + '%');
  elem.classList.toggle('uncertain', p.indeterminate);
}
function facts(element, items) {
  element.replaceChildren();
  for (const [name, value] of items) {
    if (value === undefined || value === null || value === '') continue;
    const pair = create('div');
    pair.append(create('dt', '', name), create('dd', '', value));
    element.append(pair);
  }
}
function warning(selector, message = '') {
  const elem = $(selector);
  elem.textContent = message;
  elem.hidden = !message;
}
export function createFlow({
  hull,
  picked,
  request,
  select,
  fileURL,
  labels,
  busy,
  toast,
  makeLink,
  finish,
  handoff,
  sourceName,
  preview,
  adjust,
  refresh,
}) {
  const dialog = $('#flowDialog');
  const editor = createMaskEditor({ fileURL, submit: resume });
  let job,
    selected = '',
    active = '',
    posting = false,
    following = false;
  const endpoint = (key, action) => '/api/jobs/' + key + '/' + action;
  function showImage(j, s, target) {
    const f =
      j.candidates && s === 'generate' && picked()
        ? picked().file
        : s === 'blender'
          ? 'preview.png'
          : output[s];
    if (f.endsWith('png') && has(j, f)) {
      const image = create('img');
      image.alt = '';
      image.src = fileURL(j, f);
      target.append(image);
      target.classList.toggle('checkedBg', s === 'cutout' || s === 'views');
    } else if (s === 'reconstruct' || s === 'mesh' || s === 'hull') {
      const image = create('img', 'wireCube');
      image.src = '/static/cube.svg';
      image.alt = '';
      target.append(image);
    } else target.append(pictogram(icons[s]));
  }
  function nodes(host, j, detail) {
    const stages = route(j);
    const key = [
      j.id,
      j.status,
      j.stage,
      picked()?.index,
      ...j.files,
      ...stages,
      ...Object.keys(j.seconds || {}),
    ].join('|');
    if (host.dataset.signature !== key) {
      const hadFocus = host.contains(document.activeElement)
        ? document.activeElement.dataset.stage
        : null;
      host.dataset.signature = key;
      host.replaceChildren();
      host.dataset.count = stages.length;
      stages.forEach((s, i) => {
        const state = nodeState(j, s);
        if (i) {
          const line = create('span', 'nodeLink');
          line.setAttribute('aria-hidden', 'true');
          line.dataset.from = nodeState(j, stages[i - 1]);
          line.append(create('i'));
          host.append(line);
        }
        const item = create('button', 'flowNode');
        item.dataset.stage = s;
        item.dataset.status = state;
        const art = create('span', 'nodeIcon');
        showImage(j, s, art);
        const text = create('span', 'nodeText');
        const short = {
          views: '三视图',
          hull: '重建',
          source: '参考图',
          generate: '参考图',
          cutout: '抠图',
          reconstruct: '重建',
          mesh: '网格',
          blender: '导出',
          inspect: '检查',
          repair: '修复',
          audit: '复核',
          print: '打印文件',
        };
        text.append(
          create('b', 'nodeLong', stageName(j, s)),
          create('b', 'nodeShort', retrievalName(j, s) ? '取回' : short[s]),
          create('small', 'nodeTime'),
        );
        const mark = create('span', 'nodeState');
        const icon = {
          done: 'circle-check',
          reused: j.resume_from ? 'git-branch' : 'circle-check',
          running: 'loader-circle',
          paused: 'circle-pause',
          failed: 'circle-alert',
          cancelled: 'x',
          queued: 'clock-3',
        }[state];
        if (icon) mark.append(pictogram(icon));
        else mark.textContent = String(i + 1).padStart(2, '0');
        item.append(art, text, mark);
        if (state === 'running') item.append(create('span', 'subProgress'));
        item.title =
          (!detail && !['print', 'audit'].includes(s) && has(j, output[s]) ? '预览' : '查看步骤') +
          ' · ' +
          stageName(j, s);
        item.onclick = () => {
          if (detail) {
            following = false;
            selected = s;
            showDetail(true);
          } else if (!['print', 'audit'].includes(s) && has(job, output[s])) preview(output[s]);
          else open(s);
        };
        host.append(item);
      });
      if (hadFocus)
        Array.from(host.querySelectorAll('button'))
          .find((b) => b.dataset.stage === hadFocus)
          ?.focus({ preventScroll: true });
    }
    for (const btn of host.querySelectorAll('button')) {
      const s = btn.dataset.stage;
      const stepBar = btn.querySelector('.subProgress');
      if (stepBar) stepBar.style.width = (j.progress.stage_percent || 0) + '%';
      const time = timing(j, s);
      btn.querySelector('.nodeTime').textContent = time;
      btn.setAttribute('aria-label', stageName(j, s) + '，' + time);
      btn.setAttribute('aria-pressed', String(detail ? selected === s : isActive(s)));
    }
  }
  function isActive(s) {
    return (
      output[s] === active ||
      (s === 'views' && ['right.png', 'top.png'].includes(active)) ||
      (s === 'blender' && ['preview.png', 'basecolor.png'].includes(active))
    );
  }
  function highlight(name) {
    active = name;
    for (const btn of $('#flowNodes').querySelectorAll('button'))
      btn.setAttribute('aria-pressed', String(isActive(btn.dataset.stage)));
    $('#stillTools').hidden = !(name === 'cutout.png' && has(job, 'source.png') && !busy(job));
    $('#editCutout').hidden = !(
      name === 'cutout.png' &&
      job?.mask_ready &&
      !busy(job) &&
      job.status !== 'review'
    );
  }
  function statusText(j) {
    if (j.stopping) return '正在停止任务…';
    if (j.status === 'queued')
      return j.ahead ? '前面还有 ' + j.ahead + ' 个任务' : '已进入队列，等待启动';
    if (j.status === 'cancelled') return j.notice || '本次任务已取消。';
    if (j.status === 'review') return '检查抠图后继续建模';
    if (j.status === 'failed')
      return (retrievalName(j, j.stage) || labels[j.stage] || '任务') + '失败 · ' + j.error;
    if (j.status === 'running')
      return (
        j.activity?.label ||
        (j.stage === 'generate' ? j.colab_phase : j.stage === 'reconstruct' ? j.mesh_phase : '') ||
        labels[j.stage] ||
        '启动工作流'
      );
    return states[j.status];
  }
  function render(j, name) {
    if (job?.id !== j.id && dialog.open) {
      dialog.close();
    }
    job = j;
    active = name;
    const progress = j.progress,
      state = j.status,
      isActiveJob = busy(j);
    $('#flow').dataset.state = state;
    $('#flowState').textContent = states[state];
    $('#stepCount').textContent = progress.completed + ' / ' + progress.total;
    $('#stepCount').title = '本次已完成的步骤数';
    $('#percent').textContent = progress.percent + '%';
    setMeter('#flowMeter', j);
    nodes($('#flowNodes'), j, false);
    highlight(name);
    $('#progress').hidden = ['done', 'ready'].includes(state);
    const text = statusText(j);
    if ($('#activityText').textContent !== text) $('#activityText').textContent = text;
    $('#activityUnits').textContent = isActiveJob && !j.stopping ? counter(j.activity) : '';
    $('#elapsed').textContent = isActiveJob
      ? (state === 'queued' ? '已等待 ' : '已用 ') + elapsed(j.started || j.created) + ' 秒'
      : '';
    $('#stopJob').hidden = !isActiveJob || !j.can_cancel;
    $('#stopJob').disabled = !!j.stopping;
    const cloud =
      (j.stage === 'generate' && j.options.provider === 'colab') ||
      (j.stage === 'reconstruct' && j.options.reconstruction === 'colab');
    $('#stopJob span').textContent = cloud ? '停止等待' : '取消任务';
    $('#stopJob').title = cloud
      ? '只停止本地等待，远程计算可能仍会继续。'
      : '取消本次任务，保留已完成的文件';
    $('#reviewEdit').hidden = state !== 'review' || !j.mask_ready;
    $('#takeNext').hidden = !['failed', 'cancelled', 'review'].includes(state);
    $('#takeNext span').textContent = j.can_retrieve
      ? '取回结果'
      : state === 'review'
        ? '继续建模'
        : j.files.length
          ? '从此继续'
          : '调整重试';
    $('#viewLog').hidden = state !== 'failed';
    if (state === 'failed') $('#viewLog').href = fileURL(j, 'run.log');
    const empty = !j.files.some((f) =>
      [
        'raw.ply',
        'model.glb',
        'original.glb',
        'repaired.glb',
        'source.png',
        'cutout.png',
        'preview.png',
      ].includes(f),
    );
    $('#stageWait').hidden = !empty || !valid(j);
    $('#stageWait').classList.toggle('processing', isActiveJob);
    $('#waitTitle').textContent =
      state === 'running' ? retrievalName(j, j.stage) || labels[j.stage] || '启动工作流' : states[state];
    if (dialog.open) showDetail(false);
  }
  function draft(kind, mode, review) {
    const stages = [
      kind === 'upload' ? 'source' : 'generate',
      'cutout',
      ...(mode === 'tripo' ? ['reconstruct'] : []),
      'blender',
    ];
    render(
      {
        id: 'draft',
        status: 'ready',
        options: { mode, review, provider: kind === 'colab' ? 'colab' : 'local' },
        files: [],
        stages,
        progress: { completed: 0, total: stages.length, percent: 0 },
      },
      '',
    );
  }
  function chooseStage(j) {
    if (j.can_retrieve) return j.stage;
    if (j.hull && ['failed', 'cancelled'].includes(j.status)) return j.stage || 'views';
    if (j.status === 'review') return 'cutout';
    if (j.finish && j.status !== 'done') return j.stage || j.stages[0];
    if (['failed', 'cancelled'].includes(j.status)) {
      if (has(j, 'raw.ply')) return j.options.mode === 'mesh' ? 'mesh' : 'reconstruct';
      if (has(j, 'cutout.png')) return 'cutout';
      if (has(j, 'source.png')) return route(j)[0];
    }
    if (busy(j)) return j.stage || j.stages[0];
    return route(j).find(isActive) || j.stage || j.stages[0];
  }
  function open(stage) {
    following = !stage && busy(job);
    selected = stage || chooseStage(job);
    warning('#flowError');
    $('#branchMode').value = job.options.mode === 'quick' ? 'quick' : 'tripo';
    $('#branchCompute').value = 'local';
    $('#branchRes').value = job.options.resolution || 128;
    showDetail(true);
    if (!dialog.open) dialog.showModal();
  }
  function updateBranch() {
    const quick = $('#branchMode').value === 'quick';
    $('#branchCompute').parentElement.hidden = $('#branchRes').parentElement.hidden = quick;
    if (quick) $('#branchCompute').value = 'local';
    const cloud = $('#branchCompute').value === 'colab';
    $('#uploadNotice').hidden = !cloud;
    const go = $('#continueFlow');
    if (go)
      go.textContent = quick
        ? '生成快速轮廓'
        : cloud
          ? '上传抠图并重建'
          : job.status === 'review'
            ? '确认并继续建模'
            : '用此抠图重建';
  }
  $('#branchMode').onchange = $('#branchCompute').onchange = updateBranch;
  function resume(key, values, mask) {
    const form = new FormData();
    for (const [k, v] of Object.entries(values)) form.set(k, String(v));
    if (mask) form.set('mask', mask, 'mask.png');
    // Carry the unconfirmed finishing defaults through the mask review dialog.
    if (job.id === key && job.status === 'review' && job.canvas?.handoff)
      form.set('canvas', JSON.stringify({ ...job.canvas, positions: {} }));
    return createVersion(key, 'continue', form);
  }
  async function createVersion(key, kind, data) {
    if (posting) return;
    posting = true;
    try {
      const child = await request(endpoint(key, kind), data);
      if (dialog.open) dialog.close();
      select(child);
      if (innerWidth <= 800) $('article').scrollIntoView({ block: 'start' });
      return child;
    } finally {
      posting = false;
    }
  }
  function branch() {
    if ($('#branchMode').value === 'quick') return resume(job.id, { start: 'blender', mode: 'quick' });
    return resume(job.id, {
      start: 'reconstruct',
      mode: 'tripo',
      resolution: $('#branchRes').value,
      reconstruction: $('#branchCompute').value,
    });
  }
  function action(id, title, handler, primary = false) {
    const button = create('button', primary ? 'dark' : 'border', title);
    button.id = id;
    button.onclick = async () => {
      if (posting) return;
      warning('#flowError');
      button.disabled = true;
      try {
        await handler();
      } catch (e) {
        warning('#flowError', e.message);
      } finally {
        button.disabled = false;
      }
    };
    $('#detailActions').append(button);
  }
  function localMask() {
    const choice = picked();
    return resume(job.id, {
      ...(choice ? { candidate: choice.index } : {}),
      start: 'cutout',
      review: 1,
      mode: job.options.mode === 'quick' ? 'quick' : 'tripo',
    });
  }
  function edit() {
    return editor.open(job);
  }
  function showActions(j, s) {
    $('#detailActions').replaceChildren();
    $('#branchSettings').hidden = true;
    const foot = $('#flowFoot');
    foot.textContent = '每次继续都会新建任务，原有版本和文件会保留。';
    if (!valid(j)) {
      foot.textContent = '填写提示词或选择图片后开始。可在「建模方式」旁开启抠图检查。';
      return;
    }
    if (busy(j)) {
      foot.textContent = '总进度按本次步骤等权计算。无精确计数时，进度条停留在最近一次已知进度。';
      if (j.can_cancel)
        action('stopFromDialog', j.stopping ? '正在停止…' : $('#stopJob span').textContent, stop);
      return;
    }
    const show = has(j, output[s]);
    const retrieve = j.can_retrieve && j.stage === s;
    if (retrieve) {
      const { kind, index } = j.can_retrieve;
      const target = index ? '第 ' + index + ' 张图' : '参考图';
      const label = kind === 'mesh' ? '取回网格并导出' : '取回' + target;
      foot.textContent =
        kind === 'mesh'
          ? '仅查询原任务并下载网格，随后用本机 Blender 导出新版本。不会再次上传抠图或提交重建。'
          : '仅取回已提交的' + target + '并另存为新版本。不会重新生图、追加候选或自动建模。';
      action('retrieveResult', label, () => createVersion(j.id, 'retrieve', {}), true);
    }
    if (show && !['print', 'audit'].includes(s))
      action('previewStep', '预览这一步', () => {
        dialog.close();
        preview(output[s]);
      });
    if (j.finish) {
      const r = j.result;
      foot.textContent = [
        r?.floating ? r.floating + ' 个部件悬空，请检查支撑。' : '',
        r?.base && !r.base.patches ? '底部没有平面，可在修整时预览切平效果。' : '',
        r?.fits === false ? '尺寸超出填写的可用空间。' : '',
        s === 'print'
          ? r?.audit
            ? '几何筛查不能替代实际切片检查。'
            : '未检测薄壁、自交或实际切片效果。'
          : '每次修整保留原版本和文件。',
      ].join('');
      if (j.parent)
        action(
          'retryFinish',
          '调整修整参数',
          async () => {
            const original = await request('/api/jobs/' + j.parent);
            dialog.close();
            await finish.open(original, j.finish);
          },
          !has(j, 'model.3mf'),
        );
      if (s === 'audit' && has(j, 'model.glb'))
        action(
          'locateReport',
          '定位成品问题',
          async () => {
            dialog.close();
            await finish.open(j, null, true);
          },
          true,
        );
      else if (has(j, 'model.3mf'))
        action(
          'printFromFlow',
          '导入 Bambu Studio',
          () => {
            dialog.close();
            handoff(j);
          },
          true,
        );
      return;
    }
    if (j.hull) {
      action(
        'adjustHull',
        '套用三视图',
        () => {
          dialog.close();
          hull.open(j);
        },
        !has(j, 'raw.ply'),
      );
      if (['views', 'hull'].includes(s)) foot.textContent = '可旋转或替换任一面的抠图，再生成独立版本。';
    }
    if (s === 'cutout' && show) {
      $('#branchSettings').hidden = false;
      if (j.mask_ready) action('editFromFlow', '编辑蒙版', edit);
      else if (has(j, 'source.png')) action('prepareMask', '重新抠图并检查', localMask);
      action('continueFlow', '继续建模', branch, true);
      updateBranch();
    } else if ((s === 'generate' || s === 'source' || s === 'cutout') && has(j, 'source.png')) {
      action(
        'prepareMask',
        j.candidates
          ? '检查第 ' + picked()?.index + ' 张抠图'
          : has(j, 'cutout.png')
            ? '重新抠图并检查'
            : '提取主体并检查',
        localMask,
        !retrieve,
      );
    } else if (['mesh', 'blender', 'reconstruct', 'hull'].includes(s)) {
      if (s === 'blender' && has(j, 'model.glb'))
        action('finishFromFlow', '修整与打印', () => {
          dialog.close();
          finish.open(j);
        });
      if (has(j, 'cutout.png'))
        action('goCutout', '从抠图重新建模', () => {
          selected = 'cutout';
          showDetail(true);
        });
      if (has(j, 'raw.ply') || (j.options.mode === 'quick' && has(j, 'cutout.png')))
        action('exportAgain', '仅重做 Blender', () => resume(j.id, { start: 'blender' }), true);
    }
    if (!$('#detailActions').children.length) {
      if (j.status === 'failed' || j.status === 'cancelled')
        action(
          'adjustFlow',
          '调整参数重试',
          () => {
            dialog.close();
            adjust();
          },
          true,
        );
      else foot.textContent = '完成前面的步骤后，即可继续。';
    }
    if (j.reused?.length) foot.textContent += ' 复用节点不计入本次进度。';
    if (s === 'cutout' && show && !j.mask_ready)
      foot.textContent = '此记录没有与原图对齐的蒙版。可直接建模，或重新抠图后再编辑。';
  }
  function quality(j, s) {
    const q = j.stats?.quality;
    $('#quality').hidden = !(s === 'blender' && q);
    if ($('#quality').hidden) return;
    facts($('#qualityStats'), [
      ['连通部件', fmt(q.components)],
      ['非流形边', fmt(q.non_manifold_edges)],
      ['边界边', fmt(q.boundary_edges)],
      ['法线方向异常边', fmt(q.inconsistent_edges)],
      ['退化面', fmt(q.degenerate_faces)],
      ['UV / 顶点色', (q.uv ? '有' : '无') + ' / ' + (q.vertex_colors ? '有' : '无')],
    ]);
    const hints = [];
    if (q.components > 1) hints.push('含多个独立部件，请检查是否有漂浮碎片。');
    if (q.non_manifold_edges || q.degenerate_faces || q.inconsistent_edges)
      hints.push('有几何异常，请打开「修整与打印」查看网格修复建议。');
    $('#qualityHint').textContent = hints.join('') || '未发现上述拓扑异常。';
  }
  function stageFacts(j, s) {
    const o = j.options,
      stats = j.stats || {},
      mesh = j.mesh || {};
    if (!valid(j)) return [];
    if (j.finish) {
      const r = j.result,
        source = j.input_report,
        settings = j.finish;
      if (s === 'repair') {
        const proof = j.repair || source?.repair;
        if (!proof)
          return [
            ['已选开口', settings.repair?.fill.length],
            ['最大跨度', settings.repair?.max_mm + ' mm'],
          ];
        const { before, after, actions: a } = proof;
        return [
          ['开放边', fmt(before.boundary_edges) + ' → ' + fmt(after.boundary_edges)],
          ['三角面', fmt(before.triangles) + ' → ' + fmt(after.triangles)],
          ['合并顶点', fmt(a.merged_vertices)],
          ['清除重复 / 退化面', fmt(a.removed_duplicates) + ' / ' + fmt(a.removed_degenerate)],
          ['校正朝向', fmt(a.reoriented_faces) + ' 面'],
          ['补洞', fmt(a.filled_loops) + ' 处 · 新增 ' + fmt(a.added_faces) + ' 面'],
          ['修复后闭合', after.closed ? '是' : '否'],
        ];
      }
      if (s === 'inspect')
        return [
          ['原版三角面', fmt(source?.triangles)],
          ['切平深度', settings.base_mm ? settings.base_mm + ' mm（裁前）' : null],
          ['保留部件', settings.keep.length + ' / ' + fmt(source?.parts)],
          [
            '原网格闭合',
            source ? ((source.repair?.before.closed ?? source.closed) ? '是' : '否') : '待检查',
          ],
          [
            '尺寸基准',
            { max: '最长边', x: '宽度 X', y: '深度 Y', z: '高度 Z' }[settings.axis] +
              ' ' +
              settings.mm +
              ' mm',
          ],
        ];
      const measured = r?.dimensions_mm.map((v) => v.toFixed(2)).join(' × ');
      const common = [
        ['实测尺寸', measured ? measured + ' mm' : '待测量'],
        ['平面底部', r?.base ? r.base.area_mm2.toFixed(2) + ' mm² · ' + r.base.patches + ' 块' : null],
        ['三角面', fmt(r?.triangles)],
      ];
      if (s === 'audit')
        return [
          ['薄处阈值', settings.wall + ' mm'],
          ['疑似相交', r?.audit ? r.audit.intersection_pairs + ' 对' : '待检查'],
          [
            '疑似薄处',
            r?.audit ? (r.audit.sampled_faces ? fmt(r.audit.thin_faces) + ' 面' : '未采样') : '待检查',
          ],
          ['最小命中距离', r?.audit?.min_sample_mm != null ? r.audit.min_sample_mm + ' mm' : null],
          ['采样面数', fmt(r?.audit?.sampled_faces)],
        ];
      if (s === 'print')
        return [
          ...common,
          [
            '修复复核',
            r?.print_review
              ? [
                  ...r.print_review.blockers,
                  ...r.print_review.warnings,
                  ...r.print_review.unchecked,
                ].join('，') || '所测项目未命中异常'
              : null,
          ],
          ['几何体积', r?.volume_cm3 != null ? r.volume_cm3.toFixed(2) + ' cm³' : null],
          ['悬空部件', fmt(r?.floating)],
          ['悬垂面积占比', r?.overhang ? r.overhang.percent.toFixed(2) + '%' : null],
          ['空间校验', r?.fits == null ? '未指定' : r.fits ? '尺寸范围内' : '超出范围'],
        ];
      return [
        ...common,
        ['方向', { upright: '直立', back: '背放', side: '侧放', invert: '倒置' }[settings.pose]],
        ['整体面数保留', r ? r.ratio + '%' : null],
        ['基础色贴图', r?.bake ? r.bake.resolution + ' × ' + r.bake.resolution : null],
        ['UV 岛', r?.bake ? fmt(r.bake.islands) : null],
      ];
    }
    if (s === 'views' && j.hull)
      return ['正面相容', '右侧相容', '俯视相容'].map((name, i) => [
        name,
        (100 * j.hull.coverage[i]).toFixed(1) + '%',
      ]);
    if (s === 'hull' && j.hull)
      return [
        ['采样网格', j.hull.grid.join(' × ')],
        ['顶点', mesh.vertices && fmt(mesh.vertices)],
        ['三角面', mesh.faces && fmt(mesh.faces)],
      ];
    if (s === 'generate')
      return [
        ['生图设备', sourceName(j)],
        ['采样步数', o.steps],
        [j.candidates ? '起始种子' : '随机种子', o.seed],
        ['候选图', j.candidates ? j.files.length + ' / ' + j.candidates.length + ' 张' : null],
        [
          '已选',
          j.candidates && picked() ? '第 ' + picked().index + ' 张 · 种子 ' + picked().seed : null,
        ],
      ];
    if (s === 'source')
      return [
        ['来源', j.parent ? '已有任务' : '本地图片'],
        ['输入文件', 'source.png'],
        ['所选候选图', j.choice ? '第 ' + j.choice.index + ' 张 · 种子 ' + j.choice.seed : null],
      ];
    if (s === 'cutout')
      return [
        ['蒙版来源', { manual: '手绘调整', alpha: '原始透明度', import: '导入抠图' }[j.mask] || j.mask],
        ['主体占比', j.mask === 'import' ? null : (j.fill || 85) + '%'],
        ['输出格式', '透明 PNG'],
      ];
    if (s === 'reconstruct' || s === 'mesh')
      return [
        [
          '网格来源',
          s === 'mesh'
            ? '已导入'
            : reused(j, s)
              ? '复用网格'
              : o.reconstruction === 'colab'
                ? 'Colab GPU'
                : '本机 CPU',
        ],
        ['分辨率', o.resolution ? o.resolution + '³' : null],
        ['顶点', mesh.vertices && fmt(mesh.vertices)],
        ['三角面', mesh.faces && fmt(mesh.faces)],
      ];
    return [
      ['顶点', stats.vertices && fmt(stats.vertices)],
      ['三角面', stats.triangles && fmt(stats.triangles)],
      ['尺寸', stats.dimensions?.map((v) => v.toFixed(2)).join(' × ')],
    ];
  }
  function showDetail(reset) {
    const j = job;
    if (following) selected = chooseStage(j);
    const s = selected;
    const signature = [j.id, s, j.status, j.stopping, ...j.files].join('|');
    $('#flowTask').textContent = valid(j) ? j.annotation?.name || j.title : '新建任务';
    $('#detailStatus').textContent = states[j.status] + ' · ' + j.progress.percent + '%';
    $('#parentJob').hidden = !j.parent;
    setMeter('#detailMeter', j);
    nodes($('#detailNodes'), j, true);
    $('#detailTime').textContent = timing(j, s);
    let description = descriptions[s];
    if (retrievalName(j, s))
      description =
        s === 'generate'
          ? '此版本来自已提交的 Colab 生图任务。取回后可以从抠图继续建模。'
          : '此网格取自原 Colab 任务，已核对任务输入和文件摘要。';
    if (s === 'generate' && j.candidates)
      description = '每张图使用独立种子，选中一张后可检查抠图或继续建模。';
    if (s === 'blender' && j.options.mode === 'quick')
      description = '在 Blender 中沿抠图轮廓挤出厚度，生成带正面贴图的模型。';
    if (s === 'blender' && j.finish)
      description = '在 Blender 中保留选定部件、调整方向和尺寸，导出新版本并复核网格。';
    if (s === 'blender' && j.result?.bake)
      description =
        '工程已内嵌基础色贴图并保留顶点色。贴图版 GLB 在 UV 接缝处拆点，打印文件使用原网格。' +
        (j.result.bake.large_color_errors ? ' 部分区域色差较大，请在三维视图切换贴图复核。' : '');
    if (playing(j, s)) description = [statusText(j), counter(j.activity)].filter(Boolean).join(' · ');
    if ((j.status === 'failed' || j.status === 'cancelled') && j.stage === s)
      description = statusText(j);
    if (s === 'blender' && j.status === 'done' && !j.stats?.quality)
      description += ' 此版本尚无网格检查数据。';
    $('#detailInfo').textContent = description;
    if (!reset && dialog.dataset.view === signature) return;
    dialog.dataset.view = signature;
    warning('#flowError');
    $('#detailStage').textContent = retrievalName(j, s) || labels[s] || titles[s];
    const picture = $('#detailPreview');
    picture.replaceChildren();
    picture.className = '';
    picture.disabled = ['print', 'audit'].includes(s) || !has(j, output[s]);
    showImage(j, s, picture);
    picture.onclick = () => {
      dialog.close();
      preview(output[s]);
    };
    facts($('#detailFacts'), stageFacts(j, s));
    const files =
      s === 'views'
        ? ['source.png', 'right.png', 'top.png']
        : s === 'generate' && j.candidates
          ? j.candidates.map((c) => c.file)
          : s === 'print'
            ? ['model.3mf', 'model.stl', 'mesh-report.json']
            : s === 'repair'
              ? ['repaired.glb', 'repair-report.json']
              : s === 'inspect'
                ? ['original.glb', 'recipe.json']
                : s === 'blender'
                  ? [
                      'model.blend',
                      'model.glb',
                      'textured.glb',
                      'basecolor.png',
                      'preview.png',
                      'mesh-report.json',
                    ]
                  : s === 'cutout'
                    ? ['cutout.png', 'mask.png']
                    : [output[s]];
    $('#detailFiles').replaceChildren(
      ...files
        .filter((f) => has(j, f) || (f === 'mask.png' && j.mask_ready))
        .map((f) => {
          const link = makeLink(j, f);
          if (s !== 'views') link.textContent = f;
          link.prepend(pictogram('download'));
          return link;
        }),
    );
    quality(j, s);
    showActions(j, s);
  }
  async function stop() {
    const key = job.id;
    $('#stopJob').disabled = true;
    try {
      const next = await request(endpoint(key, 'cancel'), new FormData());
      if (job.id === key && busy(job)) refresh(next);
    } catch (e) {
      $('#stopJob').disabled = false;
      if (dialog.open) warning('#flowError', e.message);
      else toast(e.message);
    }
  }
  $('#parentJob').onclick = async () => {
    try {
      const original = await request('/api/jobs/' + job.parent);
      dialog.close();
      select(original);
    } catch (e) {
      warning('#flowError', e.message);
    }
  };
  $('#editCutout').onclick = $('#reviewEdit').onclick = edit;
  $('#flowDetails').onclick = () => open();
  $('#stopJob').onclick = stop;
  $('#takeNext').onclick = () => open();
  $('#foldFlow').onclick = () => {
    const hidden = ($('#flowNodes').hidden = !$('#flowNodes').hidden);
    $('#foldFlow').setAttribute('aria-expanded', String(!hidden));
    const label = hidden ? '展开工作流' : '折叠工作流';
    $('#foldFlow').title = label;
    $('#foldFlow').setAttribute('aria-label', label);
  };
  return { render, draft, highlight, open, stop };
}

// Shared by the compact task strip and the editable canvas.
export const stageInfo = {
  titles,
  icons,
  output,
  descriptions,
  states,
  route,
  nodeState,
  stageName,
  timing,
  counter,
};
