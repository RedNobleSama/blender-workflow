// Local visual hull. Send only the displayed, oriented cutouts to the job.
const $ = (q) => document.querySelector(q);
const files = ['source.png', 'right.png', 'top.png'];
const directions = ['front', 'right', 'top'];

async function transform(blob, rotate) {
  const image = await createImageBitmap(blob);
  try {
    const canvas = document.createElement('canvas');
    canvas.width = rotate ? image.height : image.width;
    canvas.height = rotate ? image.width : image.height;
    const g = canvas.getContext('2d');
    if (rotate) g.setTransform(0, 1, -1, 0, canvas.width, 0);
    else g.setTransform(-1, 0, 0, 1, canvas.width, 0);
    g.drawImage(image, 0, 0);
    const result = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    if (!result) throw new Error('无法调整方向，请重新选择图片。');
    return result;
  } finally {
    image.close();
  }
}

export function createHull({ request, select, fileURL, toast }) {
  const dialog = $('#hullDialog'),
    cards = Array.from($('#hullViews').children),
    submit = $('#buildHull');
  const name = $('#hullName'),
    res = $('#hullRes');
  let session;
  const live = (s) => s === session && dialog.open;
  const count = (s) => s.photos.filter(Boolean).length;
  function clearURLs(s) {
    for (const photo of s?.photos || []) if (photo) URL.revokeObjectURL(photo.url);
  }
  function update(s, message, status = '') {
    if (!live(s)) return;
    const n = count(s);
    $('#hullInspect').dataset.status = status;
    $('#hullMsg').textContent = message;
    $('#hullGrid').textContent = s.report ? s.report.grid.join(' × ') + ' 格' : '';
    $('#loadHullExample').hidden = n > 0;
    $('#loadHullExample').disabled = res.disabled = !!s.busy;
    name.disabled = !!s.posting;
    submit.disabled = s.busy || !s.report || !!s.report.blocked;
    submit.querySelector('span').textContent = s.posting
      ? '正在提交…'
      : s.parent
        ? '生成新版本'
        : '生成三维模型';
    dialog.querySelector('.close').disabled = !!s.posting;
    cards.forEach((card, i) => {
      const photo = s.photos[i];
      const group = card.querySelector('.hullPicture'),
        img = group.querySelector('img');
      group.disabled = !!s.busy;
      group.querySelector('span').hidden = !!photo;
      img.hidden = !photo;
      if (photo && img.getAttribute('src') !== photo.url) img.src = photo.url;
      if (!photo) img.removeAttribute('src');
      const loss = card.querySelector('.hullLoss');
      const overlay = s.report?.overlays?.[i];
      loss.hidden = !overlay;
      if (overlay) loss.src = 'data:image/png;base64,' + overlay;
      else loss.removeAttribute('src');
      const area = s.report?.coverage[i];
      card.querySelector('strong').textContent =
        area != null ? '相容 ' + (area * 100).toFixed(1) + '%' : photo ? '已添加' : '待添加';
      for (const btn of card.querySelectorAll('[data-fix]')) btn.disabled = !photo || s.busy;
    });
  }
  function replace(s, index, blob) {
    const before = s.photos[index];
    s.photos[index] = blob ? { blob, url: URL.createObjectURL(blob) } : null;
    if (before) URL.revokeObjectURL(before.url);
  }
  function form(s) {
    const data = new FormData();
    directions.forEach((d, i) => data.set(d, s.photos[i].blob, d + '.png'));
    data.set('resolution', res.value);
    if (name.value.trim()) data.set('name', name.value.trim());
    if (s.parent) data.set('parent', s.parent);
    return data;
  }
  function ready(s) {
    if (!s.report) return update(s, '已添加 ' + count(s) + ' / 3 面，添加齐后自动检查比例和朝向。');
    if (s.report.blocked) return update(s, s.report.blocked, 'error');
    const low = Math.min(...s.report.coverage);
    const hint =
      low < 1 ? '红色部分无法保留，请核对三张图的方向和轮廓。' : '轮廓检查通过，仍需核对图片方向。';
    update(s, hint, low < 0.96 ? 'warn' : 'ok');
  }
  async function change(note, action) {
    const s = session;
    if (!s || s.busy) return;
    const before = s.report;
    const original = [...s.photos];
    s.busy = true;
    s.report = null;
    update(s, note);
    try {
      if (action) await action(s);
      if (!live(s)) return;
      if (count(s) === 3) {
        update(s, '正在核对三面比例和共同体积…');
        s.report = await request('/api/views/check', form(s));
      }
      if (!live(s)) return;
      s.busy = false;
      ready(s);
    } catch (e) {
      if (!live(s)) return;
      s.busy = false;
      if (action && original.every((value, i) => value === s.photos[i])) s.report = before;
      update(s, e.message || '检查失败，请重新选择图片。', 'error');
    }
  }
  function fileAt(index, file) {
    if (!file || !session || session.busy) return;
    if (file.size > 18 * 1024 ** 2)
      return update(session, '每张图片请控制在 18 MiB 以内。', 'error');
    return change('正在本机准备抠图…', async (s) => {
      const f = new FormData();
      f.set('image', file, 'reference');
      const { blob } = await request('/api/reference/cutout', f);
      if (live(s)) replace(s, index, blob);
    });
  }
  function loadSet(job) {
    return change(job ? '正在读取三个方向…' : '正在载入示例…', async (s) => {
      const images = await Promise.all(
        directions.map((d, i) => request(job ? fileURL(job, files[i]) : '/api/views/example/' + d)),
      );
      if (!live(s)) return;
      images.forEach(({ blob }, i) => replace(s, i, blob));
      if (!job) name.value = '阶梯孔座 · 三视图';
    });
  }
  cards.forEach((card, index) => {
    const input = card.querySelector('input');
    card.querySelector('.hullPicture').onclick = () => input.click();
    input.onchange = () => {
      fileAt(index, input.files[0]);
      input.value = '';
    };
    card.ondragover = (e) => {
      e.preventDefault();
      card.classList.add('over');
    };
    card.ondragleave = () => card.classList.remove('over');
    card.ondrop = (e) => {
      card.classList.remove('over');
      e.preventDefault();
      if (session.busy) return;
      if (e.dataTransfer.files.length !== 1)
        return update(session, '每个方向请放入一张图片。', 'error');
      fileAt(index, e.dataTransfer.files[0]);
    };
    for (const button of card.querySelectorAll('[data-fix]')) {
      button.onclick = () =>
        change('正在调整方向…', async (s) => {
          const what = button.dataset.fix;
          const next =
            what === 'remove' ? null : await transform(s.photos[index].blob, what === 'rotate');
          if (live(s)) replace(s, index, next);
        });
    }
  });
  res.onchange = () => change('正在更新网格…');
  $('#loadHullExample').onclick = () => loadSet(null);
  submit.onclick = async () => {
    const s = session;
    if (!s || s.busy || !s.report || s.report.blocked) return;
    s.posting = s.busy = true;
    update(s, '正在新建本机任务…');
    try {
      const data = form(s);
      if (s.layout) data.set('canvas', JSON.stringify(s.layout));
      const result = await request('/api/views', data);
      if (!live(s)) return;
      s.posting = false;
      dialog.close();
      select(result);
      s.after?.(result);
      if (innerWidth <= 800) $('article').scrollIntoView({ block: 'start' });
    } catch (e) {
      if (!live(s)) return;
      s.busy = s.posting = false;
      update(s, e.message || '创建失败，请稍后重试。', 'error');
    }
  };
  dialog.addEventListener('cancel', (e) => {
    if (session?.posting) e.preventDefault();
  });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    clearURLs(session);
    session = null;
    for (const img of dialog.querySelectorAll('img')) img.removeAttribute('src');
  });
  function open(job = null, graph = null) {
    if (dialog.open) return;
    try {
      dialog.showModal();
    } catch {
      return toast('请退出全屏后重试。');
    }
    clearURLs(session);
    session = {
      photos: [null, null, null],
      parent: job?.id || '',
      layout: graph?.layout,
      after: graph?.after,
    };
    name.value = job?.annotation?.name || job?.title || '';
    res.value = String(graph?.resolution || job?.options.resolution || 128);
    ready(session);
    if (job) loadSet(job);
  }
  $('#openHull').onclick = $('#freshViews').onclick = () => open();
  function describe(job) {
    $('#hullSummary').hidden = !job;
    const buttons = Array.from($('#hullThumbnails').children);
    buttons.forEach((button, index) => {
      const image = button.querySelector('img');
      if (!job) {
        image.removeAttribute('src');
        button.onclick = null;
        return;
      }
      image.src = fileURL(job, files[index]);
      button.querySelector('small').textContent =
        '相容 ' + (job.hull.coverage[index] * 100).toFixed(1) + '%';
      button.onclick = () => {
        open(job);
        cards[index].querySelector('.hullPicture').scrollIntoView({ block: 'nearest' });
      };
    });
    if (job) $('#hullSampling').textContent = job.hull.grid.join(' × ') + ' 格';
  }
  return { open, describe };
}
