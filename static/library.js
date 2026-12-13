import { createComparison } from './compare.js?v=15';
import { createShelf } from './assets.js?v=18';
import { roots, available, bundle, completed, normalize, splitTags } from './assets-model.mjs?v=18';

const $ = (q) => document.querySelector(q);
const byId = (id) => '/api/jobs/' + id;
const defaults = { name: '', note: '', favorite: false, revision: 0, tags: [] };
export const versionTitle = (j) => j.annotation?.name || j.title;
const when = (job) => new Date(job.created * 1000).toLocaleString('zh-CN', { hour12: false });
const bytes = (n) => {
  if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + ' GiB';
  if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(1) + ' MiB';
  return n ? Math.ceil(n / 1024) + ' KiB' : '0 B';
};
const usage = (jobs) =>
  jobs.length + ' 条 · ' + bytes(jobs.reduce((sum, j) => sum + (j.size_bytes || 0), 0));
const preview = (j, url) => {
  const pic = ['preview.png', 'source.png'].find((f) => available(j, f));
  return pic ? url(j, pic) : '/static/mark.svg';
};
function warn(el, message = '') {
  el.hidden = !message;
  el.textContent = message;
}

export function createLibrary({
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
  current,
  refreshTitle,
  apply,
}) {
  const drawer = $('#drawer'),
    editor = $('#versionEditor'),
    list = $('#jobs'),
    mode = $('#historyMode'),
    query = $('#historySearch');
  const saving = new Set();
  let jobs = [],
    records = new Map(),
    families = new Map(),
    anchor,
    session = 0,
    timer,
    editing;

  function remember(entries) {
    // Polling may have started before the last successful note save.
    for (const j of entries) {
      const seen = records.get(j.id)?.annotation;
      if (seen && j.annotation && !j.annotation.unreadable && seen.revision > j.annotation.revision)
        j.annotation = seen;
    }
    jobs = entries;
    records = new Map(jobs.map((j) => [j.id, j]));
    families = roots(records);
  }
  function inputs(job) {
    const seen = new Set();
    while (job?.options.mode === 'finish') {
      if (seen.has(job.id)) return null;
      seen.add(job.id);
      job = records.get(job.parent);
    }
    return job || null;
  }
  function family(id) {
    const root = families.get(id);
    return root ? jobs.filter((j) => families.get(j.id) === root) : [];
  }
  const models = (id) => family(id).filter(completed);
  function filtered() {
    const text = normalize(query.value);
    const source = mode.value === 'family' ? family(anchor) : jobs;
    return source.filter((j) => {
      if (
        text &&
        !normalize(
          [
            j.title,
            j.canvas_name,
            ...(j.annotation?.tags || []),
            j.annotation?.name,
            j.annotation?.note,
            j.options.prompt,
            j.id,
            modeNames[j.options.mode],
            j.options.candidates > 1 ? '候选图 多张选图' : '',
            j.choice?.seed ?? '',
          ].join(' '),
        ).includes(text)
      )
        return false;
      switch (mode.value) {
        case 'candidates':
          return j.options.candidates > 1;
        case 'favorite':
          return !!j.annotation?.favorite;
        case 'open':
          return j.status !== 'done';
        case 'retrieve':
          return !!j.can_retrieve;
        case 'repair':
          return available(j, 'repair-report.json');
        case 'finish':
          return !!j.finish;
        case 'texture':
          return available(j, 'basecolor.png');
        case 'hull':
          return j.options.mode === 'hull';
        case 'mesh':
          return available(j, 'model.glb');
        case 'print':
          return available(j, 'model.3mf') || available(j, 'model.stl');
        default:
          return true;
      }
    });
  }
  function summary(j) {
    const o = j.options,
      f = j.finish;
    if (f)
      return [
        j.choice ? '第 ' + j.choice.index + ' 张' : '',
        (f.axis && f.axis !== 'max' ? f.axis.toUpperCase() + ' ' : '最长边 ') + f.mm + ' mm',
        f.ratio && f.ratio !== 100 ? '主体 ' + f.ratio + '%' : '',
        f.base_mm ? '切平 ' + f.base_mm + ' mm' : '',
        f.texture ? f.texture / 1024 + 'K 贴图' : '',
        j.files.includes('model.3mf') ? '3MF' : '',
        j.triangles ? j.triangles.toLocaleString('en-US') + ' 面' : '',
      ]
        .filter(Boolean)
        .join(' · ');
    if (o.mode === 'hull') return '三视图建模 · 采样上限 ' + o.resolution + ' 格';
    if (o.candidates > 1)
      return (
        '候选图 ' +
        j.files.length +
        ' / ' +
        o.candidates +
        ' 张 · ' +
        sourceName(j) +
        ' · 起始种子 ' +
        o.seed
      );
    const step = {
      cutout: j.mask === 'manual' ? '手绘蒙版' : '重新抠图',
      reconstruct: '复用抠图',
      blender: '重新导出',
      retrieve: j.retrieval?.kind === 'mesh' ? '取回网格' : '取回参考图',
    }[j.resume_from];
    return [
      j.retrieval && j.choice ? step : '',
      j.choice
        ? '第 ' + j.choice.index + ' 张 · 种子 ' + j.choice.seed
        : step || (o.prompt ? sourceName(j) : ''),
      modeNames[o.mode] +
        (o.resolution && ['tripo', 'mesh'].includes(o.mode) ? ' ' + o.resolution + '³' : ''),
      o.prompt && !j.choice && o.seed != null ? '种子 ' + o.seed : '',
    ]
      .filter(Boolean)
      .join(' · ');
  }

  async function openRecord(id) {
    const active = session;
    try {
      const job = await request(byId(id));
      if (active !== session) return;
      if (editor.open) editor.close();
      drawer.close();
      select(job);
      if (innerWidth <= 800) document.querySelector('article').scrollIntoView({ block: 'start' });
    } catch (e) {
      warn($('#historyError'), e.message);
    }
  }
  const comparison = createComparison({ request, fileURL, openRecord, versionTitle });
  $('#compareGroup').onclick = () => comparison.open(models(anchor), anchor);

  function renderItem(wrapper, j) {
    const row = wrapper.querySelector('.record');
    const name = versionTitle(j);
    const active = j.id === current()?.id;
    wrapper.dataset.job = row.dataset.job = j.id;
    row.dataset.status = j.status;
    row.classList.toggle('current', active);
    wrapper.classList.toggle('selected', active);
    row.setAttribute('aria-current', String(active));
    const picture = row.querySelector('img'),
      src = preview(j, fileURL);
    if (picture.getAttribute('src') !== src) picture.src = src;
    row.querySelector('b').textContent = name;
    row.querySelector('small').textContent = summary(j);
    row.querySelector('.stamp').textContent = when(j) + ' · ' + bytes(j.size_bytes);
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
    if (j.can_retrieve) state.textContent += ' · 可尝试取回';
    state.hidden = !state.textContent;
    bar.hidden = !busy(j);
    if (j.progress?.indeterminate && !p) bar.removeAttribute('value');
    else bar.value = p;
    row.onclick = () => openRecord(j.id);
    const star = wrapper.querySelector('.favorite'),
      edit = wrapper.querySelector('.editVersion');
    const favorite = !!j.annotation?.favorite;
    star.title = favorite ? '取消收藏' : '收藏';
    star.setAttribute('aria-pressed', String(favorite));
    star.setAttribute('aria-label', star.title + ' · ' + name);
    star.disabled = saving.has(j.id) || !!j.annotation?.unreadable;
    star.onclick = () => toggleFavorite(j, star);
    edit.disabled = saving.has(j.id);
    edit.setAttribute('aria-label', '版本详情与备注 · ' + name);
    edit.onclick = () => editVersion(j);
  }
  async function toggleFavorite(j, star) {
    star.disabled = true;
    warn($('#historyError'));
    try {
      await save(j, { favorite: !j.annotation?.favorite });
    } catch (e) {
      warn($('#historyError'), e.message);
    }
  }
  const shelf = createShelf({
    openTrials,
    fileURL,
    bytes,
    when,
    openRecord,
    editVersion,
    toggleFavorite,
    compare: comparison.open,
    saving,
    names,
  });
  function setPane(showShelf) {
    drawer.dataset.pane = showShelf ? 'assets' : 'history';
    $('#libraryHeading').textContent = showShelf ? '模型库' : '生成记录';
    $('#shelf').hidden = $('#shelfRefresh').hidden = $('#shelfSummary').hidden = !showShelf;
    $('#historyFilters').hidden = $('#historyInfo').hidden = list.hidden = showShelf;
    $('#switchLibrary span').textContent = showShelf ? '生成记录' : '模型库';
    $('#switchLibrary use').setAttribute(
      'href',
      '/static/icons.svg#' + (showShelf ? 'history' : 'grid-2x2'),
    );
    warn($('#historyError'));
  }
  function render(first = false) {
    if (drawer.dataset.pane === 'assets') {
      const count = jobs.filter(busy).length;
      $('#queueSummary').textContent = count ? count + ' 个任务待完成' : '';
      shelf.update(jobs, families, current()?.id, first);
      return;
    }
    const visible = filtered();
    const count = visible.filter(busy).length;
    $('#queueSummary').textContent = count ? count + ' 个任务待完成' : '';
    $('#fileUsage').textContent = usage(visible);
    const items = models(anchor);
    const compare = $('#compareGroup');
    compare.disabled = items.length < 2;
    compare.title = compare.disabled
      ? '同一来源需要至少两个已完成的模型'
      : '对比同一来源的 ' + items.length + ' 个模型';
    if (!visible.length) {
      list.textContent = jobs.length ? '没有符合条件的记录。' : '还没有生成记录。';
      return;
    }
    if (!list.childElementCount) list.replaceChildren();
    const rows = new Map(Array.from(list.children, (r) => [r.dataset.job, r]));
    for (const [i, j] of visible.entries()) {
      const row = rows.get(j.id) || $('#historyItem').content.firstElementChild.cloneNode(true);
      rows.delete(j.id);
      renderItem(row, j);
      if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null);
    }
    for (const stale of rows.values()) stale.remove();
  }
  function filter() {
    if (mode.value !== 'family') anchor = current()?.id;
    render();
    list.scrollTop = 0;
  }
  query.oninput = mode.onchange = filter;
  async function show(active, first = false, showShelf = false) {
    try {
      const all = await historyList(true);
      if (active !== session) return;
      remember(all);
      if (first) {
        setPane(showShelf);
        list.replaceChildren();
        query.value = '';
        mode.value = 'all';
        anchor = current()?.id;
        mode.querySelector('[value="family"]').disabled = !anchor;
        warn($('#historyError'));
        const version = records.get(anchor);
        if (version) syncTitle(version);
      }
      render(first);
      if (first) {
        drawer.showModal();
        list.scrollTop = 0;
      }
      if (jobs.some(busy) && drawer.open)
        timer = setTimeout(() => show(active), document.hidden ? 3500 : 1100);
    } catch (e) {
      if (first) toast(e.message);
      else if (active === session && drawer.open) {
        warn($('#historyError'), e.message);
        timer = setTimeout(() => show(active), 3500);
      }
    }
  }
  $('#history').onclick = () => show(++session, true);
  $('#openShelf').onclick = () => show(++session, true, true);
  $('#switchLibrary').onclick = () => {
    const target = drawer.dataset.pane !== 'assets';
    setPane(target);
    render(target);
  };
  $('#shelfRefresh').onclick = async () => {
    clearTimeout(timer);
    const b = $('#shelfRefresh');
    b.disabled = true;
    warn($('#historyError'));
    try {
      await show(++session);
    } finally {
      b.disabled = false;
    }
  };
  drawer.addEventListener('close', () => {
    session++;
    clearTimeout(timer);
  });

  function syncTitle(job) {
    if (current()?.id === job.id) {
      current().annotation = job.annotation;
      refreshTitle(current());
    }
  }
  async function save(job, patch) {
    if (saving.has(job.id)) return;
    saving.add(job.id);
    try {
      const { annotation } = await request(byId(job.id) + '/annotation', {
        ...defaults,
        ...job.annotation,
        ...patch,
      });
      job.annotation = annotation;
      const latest = records.get(job.id);
      if (latest) latest.annotation = annotation;
      syncTitle(job);
    } finally {
      saving.delete(job.id);
      if (drawer.open) render();
    }
  }
  const backup = $('#backupFamily'),
    bar = $('#backupProgress'),
    status = $('#backupStatus');
  let controller;
  editor.addEventListener('close', () => controller?.abort());
  $('#privateBackup').addEventListener('toggle', (event) => {
    if (event.target.open) event.target.scrollIntoView({ block: 'nearest' });
  });
  backup.onclick = async () => {
    if (controller) return;
    const draft = editing;
    const key = draft.id;
    controller = new AbortController();
    const { signal } = controller;
    backup.disabled = true;
    bar.hidden = false;
    bar.removeAttribute('value');
    status.classList.remove('error');
    warn(status, '正在打包已保存的同源任务…');
    try {
      const response = await fetch(byId(key) + '/backup', {
        method: 'POST',
        headers: { 'X-Studio': token },
        signal,
      });
      if (!response.ok)
        throw new Error(
          (await response.json().catch(() => ({}))).error || '无法备份，请刷新记录后再试。',
        );
      const length = Number(response.headers.get('Content-Length'));
      const total = response.headers.get('X-Forma-Records');
      const reader = response.body.getReader(),
        chunks = [];
      let loaded = 0;
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        loaded += value.byteLength;
        chunks.push(value);
        if (length > 0) bar.value = loaded / length;
        warn(status, '正在接收 ' + bytes(loaded) + (length ? ' / ' + bytes(length) : ''));
      }
      if (signal.aborted || editing !== draft || !editor.open) return;
      if (!loaded || (length && length !== loaded)) throw new Error('未收到完整备份，请重试。');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob(chunks, { type: 'application/zip' }));
      link.download = 'forma-' + key + '.forma.zip';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      warn(status, '已交给浏览器下载 · ' + total + ' 条记录 · ' + bytes(loaded));
    } catch (e) {
      if (!signal.aborted && editing === draft) {
        status.classList.add('error');
        warn(status, e.message || '下载备份失败，请重试。');
      }
    } finally {
      controller = null;
      backup.disabled = false;
      bar.hidden = true;
    }
  };
  function editVersion(job) {
    // Preserve this revision while later history polls update the list.
    editing = { ...job, annotation: { ...defaults, ...job.annotation } };
    const a = editing.annotation;
    $('#versionThumb').src = preview(job, fileURL);
    $('#originalTitle').textContent = job.title;
    $('#versionId').textContent = job.id;
    $('#versionSize').textContent = summary(job) + ' · ' + bytes(job.size_bytes);
    $('#versionName').value = a.name;
    $('#versionNote').value = a.note;
    $('#versionTags').value = (a.tags || []).join('，');
    $('#versionFavorite').checked = a.favorite;
    $('#familyInfo').textContent = usage(family(job.id));
    $('#privateBackup').open = false;
    $('#backupCount').textContent = '原记录 ' + $('#familyInfo').textContent;
    warn(status);
    const source = inputs(job);
    $('#copyInputs').hidden = !source || !(source.options.prompt || source.files.includes('source.png'));
    $('#copyFinish').hidden = !job.finish || !records.has(job.parent);
    $('#designPack').hidden = !bundle(job);
    $('#packFromHistory').href = fileURL(job, 'design.zip');
    for (const c of $('#annotationForm').elements) c.disabled = !!a.unreadable;
    warn($('#versionError'), a.unreadable ? '版本备注文件不可读，已保留原文件。' : '');
    editor.showModal();
  }
  function leaveEditor() {
    editor.close();
    drawer.close();
  }
  $('#familyJump').onclick = () => {
    anchor = editing.id;
    setPane(false);
    mode.value = 'family';
    query.value = '';
    filter();
    editor.close();
  };
  $('#copyInputs').onclick = () => {
    const source = inputs(editing);
    if (!source) return;
    leaveEditor();
    apply(source);
  };
  $('#copyFinish').onclick = async () => {
    const draft = editing;
    try {
      const [job, source] = await Promise.all([draft.id, draft.parent].map((id) => request(byId(id))));
      if (!editor.open || draft !== editing) return;
      leaveEditor();
      await finish.open(source, job.finish);
    } catch (e) {
      if (editor.open) warn($('#versionError'), e.message);
      else toast(e.message);
    }
  };
  $('#annotationForm').onsubmit = async (e) => {
    e.preventDefault();
    const job = editing;
    if (saving.has(job.id) || job.annotation.unreadable) return;
    editor.querySelector('.close').disabled = true;
    for (const el of editor.querySelectorAll('input,textarea,button')) el.disabled = true;
    try {
      await save(job, {
        name: $('#versionName').value,
        tags: splitTags($('#versionTags').value),
        note: $('#versionNote').value,
        favorite: $('#versionFavorite').checked,
      });
      editor.close();
    } catch (error) {
      warn($('#versionError'), error.message);
    } finally {
      for (const el of editor.querySelectorAll('input,textarea,button')) el.disabled = false;
    }
  };
  editor.addEventListener('cancel', (event) => {
    if (saving.has(editing?.id)) event.preventDefault();
  });
  return { inputs, remember };
}
