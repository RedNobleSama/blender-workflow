// Typed Forma routes, with explicit source bindings kept out of portable templates.
// The service independently determines the executable stages from normal job options.
export const defaults = Object.freeze({
  input: 'text',
  prompt: '',
  negative: '',
  provider: 'local',
  engine: 'sdxl',
  seed: '',
  steps: 6,
  cfg: 7,
  style: true,
  candidates: 1,
  mode: 'tripo',
  review: false,
  fill: 85,
  resolution: 128,
  reconstruction: 'local',
  handoff: false,
  mm: 80,
  axis: 'max',
  pose: 'upright',
  wall: 1,
  package: true,
});
export const library = {
  text: { name: '文字生成模型', settings: {} },
  penguin: {
    name: '小企鹅 · 74 mm 摆件',
    settings: {
      prompt:
        'a cute chubby baby penguin figurine with a warm orange scarf, white belly, dark navy wings, orange beak and orange feet, standing upright, single full body, smooth matte clay, collectible toy',
      seed: '203',
      steps: 5,
      handoff: true,
      mm: 74,
    },
  },
  quick: { name: '图片快速轮廓', settings: { input: 'image', mode: 'quick' } },
  gallery: { name: '多张参考图', settings: { mode: 'image', candidates: 3 } },
  review: { name: '检查抠图再重建', settings: { input: 'image', review: true } },
  views: { name: '三视图建模', settings: { input: 'views', mode: 'hull', handoff: true } },
  mesh: { name: '网格修整与打印', settings: { input: 'mesh', mode: 'mesh', handoff: true } },
};
export const presets = (key) => ({ ...defaults, ...library[key].settings });
const dict = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const oneOf = (v, list) => list.includes(v);
const bounded = (v, a, b) => Number.isFinite(v) && v >= a && v <= b;
const integer = (v, a, b) => Number.isInteger(v) && bounded(v, a, b);
const keys = (v, known) =>
  dict(v) && Object.keys(v).length === known.length && known.every((k) => Object.hasOwn(v, k));
