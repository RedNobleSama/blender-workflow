import { createRepair } from './repair.js?v=15';
import { createAudit } from './audit.js?v=6';
import { createViewer } from './viewer.min.js?v=15';
import { createBase } from './base.js?v=15';

const $ = (q) => document.querySelector(q);
const all = (q) => Array.from(document.querySelectorAll(q));
const fmt = (v) => v.toLocaleString('zh-CN');
const dims = (items) => items.map((x) => x.toFixed(2)).join(' × ') + ' mm';
const axes = ['X', 'Y', 'Z'];
const poses = { upright: [0, 1, 2], back: [0, 2, 1], side: [2, 1, 0], invert: [0, 1, 2] };
const name = (id) => (id === 0 ? '主体' : '部件 ' + (id + 1));
const setNote = (selector, message = '') => {
  const el = $(selector);
  el.hidden = !message;
  el.textContent = message;
};
const icon = (key) => {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg'),
    use = document.createElementNS(ns, 'use');
  svg.classList.add('icon');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '/static/icons.svg#' + key);
  svg.append(use);
  return svg;
};
function decode(encoded, count) {
  if (!encoded) return null;
  const bytes = atob(encoded);
  if (bytes.length !== 2 * count) throw new Error('部件索引长度异常，请重新加载。');
  const ids = new Uint16Array(count);
  for (let i = 0; i < count; i++)
    ids[i] = bytes.charCodeAt(2 * i) | (bytes.charCodeAt(2 * i + 1) << 8);
  return ids;
}

// Blender coordinates. All available poses are axis permutations with signs.
// Use the selected bounds, including gaps between disconnected components.
function measure(selected, pose, axis, mm) {
  const order = poses[pose];
  const span = order.map(
    (i) => Math.max(...selected.map((p) => p.high[i])) - Math.min(...selected.map((p) => p.low[i])),
  );
  const ref = axis === 'max' ? Math.max(...span) : span[axes.indexOf(axis.toUpperCase())];
  const k = mm / ref;
  const result = span.map((v) => v * k);
  const bottom = (p) => (pose === 'upright' ? p.low[2] : -p.high[order[2]]);
  const floor = Math.min(...selected.map(bottom));
  const gap = (p) => (bottom(p) - floor) * k;
  const error =
    !Number.isFinite(mm) || mm < 1 || mm > 2000
      ? '目标尺寸应在 1 至 2000 毫米之间。'
      : ref <= 1e-9
        ? '此方向没有厚度，请更换尺寸基准。'
        : Math.max(...result) > 2000.0001
          ? '等比缩放后最长边超过 2000 毫米。'
          : '';
  return { result, gap, error, floor, scale: k };
}

