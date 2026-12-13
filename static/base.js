import { paintSection } from './viewer.min.js?v=15';

const $ = (q) => document.querySelector(q);
const panel = $('#basePanel'),
  range = $('#baseRange'),
  depth = $('#baseDepth'),
  presets = Array.from(document.querySelectorAll('#basePresets button')),
  apply = $('#applyBase'),
  summary = $('#baseSummary'),
  status = $('#baseStatus'),
  view = $('#viewBase');
const area = (v) => (v > 0 && v < 0.01 ? '< 0.01' : v.toFixed(2));

// A preview is read-only. Any consent to trim is scoped to the chosen parts
// and orientation. Never issue a finish request on a preview response.
export function createBase({ request, update, look }) {
  let source,
    timer,
    key,
    selection,
    result,
    error,
    revision = 0;
  function reset() {
    revision++;
    clearTimeout(timer);
    source = key = selection = result = error = null;
    panel.open = false;
    apply.checked = false;
    $('#baseMap').hidden = true;
    status.textContent = '';
    summary.textContent = '预览截面 · 未启用';
  }
  function init(job, saved) {
    reset();
    source = job;
    depth.value = saved?.base_mm ?? 0.5;
    panel.open = apply.checked = !!saved?.base_mm;
  }
  function preview(nextKey, params, problem) {
    const id = ++revision;
    key = nextKey;
    clearTimeout(timer);
    result = null;
    error = problem;
    if (problem || !nextKey) return;
    timer = setTimeout(async () => {
      try {
        const response = await request('/api/jobs/' + source.id + '/base', params);
        if (id !== revision) return;
        if (
          response.digest !== params.digest ||
          response.base_mm !== params.base_mm ||
          !response.rings?.length ||
          !response.dimensions_mm ||
          !response.area_mm2
        )
          throw new Error('截面无效，请调整切平深度。');
        result = response;
      } catch (e) {
        if (id === revision) error = e.message;
      } finally {
        if (id === revision) update();
      }
    }, 120);
  }
  function sync(config, dims, valid, closed, ready) {
    if (!source) return {};
    const { digest, keep, pose, axis, mm } = config;
    const chosen = JSON.stringify([pose, keep]);
    if (selection && selection !== chosen) apply.checked = false;
    selection = chosen;
    const d = depth.valueAsNumber;
    const selected = panel.open || apply.checked;
    const step = 0.01;
    const limit = valid ? (Math.ceil(dims[2] * 100 - 1e-7) - 1) / 100 : 0;
    depth.max = Math.max(step, limit);
    range.max = Math.min(
      Math.max(step, limit),
      Math.max(5, Number.isFinite(d) ? d : 0, Math.round(dims[2] * 10) / 100 || 0),
    );
    range.value = Number.isFinite(d) ? d : step;
    for (const button of presets) {
      button.disabled = !closed || Number(button.dataset.value) > limit;
      button.setAttribute('aria-pressed', String(Number(button.dataset.value) === d));
    }
    depth.disabled = range.disabled = !closed || !valid || limit < step;
    const problem = !closed
      ? '请先修复或排除未闭合的部件。'
      : !valid
        ? '请先设置有效的模型尺寸。'
        : limit < step
          ? '模型高度不足，请调大成品尺寸。'
          : !(d >= step && d <= limit)
            ? '请输入 0.01 到 ' + limit + ' mm 之间的深度。'
            : '';
    const params = {
      digest,
      keep,
      pose,
      axis,
      mm,
      base_mm: d,
      ...(config.repair ? { repair: config.repair } : {}),
    };
    const nextKey = selected ? JSON.stringify([params, problem]) : null;
    if (nextKey !== key) preview(nextKey, params, problem);
    const waiting = selected && !error && !result;
    summary.textContent = apply.checked
      ? Number.isFinite(d)
        ? '切平 ' + d + ' mm'
        : '待调整'
      : panel.open
        ? '仅预览'
        : '预览截面 · 未启用';
    summary.classList.toggle('issue', !!error && apply.checked);
    summary.classList.toggle('selected', apply.checked && !error);
    apply.disabled = !apply.checked && !result;
    $('#baseMap').hidden = !result;
    view.hidden = !ready;
    status.classList.toggle('issue', !!error);
    status.textContent = error || (waiting ? '计算截面中…' : '');
    if (result) {
      const {
        area_mm2: amount,
        patches,
        holes,
        dimensions_mm: actual,
        patch_areas: sizes,
      } = result;
      paintSection($('#basePlot'), result.rings, dims[0] / dims[1]);
      $('#baseArea').value = area(amount);
      $('#basePatches').textContent =
        patches + ' 块底面' + (holes ? ' · ' + holes + ' 处孔洞' : '');
      const parts =
        !sizes || patches < 2
          ? ''
          : '各块面积约 ' +
            sizes.slice(0, 4).map(area).join('、') +
            (patches > 4 ? ' 等' : '') +
            ' mm²。';
      status.textContent =
        '原底面 ' +
        area(result.original_mm2) +
        ' mm²。' +
        parts +
        '预计成品 ' +
        actual.map((v) => v.toFixed(2)).join(' × ') +
        ' mm。' +
        (config.ratio < 100 ? '预览未减面，实际先减面再切平。' : '') +
        (d / dims[2] > 0.1 ? '切去高度超过 10%，请检查外形。' : '');
    }
    return {
      applied: apply.checked,
      error: apply.checked && error ? error : '',
      waiting: apply.checked && waiting,
      dimensions: apply.checked && result ? result.dimensions_mm : null,
      section: panel.open ? result : null,
      portion: result ? d / dims[2] : 0,
    };
  }
  function changed() {
    if (source) update();
  }
  range.oninput = () => {
    depth.value = range.value;
    changed();
  };
  depth.oninput = changed;
  for (const button of presets)
    button.onclick = () => {
      depth.value = button.dataset.value;
      changed();
    };
  apply.onchange = changed;
  panel.ontoggle = () => {
    if (!source) return;
    changed();
    if (panel.open) panel.scrollIntoView({ block: 'nearest' });
  };
  view.onclick = look;
  return { reset, init, sync, depth: () => (apply.checked ? depth.valueAsNumber : null) };
}
