import { createOutline } from './outline.js?v=14';

const $ = (q) => document.querySelector(q);
const format = (v) => (v < 0.01 && v > 0 ? '<0.01' : v.toFixed(2));
const countText = (i) => String(i + 1).padStart(2, '0');
const measurement = (face) => {
  const units = face.axes.map((i) => 'XYZ'[i]);
  return face.lengths
    ? units[0] + ' ' + format(face.lengths[0]) + ' × ' + units[1] + ' ' + format(face.lengths[1]) + ' mm'
    : units.join(' · ') + ' 平面';
};
const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));
const font = (size, weight = 500) =>
  weight + ' ' + size + 'px Arial, "Noto Sans CJK SC", "Microsoft YaHei", sans-serif';

function dimension(ctx, x, y, length, text, vertical = false) {
  ctx.save();
  ctx.translate(x, y);
  if (vertical) ctx.rotate(-Math.PI / 2);
  ctx.strokeStyle = '#377485';
  ctx.fillStyle = '#20556a';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(length, 0);
  for (const end of [0, length]) {
    ctx.moveTo(end, -11);
    ctx.lineTo(end, 11);
    if (length > 48) {
      const tail = end === 0 ? 12 : length - 12;
      ctx.moveTo(tail, -5);
      ctx.lineTo(end, 0);
      ctx.lineTo(tail, 5);
    }
  }
  ctx.stroke();
  ctx.textAlign = 'center';
  ctx.font = font(23, 600);
  ctx.fillText(text, length / 2, 36);
  ctx.restore();
}

// All annotations are measured outside the model bounds. No camera perspective,
// stage furniture, source prompt or private notes are included in this file.
function drawSheet(job, frames, views, mm, plain) {
  const sheet = document.createElement('canvas');
  sheet.width = 2880;
  sheet.height = 2160;
  const g = sheet.getContext('2d');
  g.fillStyle = '#eaf0f5';
  g.fillRect(0, 0, sheet.width, sheet.height);
  g.fillStyle = '#101e32';
  g.fillRect(0, 0, 2880, 160);
  g.fillStyle = '#46e6d2';
  g.fillRect(72, 45, 9, 71);
  g.font = font(46, 700);
  g.fillStyle = '#f6fbff';
  g.fillText('FORMA', 107, 82);
  g.font = font(38, 600);
  g.fillText('模型六面图', 325, 80);
  g.font = font(23);
  g.fillStyle = '#a7bdd3';
  g.fillText(job.id + '    /    ' + (plain ? '白模' : '原色') + '    /    同比例正交投影', 107, 126);
  g.textAlign = 'right';
  g.font = font(36, 600);
  g.fillStyle = '#68f2dd';
  g.fillText(
    mm ? mm.map((v, i) => 'XYZ'[i] + '  ' + format(v)).join('    ×    ') + '   mm' : '实物尺寸未标定',
    2808,
    83,
  );
  g.font = font(24);
  g.fillStyle = '#c4d3e3';
  g.fillText(mm ? '模型外包尺寸    /    毫米' : '在「修整与打印」中设置毫米尺寸后再导出', 2808, 124);
  g.textAlign = 'left';
  views.forEach((view, i) => {
    g.save();
    g.translate(72 + (i % 3) * 920, 192 + Math.floor(i / 3) * 928);
    g.fillStyle = '#ffffff';
    g.fillRect(0, 0, 896, 904);
    g.strokeStyle = '#cad9e3';
    g.lineWidth = 2;
    g.strokeRect(0, 0, 896, 904);
    g.fillStyle = '#127578';
    g.font = font(26, 700);
    g.fillText(countText(i), 38, 53);
    g.fillStyle = '#122c40';
    g.font = font(30, 600);
    g.fillText(view.label, 98, 54);
    g.fillStyle = '#48637b';
    g.textAlign = 'right';
    g.font = font(24);
    g.fillText(view.id.toUpperCase() + '    /    ' + view.axis, 858, 53);
    const x = mm ? 421 : 448,
      y = mm ? 455 : 474,
      width = mm ? 770 : 802;
    const [w, h] = view.extents.map((n) => n * width);
    g.drawImage(frames[i], x - width / 2, y - width / 2, width, width);
    if (mm) {
      const labels = view.axes.map((a, k) => 'XYZ'[a] + '  ' + format(view.lengths[k]));
      dimension(g, x - w / 2, 840, w, labels[0]);
      dimension(g, 815, y + h / 2, h, labels[1], true);
    }
    g.restore();
  });
  g.fillStyle = '#365368';
  g.font = font(24);
  g.fillText('视图方向按模型坐标轴定义。仅供外形检查，图面不代表实物大小。', 72, 2108);
  g.textAlign = 'right';
  g.font = font(24, 600);
  g.fillStyle = '#216677';
  g.fillText('FORMA     /     ORTHOGRAPHIC VIEWS     +     06', 2808, 2108);
  return sheet;
}

