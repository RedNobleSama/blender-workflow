import { stageInfo } from './flow.js?v=16';
import { element, icon } from './graph-board.js?v=16';
import { defaults, isReuse } from './graph-model.mjs?v=16';
const $ = (q) => document.querySelector(q);
const { titles, icons, output, descriptions, nodeState, timing, stageName } = stageInfo;
const tone = {
  generate: 'purple',
  source: 'purple',
  views: 'purple',
  mesh: 'purple',
  cutout: 'cyan',
  hull: 'blue',
  reconstruct: 'blue',
  blender: 'orange',
  refine: 'mint',
  inspect: 'cyan',
  repair: 'mint',
  audit: 'blue',
  print: 'mint',
};
const labels = {
  queued: '排队中',
  running: '运行中',
  reused: '已复用',
  paused: '待确认',
  done: '已完成',
  pending: '待执行',
  failed: '失败',
  cancelled: '已取消',
  draft: '已配置',
  manual: '手动确认',
};
const format = (n) => n?.toLocaleString('zh-CN') || '—';
export function nameOf(key) {
  return key === 'refine' ? '修整与打印' : titles[key];
}
export function summary(p, k, job, binding) {
  const remote = p.provider === 'colab',
    compute = p.reconstruction === 'colab';
  const actual = job?.result;
  const source = binding?.job;
  const chosen = binding?.choice;
  const sourceTitle = source?.annotation?.name || source?.title || binding?.file?.name;
  const total = job?.stats?.triangles;
  const level = p.resolution || 128;
  switch (k) {
    case 'generate':
      return [
        remote ? 'Colab · ' + (p.engine === 'sd15' ? 'SD 1.5' : 'SDXL') : '本机 · Stable Diffusion',
        (p.candidates || 1) +
          ' 张 · ' +
          (p.steps || '—') +
          ' 步 · ' +
          (p.seed === '' || p.seed == null ? '随机种子' : '种子 ' + p.seed),
        'PNG',
      ];
    case 'source':
      return [
        chosen ? '候选图 ' + chosen.index : sourceTitle || job?.title || '等待选择图片',
        source || job ? '本机参考图' : 'PNG / JPG / WebP',
        'PNG',
      ];
    case 'views':
      return ['正面 · 右侧 · 俯视', job?.hull ? '已核对三面比例' : '运行前核对三个方向', '3 × PNG'];
    case 'hull':
      return ['本机 · ' + level + ' 格', job?.hull?.grid.join(' × ') || '三面轮廓求交', 'PLY'];
    case 'mesh':
      return [
        sourceTitle || job?.title || '导入彩色网格',
        job?.mesh ? format(job.mesh.vertices) + ' 顶点' : 'PLY / Forma ZIP',
        'PLY',
      ];
    case 'cutout':
      return [
        {
          alpha: '保留原图透明度',
          manual: '手绘蒙版',
          import: '导入蒙版',
          'IS-Net': 'IS-Net 抠图',
        }[job?.mask] || (p.input === 'matte' ? '复用透明抠图' : '提取前景主体'),
        (p.review ? '抠图后暂停' : '主体居中') + ' · ' + (job?.fill ?? p.fill ?? 85) + '%',
        'RGBA',
      ];
    case 'reconstruct':
      return [
        compute ? 'Colab · TripoSR' : '本机 · TripoSR',
        level + '³' + (job?.mesh?.faces ? ' · ' + format(job.mesh.faces) + ' 面' : ' · 顶点色'),
        'PLY',
      ];
    case 'blender':
      return [
        p.mode === 'quick' ? '快速轮廓 · 正面贴图' : job?.finish ? '修整并导出工程' : '建模与渲染',
        total ? format(total) + ' 个三角面' : '工程 · 模型 · 预览图',
        'GLB',
      ];
    case 'refine':
      return [
        p.mm + ' mm · ' + ({ max: '最长边', x: 'X 轴', y: 'Y 轴', z: 'Z 轴' }[p.axis] || '最长边'),
        p.package ? '准备 3MF 与 STL' : '仅另存模型',
        '手动',
      ];
    case 'inspect':
      return ['网格体检', format(job?.input_report?.selected_triangles) + ' 面', 'GLB'];
    case 'repair':
      return [
        '网格清理和补洞',
        job?.repair
          ? '开放边 ' + job.repair.before.boundary_edges + ' → ' + job.repair.after.boundary_edges
          : '已确认修复方案',
        'GLB',
      ];
    case 'audit':
      return [
        '自交和薄处',
        actual?.audit
          ? actual.audit.intersection_pairs + ' 对相交 · ' + actual.audit.thin_faces + ' 处薄面'
          : job?.finish?.wall + ' mm 阈值',
        'JSON',
      ];
    case 'print':
      return [
        '3MF 与 STL',
        actual?.dimensions_mm?.map((x) => +x.toFixed(2)).join(' × ') + ' mm',
        '毫米',
      ];
    default:
      return [nameOf(k), '', ''];
  }
}
export function node(k, p, job, binding, thumb) {
  const manual = k === 'refine';
  const state = manual ? 'manual' : job ? nodeState(job, k) : isReuse(p, k) ? 'reused' : 'draft';
  const [primary, secondary, tag] = summary(p, k, job, binding);
  const running = state === 'running';
  const status =
    running && job.activity?.label
      ? job.activity.label
      : state === 'reused' && job && !job.resume_from
        ? '已导入'
        : state === 'draft' &&
            (((k === 'source' || k === 'mesh') && !binding?.file) ||
              (k === 'generate' && !p.prompt?.trim()) ||
              (k === 'views' && !binding?.job))
          ? '待输入'
          : labels[state];
  return {
    key: k,
    name: job && !manual ? stageName(job, k) : nameOf(k),
    icon: manual ? 'pencil-ruler' : icons[k],
    tone: tone[k] || 'blue',
    primary,
    secondary,
    thumb,
    tag:
      job &&
      !manual &&
      !['pending', 'reused', 'paused', 'failed', 'cancelled', 'queued'].includes(state) &&
      !running
        ? timing(job, k)
        : running && !job.progress.indeterminate
          ? job.progress.stage_percent + '%'
          : tag,
    state,
    stateLabel: status,
    percent: running
      ? job.progress.stage_percent
      : state === 'done' || state === 'reused'
        ? 100
        : 0,
    waiting: running && job.progress.indeterminate,
  };
}
export function branch(job, input, choice = null) {
  const o = job.options;
  const text = input === 'text',
    original = o.mode === 'quick' ? 'quick' : 'tripo';
  const mode =
    input === 'views'
      ? 'hull'
      : input === 'raw'
        ? 'mesh'
        : text && o.mode === 'image'
          ? 'image'
          : original;
  const d = {
    ...defaults,
    mode,
    input,
    fill: job.fill || 85,
    resolution: o.resolution || 128,
    review: ['text', 'reference'].includes(input) && !!o.review && mode !== 'image',
  };
  if (text)
    Object.assign(d, {
      prompt: o.prompt || '',
      negative: o.negative || '',
      style: o.style ?? true,
      provider: o.provider || 'local',
      engine: o.engine || 'sdxl',
      steps: o.steps || 6,
      seed: String(o.seed ?? ''),
      cfg: o.cfg ?? 7,
      candidates: o.candidates || 1,
    });
  if (mode === 'tripo' && !d.review) d.reconstruction = o.reconstruction || 'local';
  if (job.canvas?.handoff && mode !== 'image')
    Object.assign(d, job.canvas.handoff, { handoff: true });
  return {
    config: d,
    binding: text ? {} : { job, choice },
    name: job.canvas?.name || '从已有结果继续',
    positions: {},
  };
}
export function createDetails({
  fileURL,
  makeLink,
  close,
  flow,
  finish,
  pick,
  reroute,
  openFinish,
  view,
}) {
  let previous = '';
  function paint(job, step, force = false) {
    const manual = step === 'refine',
      title = job.annotation?.name || job.canvas?.name || job.title;
    const active = ['queued', 'running'].includes(job.status);
    const picture =
      step === 'blender' || manual || step === 'print' || step === 'audit'
        ? 'preview.png'
        : step === 'generate'
          ? pick()?.file || 'source.png'
          : output[step];
    const choice = job.candidates ? pick() : null;
    const load = (key) => job.files.includes(key);
    const state = manual ? 'manual' : nodeState(job, step);
    const activity = job.activity;
    $('#graphProgress').hidden = state !== 'running';
    $('#graphActivity').textContent = activity?.label || '';
    $('#graphUnits').textContent = stageInfo.counter(activity);
    const stamp = [job.id, job.status, job.stage, step, choice?.index, ...job.files].join('/');
    if (previous === stamp && !force) return;
    previous = stamp;
    const image = load(picture) && picture.endsWith('.png');
    $('#graphThumb').hidden = !image;
    if (image) $('#graphThumb img').src = fileURL(job, picture);
    $('#graphDescription').textContent = manual
      ? '使用画布预设打开模型，确认部件、修复和实物尺寸后创建独立版本。'
      : job.status === 'failed' && job.stage === step
        ? job.error
        : descriptions[step] || '';
    const facts = $('#graphInfo');
    facts.replaceChildren();
    const rows = [
      ['来源', title],
      ['节点状态', manual ? (load('model.glb') ? '可确认' : '等待建模') : timing(job, step)],
    ];
    const o = job.options;
    if (step === 'generate')
      rows.push(['种子', choice?.seed ?? o.seed], ['采样步数', o.steps], ['提示词', o.prompt]);
    if (step === 'cutout')
      rows.push(
        ['主体占比', (job.fill ?? 85) + '%'],
        ['蒙版', job.mask_ready ? '可编辑' : '未生成'],
      );
    if (step === 'reconstruct') rows.push(['分辨率', o.resolution ? o.resolution + '³' : null]);
    if (step === 'repair' && job.repair)
      rows.push(
        ['开放边', job.repair.before.boundary_edges + ' → ' + job.repair.after.boundary_edges],
        ['已补边界', job.repair.actions.filled_loops + ' 处'],
      );
    if (['blender', 'inspect', 'audit', 'print'].includes(step) && job.result)
      rows.push(
        ['成品尺寸', job.result.dimensions_mm.map((v) => +v.toFixed(3)).join(' × ') + ' mm'],
        ['闭合', job.result.closed ? '是' : '否'],
      );
    if (step === 'audit' && job.result?.audit)
      rows.push(
        ['疑似自交', job.result.audit.intersection_pairs + ' 对'],
        ['疑似薄处', job.result.audit.thin_faces + ' 面'],
      );
    if (manual)
      rows.push(
        ['目标', job.canvas.handoff.mm + ' mm'],
        ['输出', job.canvas.handoff.package ? '模型和打印文件' : '模型'],
      );
    for (const [key, value] of rows) {
      if (value == null || value === '') continue;
      facts.append(element('dt', '', key), element('dd', '', String(value)));
    }
    const files = {
      generate: job.candidates?.map((c) => c.file),
      views: ['source.png', 'right.png', 'top.png'],
      blender: ['model.blend', 'model.glb', 'preview.png', 'textured.glb'],
      repair: ['repaired.glb', 'repair-report.json'],
      print: ['model.3mf', 'model.stl', 'mesh-report.json'],
    }[step] || [output[step]];
    $('#graphFiles').replaceChildren(
      ...files.filter(load).map((f) => {
        const link = makeLink(job, f);
        link.textContent = f;
        link.prepend(icon('download'));
        return link;
      }),
    );
    $('#graphDetail').hidden = manual;
    $('#graphDetail').onclick = () => {
      close();
      flow.open(step);
    };
    const replay = $('#graphReplay'),
      next = $('#graphNext');
    replay.hidden = next.hidden = true;
    if (active) return;
    const action = (btn, label, fn) => {
      btn.hidden = false;
      btn.querySelector('span').textContent = label;
      btn.onclick = fn;
    };
    if (job.finish && job.parent) action(replay, '从原版重新修整', () => openFinish(job));
    else if ((step === 'views' || step === 'hull') && job.hull)
      action(replay, '调整三视图重建', () => reroute(branch(job, 'views'), step));
    else if (step === 'generate' && o.prompt)
      action(replay, '调整参数重新生图', () => reroute(branch(job, 'text'), 'generate'));
    else if ((step === 'source' || step === 'cutout') && load('source.png'))
      action(replay, '从参考图重新抠图', () => reroute(branch(job, 'reference', choice), 'cutout'));
    else if (step === 'reconstruct' && load('cutout.png'))
      action(replay, '从抠图重新建模', () => reroute(branch(job, 'matte'), 'reconstruct'));
    else if (
      (step === 'blender' || step === 'mesh') &&
      (load('raw.ply') || (o.mode === 'quick' && load('cutout.png')))
    )
      action(replay, '仅重跑 Blender', () =>
        reroute(branch(job, o.mode === 'quick' ? 'matte' : 'raw'), 'blender'),
      );
    if (step === 'cutout' && load('cutout.png'))
      action(next, '用此抠图继续建模', () =>
        reroute(branch(job, 'matte'), o.mode === 'quick' ? 'blender' : 'reconstruct'),
      );
    if (step === 'generate' && load('source.png')) {
      if (job.candidates && !choice) action(next, '返回工作台选图', () => view('source.png'));
      else
        action(next, choice ? '用选图 ' + choice.index + ' 建模' : '用此图建模', () =>
          reroute(branch(job, 'reference', choice), 'cutout'),
        );
    }
    if (step === 'blender' && job.finish && load('model.glb'))
      action(next, '修整与打印', () => {
        close();
        finish.open(job);
      });
    if (step === 'audit' && load('model.glb'))
      action(next, '定位成品问题', () => {
        close();
        finish.open(job, null, true);
      });
  }
  return { paint };
}
