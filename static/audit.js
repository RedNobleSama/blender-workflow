// Read-only checks use the exact triangle order of the inspected parent GLB.
// Changing scale, selection or orientation invalidates both results and late replies.
const $ = (q) => document.querySelector(q);
const buttons = Array.from(document.querySelectorAll('#auditHits button'));
const titles = { 1: '拓扑异常', 2: '疑似自交', 4: '疑似薄处' };
export function createAudit({ request, getViewer, showAssembly, update }) {
  const panel = $('#deepCheck'),
    run = $('#audit'),
    note = $('#auditNotes'),
    wall = $('#wall');
  let job,
    key = '',
    params,
    flags,
    marked = 0,
    index = 0,
    count = 0,
    revision = 0;
  let pending = false,
    ready = false,
    afterChosen = false;
  function clearMarks() {
    if (marked) getViewer()?.mark(null, 0);
    marked = 0;
    $('#issueNavigator').hidden = true;
    for (const b of buttons) b.setAttribute('aria-pressed', 'false');
  }
  function reset() {
    revision++;
    clearMarks();
    note.hidden = $('#auditHits').hidden = true;
    $('#auditSummary').textContent = '自交 · 薄处 · 拓扑';
    $('#auditSummary').classList.remove('issue');
    flags = null;
    run.textContent = '检查当前模型';
    pending = false;
    key = '';
  }
  function init(source, settings) {
    reset();
    job = source;
    panel.open = false;
    afterChosen = false;
    wall.value = settings?.wall || source.finish?.wall || 1;
    $('#auditAfter').checked = !!settings?.wall;
  }
  let overview = false;
  function goto(next) {
    overview = false;
    $('#regionHome').textContent = '全貌';
    if (!count) return;
    index = (next + count) % count;
    getViewer().region(index);
    $('#regionIndex').textContent = index + 1 + ' / ' + count;
  }
  function mark(kind) {
    if (kind === marked) {
      clearMarks();
      return;
    }
    clearMarks();
    if (!flags || !ready) return;
    showAssembly();
    count = getViewer().mark(flags, kind);
    if (!count) {
      getViewer().mark(null, 0);
      return;
    }
    marked = kind;
    for (const b of buttons) b.setAttribute('aria-pressed', String(Number(b.dataset.issue) === kind));
    $('#issueNavigator').hidden = false;
    $('#regionName').textContent = titles[kind];
    $('#previousRegion').disabled = $('#nextRegion').disabled = count === 1;
    goto(0);
  }
  function info(message) {
    note.textContent = message;
    note.hidden = false;
  }
  function render(result) {
    flags = Uint8Array.from(atob(result.flags), (c) => c.charCodeAt(0));
    const counts = [result.topology_faces, result.intersection_faces, result.thin_faces];
    buttons.forEach((b, i) => {
      b.querySelector('b').textContent =
        i === 2 && !result.sampled_faces ? '未采样' : counts[i].toLocaleString() + ' 面';
      b.dataset.hits = counts[i];
      b.disabled = !counts[i] || !ready;
    });
    $('#auditHits').hidden = false;
    const hits = counts.some(Boolean);
    const partial = result.sampled_faces < result.selected;
    $('#auditSummary').textContent = hits ? '有待复核区域' : partial ? '部分已检查' : '未命中异常';
    $('#auditSummary').classList.toggle('issue', hits || partial);
    const hints = [];
    if (result.min_sample_mm !== null) hints.push('最小采样距离 ' + result.min_sample_mm + ' mm。');
    if (result.intersection_pairs) hints.push('疑似相交 ' + result.intersection_pairs + ' 对。');
    if (partial) hints.push('开放或方向异常的部件不测薄处。');
    if (hits && ready) hints.push('点下方项目逐处定位。');
    if (!hits) hints.push('本次筛查未发现异常。');
    info(hints.join(' '));
    run.textContent = '重新检查';
    if (!afterChosen) $('#auditAfter').checked = true;
    if (hits && ready) mark([1, 2, 4][counts.findIndex((n) => n > 0)]);
    if (panel.open) panel.scrollIntoView({ block: 'nearest' });
  }
  function sync(values, valid, webgl) {
    ready = webgl;
    const { digest, keep, pose, axis, mm } = values;
    params = { digest, keep, pose, axis, mm, wall: wall.valueAsNumber };
    const next = JSON.stringify(params);
    if (next !== key) {
      reset();
      key = next;
    }
    const ok = wall.validity.valid && Number.isFinite(params.wall);
    run.disabled = pending || !ok || !valid;
    if (flags) buttons.forEach((b) => (b.disabled = !ready || !Number(b.dataset.hits)));
    return !ok && $('#auditAfter').checked ? '请指定 0.01 到 2000 mm 的薄处阈值。' : '';
  }
  run.onclick = async () => {
    if (pending) return;
    const v = ++revision;
    clearMarks();
    pending = true;
    run.disabled = true;
    update();
    run.textContent = '检查中…';
    $('#auditHits').hidden = true;
    info('Blender 正在检查所选部件…');
    try {
      const result = await request('/api/jobs/' + job.id + '/audit', params);
      if (v !== revision) return;
      if (result.digest !== params.digest) throw new Error('模型已更改，请重新打开。');
      render(result);
    } catch (e) {
      if (v !== revision) return;
      info(e.message);
      run.textContent = '重试';
      $('#auditSummary').textContent = '检查未完成';
    } finally {
      if (v === revision) {
        pending = false;
        update();
      }
    }
  };
  for (const b of buttons) b.onclick = () => mark(Number(b.dataset.issue));
  $('#exitRegion').onclick = clearMarks;
  $('#regionHome').onclick = () => {
    if (overview) return goto(index);
    getViewer()?.home();
    overview = true;
    $('#regionHome').textContent = '定位';
  };
  $('#regionZoom').onclick = () => {
    if (overview) goto(index);
    getViewer()?.zoom(1.8);
  };
  $('#nextRegion').onclick = () => goto(index + 1);
  $('#previousRegion').onclick = () => goto(index - 1);
  wall.oninput = update;
  $('#auditAfter').onchange = () => {
    afterChosen = true;
    update();
  };
  return {
    sync,
    init,
    clearMarks,
    reset,
    wall: () => ($('#auditAfter').checked ? wall.valueAsNumber : null),
    checking: () => pending,
  };
}
