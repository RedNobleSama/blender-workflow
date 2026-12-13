import {
  axes,
  duration,
  errors,
  exported,
  signed,
  sameSetup,
  usageDifference,
  sliceComparison,
  supportName,
} from './trial-model.mjs?v=18';

const $ = (selector) => document.querySelector(selector);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};
const when = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});
const stamp = (t) => when.format(t * 1000);
const pad = (i) => String(i + 1).padStart(2, '0');
const len = (n) => (n / 1000).toFixed(2) + ' m';
const label = (r) =>
  r.kind === 'slice' ? supportName(r) : r.outcome === 'failed' ? '未完成' : '实物测量';
const metric = (name, value) => {
  const node = el('div', 'tMetric');
  node.append(el('span', '', name), el('b', '', value));
  return node;
};
const onMobile = () => matchMedia('(max-width: 760px)').matches;

export function createTrials({ request, fileURL, toast }) {
  const dialog = $('#trialDialog'),
    machine = $('#trialMachine'),
    material = $('#trialMaterial'),
    mode = $('#trialSupport'),
    go = $('#trialGo'),
    cards = $('#trialCards'),
    output = $('#trialResults'),
    form = $('#trialRealForm'),
    refresh = $('#trialRefresh'),
    alert = $('#trialError'),
    list = $('#trialList'),
    left = $('#trialConfig'),
    body = $('#trialBody');
  let book,
    job,
    profiles = {},
    real = false,
    busy = false,
    saved = false,
    stopAfter = false,
    sourceNumber = null,
    ticket = 0;
  let compared = [];
  const api = (suffix) => '/api/jobs/' + job.id + '/' + suffix;
  const records = () => (book?.entries || []).map((item, index) => ({ item, index })).reverse();
  const report = (message = '') => {
    alert.textContent = message;
    alert.hidden = !message;
    if (message && dialog.open) alert.scrollIntoView({ block: 'nearest' });
  };
  const refreshLibrary = () => {
    if (saved && $('#drawer').open && $('#drawer').dataset.pane === 'assets')
      $('#shelfRefresh').click();
    saved = false;
  };
  const details = () => {
    const name = job.annotation?.name || job.canvas_name || job.title || job.id;
    $('#trialName').textContent = $('#trialName').title = name;
    $('#trialID').textContent = job.id;
    $('#trialSize').textContent = book
      ? book.dimensions_mm.map((n) => +n.toFixed(2)).join(' × ') + ' mm'
      : '';
    $('#trialImage').src = job.files.includes('preview.png')
      ? fileURL(job, 'preview.png')
      : '/static/mark.svg';
  };
  function setProfile(prefer) {
    const choices = profiles[machine.value] || [];
    material.replaceChildren(
      ...(choices.length ? choices.map((n) => new Option(n, n)) : [new Option('请先选择机型', '')]),
    );
    if (choices.includes(prefer)) material.value = prefer;
    material.disabled = !choices.length;
    go.disabled = !choices.length;
  }
  machine.onchange = () => setProfile(material.value);
  mode.onchange = () =>
    (go.querySelector('span').textContent =
      mode.value === 'both' ? '开始两次试切' : '开始离线试切');
  function setBusy(value) {
    busy = value;
    dialog.setAttribute('aria-busy', String(value));
    $('#trialSliceFields').disabled = value || !book;
    $('#trialRealFields').disabled = value || !book;
    $('#trialSliceMode').disabled = $('#trialRealMode').disabled = value;
    refresh.disabled = value;
    for (const b of list.querySelectorAll('button')) b.disabled = value;
  }
  function progress(message, count, total) {
    $('#trialRun').hidden = !message;
    $('#trialStatus').textContent = message;
    $('#trialSteps').textContent = total ? count + ' / ' + total : '';
    const line = $('#trialLine');
    line.hidden = !total;
    line.setAttribute('aria-valuemax', total || 1);
    line.setAttribute('aria-valuenow', count || 0);
    line.firstChild.style.width = (total ? (count / total) * 100 : 0) + '%';
    $('#trialBusyText').hidden = !total || !busy;
  }
  function show(which) {
    real = which;
    $('#trialSliceMode').setAttribute('aria-pressed', String(!real));
    $('#trialRealMode').setAttribute('aria-pressed', String(real));
    form.hidden = !real;
    $('#trialSliceForm').hidden = real;
    dialog.dataset.mode = real ? 'actual' : 'slice';
    progress('');
    report();
    compared = [];
    render();
    left.scrollTop = output.scrollTop = 0;
  }
  $('#trialSliceMode').onclick = () => show(false);
  $('#trialRealMode').onclick = () => show(true);

  function card(row, slot, options) {
    const r = row.item;
    const panel = el('article', 'tCard');
    panel.dataset.kind = r.kind;
    panel.classList.toggle('tAlert', !!r.warning || r.outcome === 'failed');
    const select = el('select', 'tChoice');
    select.setAttribute('aria-label', slot ? '右栏记录' : '左栏记录');
    for (const { item, index } of options)
      select.add(new Option(pad(index) + ' · ' + label(item), index));
    select.value = String(row.index);
    select.disabled = options.length < 2;
    select.onchange = () => {
      const i = Number(select.value);
      if (compared[1 - slot] === i) compared.reverse();
      else compared[slot] = i;
      paintCards(options);
      cards.children[slot].querySelector('select').focus({ preventScroll: true });
    };
    const info = el('p', 'tMachine', r.machine + ' · ' + r.material);
    info.title = info.textContent;
    panel.append(select, info);
    if (r.kind === 'slice') {
      const main = el('div', 'tNumber', duration(r.seconds));
      main.title = '切片器预估总时间';
      panel.append(
        main,
        metric('预估用料', len(r.filament_mm) + ' · ' + r.filament_g.toFixed(2) + ' g'),
        metric('纹理 PEI 板', r.infill_percent + '% 填充'),
        metric('总层数', r.layers + ' 层'),
        metric('支撑路径', r.used_support ? '已生成' : '未生成'),
        el('div', 'tAdvisory', r.warning || '未收到切片警告，打印前仍需预览。'),
      );
    } else {
      const dims = errors(book.dimensions_mm, r.measured_mm);
      panel.append(
        el(
          'p',
          'tSetup',
          r.nozzle_mm +
            ' mm 喷嘴 · ' +
            r.layer_mm +
            ' mm 层高 · ' +
            supportName(r) +
            (r.plate ? ' · ' + r.plate : ''),
        ),
      );
      if (r.outcome === 'finished') {
        for (const [i, v] of dims.entries()) {
          const axis = metric(axes[i] + ' 轴', v ? r.measured_mm[i] + ' mm' : '未测');
          if (v)
            axis.append(
              el('span', 'tOffset', signed(v.mm, 3) + ' mm · ' + signed(v.percent) + '%'),
            );
          panel.append(axis);
        }
      }
      const delta = usageDifference(r, book);
      if (r.elapsed_seconds != null) {
        const time = metric('实际用时', duration(r.elapsed_seconds));
        const diff = delta?.seconds;
        if (diff != null) {
          const label =
            diff === 0 ? '用时相同' : (diff > 0 ? '多用时 ' : '少用时 ') + duration(Math.abs(diff));
          time.append(el('span', 'tOffset', '比试切 ' + pad(r.slice_number - 1) + ' · ' + label));
        }
        panel.append(time);
      }
      if (r.used_g != null) {
        const mass = metric('实际用料', r.used_g + ' g');
        if (delta?.grams != null) {
          mass.append(
            el(
              'span',
              'tOffset',
              '比试切 ' + pad(r.slice_number - 1) + ' · ' + signed(delta.grams, 3) + ' g',
            ),
          );
        }
        panel.append(mass);
      }
      if (r.slice_number && !delta)
        panel.append(el('small', 'trialHint', '关联试切 ' + pad(r.slice_number - 1)));
      if (r.note) panel.append(el('div', 'tAdvisory', r.note));
    }
    panel.append(
      el('small', 'tTime', stamp(r.created) + (r.updated !== r.created ? ' · 已修订' : '')),
    );
    return panel;
  }

  function paintCards(options) {
    const delta = $('#trialDelta'),
      empty = $('#trialEmpty');
    empty.hidden = !!options.length;
    cards.hidden = !options.length;
    delta.hidden = true;
    cards.replaceChildren();
    if (!options.length) {
      empty.querySelector('strong').textContent = !book
        ? '等待载入记录'
        : real
          ? '还没有实物试印记录'
          : '还没有离线试切记录';
      empty.querySelector('p').textContent = !book
        ? ''
        : real
          ? book.entries.some((r) => r.kind === 'slice')
            ? '试印后填写尺寸、用时或用料。点下方「填入试印」可关联试切预估。'
            : '填写实际使用的配置，记录尺寸、用时或用料。未完成时请说明原因。'
          : '选好机型和耗材，比较两种支撑设置的估时、耗材和警告。';
      return;
    }
    const ids = new Set(options.map((v) => v.index));
    if (
      !compared.length ||
      compared.some((i) => !ids.has(i)) ||
      compared.length !== Math.min(options.length, 2)
    )
      compared = options
        .slice(0, 2)
        .reverse()
        .map((v) => v.index);
    compared.forEach((index, i) =>
      cards.append(card({ item: book.entries[index], index }, i, options)),
    );
    const picked = compared.map((i) => book.entries[i]);
    delta.hidden = false;
    delta.textContent = real
      ? '偏差按实测减设计或预估值计算。未完成的试印不计偏差。'
      : picked.length === 2
        ? sliceComparison(...picked, ...compared.map(pad))
        : '完成第二次试切后，可在这里选择两条记录对照。';
    delta.classList.toggle('single', picked.length === 1);
  }
  function paintList(rows) {
    list.replaceChildren();
    $('#trialHistory').hidden = !rows.length;
    const visible = rows.slice(0, 40);
    for (const { item: r, index: i } of visible) {
      const row = el('div', 'tRow');
      const meta = el('div', 'tRowInfo');
      const title = r.machine + ' · ' + r.material + ' · ' + supportName(r);
      const first = el('strong', '', title);
      first.title = title;
      const tag = el(
        'span',
        'tBadge',
        r.kind === 'slice' ? '试切' : r.outcome === 'finished' ? '实测' : '未完成',
      );
      tag.dataset.kind = r.kind;
      const subtitle =
        r.kind === 'slice'
          ? r.layers + ' 层 · ' + len(r.filament_mm) + ' · ' + r.engine
          : [
              r.measured_mm.some((v) => v != null) &&
                r.measured_mm.map((n) => n ?? '—').join(' × ') + ' mm',
              r.elapsed_seconds && duration(r.elapsed_seconds),
              r.used_g && r.used_g + ' g',
            ]
              .filter(Boolean)
              .join(' · ');
      const extra = el(
        'small',
        '',
        stamp(r.created) + ' · ' + (r.outcome === 'failed' ? r.note : subtitle),
      );
      extra.title = extra.textContent;
      meta.append(first, extra);
      const use = el(
        'button',
        'border',
        r.kind === 'slice' ? (real ? '填入试印' : '套用参数') : '修订',
      );
      use.disabled = busy;
      use.type = 'button';
      use.title =
        r.kind === 'slice'
          ? real
            ? '关联这次试切，带入对应配置，保留实测数据'
            : '套用机型、材料和支撑，不会自动试切'
          : '修订实物试印记录';
      use.onclick = () => {
        if (r.kind === 'slice' && real) {
          fillSettings(r);
          sourceNumber = i + 1;
          showReference();
          report();
          progress('');
        } else if (r.kind === 'slice') {
          if (!Object.hasOwn(profiles, r.machine) || !profiles[r.machine].includes(r.material))
            return report('当前安装中找不到这组配置。');
          machine.value = r.machine;
          setProfile(r.material);
          mode.value = r.support;
          mode.onchange();
          show(false);
          progress('已载入第 ' + pad(i) + ' 条参数');
        } else {
          show(true);
          fillReal(r, i);
        }
        left.scrollTop = 0;
        if (onMobile()) body.scrollTop = 0;
      };
      row.append(el('span', 'tIndex', pad(i)), tag, meta, use);
      list.append(row);
    }
    if (rows.length > visible.length)
      list.append(el('p', 'trialHint', '显示最近 40 条。全部记录可导出，或在上方选择版本查看。'));
  }
  function render() {
    const all = records();
    const estimates = all.filter((x) => x.item.kind === 'slice');
    const measured = all.filter((x) => x.item.kind === 'actual');
    $('#trialCount').textContent = estimates.length + ' 次试切 · ' + measured.length + ' 次实印';
    $('#trialSection').textContent = real ? '实物试印对照' : '试切预估对照';
    $('#trialExport').disabled = !all.length;
    paintCards(real ? measured : estimates);
    paintList(all);
  }
  function updateReal() {
    const failed = $('#trialOutcome').value === 'failed';
    $('#trialMeasurements').hidden = failed;
    for (const key of axes) $('#trial' + key).disabled = failed;
    $('#trialNoteLabel').textContent = failed ? '未完成原因（必填）' : '实物备注';
    $('#trialNote').required = failed;
    const editing = $('#trialEditing').value !== '';
    $('#trialNew').hidden = !editing;
    $('#trialSave').textContent = editing ? '保存修订' : failed ? '记录未完成的试印' : '保存实测';
  }
  function fillSettings(r) {
    $('#trialDevice').value = r.machine;
    $('#trialSpool').value = r.material;
    $('#trialNozzle').value = r.nozzle_mm;
    $('#trialLayer').value = r.layer_mm;
    $('#trialRealSupport').value = r.support;
    $('#trialBed').value = r.plate === 'Textured PEI Plate' ? '纹理 PEI 板' : r.plate;
  }
  function fillReal(r, index) {
    form.reset();
    sourceNumber = r?.slice_number ?? null;
    $('#trialEditing').value = index ?? '';
    if (r) {
      fillSettings(r);
      $('#trialOutcome').value = r.outcome;
      $('#trialNote').value = r.note;
      if (r.elapsed_seconds != null)
        $('#trialMinutes').value = +(r.elapsed_seconds / 60).toFixed(2);
      $('#trialGrams').value = r.used_g ?? '';
      axes.forEach((k, i) => ($('#trial' + k).value = r.measured_mm[i] ?? ''));
    }
    updateReal();
    showReference();
  }
  $('#trialOutcome').onchange = updateReal;
  $('#trialNew').onclick = () => {
    fillReal();
    report();
    progress('');
  };
  const measurement = () => ({
    machine: $('#trialDevice').value.trim(),
    material: $('#trialSpool').value.trim(),
    nozzle_mm: $('#trialNozzle').valueAsNumber,
    layer_mm: $('#trialLayer').valueAsNumber,
    support: $('#trialRealSupport').value,
    plate: $('#trialBed').value.trim(),
    outcome: $('#trialOutcome').value,
    note: $('#trialNote').value.trim(),
    elapsed_seconds:
      $('#trialMinutes').value === '' ? null : Math.round($('#trialMinutes').valueAsNumber * 60),
    used_g: $('#trialGrams').value === '' ? null : $('#trialGrams').valueAsNumber,
    measured_mm: axes.map((k) => {
      const input = $('#trial' + k);
      return input.disabled || input.value === '' ? null : input.valueAsNumber;
    }),
  });
  function showReference() {
    const box = $('#trialReference');
    box.hidden = !sourceNumber;
    if (box.hidden) return;
    const match = sameSetup(measurement(), book?.entries[sourceNumber - 1]);
    box.classList.toggle('tChanged', !match);
    $('#trialReferenceText').textContent = match
      ? '关联试切 ' +
        pad(sourceNumber - 1) +
        ' · ' +
        (measurement().outcome === 'failed' ? '未完成不计偏差' : '按实耗对照预估')
      : '设置已变，保存时将取消关联';
  }
  form.oninput = showReference;
  $('#trialUnlink').onclick = () => {
    sourceNumber = null;
    showReference();
    progress('已取消关联，保留表单内容');
  };
  function finish() {
    setBusy(false);
    $('#trialBusyText').hidden = true;
    if (!dialog.open) {
      refreshLibrary();
      toast(alert.textContent || '试印面板的记录已更新。');
    } else if (!alert.textContent && onMobile()) {
      output.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }
  }
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (busy || !book) return;
    const val = $('#trialEditing').value;
    const index = val === '' ? null : Number(val);
    const trial = measurement();
    trial.slice_number =
      sourceNumber && sameSetup(trial, book.entries[sourceNumber - 1]) ? sourceNumber : null;
    if (
      trial.outcome === 'finished' &&
      !trial.elapsed_seconds &&
      !trial.used_g &&
      trial.measured_mm.every((v) => v === null)
    )
      return report('请至少填写实测尺寸、用时或用料中的一项。');
    report();
    setBusy(true);
    progress('正在保存…');
    try {
      const res = await request(api('trials'), { revision: book.revision, index, trial });
      book = res.book;
      saved = true;
      fillReal();
      progress(index === null ? '已保存本次实物记录' : '已更新第 ' + pad(index) + ' 条记录');
      const target = index ?? book.entries.length - 1;
      const other = records().find((r) => r.item.kind === 'actual' && r.index !== target);
      compared = other ? [other.index, target] : [target];
      render();
      output.scrollTop = 0;
    } catch (err) {
      progress('');
      report(err.message);
    } finally {
      finish();
    }
  };
  $('#trialSliceForm').onsubmit = async (e) => {
    e.preventDefault();
    if (busy || !book || !machine.value || !material.value) return;
    const runs = mode.value === 'both' ? ['none', 'tree'] : [mode.value];
    stopAfter = false;
    report();
    setBusy(true);
    let n = 0;
    try {
      for (const support of runs) {
        if (stopAfter || !dialog.open) break;
        const settings = { machine: machine.value, material: material.value, support };
        progress('正在试切 · ' + supportName({ kind: 'slice', support }), n, runs.length);
        const res = await request(api('slice'), { revision: book.revision, settings });
        book = res.book;
        saved = true;
        compared = [];
        n++;
        render();
      }
      progress(n === runs.length ? '试切完成，摘要已保存' : '已保存完成的试切', n, runs.length);
      output.scrollTop = 0;
    } catch (err) {
      progress(n ? '已保留完成的试切' : '试切未完成', n, runs.length);
      report(err.message);
    } finally {
      finish();
    }
  };
  $('#trialExport').onclick = () => {
    if (!book?.entries.length) return;
    const a = el('a');
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify(exported(book), null, 2)], { type: 'application/json' }),
    );
    a.download = 'forma-trials-' + book.job + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  };
  async function read(keep = false) {
    const id = ++ticket;
    const oldMachine = keep ? machine.value : '',
      oldMaterial = keep ? material.value : '';
    report();
    refresh.disabled = true;
    $('#trialSliceFields').disabled = $('#trialRealFields').disabled = true;
    progress('正在读取记录…');
    try {
      const reply = await request(api('trials'));
      if (!dialog.open || id !== ticket) return;
      book = reply.book;
      profiles = reply.profiles;
      const choices = Object.keys(profiles);
      $('#trialInstall').hidden = !!choices.length;
      $('#trialSliceFields').hidden = $('#trialHelp').hidden = !choices.length;
      machine.replaceChildren(new Option('选择机型', ''), ...choices.map((n) => new Option(n, n)));
      if (choices.includes(oldMachine)) machine.value = oldMachine;
      setProfile(oldMaterial);
      mode.onchange();
      if (!keep) fillReal();
      else if ($('#trialEditing').value !== '') {
        $('#trialEditing').value = '';
        updateReal();
        report('记录已刷新。修订内容保留为新草稿，原记录未改动。');
      }
      if (
        !keep &&
        !book.entries.some((r) => r.kind === 'slice') &&
        (!choices.length || book.entries.length)
      )
        show(true);
      progress(keep ? '已刷新记录' : '');
      showReference();
      details();
      compared = [];
      render();
    } catch (err) {
      if (!dialog.open || id !== ticket) return;
      book = null;
      progress('');
      render();
      report(err.message);
    } finally {
      if (id === ticket) setBusy(false);
    }
  }
  refresh.onclick = () => {
    if (!busy) read(true);
  };
  function openTrials(j) {
    if (dialog.open) return;
    if (busy) {
      if (job.id === j.id) dialog.showModal();
      else toast('另一版本仍在处理试印记录，请稍后再试。');
      return;
    }
    job = j;
    book = null;
    saved = false;
    profiles = {};
    machine.replaceChildren(new Option('选择机型', ''));
    setProfile();
    mode.value = 'both';
    $('#trialInstall').hidden = true;
    $('#trialSliceFields').hidden = $('#trialHelp').hidden = false;
    details();
    dialog.showModal();
    body.scrollTop = 0;
    fillReal();
    show(false);
    read();
  }
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    ++ticket;
    stopAfter = true;
    if (!busy) refreshLibrary();
  });
  return { openTrials };
}
