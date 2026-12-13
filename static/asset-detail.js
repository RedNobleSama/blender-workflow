import { createQuickView } from './peek.js?v=18';
import {
  available,
  bundle,
  completed,
  dimensions,
  label,
  lineage,
  missing,
  normalize,
  printed,
  sourceLabels,
  thumbnail,
  usage,
} from './assets-model.mjs?v=18';

const $ = (q) => document.querySelector(q);
export const el = (kind, cls, content) => {
  const e = document.createElement(kind);
  if (cls) e.className = cls;
  if (content != null) e.textContent = content;
  return e;
};
const nf = new Intl.NumberFormat('zh-CN');
export const triangles = (j) => (j.triangles ? nf.format(j.triangles) + ' 面' : '');
export const statusText = (j) => {
  const progress = j.progress?.percent || 0;
  if (j.stopping) return '正在停止';
  if (j.status === 'running') return '生成中 · ' + progress + '%';
  if (j.status === 'queued') return '排队中';
  if (j.status === 'review') return '待检查抠图';
  if (j.status === 'cancelled') return '已取消';
  if (j.status === 'failed') return '执行失败';
  if (missing(j)) return '文件不全';
  if (printed(j)) return '有打印文件';
  if (completed(j)) return '已建模';
  return '参考图';
};
export function putImage(img, j, fileURL) {
  const file = thumbnail(j);
  const path = file ? fileURL(j, file) : '/static/mark.svg';
  if (img.getAttribute('src') !== path) img.src = path;
  img.classList.toggle('placeholder', !file);
}
const partName = (j) =>
  j.finish
    ? [
        j.finish.mm + ' mm',
        available(j, 'repair-report.json') ? '修复' : '',
        j.finish.base_mm ? '切平 ' + j.finish.base_mm + ' mm' : '',
        j.finish.texture ? j.finish.texture / 1024 + 'K 贴图' : '',
      ]
        .filter(Boolean)
        .join(' · ')
    : { tripo: '三维重建', quick: '快速轮廓', hull: '轮廓重建', mesh: '网格导入', image: '参考图' }[
        j.options.mode
      ] || '原始记录';
const dateShort = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

