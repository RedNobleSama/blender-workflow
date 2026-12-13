const $ = (q) => document.querySelector(q);
const pressed = (b, on) => b.setAttribute('aria-pressed', String(on));

export function createCandidates({
  request,
  textOptions,
  select,
  fillForm,
  fileURL,
  busy,
  toast,
  current,
  scrollToSection,
  onPick,
}) {
  const setup = $('#candidateSetup'),
    submit = $('#runCandidates'),
    grid = $('#candidateGrid');
  const quantities = Array.from(setup.querySelectorAll('[data-count]'));
  const chosen = new Map();
  let form,
    count = 3,
    key = '',
    number = 1,
    solo = false;

  function configure(n) {
    count = n;
    const cloud = form.get('provider') === 'colab';
    const seed = form.get('seed'),
      steps = Number(form.get('steps'));
    quantities.forEach((b) => pressed(b, Number(b.dataset.count) === count));
    $('#batchCost').textContent = count + ' 张 × ' + steps + ' 步 · 共 ' + count * steps + ' 个采样步骤';
    $('#batchSeeds').textContent =
      seed === ''
        ? '随机起始种子，后续每张递增 1'
        : '种子 ' + Array.from({ length: count }, (_, i) => (Number(seed) + i) % 2 ** 32).join(' / ');
    $('#batchHint').textContent =
      (cloud
        ? '将通过 H3 依次向 Colab 发送 ' +
          count +
          ' 次提示词和参数。停止等待后，已提交的计算可能仍会继续。'
        : '本机只加载一次模型，逐张生成。取消时保留已完成的图。') + '选好一张后再建模。';
    $('#runCandidates span').textContent = '生成 ' + count + ' 张参考图';
    form.set('candidates', String(count));
  }
  quantities.forEach((button) => (button.onclick = () => configure(Number(button.dataset.count))));
  $('#newCandidates').onclick = () => {
    if (submit.disabled) return;
    try {
      form = textOptions();
    } catch (e) {
      return toast(e.message);
    }
    form.set('mode', 'image');
    form.set('resolution', $('#res').value);
    $('#batchPreview').textContent = form.get('prompt');
    $('#batchModel').textContent =
      form.get('provider') === 'colab'
        ? 'Colab · ' + (form.get('engine') === 'sdxl' ? 'SDXL' : 'SD 1.5')
        : '本地 CPU';
    $('#batchError').hidden = true;
    configure(count);
    setup.showModal();
  };
  submit.onclick = async () => {
    if (submit.disabled) return;
    $('#batchError').hidden = true;
    submit.disabled = true;
    quantities.forEach((button) => (button.disabled = true));
    try {
      const job = await request('/api/jobs', form);
      setup.close();
      select(job, false);
      if (innerWidth <= 800) scrollToSection('article');
    } catch (e) {
      $('#batchError').hidden = false;
      $('#batchError').textContent = e.message;
      if (!setup.open) toast(e.message);
    } finally {
      submit.disabled = false;
      quantities.forEach((button) => (button.disabled = false));
    }
  };

  function picked() {
    const j = current();
    if (!j?.candidates) return null;
    const choice = j.candidates[(chosen.get(j.id) || 1) - 1];
    return choice && j.files.includes(choice.file) ? choice : null;
  }

  function choose(index, single = solo) {
    const j = current(),
      choice = j?.candidates?.[index - 1];
    if (!choice || !j.files.includes(choice.file)) return;
    number = index;
    chosen.set(j.id, index);
    solo = single;
    onPick(j, choice);
    render(j);
  }
  function move(step) {
    const j = current();
    const ready = j.candidates.filter((c) => j.files.includes(c.file));
    if (!ready.length) return;
    const i = ready.findIndex((c) => c.index === number);
    choose(ready[(i + step + ready.length) % ready.length].index);
  }

  $('#prevChoice').onclick = () => move(-1);
  $('#nextChoice').onclick = () => move(1);
  $('#viewOne').onclick = () => choose(number, true);
  function overview() {
    solo = false;
    render(current());
  }
  $('#viewAll').onclick = overview;
  $('#applyChoice').onclick = () => {
    const selected = picked();
    if (!selected) return;
    fillForm(current());
    $('#seed').value = selected.seed;
    $('#advanced').open = true;
    if (innerWidth <= 800) scrollToSection('aside');
    toast('已套用第 ' + selected.index + ' 张的提示词、种子和采样参数。');
  };
  function slot(c) {
    const button = $('#candidateSlot').content.firstElementChild.cloneNode(true);
    button.dataset.index = c.index;
    button.querySelector('.candidateNumber').textContent = String(c.index).padStart(2, '0');
    button.querySelector('small').textContent = '种子 ' + c.seed;
    button.onclick = () => choose(c.index);
    button.ondblclick = () => choose(c.index, true);
    button.onkeydown = (e) => {
      if (!['ArrowLeft', 'ArrowRight', 'ArrowDown', 'ArrowUp'].includes(e.key)) return;
      e.preventDefault();
      move(['ArrowLeft', 'ArrowUp'].includes(e.key) ? -1 : 1);
      grid.children[number - 1].focus();
    };
    return button;
  }
  function render(j) {
    const items = j.candidates;
    $('#workspace').classList.toggle('gallery', !!items);
    $('#choiceNav').hidden = $('#choiceBar').hidden = !items;
    $('#tabs').hidden = !!items;
    if (!items) {
      grid.hidden = true;
      if (key) {
        key = '';
        grid.replaceChildren();
        $('#reuse span').textContent = '用此图建模';
      }
      return;
    }
    if (key !== j.id) {
      key = j.id;
      number = chosen.get(j.id) || 1;
      solo = false;
      grid.dataset.count = items.length;
      grid.replaceChildren(...items.map(slot));
    }
    const choice = picked();
    const count = items.filter((c) => j.files.includes(c.file)).length;
    items.forEach((c, i) => {
      const b = grid.children[i],
        img = b.querySelector('img'),
        wait = b.querySelector('.candidateWait');
      const ready = j.files.includes(c.file),
        active = c === choice;
      const running = !ready && j.status === 'running' && i === count;
      const state = ready ? '已生成' : running ? '生成中' : busy(j) ? '等待中' : '未生成';
      b.disabled = img.hidden = !ready;
      b.classList.toggle('creating', running);
      wait.hidden = ready;
      if (ready && !img.hasAttribute('src')) img.src = fileURL(j, c.file);
      wait.querySelector('span').textContent = state;
      b.setAttribute('aria-label', '第 ' + c.index + ' 张，种子 ' + c.seed + '，' + state);
      b.title = ready ? '点击选择，双击放大查看' : state;
      pressed(b, active);
      b.querySelector('.candidateTick').hidden = !active;
    });
    $('#stageWait').hidden = true;
    $('#still').hidden = !(solo && choice);
    grid.hidden = !$('#still').hidden;
    for (const [id, active] of [
      ['#viewOne', solo],
      ['#viewAll', !solo],
    ]) {
      pressed($(id), active);
      $(id).classList.toggle('active', active);
    }
    $('#viewOne').disabled = $('#applyChoice').disabled = !choice;
    $('#nextChoice').disabled = $('#prevChoice').disabled = count < 2;
    $('#saveImage').hidden = !choice;
    $('#reuse').hidden = !choice || busy(j);
    const label = choice
      ? number + ' / ' + items.length + ' · 种子 ' + choice.seed
      : busy(j)
        ? '等待第一张图'
        : '暂无可用图片';
    if ($('#chosenLabel').textContent !== label) $('#chosenLabel').textContent = label;
    if (choice) {
      $('#reuse span').textContent = '用第 ' + number + ' 张建模';
      const url = fileURL(j, choice.file);
      if ($('#resultPhoto').getAttribute('src') !== url) $('#resultPhoto').src = url;
      if (solo && $('#photo').getAttribute('src') !== url) $('#photo').src = url;
      $('#photo').alt = '第 ' + number + ' 张候选图';
    }
  }
  return { render, picked, overview };
}