const localInputs = ['text', 'image', 'mesh', 'views'];
export const boundInputs = ['reference', 'matte', 'raw'];
export const hasCut = (p) => ['text', 'image', 'reference'].includes(p.input) && p.mode !== 'image';
export const canChooseMode = (p) => ['text', 'image', 'reference', 'matte'].includes(p.input);
export function routing(p, source = null) {
  const list = [];
  if (p.input === 'raw') {
    const original = source?.options?.mode;
    list.push(original === 'hull' ? 'hull' : original === 'mesh' ? 'mesh' : 'reconstruct');
  } else if (p.input === 'mesh') list.push('mesh');
  else if (p.input === 'views') list.push('views', 'hull');
  else {
    if (p.input !== 'matte') list.push(p.input === 'text' ? 'generate' : 'source');
    if (p.mode === 'image') return list;
    list.push('cutout');
    if (p.mode === 'tripo') list.push('reconstruct');
  }
  list.push('blender');
  if (p.handoff) list.push('refine');
  return list;
}
export function isReuse(p, key) {
  return (
    (p.input === 'reference' && key === 'source') ||
    (p.input === 'matte' && key === 'cutout') ||
    (p.input === 'raw' && ['hull', 'mesh', 'reconstruct'].includes(key))
  );
}
export function changeMode(p, mode) {
  if (
    !canChooseMode(p) ||
    !['quick', 'tripo', 'image'].includes(mode) ||
    (mode === 'image' && p.input !== 'text')
  )
    throw new Error('当前输入不能切换到这个建模方式。');
  p.mode = mode;
  if (mode === 'image') {
    p.review = p.handoff = false;
  } else p.candidates = 1;
  if (mode !== 'tripo') p.reconstruction = 'local';
}
// Inserting or bypassing a processor is an edit to the real run, not a visual reorder.
export function wire(p, from, to) {
  if (from === 'cutout' && to === 'blender' && canChooseMode(p)) changeMode(p, 'quick');
  else if (from === 'cutout' && to === 'reconstruct' && canChooseMode(p)) changeMode(p, 'tripo');
  else if (from === 'generate' && to === 'cutout' && p.input === 'text') {
    if (p.mode === 'image') changeMode(p, 'tripo');
  } else if (from === 'blender' && to === 'refine' && p.mode !== 'image') p.handoff = true;
  else if (!routing(p).some((key, i, stages) => key === from && stages[i + 1] === to))
    throw new Error('无法连接这两个节点。请按图片、抠图、三维网格和模型的顺序连接。');
}
export function changeInput(p, input) {
  if (!localInputs.includes(input)) throw new Error('请选择可用的输入。');
  if (p.input !== input) p.reconstruction = 'local';
  p.input = input;
  if (input === 'mesh' || input === 'views') {
    p.mode = input === 'mesh' ? 'mesh' : 'hull';
    p.review = false;
    p.candidates = 1;
    if (input === 'views' && p.resolution > 192) p.resolution = 128;
    p.reconstruction = 'local';
  } else if (!['quick', 'tripo'].includes(p.mode)) {
    changeMode(p, 'tripo');
  }
  if (input !== 'text') {
    p.provider = 'local';
    if (!integer(p.steps, 1, 20)) p.steps = defaults.steps;
  }
}
export function invalid(p, portable = false) {
  if (
    !keys(p, Object.keys(defaults)) ||
    !oneOf(p.input, portable ? localInputs : [...localInputs, ...boundInputs])
  )
    return '模板字段不完整或输入类型无效。';
  const modes =
    p.input === 'views'
      ? ['hull']
      : ['mesh', 'raw'].includes(p.input)
        ? ['mesh']
        : p.input === 'text'
          ? ['tripo', 'quick', 'image']
          : ['tripo', 'quick'];
  if (
    !modes.includes(p.mode) ||
    !oneOf(p.resolution, p.mode === 'hull' ? [96, 128, 192] : [96, 128, 192, 256])
  )
    return '建模路线或网格分辨率无效。';
  if (![p.style, p.review, p.handoff, p.package].every((v) => typeof v === 'boolean'))
    return '请检查工作流开关。';
  if (!integer(p.candidates, 1, 4) || (p.candidates > 1 && p.mode !== 'image'))
    return '多张候选需要先停在生图节点。';
  if ((p.review && !hasCut(p)) || (p.handoff && p.mode === 'image'))
    return '暂停位置与所选路线不匹配。';
  if (
    !['local', 'colab'].includes(p.provider) ||
    !['local', 'colab'].includes(p.reconstruction) ||
    (p.input !== 'text' && p.provider !== 'local') ||
    ((p.review || p.mode !== 'tripo') && p.reconstruction !== 'local')
  )
    return '当前节点不能使用指定的算力端。';
  if (!integer(p.fill, 55, 95)) return '抠图主体占比应为 55 至 95 的整数。';
  if (portable || p.input === 'text') {
    if (![p.prompt, p.negative].every((v) => typeof v === 'string' && [...v].length <= 400))
      return '提示词不能超过 400 字。';
    if (
      typeof p.seed !== 'string' ||
      (p.seed !== '' && (!/^\d{1,10}$/.test(p.seed) || +p.seed > 4294967295))
    )
      return '种子应为 0 至 4294967295 的整数，留空表示随机。';
    if (!integer(p.steps, 1, p.provider === 'colab' ? 100 : 20))
      return p.provider === 'colab'
        ? 'Colab 采样步数应为 1 到 100。'
        : '本机采样步数应为 1 到 20。';
    if (!bounded(p.cfg, 1, 20) || !['sdxl', 'sd15'].includes(p.engine))
      return '请检查 Colab 模型与引导强度。';
  }
  if (portable || p.handoff) {
    if (!bounded(p.mm, 1, 2000) || !['max', 'x', 'y', 'z'].includes(p.axis))
      return '修整尺寸应为 1 至 2000 mm。';
    if (!['upright', 'back', 'side', 'invert'].includes(p.pose)) return '请选择修整方向。';
    if (p.wall !== null && !bounded(p.wall, 0.01, 2000)) return '薄处阈值应为 0.01 至 2000 mm。';
  }
  return '';
}
export function problem(p, binding) {
  const issue = invalid(p);
  if (issue) return issue;
  if (p.input === 'text' && !p.prompt.trim()) return '在生图节点填写提示词，或选择其他输入。';
  if (p.input === 'image' && !binding.file) return '请在参考图节点选择图片。';
  if (p.input === 'mesh' && !binding.file) return '请在网格节点选择 PLY、Forma ZIP 或本地示例。';
  if (boundInputs.includes(p.input)) {
    const j = binding.job;
    const file =
      p.input === 'raw'
        ? 'raw.ply'
        : p.input === 'matte'
          ? 'cutout.png'
          : binding.choice?.file || 'source.png';
    if (!j?.files.includes(file) || ['queued', 'running'].includes(j.status))
      return '请先选择一条已有该步骤结果的记录。';
    if (j.options.candidates > 1 && !binding.choice) return '请先在候选图中选择一张已生成的图片。';
  }
  return '';
}
export function positionsFor(positions, stages) {
  return Object.fromEntries(
    stages
      .filter(
        (k) =>
          Array.isArray(positions?.[k]) &&
          positions[k].length === 2 &&
          positions[k].every((v) => integer(v, -6000, 6000)),
      )
      .map((k) => [k, [...positions[k]]]),
  );
}
export function makeLayout(p, job, name, positions) {
  const { mm, axis, pose, wall } = p;
  return {
    version: 1,
    name: name.trim(),
    positions: positionsFor(positions, routing(p, job)),
    handoff: p.handoff ? { mm, axis, pose, wall, package: p.package } : null,
  };
}
export function requestPlan(p, binding, name, positions) {
  const issue = problem(p, binding);
  if (issue) throw new Error(issue);
  const layout = makeLayout(p, binding.job, name, positions);
  if (p.input === 'views') return { layout, resolution: p.resolution };
  const fields = { canvas: JSON.stringify(layout) };
  let path = '/api/jobs';
  if (boundInputs.includes(p.input)) path += '/' + binding.job.id + '/continue';
  if (p.input === 'raw') {
    fields.start = 'blender';
    return { path, fields };
  }
  fields.mode = p.mode;
  if (p.input === 'mesh') {
    fields.mesh = binding.file;
    return { path, fields };
  }
  if (p.input === 'text') {
    const { prompt, negative, provider, steps, seed, style, candidates, engine, cfg } = p;
    Object.assign(fields, {
      prompt,
      negative,
      provider,
      steps,
      seed,
      style: Number(style),
      candidates,
    });
    if (provider === 'colab') Object.assign(fields, { engine, cfg });
  } else if (p.input === 'image') fields.image = binding.file;
  else if (p.input === 'reference') {
    fields.start = 'cutout';
    if (binding.choice) fields.candidate = binding.choice.index;
  } else if (p.input === 'matte') fields.start = p.mode === 'quick' ? 'blender' : 'reconstruct';
  if (hasCut(p)) {
    fields.fill = p.fill;
    if (p.review) fields.review = 1;
  }
  if (p.mode === 'tripo')
    Object.assign(fields, { resolution: p.resolution, reconstruction: p.reconstruction });
  return { path, fields };
}
export function portable(p, name, positions, saveText = false) {
  const config = { ...p };
  if (boundInputs.includes(p.input)) {
    changeInput(config, p.input === 'raw' ? 'mesh' : 'image');
    config.reconstruction = p.reconstruction;
  }
  if (config.input !== 'text' || !saveText) config.prompt = config.negative = '';
  if (config.input !== 'text')
    Object.assign(config, { seed: '', steps: 6, cfg: 7, style: true, engine: 'sdxl' });
  const template = {
    version: 1,
    name: name.trim(),
    settings: config,
    positions: positionsFor(positions, routing(config)),
  };
  return readTemplate(template);
}
export function readTemplate(value) {
  if (
    !keys(value, ['version', 'name', 'settings', 'positions']) ||
    value.version !== 1 ||
    typeof value.name !== 'string' ||
    !value.name.trim() ||
    value.name.length > 48 ||
    /[\p{C}\p{Zl}\p{Zp}]|[^\S ]/u.test(value.name) ||
    !dict(value.positions)
  )
    throw new Error('请选择有效的 Forma 工作流模板。');
  const issue = invalid(value.settings, true);
  if (issue) throw new Error(issue);
  const positions = positionsFor(value.positions, routing(value.settings));
  if (Object.keys(positions).length !== Object.keys(value.positions).length)
    throw new Error('模板中有无效的节点或位置。');
  return { version: 1, name: value.name.trim(), settings: { ...value.settings }, positions };
}
