import { stageInfo } from './flow.js?v=16';
import {
  library,
  presets,
  canChooseMode,
  changeMode,
  isReuse,
  wire,
  routing,
  problem,
  positionsFor,
  requestPlan,
} from './graph-model.mjs?v=16';
import { createBoard, arrange, icon } from './graph-board.js?v=16';
import { createTemplates } from './graph-templates.js?v=16';
import { createFields } from './graph-fields.js?v=16';
import { createDetails, nameOf, node } from './graph-detail.js?v=16';

const $ = (q) => document.querySelector(q);
const liveSteps = (j) => [...stageInfo.route(j), ...(j.canvas?.handoff ? ['refine'] : [])];
const draftSteps = (d) => routing(d.config, d.binding.job);
const active = (j) => j && ['queued', 'running'].includes(j.status);
const compact = () => $('#graphPad').clientWidth < 580;
function snapshot(d) {
  return {
    name: d.name,
    config: { ...d.config },
    positions: structuredClone(d.positions),
    binding: { ...d.binding },
  };
}
const template = (k) => ({ config: presets(k), name: library[k].name, positions: {}, binding: {} });
const label = (k, live) => (k === 'refine' ? '手动确认' : live ? '节点记录' : '参数');

export function createGraph({
  current,
  readMain,
  availability,
  select,
  flow,
  finish,
  hull,
  request,
  makeLink,
  fileURL,
  pick,
  view,
  example,
  toast,
}) {
  const dialog = $('#graphDialog'),
    run = $('#graphRun'),
    warning = $('#graphWarning'),
    liveButton = $('#graphLive');
  let draft,
    mode = 'draft',
    chosen,
    latest,
    liveLayout = {},
    stamp = '',
    follow = true,
    posting = false,
    revision = 0;
  let lastEdit = '',
    messages,
    editingTime = 0,
    liveChoice = '',
    draftChoice = '';
  const undo = [];
  const get = () => draft;
  const close = () => dialog.close();
  function notify(message) {
    clearTimeout(messages);
    if (!dialog.open) return toast(message);
    const bubble = $('#graphBubble');
    bubble.textContent = message;
    bubble.hidden = false;
    messages = setTimeout(() => (bubble.hidden = true), 3200);
  }
  function remember(key = '') {
    if (mode !== 'draft' || !draft) return;
    if (!key || lastEdit !== key || performance.now() - editingTime > 1300) {
      undo.push({ draft: snapshot(draft), chosen });
      if (undo.length > 35) undo.shift();
    }
    editingTime = performance.now();
    lastEdit = key;
    $('#graphUndo').disabled = !undo.length;
  }
  function undoEdit() {
    if (mode !== 'draft' || !undo.length || posting) return;
    const prior = undo.pop();
    draft = prior.draft;
    chosen = prior.chosen;
    lastEdit = '';
    render(true, true);
  }
  function choose(key) {
    if (posting) return;
    if (chosen === key) {
      follow = false;
      return;
    }
    const keys = mode === 'draft' ? draftSteps(draft) : liveSteps(latest);
    if (!keys.includes(key)) return;
    chosen = key;
    follow = false;
    lastEdit = '';
    render(false, true);
  }
  function change(patch, target = null, field = null) {
    if (posting || mode !== 'draft') return;
    const previous = draftSteps(draft);
    const copy = snapshot(draft);
    try {
      patch(copy);
    } catch (e) {
      notify(e.message);
      return;
    }
    remember(field);
    const keys = draftSteps(copy);
    const reroute = previous.join() !== keys.join();
    if (reroute) {
      const proposed = arrange(keys, compact());
      if (keys.some((k) => !copy.positions[k])) copy.positions = proposed;
      else copy.positions = positionsFor(copy.positions, keys);
    }
    draft = copy;
    const before = chosen;
    if (target === 'first') chosen = keys[0];
    else if (keys.includes(target)) chosen = target;
    else if (!keys.includes(chosen))
      chosen = keys[Math.max(0, Math.min(previous.indexOf(chosen), keys.length - 1))];
    render(reroute, before !== chosen || !field);
  }
  function replace(next, selected) {
    if (posting) return;
    if (mode === 'live') {
      liveChoice = chosen;
      mode = 'draft';
      chosen = draftChoice;
    }
    remember();
    draft = next;
    const ids = draftSteps(draft);
    chosen = ids.includes(selected) ? selected : ids[0];
    render(true, true);
  }
  function use(value) {
    if (typeof value === 'string') {
      const next = template(value);
      if (next.config.input === 'text' && !next.config.prompt) {
        next.config.prompt = draft.config.prompt;
        next.config.negative = draft.config.negative;
      }
      if (
        ['image', 'mesh'].includes(next.config.input) &&
        next.config.input === draft.config.input &&
        draft.binding.file
      )
        next.binding = { file: draft.binding.file };
      replace(next);
    } else
      replace({
        name: value.name,
        config: value.settings,
        positions: value.positions,
        binding: {},
      });
  }
  function toggle(k, position = null) {
    const exists = draftSteps(draft).includes(k);
    if (position && exists) {
      change((d) => {
        d.positions[k] = position;
      }, k);
      return;
    }
    change(
      (d) => {
        const p = d.config;
        if (k === 'cutout') changeMode(p, exists ? 'image' : 'tripo');
        else if (k === 'reconstruct') changeMode(p, exists ? 'quick' : 'tripo');
        else if (k === 'refine' && p.mode !== 'image') p.handoff = !exists;
        else throw new Error('请先连接建模节点。');
        if (position) d.positions[k] = position;
      },
      exists ? null : k,
    );
  }
  function connect(from, to) {
    if (isReuse(draft.config, from) && draft.config.input === 'raw')
      return notify('该节点使用已发布的网格。');
    change((d) => wire(d.config, from, to), to);
  }
  const board = createBoard({
    choose,
    beforeMove: () => remember(),
    moveDone: () => {},
    connect,
    insert: toggle,
    notify,
  });
  const fields = createFields({ get, change, notify, fileURL, example });
  const templates = createTemplates({ get, use, notify });
  async function openFinish(job) {
    const version = revision;
    try {
      const source = await request('/api/jobs/' + job.parent);
      if (dialog.open && version === revision && latest?.id === job.id) {
        close();
        finish.open(source, job.finish);
      }
    } catch (e) {
      notify(e.message);
    }
  }
  const detail = createDetails({
    fileURL,
    makeLink,
    close,
    flow,
    finish,
    pick,
    reroute: replace,
    openFinish,
    view: (file) => {
      close();
      view(file);
    },
  });
  function preview(k, p, j) {
    const source = j || draft.binding.job;
    if (!j && k === 'source' && p.input === 'image') return fields.snapshot();
    if (!source) return '';
    if (!j && !isReuse(p, k) && !(p.input === 'views' && k === 'views')) return '';
    const name =
      k === 'generate'
        ? pick()?.file || 'source.png'
        : k === 'views'
          ? 'source.png'
          : k === 'source'
            ? (!j && draft.binding.choice?.file) || 'source.png'
            : k === 'cutout'
              ? 'cutout.png'
              : ['blender', 'print', 'audit', 'refine'].includes(k)
                ? 'preview.png'
                : '';
    return name && source.files.includes(name) ? fileURL(source, name) : '';
  }
  function draftControls(p, steps) {
    const chips = [
      ['graphCut', 'cutout'],
      ['graphTripo', 'reconstruct'],
      ['graphFinish', 'refine'],
    ];
    for (const [id, k] of chips) {
      const button = $('#' + id);
      const on = steps.includes(k);
      button.setAttribute('aria-pressed', String(on));
      button.hidden =
        k === 'cutout' ? p.input !== 'text' : k === 'reconstruct' ? !canChooseMode(p) : false;
      button.disabled = k === 'refine' && p.mode === 'image';
      button.title = (on ? '移除' : '添加') + nameOf(k) + '节点';
    }
    $('#graphUndo').disabled = !undo.length;
    const issue = problem(p, draft.binding);
    const cloud = p.provider === 'colab' || p.reconstruction === 'colab';
    const notice = [
      p.provider === 'colab' ? '将提示词和参数发给 H3' : null,
      p.reconstruction === 'colab' ? '将透明抠图上传到 H3' : null,
    ]
      .filter(Boolean)
      .join('，');
    const local = availability();
    const unavailable = [
      p.input === 'text' && p.provider === 'local' && local['Stable Diffusion'] === false
        ? 'Stable Diffusion'
        : '',
      p.mode === 'tripo' && !p.review && p.reconstruction === 'local' && local.TripoSR === false
        ? 'TripoSR'
        : '',
      p.mode === 'hull' && local['三视图'] === false ? '三视图' : '',
      p.mode !== 'image' && !p.review && local.Blender === false ? 'Blender' : '',
    ].filter(Boolean);
    const info = unavailable.length ? '本机尚未就绪 · ' + unavailable.join('、') : '';
    const message = issue || [notice, info].filter(Boolean).join('。');
    warning.hidden = !message;
    warning.textContent = message;
    warning.classList.toggle('issue', !!issue);
    run.disabled = posting || !!issue;
    const ready = p.input === 'views' ? '核对三视图' : cloud ? '使用 Colab 运行' : '运行工作流';
    run.querySelector('span').textContent = posting ? '提交中…' : ready;
    run.dataset.cloud = String(cloud);
    const automatic = steps.filter(
      (k) => k !== 'refine' && !isReuse(p, k) && !['mesh', 'views'].includes(k),
    );
    const summary = [automatic.length + ' 个执行节点'];
    if (p.input === 'text' && p.steps) summary.push(p.steps * p.candidates + ' 步采样');
    if (p.review) summary.push('抠图后暂停');
    if (p.handoff) summary.push('手动修整');
    $('#graphEstimate').textContent = summary.join(' · ');
  }
  function liveControls(j) {
    const p = j.progress;
    $('#graphState').textContent = stageInfo.states[j.status];
    $('#graphPercent').textContent = p.percent + '%';
    $('#graphCount').textContent = p.completed + ' / ' + p.total + ' 步';
    $('#graphMeter').style.setProperty('--pct', p.percent + '%');
    $('#graphMeter').setAttribute('aria-valuenow', p.percent);
    $('#graphMeter').setAttribute(
      'aria-valuetext',
      p.percent + '%，本次已完成 ' + p.completed + ' / ' + p.total + ' 步',
    );
    $('#graphMeter').classList.toggle('uncertain', p.indeterminate);
    $('#graphTracker').dataset.state = j.status;
    $('#graphStop').hidden = !active(j) || !j.can_cancel;
    $('#graphStop').disabled = !!j.stopping;
    $('#graphStop span').textContent = j.stopping ? '正在停止…' : $('#stopJob span').textContent;
    $('#graphStop').title = $('#stopJob').title;
    const error =
      j.status === 'failed'
        ? j.error
        : j.status === 'cancelled'
          ? j.notice || '本次任务已取消。'
          : '';
    warning.hidden = !error;
    warning.textContent = error;
    warning.classList.toggle('issue', !!error);
    const estimate =
      j.canvas?.handoff && j.status === 'done'
        ? '建模完成 · 待确认修整'
        : j.status === 'review'
          ? '检查抠图后可继续建模'
          : j.progress.completed + ' / ' + j.progress.total + ' 步 · ' + stageInfo.states[j.status];
    $('#graphEstimate').textContent = estimate;
    run.disabled = false;
    run.dataset.cloud = 'false';
    let title = '返回工作台',
      action = close;
    if (j.status === 'review') {
      title = '检查抠图并继续';
      action = () => {
        close();
        flow.open('cutout');
      };
    } else if (!active(j) && j.files.includes('model.glb') && (!j.finish || chosen === 'refine')) {
      title = j.canvas?.handoff ? '确认修整参数' : '修整与打印';
      action = () => {
        close();
        finish.open(j);
      };
    } else if (j.status === 'done' && j.files.includes('model.3mf')) {
      title = '查看打印文件';
      action = () => {
        close();
        $('#bambu').click();
      };
    } else if (j.status === 'done' && j.candidates) {
      title = '返回工作台选图';
      action = () => {
        close();
        view('source.png');
      };
    } else if (j.can_retrieve) {
      title = '查看取回选项';
      action = () => {
        close();
        flow.open(j.stage);
      };
    }
    run.querySelector('span').textContent = title;
    run.onclick = action;
  }
  function render(refit = false, changed = false) {
    if (!dialog.open) return;
    const live = mode === 'live' && !!latest;
    const j = live ? latest : null;
    const p = live ? { ...j.options, ...j.canvas?.handoff } : draft.config;
    const ids = live ? liveSteps(j) : draftSteps(draft);
    if (!ids.includes(chosen)) chosen = ids[0];
    const focus = [mode, j?.id, chosen].join('|');
    if (focus !== stamp) {
      changed = true;
      stamp = focus;
      $('#graphScroll').scrollTop = 0;
    }
    dialog.dataset.mode = mode;
    $('#graphDraft').setAttribute('aria-pressed', String(!live));
    liveButton.setAttribute('aria-pressed', String(live));
    liveButton.disabled = !latest;
    $('#graphPalette').hidden =
      $('#graphMain').hidden =
      $('#graphManage').hidden =
      $('#graphFields').hidden =
        live;
    $('#graphTracker').hidden = $('#graphInspect').hidden = !live;
    const nodes = ids.map((k) => node(k, p, j, live ? null : draft.binding, preview(k, p, j)));
    board.update(nodes, live ? liveLayout : draft.positions, chosen, !live, refit);
    const item = nodes.find((n) => n.key === chosen);
    $('#graphStep').textContent = String(ids.indexOf(chosen) + 1).padStart(2, '0');
    $('#graphSelected').textContent = item.name;
    $('#graphKind').textContent = live
      ? item.stateLabel
      : isReuse(p, chosen)
        ? '复用'
        : label(chosen, live);
    $('#graphInspector').dataset.color = item.tone;
    $('#graphName').textContent = live
      ? j.canvas?.name || j.annotation?.name || j.title
      : draft.name || '未命名工作流';
    $('#graphHelp').textContent = live
      ? active(j)
        ? j.activity?.label || '等待执行'
        : '选择节点查看输出或从此处重跑'
      : '拖动节点排布 · 从输出端拖线 · 滚轮缩放';
    if (live) {
      detail.paint(j, chosen, changed);
      liveControls(j);
    } else {
      fields.render(chosen, changed);
      draftControls(p, ids);
      run.onclick = submit;
    }
  }
  function switchMode(next) {
    if (posting || (next === 'live' && !latest) || next === mode) return;
    if (next === 'live') {
      draftChoice = chosen;
      chosen = liveChoice || latest.stage || liveSteps(latest)[0];
      follow = !!active(latest);
    } else {
      liveChoice = chosen;
      chosen = draftChoice;
    }
    mode = next;
    render(true, true);
  }
  function followJob(j) {
    if (!dialog.open) return;
    const fresh = latest?.id !== j.id;
    const was = latest?.stage;
    latest = j;
    liveButton.disabled = false;
    if (fresh) {
      liveLayout = positionsFor(j.canvas?.positions, liveSteps(j));
      liveChoice = '';
      follow = true;
    }
    if (mode === 'live') {
      if (follow || fresh)
        chosen =
          j.status === 'review'
            ? 'cutout'
            : j.status === 'done' && j.canvas?.handoff
              ? 'refine'
              : j.stage || j.stages[0];
      render(fresh, was !== j.stage);
    }
  }
  function lock(active) {
    posting = active;
    for (const q of ['.gHeader', '#graphFields', '#graphPalette', '#graphPad']) $(q).inert = active;
    $('#graphDialog .close').disabled = active;
    run.disabled = active;
  }
  async function submit() {
    if (posting || mode !== 'draft') return;
    try {
      const plan = requestPlan(draft.config, draft.binding, draft.name, draft.positions);
      if (draft.config.input === 'views') {
        const ref = draft.binding.job;
        close();
        hull.open(ref, { ...plan, after: () => open('live') });
        return;
      }
      const body = new FormData();
      for (const [key, value] of Object.entries(plan.fields)) body.set(key, value);
      lock(true);
      run.querySelector('span').textContent = '提交中…';
      const j = await request(plan.path, body);
      lock(false);
      follow = true;
      liveChoice = '';
      select(j, false);
      latest = j;
      liveLayout = positionsFor(j.canvas?.positions, liveSteps(j));
      switchMode('live');
    } catch (e) {
      lock(false);
      render();
      warning.textContent = e.message;
      warning.hidden = false;
      warning.classList.add('issue');
    }
  }
  function open(which, preset = '') {
    if (dialog.open) return;
    revision++;
    latest = current();
    if (!draft) draft = Object.hasOwn(library, preset) ? template(preset) : readMain();
    mode = (which === 'live' || (!which && active(latest))) && latest ? 'live' : 'draft';
    follow = mode === 'live';
    if (latest) liveLayout = positionsFor(latest.canvas?.positions, liveSteps(latest));
    chosen = follow
      ? latest.status === 'review'
        ? 'cutout'
        : latest.stage || latest.stages[0]
      : draftChoice;
    templates.refresh();
    $('#graphBubble').hidden = true;
    dialog.showModal();
    render(true, true);
  }
  $('#editGraph').onclick = () => open();
  $('#graphLive').onclick = () => switchMode('live');
  $('#graphDraft').onclick = () => switchMode('draft');
  $('#graphMain').onclick = () => {
    replace(readMain());
    notify('已同步主页输入。');
  };
  $('#graphStop').onclick = () => flow.stop();
  $('#graphUndo').onclick = undoEdit;
  for (const b of document.querySelectorAll('[data-insert]'))
    b.onclick = () => toggle(b.dataset.insert);
  dialog.addEventListener('cancel', (e) => {
    if (posting) e.preventDefault();
  });
  dialog.addEventListener('keydown', (e) => {
    if (e.target.closest('textarea,input,select,[contenteditable]') || mode !== 'draft') return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      undoEdit();
    }
    if (
      e.key === 'Delete' &&
      ['cutout', 'reconstruct', 'refine'].includes(chosen) &&
      !isReuse(draft.config, chosen)
    ) {
      const chip = $('[data-insert="' + chosen + '"]');
      if (!chip.hidden && !chip.disabled) toggle(chosen);
    }
  });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    revision++;
    if (mode === 'draft') draftChoice = chosen;
    board.reset();
    fields.clear();
    clearTimeout(messages);
  });
  return { open, follow: followJob };
}
