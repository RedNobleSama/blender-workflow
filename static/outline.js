import { difference, normalize, outlineSheet, pct } from './contours.js?v=13';

const $ = (q) => document.querySelector(q);
const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));

export function createOutline({ toast, request, fileURL }) {
  const dialog = $('#outlines');
  const tabs = $('#outlineTabs');
  const layers = Array.from($('#outlineImages').children);
  const chooser = $('#outlinePhoto');
  const canvas = $('#outlineMap');
  const g = canvas.getContext('2d');
  let current;
  const live = (s) => s === current && dialog.open;
  const model = (item) => (item.model ||= normalize(item.frame));
  const error = (message = '') => {
    $('#outlineError').hidden = !message;
    $('#outlineError').textContent = message;
  };
  function busy(s, label) {
    if (!live(s)) return;
    s.busy = !!label;
    dialog.setAttribute('aria-busy', String(s.busy));
    $('#outlineWait').hidden = !label;
    $('#outlineWait').textContent = label;
    for (const btn of dialog.querySelectorAll('button:not(.close)')) btn.disabled = s.busy;
  }
  async function perform(label, task) {
    const s = current;
    if (!s || s.busy) return;
    const trigger = document.activeElement;
    error();
    busy(s, label);
    try {
      await task(s);
    } catch (e) {
      if (live(s)) error(e.message || '无法处理这张图，请检查后重试。');
    } finally {
      if (live(s)) {
        busy(s, '');
        render();
        if (!dialog.contains(document.activeElement)) {
          const target =
            dialog.contains(trigger) && !trigger.disabled ? trigger : tabs.children[s.index];
          target.focus({ preventScroll: true });
        }
      }
    }
  }

  function render() {
    const s = current;
    if (!s || !live(s)) return;
    const item = s.items[s.index];
    const { match, view } = item;
    const count = s.items.filter((i) => i.match).length;
    $('#outlineCount').textContent = '已校对 ' + count + ' / 6 面';
    $('#outlineAxis').textContent = view.id.toUpperCase() + '   /   ' + view.axis;
    $('#outlineFace').textContent = view.label + '参考';
    $('#outlineSource').textContent = match?.source || '未添加';
    $('#outlineBlank').hidden = !!match;
    $('#outlineScores').hidden = !match;
    $('#clearOutline').hidden = !match;
    $('#saveOutlines').disabled = count === 0;
    $('#choosePhoto span').textContent = match ? '更换参考图' : '添加参考图';
    $('#useOriginal').hidden =
      count === 6 || !s.job.finish || !s.job.files.includes('original.glb');
    $('#useOriginal span').textContent = count ? '用修整前模型补齐空缺' : '对照修整前的六面';
    $('#useMatte').hidden = !s.job.files.includes('cutout.png');
    $('#useViews').hidden = !s.job.hull || [0, 1, 4].every((i) => s.items[i].match);
    if (match) {
      $('#outlineScore strong').textContent = pct(match.fractions[0]);
      match.fractions.forEach((value, i) => {
        $('#outlineBar').children[i].style.width = value * 100 + '%';
        $('#outlineLegend').children[i].querySelector('dd').textContent = pct(value);
      });
    }
    s.items.forEach(({ match, view }, i) => {
      const tab = tabs.children[i];
      tab.setAttribute('aria-pressed', String(s.index === i));
      const summary = match ? pct(match.fractions[0]) : '待校对';
      tab.querySelector('small').textContent = summary;
      tab.classList.toggle('matched', !!match);
      tab.setAttribute('aria-label', view.label + '，' + summary);
    });
    const active = match ? s.layer : 'model';
    layers.forEach((b) => {
      b.disabled = !match && b.dataset.layer !== 'model';
      b.setAttribute('aria-pressed', String(b.dataset.layer === active));
    });
    const label = layers.find((b) => b.dataset.layer === active).textContent;
    canvas.setAttribute('aria-label', view.label + ' · ' + label);
    g.clearRect(0, 0, canvas.width, canvas.height);
    const source = active === 'model' ? item.model || item.frame : match[active];
    g.drawImage(source, 0, 0, canvas.width, canvas.height);
  }

  function select(index) {
    if (!current || current.busy) return;
    error();
    current.index = index;
    current.layer = 'delta';
    render();
  }
  function makeTab(item, i) {
    const button = document.createElement('button');
    button.dataset.face = item.view.id;
    const thumb = document.createElement('canvas');
    thumb.width = thumb.height = 84;
    thumb.setAttribute('aria-hidden', 'true');
    thumb.getContext('2d').drawImage(item.frame, 0, 0, 84, 84);
    const name = document.createElement('b');
    name.textContent = item.view.label;
    button.append(thumb, name, document.createElement('small'));
    button.onclick = () => select(i);
    return button;
  }
  function compare(item, original, source) {
    const photo = normalize(original);
    return { ...difference(model(item), photo), photo, source };
  }
  async function addImage(s, blob, label) {
    const bitmap = await createImageBitmap(blob);
    try {
      if (!live(s)) return;
      const image = document.createElement('canvas');
      image.width = bitmap.width;
      image.height = bitmap.height;
      image.getContext('2d').drawImage(bitmap, 0, 0);
      const item = s.items[s.index];
      item.match = compare(item, image, label);
      s.layer = 'delta';
    } finally {
      bitmap.close();
    }
  }
  async function loadPrevious(s) {
    const pass = await s.viewer.referenceProjections(
      fileURL(s.job, 'original.glb'),
      s.job.finish.pose,
    );
    try {
      const pending = s.items.filter((item) => !item.match);
      const skipped = [];
      let completed = 0;
      for (const item of pending) {
        if (!live(s)) return;
        busy(s, '投影对照模型   ' + ++completed + ' / ' + pending.length);
        await frame();
        if (!live(s)) return;
        const original = pass.render(s.items.indexOf(item));
        try {
          item.match = compare(item, original, '修整前模型');
        } catch {
          skipped.push(item.view.label);
        } finally {
          original.width = original.height = 0;
        }
      }
      if (skipped.length) error(skipped.join('、') + '未获得有效轮廓，请换个方向或单独添加参考。');
      s.layer = 'delta';
    } finally {
      pass.dispose();
    }
  }
  function photo(file) {
    if (!file || !current || current.busy) return;
    if (file.size > 18 * 1024 ** 2) return error('单张参考图片需要小于等于 18 MiB。');
    perform('正在本机提取轮廓…', async (s) => {
      const form = new FormData();
      form.set('image', file, 'reference');
      const { blob, method } = await request('/api/reference/cutout', form);
      if (live(s)) await addImage(s, blob, method === 'alpha' ? '透明参考图' : '本机自动抠图');
    });
  }
  async function download(s) {
    const items = s.items.filter((item) => item.match);
    if (!items.length) return;
    const sheet = outlineSheet(s.job.id, items);
    try {
      const blob = await new Promise((resolve) => sheet.toBlob(resolve, 'image/png'));
      if (!live(s)) return;
      if (!blob) throw new Error('无法导出校对图。');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = 'forma-' + s.job.id + '-outlines.png';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    } finally {
      sheet.width = sheet.height = 0;
    }
  }
  $('#choosePhoto').onclick = () => chooser.click();
  chooser.onchange = () => {
    photo(chooser.files[0]);
    chooser.value = '';
  };
  $('#useMatte').onclick = () =>
    perform('正在读取抠图…', async (s) => {
      const { blob } = await request(fileURL(s.job, 'cutout.png'));
      if (live(s)) await addImage(s, blob, '任务抠图');
    });
  $('#useViews').onclick = () =>
    perform('正在读取三视图…', async (s) => {
      const missing = [
        [0, 'source.png'],
        [1, 'right.png'],
        [4, 'top.png'],
      ].filter(([i]) => !s.items[i].match);
      const first = s.index;
      try {
        for (const [index, name] of missing) {
          const { blob } = await request(fileURL(s.job, name));
          if (!live(s)) return;
          s.index = index;
          await addImage(s, blob, '建模输入');
        }
      } finally {
        s.index = s.items[first].match ? first : (missing[0]?.[0] ?? 0);
      }
    });
  $('#useOriginal').onclick = () => perform('正在读取修整前模型…', loadPrevious);
  $('#clearOutline').onclick = () => {
    const i = current.index;
    current.items[i].match = null;
    select(i);
  };
  $('#saveOutlines').onclick = () => perform('正在导出…', download);
  layers.forEach((b) => {
    b.onclick = () => {
      current.layer = b.dataset.layer;
      render();
    };
  });
  document.addEventListener('keydown', (e) => {
    if (!dialog.open || !current || current.busy) return;
    if (e.altKey || e.metaKey || e.ctrlKey || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    select((current.index + (e.key === 'ArrowLeft' ? 5 : 1)) % 6);
    if (tabs.contains(document.activeElement)) tabs.children[current.index].focus();
  });
  dialog.addEventListener('dragover', (e) => e.preventDefault());
  dialog.addEventListener('drop', (e) => {
    e.preventDefault();
    if (e.dataTransfer.files.length !== 1) return error('每个方向请放入一张参考图。');
    photo(e.dataTransfer.files[0]);
  });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    current = null;
    chooser.value = '';
    tabs.replaceChildren();
    g.clearRect(0, 0, canvas.width, canvas.height);
  });
  return {
    open(viewer, job, views, frames, index) {
      if (dialog.open) return;
      try {
        dialog.showModal();
      } catch {
        return toast('请退出全屏后重试。');
      }
      const items = views.map((view, i) => ({ view, frame: frames[i] }));
      current = { viewer, job, items, index };
      tabs.replaceChildren(...items.map(makeTab));
      busy(current, '');
      select(index);
    },
    close() {
      if (dialog.open) dialog.close();
    },
  };
}