export function createAssetDetail({
  openTrials,
  fileURL,
  bytes,
  when,
  openRecord,
  editVersion,
  toggleFavorite,
  compare,
  saving,
  filterTag,
  names,
}) {
  const tree = $('#shelfVersions'),
    files = $('#shelfFiles'),
    lineageTab = $('#shelfLineage'),
    fileTab = $('#shelfFilesTab');
  let active,
    family,
    selected,
    useFiles = false;
  function switchTab(uploaded) {
    useFiles = uploaded;
    files.hidden = !uploaded;
    tree.hidden = uploaded;
    fileTab.setAttribute('aria-pressed', String(uploaded));
    lineageTab.setAttribute('aria-pressed', String(!uploaded));
  }
  fileTab.onclick = () => switchTab(true);
  lineageTab.onclick = () => switchTab(false);
  function renderFiles(j) {
    // Only list files with an existing UI label. Never expose runtime or note paths.
    const items = j.files.filter(
      (f) =>
        Object.hasOwn(names, f) &&
        !['run.log', 'job.json', 'design.zip', 'forma-3d.zip'].includes(f),
    );
    const keep = files.scrollTop;
    files.replaceChildren();
    fileTab.querySelector('span').textContent = items.filter((f) => available(j, f)).length;
    for (const name of items) {
      const ok = available(j, name);
      const row = el(ok ? 'a' : 'div', 'assetFile');
      const title = el('span', '');
      title.append(el('b', '', names[name]), el('small', '', name));
      row.append(title, el('small', '', ok ? bytes(j.file_sizes[name]) : '文件缺失'));
      if (ok) {
        row.href = fileURL(j, name) + '?save=1';
        row.download = name;
        row.title = '下载 ' + name;
      }
      files.append(row);
    }
    if (!items.length) files.append(el('p', 'assetHint', '本版还没有可下载的文件。'));
    else if (printed(j))
      files.append(
        el(
          'p',
          'assetHint',
          '3MF 和 STL 仅含几何。请在 Bambu Studio 内选择机型、耗材和支撑，检查预览后再打印。',
        ),
      );
    files.scrollTop = keep;
  }
  function renderTree(group, j, changed) {
    const entries = lineage(group);
    const index = new Map(group.versions.map((v, i) => [v.id, group.versions.length - i]));
    const matches = new Set(group.matches.map((v) => v.id));
    const keys = new Map(Array.from(tree.children, (el) => [el.dataset.id, el]));
    lineageTab.querySelector('span').textContent = entries.length;
    for (const [i, { job: v, depth }] of entries.entries()) {
      let b = keys.get(v.id);
      if (!b) {
        b = el('button', 'assetVersion');
        b.dataset.id = v.id;
        b.append(el('span', 'assetMark'), el('span', 'assetRowText'), el('span', 'assetRowState'));
        b.children[1].append(el('b'), el('small'));
        b.children[2].append(el('b'), el('small'));
        b.onclick = () => select(b.dataset.id);
      }
      keys.delete(v.id);
      b.title = v.id + ' · ' + label(v);
      b.classList.toggle('unmatched', !matches.has(v.id));
      b.style.setProperty('--depth', Math.min(3, depth));
      b.setAttribute('aria-pressed', String(j.id === v.id));
      b.children[0].textContent = String(index.get(v.id)).padStart(2, '0');
      b.children[1].firstChild.textContent = v.annotation?.name || partName(v);
      const predecessor = v.parent
        ? index.has(v.parent)
          ? '来自 ' + String(index.get(v.parent)).padStart(2, '0')
          : '上游缺失'
        : '起点';
      b.children[1].lastChild.textContent =
        predecessor + ' · ' + dateShort.format(v.created * 1000);
      b.children[2].firstChild.textContent = statusText(v);
      b.children[2].lastChild.textContent = bytes(v.size_bytes);
      b.dataset.state = v.status;
      if (tree.children[i] !== b) tree.insertBefore(b, tree.children[i] || null);
    }
    for (const b of keys.values()) b.remove();
    if (changed)
      requestAnimationFrame(() => {
        const picked = tree.querySelector('[aria-pressed=true]');
        if (!picked || tree.hidden || !tree.clientHeight) return;
        const a = picked.getBoundingClientRect(),
          b = tree.getBoundingClientRect();
        if (a.top < b.top || a.bottom > b.bottom)
          tree.scrollTop += a.top - b.top - (b.height - a.height) / 2;
      });
  }
  function renderSpace({ total, values }) {
    $('#shelfSpace b').textContent = bytes(total);
    const meter = $('#spaceMeter'),
      parts = $('#spaceParts');
    parts.replaceChildren();
    meter.replaceChildren();
    for (const [key, n] of Object.entries(values)) {
      const label = usage[key] + ' ' + bytes(n);
      const bar = el('i', key);
      bar.style.width = (total ? (n / total) * 100 : 0) + '%';
      bar.title = label;
      meter.append(bar);
      parts.append(el('span', key, label));
    }
    $('#shelfSpace').title =
      '同源任务目录的常规文件逻辑大小。其他包括日志、备注、报告和未发布的文件。';
  }
  const quick = createQuickView({ fileURL, names, openRecord, select });
  function select(id) {
    if (!family) return;
    const j = family.versions.find((v) => v.id === id) || family.cover;
    const changed = j.id !== active?.id;
    active = j;
    selected(j);
    putImage($('#shelfThumb'), j, fileURL);
    quick.prepare(family, j);
    $('#shelfTitle').textContent = label(j, family.root);
    $('#shelfTitle').title = label(j, family.root);
    $('#shelfKind').textContent = sourceLabels[family.source] + ' · ' + statusText(j);
    $('#shelfDate').textContent = when(j);
    const star = $('#shelfStar');
    star.title = j.annotation?.favorite ? '取消收藏' : '收藏此版本';
    star.setAttribute('aria-label', star.title);
    star.setAttribute('aria-pressed', String(!!j.annotation?.favorite));
    star.disabled = saving.has(j.id) || !!j.annotation?.unreadable;
    const meta = $('#shelfMeta');
    const details = [
      dimensions(j),
      triangles(j),
      j.closed === true ? '闭合' : j.closed === false ? '未闭合' : '',
      j.options.seed != null && j.options.prompt ? '种子 ' + j.options.seed : '',
      missing(j) ? '部分文件缺失' : '',
    ].filter(Boolean);
    meta.replaceChildren(...details.map((v) => el('span', '', v)));
    meta.hidden = !details.length;
    const note = $('#shelfNote');
    note.hidden = !j.annotation?.note;
    note.textContent = note.title = j.annotation?.note || '';
    const tags = $('#shelfTags');
    tags.replaceChildren(
      ...(j.annotation?.tags || []).map((t) => {
        const b = el('button', 'assetTag', t);
        b.title = '筛选标签 ' + t;
        b.onclick = () => filterTag(normalize(t));
        return b;
      }),
    );
    const trials = $('#shelfTrials');
    trials.hidden = !j.files.includes('model.stl') || j.status !== 'done';
    const counts = (j.trials?.slices || 0) + (j.trials?.actual || 0);
    trials.querySelector('span').textContent = j.trials?.unreadable
      ? '试印记录异常'
      : '试切与试印' + (counts ? ' · ' + counts : '');
    trials.onclick = () => {
      // If the viewport narrows while printing details are open, return
      // to the same version instead of sending the user back to the grid.
      $('#shelf').classList.add('inspecting');
      openTrials(j);
    };
    const pack = $('#shelfPack');
    pack.hidden = !bundle(j);
    if (pack.hidden) pack.removeAttribute('href');
    else pack.href = fileURL(j, 'design.zip');
    $('#shelfCompare').disabled = family.models.length < 2;
    $('#shelfCompare').title =
      family.models.length < 2 ? '同一来源需要两个已完成的模型' : '选择同源模型对比';
    if (changed) files.scrollTop = 0;
    renderTree(family, j, changed);
    renderFiles(j);
    renderSpace(family.storage);
  }
  $('#shelfOpen').onclick = () => openRecord(active.id);
  $('#shelfEdit').onclick = () => editVersion(active);
  $('#shelfStar').onclick = () => toggleFavorite(active, $('#shelfStar'));
  $('#shelfCompare').onclick = () => compare(family.models, active.id);
  function paint(group, version, onSelect) {
    selected = onSelect;
    $('#shelfSelection').hidden = !group;
    $('#shelfBlank').hidden = !!group;
    if (!group) {
      family = active = null;
      return;
    }
    if (family?.id !== group.id) switchTab(false);
    family = group;
    select(version);
  }
  return { paint };
}
