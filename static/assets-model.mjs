import { library } from './graph-model.mjs?v=16';
const genericNames = new Set([
  '从已有结果继续',
  ...Object.values(library)
    .filter((v) => !v.settings.prompt)
    .map((v) => v.name),
]);
const customName = (j) => (j?.canvas_name && !genericNames.has(j.canvas_name) ? j.canvas_name : '');
// A family is the original input and every saved descendant. Version numbers
// in the UI are deliberately not used as keys: only immutable job IDs are.
export const normalize = (value) =>
  String(value ?? '')
    .normalize('NFKC')
    .toLowerCase()
    .trim();
export const splitTags = (raw) =>
  raw
    .split(/[,，、]/)
    .map((t) => t.trim())
    .filter(Boolean);
export const sourceLabels = {
  local: '本机生图',
  cloud: 'Colab 生图',
  image: '参考图',
  views: '三视图',
  mesh: '导入网格',
  other: '来源缺失',
};
const busy = (job) => ['running', 'queued'].includes(job.status);
const sizesKnown = (job) => job.file_sizes != null;
export const available = (job, file) =>
  job.files.includes(file) && (!sizesKnown(job) || job.file_sizes[file] > 0);
export const thumbnail = (j) =>
  ['preview.png', 'source.png', 'cutout.png'].find((f) => available(j, f));
export const completed = (j) => j.status === 'done' && available(j, 'model.glb');
export const printed = (j) => available(j, 'model.3mf') || available(j, 'model.stl');
export const bundle = (j) =>
  completed(j) &&
  available(j, 'model.blend') &&
  j.files
    .filter((f) =>
      [
        'model.3mf',
        'model.stl',
        'preview.png',
        'textured.glb',
        'basecolor.png',
        'mesh-report.json',
        'repair-report.json',
        'recipe.json',
      ].includes(f),
    )
    .every((f) => available(j, f));
export const missing = (j) => j.files.some((f) => !available(j, f));
export const label = (j, root = null) =>
  j.annotation?.name ||
  customName(j) ||
  root?.annotation?.name ||
  customName(root) ||
  j.title ||
  j.id;
export const dimensions = (j) =>
  Array.isArray(j.dimensions_mm) &&
  j.dimensions_mm.length === 3 &&
  j.dimensions_mm.every((v) => Number.isFinite(v) && v > 0)
    ? j.dimensions_mm.map((v) => +v.toFixed(2)).join(' × ') + ' mm'
    : '';
