import { changeInput, changeMode, canChooseMode, isReuse, defaults } from './graph-model.mjs?v=16';
const $ = (q) => document.querySelector(q);
const all = (q) => Array.from(document.querySelectorAll(q));
const isImage = (file) => file?.type?.startsWith('image/');
// File handles stay in this browser session. A replaced image URL is always released.
export function createFields({ get, change, notify, fileURL, example }) {
  let image,
    photo,
    rev = 0;
  const controls = all('#graphFields [data-setting]');
  function clear() {
    rev++;
    if (photo) URL.revokeObjectURL(photo);
    photo = image = null;
  }
  function snapshot() {
    const { binding, config } = get();
    if (binding.file !== image) {
      clear();
      image = binding.file;
      if (config.input === 'image' && isImage(image)) photo = URL.createObjectURL(image);
    }
    return photo;
  }
  const file = $('#gFile');
  const drop = $('#gFileLabel');
  function fileAt(input) {
    if (!input) return;
    const picture = get().config.input === 'image';
    const valid = picture
      ? ['image/jpeg', 'image/png', 'image/webp'].includes(input.type)
      : /\.(zip|ply)$/i.test(input.name);
    if (!valid || !input.size || input.size > (picture ? 18 : 32) * 1024 ** 2)
      return notify(
        picture
          ? '请选择不超过 18 MiB 的 PNG、JPG 或 WebP。'
          : '请选择不超过 32 MiB 的 PLY 或 Forma ZIP。',
      );
    rev++;
    change(
      (d) => {
        d.binding = { file: input };
      },
      picture ? 'source' : 'mesh',
    );
  }
  file.onchange = () => {
    fileAt(file.files[0]);
    file.value = '';
  };
  drop.onkeydown = (e) => {
    if (['Enter', ' '].includes(e.key)) {
      e.preventDefault();
      file.click();
    }
  };
  drop.ondragover = (e) => {
    e.preventDefault();
    drop.classList.add('hover');
  };
  drop.ondragleave = () => drop.classList.remove('hover');
  drop.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove('hover');
    fileAt(e.dataTransfer.files[0]);
  };
  async function loadExample(mesh) {
    const generation = ++rev;
    const draft = get();
    const button = mesh ? $('#gMeshExample') : $('#gImageExample');
    button.disabled = true;
    try {
      const r = await fetch(mesh ? '/api/repair/example' : '/api/views/example/front');
      if (!r.ok) throw new Error('未能载入本机示例。');
      const blob = await r.blob();
      if (
        rev !== generation ||
        draft !== get() ||
        !$('#graphDialog').open ||
        get().config.input !== (mesh ? 'mesh' : 'image')
      )
        return;
      fileAt(
        new File([blob], mesh ? '修复示例-圆环.ply' : '阶梯孔座-剪影.png', { type: blob.type }),
      );
    } catch (e) {
      notify(e.message);
    } finally {
      button.disabled = false;
    }
  }
  $('#gMeshExample').onclick = () => loadExample(true);
  $('#gImageExample').onclick = () => loadExample(false);
  $('#gExample').onclick = () =>
    change((d) => {
      d.config.prompt = example(d.config.prompt);
    }, 'generate');
  $('#graphInput').onchange = (e) => {
    const choice = e.target.value;
    change((d) => {
      changeInput(d.config, choice);
      d.binding = {};
      d.positions = {};
      d.name = '';
    }, 'first');
  };
  for (const field of controls) {
    const key = field.dataset.setting;
    const discrete = field.tagName === 'SELECT' || field.type === 'checkbox';
    const handler = () => {
      const value =
        field.type === 'checkbox'
          ? field.checked
          : typeof defaults[key] === 'number'
            ? field.value === ''
              ? null
              : Number(field.value)
            : field.value;
      const patch = (d) => {
        const p = d.config;
        if (key === 'mode') changeMode(p, value);
        else {
          if (key === 'candidates' && value > 1) changeMode(p, 'image');
          if (key === 'review' && value) p.reconstruction = 'local';
          if (key === 'provider') p.steps = value === 'colab' ? 25 : 6;
          p[key] = value;
        }
      };
      change(patch, key === 'handoff' && value ? 'refine' : null, discrete ? null : key);
    };
    field[discrete ? 'onchange' : 'oninput'] = handler;
  }
  $('#graphFields').onsubmit = (e) => e.preventDefault();
  function render(step, focusChanged = false) {
    const { config: p, binding: b } = get();
    const bound = isReuse(p, step);
    const key = bound ? 'bound' : step;
    for (const panel of all('#graphFields [data-panel]'))
      panel.hidden = !panel.dataset.panel.split(' ').includes(key);
    for (const field of controls) {
      const val = p[field.dataset.setting];
      if (field.type === 'checkbox') field.checked = !!val;
      else if (
        (document.activeElement !== field || focusChanged) &&
        field.value !== String(val ?? '')
      )
        field.value = val ?? '';
    }
    for (const option of $('#graphInput').options) {
      if (['raw', 'reference', 'matte'].includes(option.value))
        option.hidden = option.disabled = p.input !== option.value;
    }
    $('#graphInput').value = p.input;
    $('#gFileHint').textContent =
      p.input === 'image' ? 'PNG · JPG · WebP，18 MiB 以内' : '彩色 PLY 或 Forma ZIP，32 MiB 以内';
    $('#gFileName').textContent = b.file?.name || '点击选择或拖入文件';
    $('#gMeshExample').hidden = p.input !== 'mesh';
    $('#gImageExample').hidden = p.input !== 'image';
    file.accept = p.input === 'image' ? 'image/png,image/jpeg,image/webp' : '.ply,.zip';
    const url = snapshot();
    $('#gImage').hidden = !url;
    if (url) $('#gImage').src = url;
    else $('#gImage').removeAttribute('src');
    if (bound) {
      const pic =
        p.input === 'reference'
          ? b.choice?.file || 'source.png'
          : p.input === 'matte'
            ? 'cutout.png'
            : 'preview.png';
      $('#gBoundName').textContent = (b.job.annotation?.name || b.job.title) + ' · ' + b.job.id;
      $('#gBoundImage').hidden = !b.job.files.includes(pic);
      if (!$('#gBoundImage').hidden) $('#gBoundImage').src = fileURL(b.job, pic);
    }
    $('#gFillValue').value = p.fill + '%';
    $('#gSteps').max = p.provider === 'colab' ? 100 : 20;
    $('#gEngineRow').hidden = $('#gCfgRow').hidden = p.provider !== 'colab';
    $('#gChoiceHint').hidden = p.candidates === 1;
    $('#gCompute').disabled = p.review;
    $('#gComputeHint').hidden = !p.review;
    $('#gResolution option[value="256"]').disabled = p.input === 'views';
    $('#gBuild').hidden = !canChooseMode(p) || step === 'refine';
    $('#gMode option[value=image]').disabled = p.input !== 'text';
    $('#gAfter').hidden = p.mode === 'image';
  }
  return { clear, render, snapshot };
}