export function createSheet({ toast, request, fileURL }) {
  const outline = createOutline({ toast, request, fileURL });
  const dialog = $('#sides'),
    grid = $('#sideViews'),
    focus = $('#sideFocus');
  let viewer,
    job,
    frames = [],
    views = [],
    mm,
    plain = false,
    active = -1,
    session = 0,
    loading = false,
    saving = false;
  const notify = (message) => {
    $('#sheetError').textContent = message;
    $('#sheetError').hidden = !message;
  };
  function refresh() {
    $('#sideColor').setAttribute('aria-pressed', String(!plain));
    $('#sideClay').setAttribute('aria-pressed', String(plain));
    const blocked = loading || saving || frames.length !== 6;
    $('#openOutline').disabled = $('#saveSheet').disabled = $('#saveFace').disabled = blocked;
    $('#sideColor').disabled = $('#sideClay').disabled = saving;
    $('#sheetBusy').textContent = loading ? '投影 ' + frames.length + ' / 6' : saving ? '导出中…' : '';
    grid.setAttribute('aria-busy', String(loading));
    Array.from(grid.children).forEach((b) => (b.disabled = loading || !frames.length));
  }
  function release() {
    for (const canvas of frames) canvas.width = canvas.height = 0;
    frames = [];
    views = [];
    grid.replaceChildren();
    $('#sideZoom').replaceChildren();
  }
  function show(index, keyFocus = false) {
    const last = active;
    if (last >= 0) grid.children[last].querySelector('.sideFrame').replaceChildren(frames[last]);
    active = index;
    const single = index >= 0;
    $('#sideBack').hidden = $('#saveFace').hidden = focus.hidden = !single;
    grid.hidden = single;
    $('#sheetNote').textContent = single
      ? '方向键切换视图，单图导出为透明背景。'
      : '按模型坐标轴取景，同一比例。点击任意视图放大。';
    if (single) {
      const face = views[index];
      $('#sideZoom').replaceChildren(frames[index]);
      $('#sideCaption').textContent =
        face.label + '  /  ' + face.axis + '     ·     ' + measurement(face);
      if (keyFocus) $('#sideBack').focus({ preventScroll: true });
    } else if (last >= 0 && keyFocus) grid.children[last].focus({ preventScroll: true });
  }
  function tile(view, i) {
    const button = $('#sideCard').content.firstElementChild.cloneNode(true);
    button.dataset.face = view.id;
    button.setAttribute('aria-label', '放大' + view.label + '，' + measurement(view));
    button.querySelector('i').textContent = countText(i);
    button.querySelector('b').textContent = view.label;
    button.querySelector('small').textContent = view.axis;
    button.querySelector('.sideMeasurements').textContent = measurement(view);
    button.onclick = () => show(i, true);
    return button;
  }

  async function render(asClay) {
    const id = ++session;
    const previous = active;
    show(-1);
    release();
    plain = asClay;
    loading = true;
    notify('');
    refresh();
    let pass;
    try {
      pass = viewer.projections(job.result?.dimensions_mm, plain);
      views = pass.views;
      mm = pass.dimensions;
      if (job.result?.dimensions_mm && !mm) notify('尺寸记录与模型范围不符，已隐藏图上的尺寸。');
      $('#sideSize').textContent = mm
        ? 'X × Y × Z　' + mm.map(format).join(' × ') + ' mm'
        : '实物尺寸未标定';
      grid.replaceChildren(...views.map(tile));
      refresh();
      for (let i = 0; i < views.length; i++) {
        await nextFrame();
        if (id !== session || !dialog.open) return;
        const canvas = pass.render(i);
        frames.push(canvas);
        grid.children[i].querySelector('.sideFrame').append(canvas);
        refresh();
      }
      if (previous >= 0) show(previous);
    } catch (e) {
      if (id === session) {
        release();
        notify(e.message || '暂时无法生成六面图，请重新载入三维模型。');
      }
    } finally {
      pass?.dispose();
      if (id === session) {
        loading = false;
        refresh();
      }
    }
  }
  async function save(single) {
    if (saving || loading || frames.length !== 6 || (single && active < 0)) return;
    const id = session;
    const trigger = document.activeElement;
    const name =
      ['forma', job.id, plain ? 'clay' : 'color', single ? views[active].id : 'views'].join('-') +
      '.png';
    saving = true;
    refresh();
    let canvas;
    try {
      canvas = single ? frames[active] : drawSheet(job, frames, views, mm, plain);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (id !== session || !dialog.open) return;
      if (!blob) throw new Error();
      const link = document.createElement('a');
      link.download = name;
      link.href = URL.createObjectURL(blob);
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } catch {
      if (id === session) notify('无法导出 PNG，请在释放内存后重试。');
    } finally {
      if (canvas && !single) canvas.width = canvas.height = 0;
      if (id === session) {
        saving = false;
        refresh();
        if (dialog.open && document.activeElement === document.body && dialog.contains(trigger))
          trigger.focus({ preventScroll: true });
      }
    }
  }
  $('#openOutline').onclick = () => {
    if (!loading && !saving && frames.length === 6)
      outline.open(viewer, job, views, frames, Math.max(0, active));
  };
  $('#sideColor').onclick = () => {
    if (plain || !frames.length) render(false);
  };
  $('#sideClay').onclick = () => {
    if (!plain || !frames.length) render(true);
  };
  $('#sideBack').onclick = () => show(-1, true);
  $('#sidePrev').onclick = () => show((active + 5) % 6);
  $('#sideNext').onclick = () => show((active + 1) % 6);
  $('#saveSheet').onclick = () => save(false);
  $('#saveFace').onclick = () => save(true);
  document.addEventListener('keydown', (event) => {
    if (
      !dialog.open ||
      $('#outlines').open ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      active < 0 ||
      !['ArrowLeft', 'ArrowRight'].includes(event.key)
    )
      return;
    event.preventDefault();
    show((active + (event.key === 'ArrowRight' ? 1 : 5)) % 6);
  });
  dialog.addEventListener('cancel', (event) => {
    if (active >= 0) {
      event.preventDefault();
      show(-1, true);
    }
  });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    ++session;
    outline.close();
    release();
    active = -1;
    saving = loading = false;
    viewer = job = null;
  });
  return {
    open(source, record) {
      if (dialog.open) return;
      viewer = source;
      job = record;
      $('#sideTitle').textContent = job.annotation?.name || job.title;
      $('#sideSize').textContent = '';
      active = -1;
      saving = false;
      try {
        dialog.showModal();
      } catch {
        return toast('请退出全屏后重试。');
      }
      render(false);
    },
  };
}