export function createFinish({ request, select, fileURL, toast, makeLink, openTrials }) {
  const dialog = $('#finisher'),
    form = $('#finishForm'),
    host = $('#partCanvas'),
    bedInputs = all('#bedDims input');
  let job,
    report,
    ids,
    viewer,
    ready = false,
    posting = false,
    session = 0;
  let pose,
    ratio,
    retained,
    focus = -1,
    solo = false,
    rows = [],
    requestedPrint = true,
    riskMode = false,
    riskSettings = null,
    lastView = '',
    repairState = {},
    baseState = {};
  const repair = createRepair({
    request,
    update,
    look: () => {
      focus = -1;
      solo = riskMode = false;
      audit.clearMarks();
      $('#basePanel').open = false;
      viewer?.basePreview(null);
    },
  });
  const base = createBase({
    request,
    update,
    look: () => {
      audit.clearMarks();
      focus = -1;
      solo = riskMode = false;
      $('#partWire').setAttribute('aria-pressed', 'false');
      viewer?.wire(false);
      preview();
      viewer?.underside();
    },
  });
  const audit = createAudit({
    request,
    update,
    getViewer: () => viewer,
    showAssembly: () => {
      focus = -1;
      solo = riskMode = false;
      $('#basePanel').open = false;
      $('#repairPanel').open = false;
      viewer?.basePreview(null);
      viewer?.repairPreview(null, null);
      preview();
    },
  });
  const postingState = () => {
    $('#commitFinish').disabled =
      posting ||
      audit.checking() ||
      repairState.waiting ||
      baseState.waiting ||
      !$('#finishError').hidden;
    $('#finisher .close').disabled = posting;
    $('#finishSettings').inert = posting;
    form.setAttribute('aria-busy', String(posting));
  };
  function values() {
    return {
      ...(repair.spec() ? { repair: repair.spec() } : {}),
      digest: report.digest,
      keep: report.parts.filter((p) => retained.has(p.id)).map((p) => p.id),
      pose,
      ratio,
      texture: Number($('#textureSize').value),
      wall: audit.wall(),
      base_mm: base.depth(),
      axis: $('#fitAxis').value,
      mm: $('#sizeMm').valueAsNumber,
      package: !$('#package').disabled && $('#package').checked,
      bed: bedInputs.every((el) => !el.value && !el.validity.badInput)
        ? null
        : bedInputs.map((el) => el.valueAsNumber),
    };
  }
  function preview() {
    if (!report) return;
    const visible = solo ? [focus] : [...retained].sort((a, b) => a - b);
    $('#partScene').textContent = solo
      ? '单独查看 · ' + name(focus)
      : focus >= 0
        ? '定位 · ' + name(focus)
        : '部件预览';
    $('#exitSolo').hidden = !solo;
    for (const [i, row] of rows.entries()) {
      row.container.classList.toggle('picked', i === focus);
      row.locate.setAttribute('aria-pressed', String(i === focus && !solo));
      row.isolate.setAttribute('aria-pressed', String(i === focus && solo));
      row.isolate.title = i === focus && solo ? '返回组合' : '单独查看 ' + name(i);
      row.isolate.setAttribute('aria-label', row.isolate.title);
    }
    $('#repairLegend').hidden = true;
    if (!ready) return;
    const key = [
      pose,
      focus,
      solo,
      riskMode,
      riskMode ? riskSettings?.floor : null,
      riskMode ? riskSettings?.scale : null,
      ...visible,
    ].join('|');
    if (key !== lastView) {
      viewer.parts(ids, visible, pose, riskMode ? -1 : focus, solo);
      $('#overhang').setAttribute('aria-pressed', String(riskMode));
      $('#riskNote').hidden = !riskMode;
      if (riskMode) {
        const stats = viewer.slope(riskSettings);
        $('#riskLabel').textContent =
          (solo ? '单件' : '') + '悬垂面积约 ' + stats.percent.toFixed(2) + '%';
        $('#riskLabel').title =
          '相对竖直面向下倾斜超过 45° 且中心高于底面 0.2 mm。仅作几何提示，请在切片中复核。';
        $('#riskLabel').dataset.triangles = stats.triangles;
      }
      lastView = key;
    }
    const showBase =
      baseState.section &&
      !solo &&
      !riskMode &&
      focus < 0 &&
      $('#partWire').getAttribute('aria-pressed') !== 'true' &&
      $('#issueNavigator').hidden;
    const showRepair =
      !showBase &&
      !solo &&
      !riskMode &&
      focus < 0 &&
      $('#issueNavigator').hidden &&
      repairState.preview?.holes.length;
    viewer.repairPreview(
      showRepair ? repairState.preview : null,
      showRepair ? repairState.focus : null,
    );
    $('#repairLegend').hidden = !showRepair;
    if (showRepair) {
      $('#partScene').textContent = repairState.focus ? '边界定位' : '补洞预览';
      $('#repairOverview').hidden = !repairState.focus;
    }
    viewer.basePreview(showBase ? baseState.section : null, baseState.portion);
    if (showBase) $('#partScene').textContent = '切平预览 · ' + baseState.section.base_mm + ' mm';
  }
  function locate(id, isolate) {
    audit.clearMarks();
    if (!isolate) riskMode = false;
    if (focus === id && solo === isolate) {
      focus = -1;
      solo = false;
    } else {
      focus = id;
      solo = isolate;
    }
    preview();
  }
  function changeKeep(next) {
    if (!next.size) {
      setNote('#finishError', '至少保留一个部件。');
      return;
    }
    retained = next;
    focus = -1;
    solo = false;
    update();
  }
  function rowFor(p) {
    const id = p.id,
      container = document.createElement('div');
    container.className = 'partRow';
    const check = document.createElement('input'),
      locateBtn = document.createElement('button'),
      isolate = document.createElement('button');
    check.type = 'checkbox';
    check.setAttribute('aria-label', '保留' + name(id));
    check.onchange = () => {
      const next = new Set(retained);
      if (check.checked) next.add(id);
      else next.delete(id);
      changeKeep(next);
    };
    locateBtn.type = isolate.type = 'button';
    locateBtn.title = '在预览中高亮' + name(id);
    locateBtn.className = 'locate';
    locateBtn.onclick = () => locate(id, false);
    const label = document.createElement('b'),
      count = document.createElement('small'),
      flag = document.createElement('span');
    label.textContent = name(id);
    count.textContent = fmt(p.triangles) + ' 面';
    locateBtn.append(label, flag, count);
    isolate.append(icon('scan-eye'));
    isolate.className = 'isolate';
    isolate.onclick = () => locate(id, true);
    container.append(check, locateBtn, isolate);
    return { container, check, locate: locateBtn, isolate, flag };
  }
  function diagnoses(selected, closed) {
    $('#meshHealth').replaceChildren(
      icon(closed ? 'circle-check' : 'circle-alert'),
      closed ? '网格闭合' : '拓扑需检查',
    );
    $('#meshHealth').classList.toggle('issue', !closed);
    $('#meshCount').textContent = fmt(selected.reduce((n, p) => n + p.triangles, 0)) + ' 三角面';
    const stats = [
      ['边界边', 'boundary_edges'],
      ['非流形边', 'non_manifold_edges'],
      ['方向异常边', 'inconsistent_edges'],
      ['异常顶点', 'split_vertices'],
      ['退化面', 'degenerate_faces'],
      ['体积方向异常', null],
    ];
    const fields = [];
    for (const [label, key] of stats) {
      const a = document.createElement('dt'),
        b = document.createElement('dd');
      a.textContent = label;
      const n = selected.reduce((n, p) => n + (key ? p[key] : Number(p.volume <= 0)), 0);
      b.textContent = fmt(n);
      b.className = n ? 'issue' : '';
      fields.push(a, b);
    }
    $('#diagnosticFacts').replaceChildren(...fields);
  }
  function update() {
    if (!report) return;
    const config = values();
    const { axis, mm, bed, keep } = config;
    const selected = keep.map((i) => report.parts[i]);
    const sourceClosed = selected.every((p) => p.closed);
    const { result: uncut, gap, error, floor, scale } = measure(selected, pose, axis, mm);
    repairState = repair.sync(config, !error, ready);
    if (repairState.chosen) config.repair = repairState.chosen;
    else delete config.repair;
    const closed = repairState.after?.closed ?? sourceClosed;
    const enforce = !!config.repair && closed && requestedPrint;
    const after = $('#auditAfter');
    if (enforce && !after.disabled) after.dataset.manual = String(after.checked);
    if (enforce) after.checked = true;
    else if (after.disabled) after.checked = after.dataset.manual === 'true';
    after.disabled = enforce;
    $('#auditAfterText').textContent = enforce
      ? '修复后导出打印文件需复核自交和薄处'
      : '生成后对新网格再检查一次';
    baseState = base.sync(config, uncut, !error, closed, ready);
    const result = baseState.dimensions || uncut;
    $('#footprint .measureLabel span').textContent = baseState.applied ? '切平后预估' : '成品预估';
    riskSettings = sourceClosed && !error ? { pose, floor, scale } : null;
    $('#overhang').disabled = !riskSettings;
    if (!riskSettings) riskMode = false;
    const auditError = audit.sync(config, !error, ready);
    $('#textureNote').hidden = !config.texture;
    const main = selected[0];
    const canReduce = main.triangles >= 100;
    if (!canReduce) ratio = 100;
    const estimate =
      repairState.after && ratio === 100
        ? repairState.after.triangles
        : Math.round((main.triangles * ratio) / 100) +
          selected.slice(1).reduce((n, p) => n + p.triangles, 0);
    $('#estimate').textContent =
      (baseState.applied ? '裁前 ' : '') + (ratio === 100 ? '' : '约 ') + fmt(estimate) + ' 面';
    $('#ratioNote').textContent = canReduce
      ? '仅对「' + name(main.id) + '」减面。预览保留原始细节，生成后可对比。'
      : '选中部件均不足 100 面，保留原有细节。';
    for (const b of all('#ratio button')) {
      const v = Number(b.dataset.value);
      b.disabled = !canReduce && v !== 100;
      b.setAttribute('aria-pressed', String(v === ratio));
    }
    for (const b of all('#pose button'))
      b.setAttribute('aria-pressed', String(b.dataset.value === pose));
    $('#keepCount').textContent = keep.length + ' / ' + rows.length;
    $('#keepMain').hidden = $('#keepAll').hidden = rows.length === 1;
    $('#keepMain').disabled = keep.length === 1 && keep[0] === 0;
    $('#keepAll').disabled = keep.length === rows.length;
    let floating = 0;
    rows.forEach(({ container, check, locate, flag, isolate }, i) => {
      const included = retained.has(i);
      check.checked = included;
      check.disabled = included && keep.length === 1;
      container.classList.toggle('excluded', !included);
      const p = report.parts[i];
      const height = gap(p);
      const airborne = included && !error && height > 0.01;
      if (airborne) floating++;
      locate.disabled = !included || !ready || rows.length === 1;
      isolate.hidden = rows.length === 1 || !ready;
      flag.textContent = !included
        ? '已排除'
        : !p.closed
          ? '需检查'
          : airborne
            ? '悬空 ' + height.toFixed(1) + ' mm'
            : '';
      flag.title = airborne ? '此部件底部距组合最低点的距离' : '';
    });
    diagnoses(selected, sourceClosed);
    $('#package').disabled = !closed;
    $('#package').checked = closed && requestedPrint;
    $('#publishList').textContent =
      (config.repair ? '修复 · ' : '') +
      (baseState.applied ? '切平 · ' : '') +
      (closed && requestedPrint ? '3MF + STL' : 'BLEND + GLB');
    $('#packageNote').textContent = !closed
      ? '先在「网格修复」中预览，或排除异常部件。可单独生成模型。'
      : enforce
        ? '导出前自动复核修复成品。如发现疑似自交，仅保留模型和报告。'
        : $('#package').checked
          ? '仅含几何。导入 Bambu Studio 后选择机型、耗材与支撑。'
          : '仅保存 Blender 工程、带材质的 GLB 与检查报告。';
    axes.forEach(
      (a, i) =>
        ($('#dim' + a).value =
          error || baseState.waiting || baseState.error ? '—' : result[i].toFixed(2)),
    );
    const invalidBed = bed && bed.some((v) => !Number.isFinite(v) || v < 1 || v > 5000);
    const outside =
      !error && bed && !invalidBed ? axes.filter((_, i) => result[i] > bed[i] + 0.001) : [];
    $('#checkBed span').textContent = invalidBed
      ? '待填完整'
      : outside.length
        ? '超出 ' + outside.join('、')
        : bed && !error
          ? '尺寸范围内'
          : '可选';
    $('#checkBed span').classList.toggle('issue', !!invalidBed || !!outside.length);
    const warnings = [];
    if (floating)
      warnings.push(
        (baseState.applied ? '裁前 ' : '') + floating + ' 个部件悬空，检查是否保留或添加支撑。',
      );
    if (outside.length) warnings.push(outside.join('、') + ' 超出可用空间，请缩小或调整方向。');
    setNote('#partWarnings', warnings.join(' '));
    $('#footprint').classList.toggle('issue', !!outside.length);
    $('#footprint').title = warnings.join(' ') || '按全部保留部件计算，减面后以导出实测为准';
    setNote(
      '#finishError',
      error ||
        repairState.error ||
        baseState.error ||
        auditError ||
        (invalidBed ? '请填写完整的可用空间（1 至 5000 mm），或全部清空。' : ''),
    );
    postingState();
    preview();
  }
  function start(reportData, saved) {
    report = reportData;
    ids = decode(report.vertex_parts, report.vertices);
    rows = report.parts.map(rowFor);
    $('#partsList').replaceChildren(...rows.map((row) => row.container));
    $('#partsList').scrollTop = 0;
    form.reset();
    const same = saved?.digest === report.digest;
    $('#auditAfter').disabled = false;
    audit.init(job, same ? saved : null);
    repair.init(job, same ? saved : null, !report.closed);
    base.init(job, same ? saved : null);
    retained = new Set(same ? saved.keep : report.parts.map((p) => p.id));
    pose = same ? saved.pose : 'upright';
    ratio = same ? saved.ratio : 100;
    // Reopening a finished model starts at its physical size, never 2 Blender units.
    const actual = job.result?.dimensions_mm;
    $('#sizeMm').value = same ? saved.mm : actual ? Math.max(...actual) : 80;
    $('#fitAxis').value = same ? saved.axis : 'max';
    const canBake = report.colors && !report.texture;
    $('#textureLine').hidden = !report.colors && !report.texture;
    $('#existingTexture').hidden = !report.texture;
    $('#textureSize').hidden = !canBake;
    $('#textureSize').value = canBake ? (same ? saved.texture || 0 : job.finish?.texture || 0) : 0;
    requestedPrint = same ? saved.package : true;
    riskMode = false;
    $('#riskNote').hidden = true;
    $('#overhang').setAttribute('aria-pressed', 'false');
    const bed = same ? saved.bed : job.finish?.bed;
    $('#checkBed').open = !!bed;
    if (bed) bedInputs.forEach((el, i) => (el.value = bed[i]));
    $('#diagnosis').open = false;
    focus = -1;
    solo = false;
    lastView = '';
    $('#finishLoading').hidden = true;
    $('#finishBody').hidden = false;
    $('#finishSettings').scrollTop = 0;
    $('#partWire').setAttribute('aria-pressed', 'false');
    $('#overhang').hidden = $('#partHome').hidden = $('#partWire').hidden = true;
    setNote('#benchMessage', '载入三维预览…');
    update();
  }
  async function open(source, saved, diagnose = false) {
    if (dialog.open) return;
    const revision = ++session;
    job = source;
    $('#finishName').textContent = job.annotation?.name || job.title;
    $('#finishLoading').textContent = '正在检查网格…';
    $('#finishLoading').hidden = false;
    $('#finishBody').hidden = true;
    dialog.showModal();
    try {
      const data = await request('/api/jobs/' + job.id + '/inspect');
      if (revision !== session) return;
      const handoff = job.canvas?.handoff;
      const defaults =
        !saved && handoff && !diagnose
          ? {
              digest: data.digest,
              keep: data.parts.map((p) => p.id),
              ratio: 100,
              mm: handoff.mm,
              axis: handoff.axis,
              pose: handoff.pose,
              wall: handoff.wall,
              package: handoff.package,
            }
          : null;
      start(data, saved || defaults);
    } catch (e) {
      if (revision === session) $('#finishLoading').textContent = e.message;
      return;
    }
    try {
      viewer ??= createViewer(host);
      const model = await viewer.load(fileURL(job, 'model.glb'));
      if (revision !== session || !model) return;
      if (model.vertices !== report.vertices) throw new Error('网格已变化。');
      ready = true;
      $('#overhang').hidden = $('#partHome').hidden = $('#partWire').hidden = false;
      setNote('#benchMessage');
      update();
    } catch (e) {
      if (revision !== session) return;
      console.warn(e);
      ready = false;
      viewer?.clear();
      setNote('#benchMessage', '三维预览不可用，仍可通过部件列表修整。');
    }
    if (diagnose && revision === session) {
      $('#deepCheck').open = true;
      $('#deepCheck').scrollIntoView({ block: 'nearest' });
      $('#audit').click();
    }
  }
  dialog.addEventListener('cancel', (e) => {
    if (posting) e.preventDefault();
  });
  dialog.addEventListener('close', () => {
    session++;
    audit.reset();
    repair.reset();
    repairState = {};
    base.reset();
    baseState = {};
    report = ids = undefined;
    ready = false;
    rows = [];
    $('#partsList').replaceChildren();
    viewer?.clear();
  });
  let down;
  host.addEventListener('pointerdown', (e) => {
    down = [e.clientX, e.clientY];
  });
  host.addEventListener('pointerup', (e) => {
    if (!ready || !ids || solo || !down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4)
      return;
    const id = viewer.partAt(e);
    locate(id, false);
    if (id >= 0) rows[id].container.scrollIntoView({ block: 'nearest' });
  });
  $('#keepMain').onclick = () => changeKeep(new Set([0]));
  $('#keepAll').onclick = () => changeKeep(new Set(report.parts.map((p) => p.id)));
  $('#exitSolo').onclick = () => locate(focus, true);
  $('#partHome').onclick = () => {
    repair.overview();
    viewer?.home();
  };
  $('#underView').onclick = () => viewer.underside();
  $('#overhang').onclick = () => {
    audit.clearMarks();
    riskMode = !riskMode;
    if (!solo) focus = -1;
    preview();
    if (riskMode) viewer.underside();
    else viewer.home();
  };
  $('#partWire').onclick = () => {
    const b = $('#partWire'),
      active = b.getAttribute('aria-pressed') !== 'true';
    b.setAttribute('aria-pressed', String(active));
    viewer?.wire(active);
    preview();
  };
  for (const b of all('#ratio button'))
    b.onclick = () => {
      ratio = Number(b.dataset.value);
      update();
    };
  for (const b of all('#pose button'))
    b.onclick = () => {
      pose = b.dataset.value;
      update();
    };
  $('#package').oninput = () => {
    requestedPrint = $('#package').checked;
    update();
  };
  for (const field of [$('#fitAxis'), $('#sizeMm'), $('#textureSize'), ...bedInputs])
    field.oninput = update;
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!report || posting) return;
    update();
    if ($('#commitFinish').disabled) return;
    posting = true;
    postingState();
    try {
      const child = await request('/api/jobs/' + job.id + '/finish', values());
      dialog.close();
      select(child, false);
    } catch (e) {
      setNote('#finishError', e.message);
    } finally {
      posting = false;
      postingState();
      if (dialog.open && !baseState.error && !repairState.waiting && !repairState.error)
        $('#commitFinish').disabled = false;
    }
  };

  // Local, explicit hand-off only. A missing GUI never prevents file downloads.
  function handoff(source, available) {
    const j = source,
      r = j.result;
    $('#printThumb').src = fileURL(j, 'preview.png');
    $('#printDims').textContent = dims(r.dimensions_mm);
    $('#printStats').textContent = fmt(r.triangles) + ' 面 · ' + r.parts + ' 个部件 · 仅几何';
    const notes = [];
    const check = r.print_review;
    setNote(
      '#repairReview',
      check
        ? '修复复核 · ' +
            (check.state === 'screened' ? '所测几何项目未命中异常' : '仍需核对') +
            ' · ' +
            (r.audit?.intersection_pairs || 0) +
            ' 对疑似自交 · ' +
            (r.audit?.thin_faces || 0) +
            ' 个疑似薄面' +
            (check.unchecked.length ? '。' + check.unchecked.join('。') : '')
        : '',
    );
    if (r.audit?.intersection_pairs)
      notes.push('疑似相交 ' + r.audit.intersection_pairs + ' 对，请在 Blender 中复核。');
    if (r.audit?.thin_faces)
      notes.push(
        r.audit.thin_faces + ' 个面命中 ' + r.audit.wall_mm + ' mm 薄处筛查，请检查壁厚。',
      );
    setNote(
      '#actualBase',
      r.base
        ? '底面 ' +
            r.base.area_mm2.toFixed(2) +
            ' mm² · ' +
            r.base.patches +
            ' 块' +
            (j.finish?.base_mm ? ' · 切平 ' + j.finish.base_mm + ' mm' : '')
        : '',
    );
    if (r.base && !r.base.patches) notes.push('最低处没有平面，请复核首层接触或尝试切平底面。');
    setNote(
      '#localSlope',
      r.overhang?.triangles
        ? '向下倾斜超过 45° 的面约占表面积 ' +
            r.overhang.percent.toFixed(2) +
            '%。请在切片中复核悬垂和桥接。'
        : '',
    );
    if (r.fits === false) notes.push('实测尺寸超出填写的可用空间。');
    if (r.floating) notes.push(r.floating + ' 个部件悬空，需检查支撑或分件摆放。');
    setNote('#printWarning', notes.join(' '));
    $('#printDownloads').replaceChildren(
      ...['model.3mf', 'model.stl'].map((f) => {
        const a = makeLink(j, f);
        a.className = 'border';
        a.textContent = '下载 ' + f.split('.')[1].toUpperCase();
        a.prepend(icon('download'));
        return a;
      }),
    );
    $('#openTrials').hidden = !j.files.includes('model.stl');
    $('#openTrials').onclick = () => openTrials(j);
    const launch = $('#launchBambu');
    const remote = document.body.hasAttribute('data-remote');
    launch.hidden = remote || !available;
    $('#handoffHint').textContent = remote
      ? '远程访问时，请下载 3MF，在自己的设备上用 Bambu Studio 打开。'
      : available
        ? '只启动本机切片软件，不会连接打印机或发送打印任务。'
        : '未检测到本机 Bambu Studio。可下载文件，在装有切片软件的电脑上导入。';
    launch.onclick = async () => {
      launch.disabled = true;
      try {
        await request('/api/jobs/' + j.id + '/open-bambu', new FormData());
        $('#handoff').close();
        toast('已请求 Bambu Studio 打开 3MF。请检查机型与切片设置。');
      } catch (e) {
        $('#handoffHint').textContent = e.message;
      } finally {
        launch.disabled = false;
      }
    };
    $('#handoff').showModal();
  }
  return { open, handoff };
}
