import { library, portable, readTemplate } from './graph-model.mjs?v=16';
import { element, icon } from './graph-board.js?v=16';

const $ = (q) => document.querySelector(q);
const key = 'forma.graph.templates.v1';
const label = (template) => {
  const p = template.settings;
  return [
    'text' === p.input
      ? '文字'
      : p.input === 'mesh'
        ? '网格'
        : p.input === 'views'
          ? '三视图'
          : '图片',
    p.provider === 'colab' || p.reconstruction === 'colab' ? 'Colab' : '本机',
    p.mode === 'image'
      ? p.candidates + ' 张'
      : p.mode === 'tripo'
        ? 'TripoSR ' + p.resolution
        : p.mode === 'quick'
          ? '快速轮廓'
          : 'Blender',
    p.handoff ? p.mm + ' mm' : '',
    p.prompt ? '含提示词' : '',
  ]
    .filter(Boolean)
    .join(' · ');
};

export function createTemplates({ get, use, notify }) {
  const dialog = $('#graphTemplates'),
    selector = $('#graphPreset'),
    name = $('#gTemplateName'),
    list = $('#gTemplateList'),
    include = $('#gSaveText'),
    status = $('#gTemplateStatus');
  let saved = [],
    unreadable = false;
  const alert = (message, bad = false) => {
    status.textContent = message;
    status.classList.toggle('issue', bad);
  };
  function load() {
    unreadable = false;
    saved = [];
    try {
      const data = JSON.parse(localStorage.getItem(key) || '[]');
      if (!Array.isArray(data) || data.length > 60) throw new Error();
      saved = data.map(readTemplate);
    } catch {
      unreadable = true;
      alert('浏览器模板无法读取，已保留原内容。仍可导入和导出 JSON。', true);
    }
  }
  function openChoice(template) {
    use(readTemplate(template));
    if (dialog.open) dialog.close();
    notify('已载入模板 · ' + template.name);
  }
  function commit(next) {
    if (unreadable) throw new Error('本地模板不可写，请改用导出 JSON。');
    if (next.length > 60) throw new Error('本地已保存 60 个模板，可先导出或移除不再使用的模板。');
    try {
      const raw = localStorage.getItem(key) || '[]';
      if (JSON.stringify(JSON.parse(raw).map(readTemplate)) !== JSON.stringify(saved)) {
        load();
        refresh();
        throw new Error('模板列表已被其他页面更新，请重新检查。');
      }
      localStorage.setItem(key, JSON.stringify(next));
    } catch (e) {
      throw new Error(
        e.message?.includes('其他页面') ? e.message : '浏览器未能写入模板，请使用导出 JSON。',
      );
    }
    saved = next;
    refresh();
  }
  function refresh() {
    selector.replaceChildren(new Option('载入模板', ''));
    const builtins = document.createElement('optgroup');
    builtins.label = '内置路线';
    for (const [k, t] of Object.entries(library)) builtins.append(new Option(t.name, k));
    selector.append(builtins);
    const custom = document.createElement('optgroup');
    custom.label = '我的模板';
    list.replaceChildren();
    saved.forEach((t, i) => {
      custom.append(new Option(t.name, 'custom-' + i));
      const row = element('div', 'gTemplateRow'),
        go = element('button', 'gLoadChoice'),
        remove = element('button', 'plain');
      go.append(element('b', '', t.name), element('small', '', label(t)));
      go.onclick = () => openChoice(t);
      remove.append(icon('x'));
      remove.setAttribute('aria-label', '移除模板 ' + t.name);
      remove.title = '移除本地模板';
      remove.onclick = () => {
        if (!remove.dataset.confirm) {
          remove.dataset.confirm = 'true';
          remove.textContent = '确认移除';
          setTimeout(() => {
            remove.replaceChildren(icon('x'));
            delete remove.dataset.confirm;
          }, 3500);
          return;
        }
        try {
          commit(saved.filter((_, j) => i !== j));
          alert('已移除 ' + t.name);
        } catch (e) {
          alert(e.message, true);
        }
      };
      row.append(go, remove);
      list.append(row);
    });
    if (saved.length) selector.append(custom);
    else list.append(element('div', 'gEmpty', '保存后可在画布的「载入模板」里选择。'));
  }
  function snapshot() {
    const current = get();
    if (!name.value.trim()) throw new Error('请填写模板名称。');
    return portable(current.config, name.value, current.positions, include.checked);
  }
  $('#graphManage').onclick = () => {
    alert('');
    load();
    refresh();
    const current = get();
    name.value = current.name || '';
    include.checked = false;
    $('#gSaveTextRow').hidden = current.config.input !== 'text';
    dialog.showModal();
    name.select();
  };
  $('#gSaveTemplate').onclick = () => {
    try {
      const t = snapshot();
      if (saved.some((v) => v.name === t.name)) throw new Error('已有同名模板，请换个名称。');
      commit([t, ...saved]);
      get().name = t.name;
      dialog.close();
      notify('模板已保存 · ' + t.name);
    } catch (e) {
      alert(e.message, true);
    }
  };
  name.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.isComposing) $('#gSaveTemplate').click();
  };
  $('#gExportTemplate').onclick = () => {
    try {
      const t = snapshot();
      const a = document.createElement('a');
      a.download = 'forma-workflow.json';
      a.href = URL.createObjectURL(
        new Blob([JSON.stringify(t, null, 2) + '\n'], { type: 'application/json' }),
      );
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      alert('已导出 JSON，未包含任务文件。');
    } catch (e) {
      alert(e.message, true);
    }
  };
  $('#gImportTemplate').onclick = () => $('#gImportFile').click();
  $('#gImportFile').onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = '';
    if (!file) return;
    try {
      if (file.size > 16384) throw new Error('请使用不超过 16 KiB 的工作流模板。');
      const t = readTemplate(JSON.parse(await file.text()));
      if (dialog.open) openChoice(t);
    } catch (e) {
      alert(e instanceof SyntaxError ? '无法读取模板 JSON。' : e.message, true);
    }
  };
  selector.onchange = () => {
    const value = selector.value;
    selector.value = '';
    if (!value) return;
    if (value.startsWith('custom-')) openChoice(saved[Number(value.slice(7))]);
    else if (Object.hasOwn(library, value)) use(value);
  };
  dialog.addEventListener(
    'close',
    () => ($('#graphName').textContent = get().name || '未命名工作流'),
  );
  return {
    refresh: () => {
      load();
      refresh();
    },
  };
}