export function roots(records) {
  const result = new Map();
  for (const job of records.values()) {
    if (result.has(job.id)) continue;
    const path = new Map();
    let id = job.id;
    while (records.get(id)?.parent && !path.has(id) && !result.has(id)) {
      path.set(id, path.size);
      id = records.get(id).parent;
    }
    // A damaged cycle is still one local family; choose the same root even
    // if a different sort order brings another member to the front.
    const root = path.has(id)
      ? [...path.keys()].slice(path.get(id)).sort()[0]
      : result.get(id) || id;
    result.set(job.id, root);
    for (const k of path.keys()) result.set(k, root);
  }
  return result;
}
export function origin(job) {
  if (!job) return 'other';
  const o = job.options;
  if (o.mode === 'hull') return 'views';
  if (o.mode === 'mesh') return 'mesh';
  if (o.prompt) return o.provider === 'colab' ? 'cloud' : 'local';
  return 'image';
}
export const usage = { design: '成品', input: '输入与中间文件', print: '打印文件', other: '其他' };
export function category(name) {
  if (name === 'model.3mf' || name === 'model.stl') return 'print';
  if (['model.glb', 'model.blend', 'preview.png', 'basecolor.png', 'textured.glb'].includes(name))
    return 'design';
  if (
    [
      'source.png',
      'right.png',
      'top.png',
      'cutout.png',
      'original.glb',
      'repaired.glb',
      'raw.ply',
    ].includes(name) ||
    /^candidate-[2-4]\.png$/.test(name)
  )
    return 'input';
  return 'other';
}
export function storage(versions) {
  const values = { design: 0, input: 0, print: 0, other: 0 };
  let total = 0;
  for (const j of versions) {
    total += j.size_bytes || 0;
    for (const f of j.files) {
      const k = category(f);
      if (k !== 'other') values[k] += j.file_sizes?.[f] || 0;
    }
  }
  values.other = Math.max(0, total - values.input - values.print - values.design);
  return { total, values };
}
const preferred = (rows) => rows.find(completed) || rows.find(thumbnail) || rows[0];
export function groupsFor(jobs, families) {
  const grouped = new Map();
  for (const j of jobs) {
    const id = families.get(j.id);
    if (!grouped.has(id)) grouped.set(id, []);
    grouped.get(id).push(j);
  }
  const groups = [];
  for (const [id, versions] of grouped) {
    versions.sort((a, b) => b.created - a.created || b.id.localeCompare(a.id));
    const root = versions.find((j) => j.id === id);
    const models = versions.filter(completed);
    const data = {
      id,
      versions,
      root,
      models,
      source: origin(root),
      cover: preferred(versions),
      updated: versions[0].created,
      working: versions.find(busy),
      pending: versions.find((j) => j.status === 'review'),
      prints: versions.filter(printed).length,
      stars: versions.filter((j) => j.annotation?.favorite).length,
      storage: storage(versions),
    };
    groups.push(data);
  }
  return groups.sort((a, b) => b.updated - a.updated || a.id.localeCompare(b.id));
}
export function tagCloud(jobs) {
  const all = new Map();
  for (const j of jobs)
    for (const tag of j.annotation?.tags || []) {
      const key = normalize(tag);
      const item = all.get(key) || { key, name: tag, count: 0 };
      item.count++;
      all.set(key, item);
    }
  return Array.from(all.values()).sort(
    (a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-CN'),
  );
}
export const states = {
  all: () => true,
  model: completed,
  print: printed,
  sliced: (j) => j.trials?.slices > 0,
  measured: (j) => j.trials?.actual > 0,
  star: (j) => !!j.annotation?.favorite,
  texture: (j) => available(j, 'basecolor.png'),
  repair: (j) => available(j, 'repair-report.json'),
  review: (j) => j.status === 'review',
  working: busy,
  unfinished: (j) => j.status !== 'done',
  missing,
};
export function searchGroups(
  groups,
  { query = '', state = 'all', source = 'all', tag = '', order = 'recent' } = {},
) {
  const terms = normalize(query).split(/\s+/).filter(Boolean);
  const filtered = [];
  for (const g of groups) {
    if (source !== 'all' && g.source !== source) continue;
    const matches = g.versions.filter((j) => {
      if (!states[state](j)) return false;
      if (tag && !j.annotation?.tags?.some((t) => normalize(t) === tag)) return false;
      if (!terms.length) return true;
      const text = normalize(
        [
          j.id,
          j.title,
          j.canvas_name,
          label(j, g.root),
          j.annotation?.name,
          j.annotation?.note,
          ...(j.annotation?.tags || []),
          j.options.prompt,
          j.choice?.seed ?? j.options.seed,
          dimensions(j),
          j.options.mode,
          sourceLabels[g.source],
          ...j.files,
        ].join(' '),
      );
      return terms.every((t) => text.includes(t));
    });
    if (matches.length) filtered.push({ ...g, matches, cover: preferred(matches) });
  }
  if (order === 'size') filtered.sort((a, b) => b.storage.total - a.storage.total);
  if (order === 'versions') filtered.sort((a, b) => b.versions.length - a.versions.length);
  if (order === 'name')
    filtered.sort((a, b) => label(a.cover, a.root).localeCompare(label(b.cover, b.root), 'zh-CN'));
  return filtered;
}
// The small lineage list is ordered by branching, with older siblings first.
// Detached parents and cycles remain visible. Traversal is iterative for deep edits.
export function lineage(group) {
  const byId = new Map(group.versions.map((j) => [j.id, j]));
  const children = new Map();
  const top = [];
  for (const job of group.versions) {
    if (job.id === group.id || !byId.has(job.parent)) {
      top.push(job);
      continue;
    }
    if (!children.has(job.parent)) children.set(job.parent, []);
    children.get(job.parent).push(job);
  }
  const rows = [],
    seen = new Set();
  for (const entry of [...top, ...group.versions]) {
    const stack = [{ job: entry, depth: 0 }];
    while (stack.length) {
      const next = stack.pop(),
        id = next.job.id;
      if (seen.has(id)) continue;
      seen.add(id);
      rows.push(next);
      const list = children.get(id) || [];
      for (let i = 0; i < list.length; i++) stack.push({ job: list[i], depth: next.depth + 1 });
    }
  }
  return rows;
}
