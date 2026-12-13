// The browser only chooses stable loop IDs. The server computes and signs each
// complete plan, including auto-cleanup, in the user's pre-cut physical frame.
const $ = (q) => document.querySelector(q);
const fmt = (v) => v.toLocaleString('zh-CN');
const actions = {
  merged_vertices: '合并重合点',
  removed_degenerate: '清除退化面',
  removed_duplicates: '清除重复面',
  reoriented_faces: '校正朝向',
  filled_loops: '补洞',
  added_faces: '新增面',
};

export function createRepair({ request, update, look }) {
  const panel = $('#repairPanel'),
    limit = $('#repairLimit'),
    apply = $('#applyRepair'),
    summary = $('#repairSummary'),
    status = $('#repairStatus'),
    list = $('#repairList');
  let job,
    timer,
    rev = 0,
    frame,
    key,
    plan,
    error,
    waiting,
    webgl,
    focus,
    restore;
  const fill = new Set();
  function reset() {
    clearTimeout(timer);
    rev++;
    job = key = frame = plan = restore = focus = null;
    error = '';
    waiting = false;
    fill.clear();
    list.replaceChildren();
    $('#repairLegend').hidden = true;
    apply.checked = false;
    apply.disabled = true;
  }
  function init(source, saved, automatic) {
    reset();
    job = source;
    restore = saved?.repair;
    panel.open = !!restore || automatic;
    limit.value = restore?.max_mm || 4;
    for (const id of restore?.fill || []) fill.add(id);
  }
  function select(holes) {
    restore = null;
    fill.clear();
    for (const id of holes) fill.add(id);
    if (!fill.size) apply.checked = false;
    update();
  }
  function rows() {
    const top = list.scrollTop;
    const active = document.activeElement?.dataset?.loop;
    list.replaceChildren();
    for (const [i, h] of (plan?.holes || []).entries()) {
      const row = document.createElement('div'),
        label = document.createElement('label'),
        box = document.createElement('input'),
        title = document.createElement('span'),
        copy = document.createElement('span'),
        reason = document.createElement('small'),
        locate = document.createElement('button');
      row.className = 'repairHole';
      row.dataset.id = h.id;
      row.dataset.state = h.reason ? 'blocked' : h.selected ? 'picked' : 'open';
      box.type = 'checkbox';
      box.dataset.loop = h.id;
      box.disabled = !!h.reason;
      box.checked = h.selected;
      box.onchange = () =>
        select(box.checked ? [...fill, h.id] : [...fill].filter((id) => id !== h.id));
      title.textContent =
        '边界 ' + String(i + 1).padStart(2, '0') + ' · ' + h.span_mm.toFixed(2) + ' mm';
      reason.textContent =
        h.reason ||
        (h.part === 0 ? '主体' : '部件 ' + (h.part + 1)) +
          ' · ' +
          h.sides +
          ' 条边 · ' +
          h.area_mm2.toFixed(2) +
          ' mm²';
      copy.append(title, reason);
      label.append(box, copy);
      locate.type = 'button';
      locate.className = 'border';
      locate.setAttribute('aria-label', '定位边界 ' + (i + 1));
      locate.onclick = () => {
        focus = focus === h.id ? null : h.id;
        look();
        update();
      };
      row.append(label, locate);
      list.append(row);
    }
    list.scrollTop = top;
    if (active) list.querySelector('[data-loop="' + active + '"]')?.focus({ preventScroll: true });
  }
  function begin(next, params, problem) {
    key = next;
    const id = ++rev;
    clearTimeout(timer);
    error = problem;
    waiting = !!next && !error;
    if (!waiting) {
      plan = null;
      return;
    }
    timer = setTimeout(async () => {
      try {
        const data = await request('/api/jobs/' + job.id + '/repair', params);
        if (id !== rev) return;
        if (
          data.digest !== params.digest ||
          !data.signature ||
          !Array.isArray(data.holes) ||
          data.holes.filter((h) => h.selected).length !== fill.size ||
          data.holes.some((h) => h.selected !== fill.has(h.id)) ||
          (restore && restore.signature !== data.signature)
        )
          throw new Error('修复预览已变化，请重新选择要填补的边界。');
        plan = data;
        apply.checked = plan.changed && (!!restore || apply.checked);
        restore = null;
        rows();
      } catch (e) {
        if (id !== rev) return;
        plan = restore = null;
        apply.checked = false;
        error = e.message;
      } finally {
        if (id === rev) {
          waiting = false;
          update();
        }
      }
    }, 150);
  }
  function spec() {
    if (!apply.checked || !plan?.changed || waiting || error) return null;
    return { signature: plan.signature, fill: [...fill].sort(), max_mm: plan.max_mm };
  }
  function sync(config, valid, ready) {
    if (!job) return {};
    webgl = ready;
    const { digest, keep, pose, axis, mm } = config;
    const max_mm = limit.valueAsNumber;
    const next = JSON.stringify([digest, keep, pose, axis, mm, max_mm]);
    const problem = !valid
      ? '先设置有效的模型尺寸。'
      : !(max_mm >= 0.01 && max_mm <= 2000)
        ? '请输入 0.01 到 2000 mm 的跨度上限。'
        : '';
    if (frame && next !== frame) {
      fill.clear();
      focus = restore = plan = null;
      apply.checked = false;
    }
    frame = next;
    const scan = panel.open || apply.checked || fill.size || restore;
    const params = { digest, keep, pose, axis, mm, repair: { max_mm, fill: [...fill].sort() } };
    const nextKey = scan ? JSON.stringify([params, problem]) : null;
    if (nextKey !== key) begin(nextKey, params, scan ? problem : '');
    const chosen = spec();
    const holes = plan?.holes || [];
    const eligible = holes.filter((h) => !h.reason);
    apply.disabled = waiting || !plan?.changed;
    $('#rescanRepair').disabled = waiting || !!problem;
    $('#repairHoles').hidden = !holes.length && !fill.size;
    $('#repairList').hidden = !holes.length;
    $('#repairCount').textContent = '已选 ' + fill.size + ' / ' + holes.length + ' 处';
    $('#repairAll').disabled = waiting || eligible.length === fill.size || !eligible.length;
    $('#repairNone').disabled = waiting || !fill.size;
    list.inert = waiting;
    for (const item of list.children) {
      const locate = item.querySelector('button');
      const active = focus === item.dataset.id;
      locate.hidden = !webgl;
      locate.textContent = active ? '全貌' : '定位';
      locate.setAttribute('aria-pressed', String(active));
    }
    $('#repairFacts').hidden = !plan;
    $('#repairActions').hidden = true;
    summary.classList.toggle('on', !!chosen);
    summary.textContent = waiting
      ? '计算中…'
      : error
        ? '待复核'
        : chosen
          ? '已启用'
          : plan
            ? holes.length + ' 处边界'
            : '检查与补洞';
    let message = '';
    if (plan) {
      const { before, after } = plan;
      $('#rimCount').value = fmt(before.boundary_edges) + ' → ' + fmt(after.boundary_edges);
      $('#faceCount').value = fmt(before.triangles) + ' → ' + fmt(after.triangles);
      $('#repairClosed').value = after.closed ? '闭合' : '需检查';
      $('#repairClosed').classList.toggle('ok', after.closed);
      const effects = Object.entries(actions)
        .filter(([k]) => plan.actions[k])
        .map(([k, label]) => label + ' ' + fmt(plan.actions[k]));
      $('#repairActions').textContent = effects.join(' · ');
      $('#repairActions').hidden = !effects.length;
      message = after.closed
        ? plan.changed
          ? chosen
            ? '已应用到新版本方案。打印前将复核自交和薄处。'
            : '预览已闭合。请确认补片位置并勾选下方开关。'
          : '网格已闭合，未发现可清理项。'
        : eligible.length > fill.size
          ? '点击定位检查洞口，按需选择填补。'
          : '仍有异常，暂时只能生成模型。请在 Blender 复核。';
    }
    status.textContent = error || (waiting ? '正在核对边界与拓扑…' : message);
    status.classList.toggle('issue', !!error);
    return {
      chosen,
      after: chosen ? plan.after : null,
      preview: panel.open && !error ? plan : null,
      focus,
      waiting: !!waiting && (!!restore || apply.checked || fill.size > 0),
      error:
        fill.size && !chosen && !waiting ? '请勾选「在新版本中应用修复」，或清空补洞选择。' : '',
    };
  }
  function overview() {
    focus = null;
    update();
  }
  $('#repairAll').onclick = () => select(plan.holes.filter((h) => !h.reason).map((h) => h.id));
  $('#repairNone').onclick = () => select([]);
  $('#repairOverview').onclick = overview;
  $('#rescanRepair').onclick = () => {
    key = null;
    update();
  };
  panel.ontoggle = () => {
    if (!panel.open) focus = null;
    if (job) update();
  };
  limit.oninput = apply.onchange = update;
  return { init, sync, spec, reset, overview };
}
