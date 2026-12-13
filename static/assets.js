import {
  groupsFor,
  searchGroups,
  label,
  sourceLabels,
  tagCloud,
  printed,
  completed,
  available,
  dimensions,
  states,
  missing,
} from './assets-model.mjs?v=17';
import { createAssetDetail, putImage, statusText, triangles } from './asset-detail.js?v=17';
const $ = (q) => document.querySelector(q);
const size = 24;
export function createShelf(options) {
  const { fileURL, bytes } = options;
  const host = $('#shelf'),
    grid = $('#shelfGrid'),
    query = $('#shelfSearch'),
    source = $('#shelfSource'),
    tag = $('#shelfTag'),
    order = $('#shelfOrder'),
    more = $('#shelfMore');
  const chips = Array.from(document.querySelectorAll('#shelfStates [data-state]'));
  const detail = createAssetDetail({
    ...options,
    filterTag: (value) => {
      reset();
      tag.value = value;
      filter();
    },
  });
  let data = [],
    state = 'all',
    page = 0,
    groupID,
    versionID,
    visible = [],
    tagKey = '',
    totalSize = 0,
    totalCount = 0;
  const narrow = () => matchMedia('(max-width: 800px)').matches;
  function reset() {
    state = 'all';
    query.value = '';
    source.value = 'all';
    tag.value = '';
    more.value = '';
    order.value = 'recent';
    host.classList.remove('inspecting');
    page = 0;
    groupID = versionID = null;
  }
  function pick(g, focus = false) {
    const changed = g?.id !== groupID;
    groupID = g?.id;
    if (changed) versionID = null;
    for (const row of grid.children)
      row.setAttribute('aria-pressed', String(row.dataset.id === groupID));
    if (!g) host.classList.remove('inspecting');
    else if (focus && narrow()) {
      host.classList.add('inspecting');
      $('#shelfDetail').scrollTop = 0;
    }
    detail.paint(g, versionID, (j) => (versionID = j.id));
    if (focus && narrow()) $('#shelfBack').focus({ preventScroll: true });
  }
  function item(row, g) {
    const j = g.cover;
    row.dataset.id = g.id;
    row.dataset.job = j.id;
    putImage(row.querySelector('img'), j, fileURL);
    const marker = row.querySelector('.assetState');
    const progress = g.working;
    const current = progress || j;
    marker.dataset.state = missing(current) ? 'failed' : current.status;
    marker.textContent = statusText(current);
    row.querySelector('.assetStar').hidden = !g.stars;
    const marks = [];
    if (available(j, 'basecolor.png'))
      marks.push(j.finish?.texture ? j.finish.texture / 1024 + 'K' : '贴图');
    if (printed(j)) marks.push(available(j, 'model.3mf') ? '3MF' : 'STL');
    if (!marks.length)
      marks.push(
        completed(j)
          ? 'GLB'
          : j.options.mode === 'hull'
            ? '三视图'
            : available(j, 'source.png')
              ? 'PNG'
              : '',
      );
    const format = row.querySelector('.assetFormat');
    format.textContent = marks.filter(Boolean).join(' / ');
    format.hidden = !format.textContent;
    const title = row.querySelector('.assetLabel');
    title.textContent = label(j, g.root);
    row.title = title.textContent + ' · ' + j.id;
    const info = [
      dimensions(j) || sourceLabels[g.source],
      triangles(j) || j.annotation?.tags?.[0] || '',
    ];
    const specs = row.querySelector('.assetSpecs');
    specs.textContent = specs.title = info.filter(Boolean).join(' · ');
    row.querySelector('.assetBottom span').textContent =
      (g.versions.length !== g.matches.length ? g.matches.length + ' / ' : '') +
      g.versions.length +
      ' 版' +
      (g.pending && j !== g.pending ? ' · 待检查' : '');
    row.querySelector('.assetBottom small').textContent = bytes(g.storage.total);
  }
  function card() {
    const row = $('#shelfCard').content.firstElementChild.cloneNode(true);
    row.onclick = () => {
      const target = visible.find((g) => g.id === row.dataset.id);
      if (target) pick(target, true);
    };
    return row;
  }
  function draw() {
    const pages = Math.max(1, Math.ceil(visible.length / size));
    page = Math.max(0, Math.min(pages - 1, page));
    const batch = visible.slice(page * size, (page + 1) * size);
    const nodes = new Map(Array.from(grid.children, (r) => [r.dataset.id, r]));
    for (const [i, g] of batch.entries()) {
      const row = nodes.get(g.id) || card();
      nodes.delete(g.id);
      item(row, g);
      if (grid.children[i] !== row) grid.insertBefore(row, grid.children[i] || null);
    }
    for (const row of nodes.values()) row.remove();
    grid.hidden = !batch.length;
    $('#shelfNone').hidden = !!batch.length;
    if (!batch.length) {
      $('#shelfNone strong').textContent = data.length ? '没有匹配的版本' : '还没有模型记录';
      $('#shelfNone p').textContent = data.length
        ? '试试其他关键词、状态、来源或标签。'
        : '回到工作台生成模型或导入已有网格。';
      $('#shelfReset').hidden = !data.length;
    }
    $('#shelfPrev').disabled = page === 0;
    $('#shelfNext').disabled = page >= pages - 1;
    $('#shelfPage').textContent = page + 1 + ' / ' + pages;
    $('#shelfPages').hidden = pages < 2;
    const count = visible.reduce((n, g) => n + g.matches.length, 0);
    $('#shelfCount').textContent =
      visible.length +
      ' 组 · ' +
      count +
      ' 个版本' +
      (count === totalCount ? '' : '匹配') +
      (pages > 1 ? ' · 每页 ' + size + ' 组' : '');
    $('#shelfSummary').textContent =
      data.length + ' 组来源 · ' + totalCount + ' 个版本 · ' + bytes(totalSize);
    pick(batch.find((g) => g.id === groupID) || batch[0]);
  }
  function search() {
    const base = searchGroups(data, {
      query: query.value,
      source: source.value,
      tag: tag.value,
      order: order.value,
    });
    for (const chip of chips) {
      const kind = chip.dataset.state;
      chip.setAttribute('aria-pressed', String(state === kind));
      chip.querySelector('small').textContent = base.filter((g) =>
        g.matches.some(states[kind]),
      ).length;
    }
    more.classList.toggle('picked', !!more.value);
    visible =
      state === 'all'
        ? base
        : searchGroups(data, {
            query: query.value,
            source: source.value,
            tag: tag.value,
            order: order.value,
            state,
          });
  }
  function filter() {
    page = 0;
    versionID = null;
    search();
    draw();
    grid.scrollTop = 0;
  }
  function update(jobs, roots, current, first) {
    if (first) reset();
    data = groupsFor(jobs, roots);
    totalCount = jobs.length;
    totalSize = jobs.reduce((n, j) => n + j.size_bytes, 0);
    const tags = tagCloud(jobs),
      key = JSON.stringify(tags);
    if (key !== tagKey) {
      const before = tag.value;
      tagKey = key;
      tag.replaceChildren(
        new Option('全部标签', ''),
        ...tags.map((t) => new Option(t.name + ' · ' + t.count, t.key)),
      );
      tag.value = tags.some((t) => t.key === before) ? before : '';
    }
    search();
    if (first) {
      versionID = current;
      groupID = roots.get(current);
    }
    const index = visible.findIndex((g) => g.id === groupID);
    if (index !== -1) page = Math.floor(index / size);
    draw();
    if (first) {
      grid.scrollTop = 0;
      requestAnimationFrame(() => {
        grid.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' });
      });
    }
  }
  for (const b of chips)
    b.onclick = () => {
      state = b.dataset.state;
      more.value = '';
      filter();
    };
  more.onchange = () => {
    state = more.value || 'all';
    filter();
  };
  query.oninput = filter;
  tag.onchange = source.onchange = filter;
  order.onchange = () => {
    page = 0;
    search();
    draw();
    grid.scrollTop = 0;
  };
  $('#shelfClear').onclick = $('#shelfReset').onclick = () => {
    reset();
    filter();
    query.focus();
  };
  const advance = (offset) => {
    page += offset;
    draw();
    grid.scrollTop = 0;
  };
  $('#shelfPrev').onclick = () => advance(-1);
  $('#shelfNext').onclick = () => advance(1);
  function back() {
    host.classList.remove('inspecting');
    grid.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true });
  }
  $('#shelfBack').onclick = back;
  $('#drawer').addEventListener('cancel', (e) => {
    if (!host.hidden && narrow() && host.classList.contains('inspecting')) {
      e.preventDefault();
      back();
    }
  });
  return { update };
}
