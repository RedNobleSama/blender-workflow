// The canvas uses a single world transform. Node positions stay in logical units
// across responsive layouts, pointer drags and zoom.
const $ = (selector) => document.querySelector(selector);
const svg = (name) => document.createElementNS('http://www.w3.org/2000/svg', name);
export const element = (tag, cls = '', label) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (label != null) e.textContent = label;
  return e;
};
export function icon(name) {
  const e = svg('svg'),
    use = svg('use');
  e.classList.add('icon');
  e.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '/static/icons.svg#' + name);
  e.append(use);
  return e;
}
const W = 214,
  H = 146;
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const snap = (n) => clamp(Math.round(n / 8) * 8, -6000, 6000);
const coord = (pos, side) => {
  const [x, y] = pos;
  return {
    r: [x + W, y + H / 2, 1, 0],
    l: [x, y + H / 2, -1, 0],
    t: [x + W / 2, y, 0, -1],
    b: [x + W / 2, y + H, 0, 1],
  }[side];
};
const direction = (a, b) => {
  const dx = b[0] - a[0],
    dy = b[1] - a[1];
  if (Math.abs(dy) >= H + 18 && Math.abs(dy) * 1.35 > Math.abs(dx))
    return dy > 0 ? ['b', 't'] : ['t', 'b'];
  return dx >= 0 ? ['r', 'l'] : ['l', 'r'];
};
const curve = ([x, y, sx, sy], [u, v, ex, ey]) => {
  const length = clamp(Math.hypot(x - u, y - v) * 0.54, 30, 174);
  return (
    'M' +
    x +
    ' ' +
    y +
    ' C' +
    (x + sx * length) +
    ' ' +
    (y + sy * length) +
    ' ' +
    (u + ex * length) +
    ' ' +
    (v + ey * length) +
    ' ' +
    u +
    ' ' +
    v
  );
};
export function arrange(ids, compact = false) {
  const layout = {};
  const gapX = compact ? 264 : 296,
    gapY = compact ? 192 : 224;
  for (const [i, key] of ids.entries()) {
    let x = i,
      y = 0;
    if (compact) {
      x = i % 2;
      y = Math.floor(i / 2);
      if (y % 2) x = 1 - x;
    } else if (ids.length >= 4) {
      const bend = ids.length === 5 ? 2 : 1;
      x = i <= bend ? i : i - 1;
      y = i <= bend ? 0 : 1;
    }
    layout[key] = [x * gapX, y * gapY];
  }
  return layout;
}
function createNode(item, i) {
  const card = element('div', 'gNode');
  card.dataset.key = item.key;
  const main = element('button', 'gCard');
  main.type = 'button';
  const top = element('span', 'gNodeTop');
  const symbol = element('span', 'gSymbol');
  symbol.append(icon(item.icon));
  top.append(
    symbol,
    element('b', '', item.name),
    element('small', 'gNumber', String(i + 1).padStart(2, '0')),
  );
  const meta = element('span', 'gNodeBody');
  const pic = element('img', 'gShot');
  pic.alt = '';
  pic.draggable = false;
  const block = element('span', 'gNodeText');
  block.append(element('strong'), element('small'));
  meta.append(pic, block);
  const foot = element('span', 'gNodeFoot');
  foot.append(element('i'), element('span'), element('small'));
  const track = element('span', 'gNodeTrack');
  track.append(element('i'));
  main.append(top, meta, foot, track);
  card.append(main);
  for (const port of ['in', 'out']) {
    const handle = element('span', 'gPort');
    handle.dataset.port = port;
    handle.dataset.side = port === 'in' ? 'l' : 'r';
    handle.title = port === 'out' ? '拖到目标节点或工具栏添加连接' : '连接输入';
    card.append(handle);
  }
  return card;
}
function paintNode(card, item, selected) {
  card.dataset.state = item.state;
  card.dataset.color = item.tone;
  card.classList.toggle('picked', selected);
  const text = (q, value) => {
    const el = card.querySelector(q);
    if (el.textContent !== value) el.textContent = value;
  };
  const main = card.querySelector('button');
  main.setAttribute('aria-pressed', String(selected));
  main.setAttribute('aria-label', item.name + '，' + item.primary + '，' + item.stateLabel);
  text('.gNodeTop b', item.name);
  text('.gNodeText strong', item.primary);
  text('.gNodeText small', item.secondary);
  text('.gNodeFoot span', item.stateLabel);
  text('.gNodeFoot small', item.tag);
  const image = card.querySelector('img');
  if (item.thumb && item.thumb !== image.getAttribute('src')) image.src = item.thumb;
  if (!item.thumb) image.removeAttribute('src');
  image.hidden = !item.thumb;
  card.style.setProperty('--done', item.percent + '%');
  card.classList.toggle('indeterminate', !!item.waiting);
}
export function createBoard({ choose, beforeMove, moveDone, connect, insert, notify }) {
  const pad = $('#graphPad'),
    world = $('#graphWorld'),
    wires = $('#graphWires'),
    blocks = $('#graphBlocks'),
    map = $('#graphMap svg'),
    toolbar = $('#graphTools');
  let ids = [],
    positions = {},
    cards = new Map(),
    links = [],
    scale = 1,
    x = 0,
    y = 0,
    drag,
    editable = true,
    stamp = '',
    pinch;
  const touches = new Map();
  function bounds() {
    const pairs = ids.map((k) => positions[k]);
    const left = Math.min(...pairs.map((v) => v[0])),
      top = Math.min(...pairs.map((v) => v[1]));
    return {
      left,
      top,
      w: Math.max(...pairs.map((v) => v[0])) + W - left,
      h: Math.max(...pairs.map((v) => v[1])) + H - top,
    };
  }
  function drawMap() {
    if (!ids.length || pad.clientWidth < 580) return;
    const { left, top, w, h } = bounds();
    const s = Math.min(122 / w, 60 / h);
    const point = ([a, b]) => [(a - left - w / 2) * s + 70, (b - top - h / 2) * s + 38];
    const rects = [];
    for (const key of ids) {
      const rect = svg('rect'),
        [a, b] = point(positions[key]);
      for (const [k, v] of Object.entries({ x: a, y: b, width: W * s, height: H * s, rx: 1.5 }))
        rect.setAttribute(k, v);
      rect.classList.toggle('active', cards.get(key).classList.contains('picked'));
      rects.push(rect);
    }
    const rect = svg('rect'),
      [a, b] = point([-x / scale, -y / scale]);
    for (const [k, v] of Object.entries({
      x: a,
      y: b,
      width: (pad.clientWidth * s) / scale,
      height: (pad.clientHeight * s) / scale,
      rx: 1,
    }))
      rect.setAttribute(k, v);
    rect.classList.add('viewport');
    map.replaceChildren(...rects, rect);
  }
  function redraw() {
    world.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + scale + ')';
    pad.style.backgroundPosition = x + 'px ' + y + 'px';
    const gap = Math.max(16, 24 * scale);
    pad.style.backgroundSize = gap + 'px ' + gap + 'px';
    pad.classList.toggle('overview', scale < 0.78);
    pad.classList.toggle('mini', scale < 0.56);
    $('#graphZoom').textContent = Math.round(scale * 100) + '%';
    drawMap();
  }
  function setPort(card, type, side) {
    const p = card.querySelector('[data-port="' + type + '"]');
    p.dataset.side = side;
  }
  function place() {
    for (const [i, key] of ids.entries()) {
      const card = cards.get(key);
      const [a, b] = positions[key];
      card.style.transform = 'translate(' + a + 'px,' + b + 'px)';
      if (i === ids.length - 1) setPort(card, 'out', 'r');
      if (!i) continue;
      const prev = cards.get(ids[i - 1]);
      const start = positions[ids[i - 1]],
        end = positions[key];
      let [head, tail] = direction(start, end);
      const incoming = prev.querySelector('[data-port=in]').dataset.side;
      if (i > 1 && incoming === head) head = end[1] >= start[1] ? 'b' : 't';
      if (head === incoming && i > 1) head = end[0] >= start[0] ? 'r' : 'l';
      setPort(prev, 'out', head);
      setPort(card, 'in', tail);
      const path = curve(coord(start, head), coord(end, tail));
      const link = links[i - 1];
      link.dataset.state = prev.dataset.state;
      link.querySelectorAll('path').forEach((p) => p.setAttribute('d', path));
      const line = link.firstElementChild;
      const len = line.getTotalLength(),
        pt = line.getPointAtLength(len * 0.5),
        next = line.getPointAtLength(len * 0.5 + 0.9);
      link.lastElementChild.setAttribute(
        'transform',
        'translate(' +
          pt.x +
          ' ' +
          pt.y +
          ') rotate(' +
          (Math.atan2(next.y - pt.y, next.x - pt.x) * 180) / Math.PI +
          ')',
      );
    }
    drawMap();
  }
  function fit() {
    if (!ids.length || !pad.clientWidth) return;
    const pw = pad.clientWidth,
      ph = pad.clientHeight;
    const compact = pw < 580;
    // Only reflow an untouched automatic layout when changing screen size.
    // A hand-positioned node stays put, including after a template import.
    const opposite = arrange(ids, !compact);
    if (ids.length > 1 && ids.every((k) => positions[k]?.every((v, i) => v === opposite[k][i]))) {
      Object.assign(positions, arrange(ids, compact));
      place();
    }
    const { left, top, w, h } = bounds();
    scale = clamp(
      Math.min((pw - (compact ? 32 : 80)) / w, (ph - (compact ? 72 : 115)) / h),
      0.3,
      compact ? 1 : 1.15,
    );
    x = Math.round((pw - w * scale) / 2 - left * scale);
    y = Math.round((ph - h * scale) / 2 - top * scale - (compact ? 18 : 12));
    redraw();
  }
  function zoom(to, cx = pad.clientWidth / 2, cy = pad.clientHeight / 2) {
    const s = clamp(to, 0.25, 2.5);
    x = cx - ((cx - x) * s) / scale;
    y = cy - ((cy - y) * s) / scale;
    scale = s;
    redraw();
  }
  function update(items, layout, selected, editing, refit = false) {
    ids = items.map((n) => n.key);
    editable = editing;
    positions = layout;
    const fallback = arrange(ids, pad.clientWidth < 580);
    // A resumed job can include extra published inputs. Lay it out afresh if
    // reusing coordinates would put different nodes on top of each other.
    if (ids.some((k) => !positions[k]) && ids.some((k) => positions[k])) {
      const proposed = ids.map((k) => positions[k] || fallback[k]);
      if (
        proposed.some(([x, y], i) =>
          proposed.slice(0, i).some(([a, b]) => Math.abs(a - x) < W && Math.abs(b - y) < H),
        )
      )
        Object.assign(positions, fallback);
    }
    const next = ids.join(',') + editing;
    const rebuild = stamp !== next;
    if (rebuild) {
      stamp = next;
      cards.clear();
      links = [];
      blocks.replaceChildren();
      wires.replaceChildren();
      for (const [i, item] of items.entries()) {
        const card = createNode(item, i);
        card.querySelector('[data-port=in]').hidden = !i;
        card.querySelector('[data-port=out]').hidden =
          i === items.length - 1 && (!editing || !['generate', 'blender'].includes(item.key));
        cards.set(item.key, card);
        blocks.append(card);
        if (i) {
          const g = svg('g');
          const base = svg('path'),
            line = svg('path'),
            arrow = svg('polygon');
          arrow.setAttribute('points', '-5,-5 5,0 -5,5 -3,0');
          g.append(base, line, arrow);
          links.push(g);
          wires.append(g);
        }
      }
    }
    for (const item of items) {
      if (!positions[item.key]) positions[item.key] = fallback[item.key];
      paintNode(cards.get(item.key), item, selected === item.key);
    }
    place();
    if (refit || rebuild) fit();
  }
  function logical(clientX, clientY) {
    const box = pad.getBoundingClientRect();
    return [(clientX - box.left - x) / scale, (clientY - box.top - y) / scale];
  }
  function startDrag(event) {
    if (toolbar.contains(event.target) || event.button !== 0) return;
    const { pointerId: id, clientX: a, clientY: b } = event;
    if (event.pointerType === 'touch') {
      touches.set(id, [a, b]);
      if (touches.size === 2) {
        endDrag();
        const [[a, b], [c, d]] = touches.values();
        pinch = { scale, dist: Math.max(1, Math.hypot(c - a, d - b)) };
        pad.setPointerCapture(id);
        return;
      }
    }
    if (drag || pinch) return;
    const card = event.target.closest('.gNode');
    const handle = event.target.closest('[data-port=out]');
    const key = card?.dataset.key;
    const kind = key ? (editable && handle ? 'link' : 'node') : 'pan';
    drag = { id, a, b, key, kind, card, start: key ? [...positions[key]] : [x, y] };
    if (kind === 'link') {
      drag.path = svg('path');
      drag.path.classList.add('connecting');
      wires.append(drag.path);
      drag.anchor = coord(positions[key], handle.dataset.side);
      pad.classList.add('wiring');
      event.preventDefault();
    }
    pad.setPointerCapture(id);
  }
  function track(event) {
    const { clientX: a, clientY: b, pointerId: id } = event;
    if (touches.has(id)) touches.set(id, [a, b]);
    if (pinch && touches.size === 2) {
      const [[a, b], [c, d]] = touches.values(),
        r = pad.getBoundingClientRect();
      zoom(
        (pinch.scale * Math.hypot(c - a, d - b)) / pinch.dist,
        (a + c) / 2 - r.left,
        (b + d) / 2 - r.top,
      );
      return;
    }
    if (!drag || drag.id !== id) return;
    const dx = a - drag.a,
      dy = b - drag.b;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) {
      drag.moved = true;
      pad.classList.add('moving');
      if (drag.kind === 'node') {
        beforeMove();
        drag.card.classList.add('moving');
      }
    }
    const [startX, startY] = drag.start;
    if (drag.kind === 'link') {
      const [u, v] = logical(a, b);
      drag.path.setAttribute('d', curve(drag.anchor, [u, v, -1, 0]));
      const over = document.elementFromPoint(a, b)?.closest('.gNode,[data-insert]');
      if (over !== drag.over) {
        drag.over?.classList.remove('drop');
        drag.over = over;
        if (over && over !== drag.card) over.classList.add('drop');
      }
    } else if (drag.kind === 'node') {
      positions[drag.key] = [snap(startX + dx / scale), snap(startY + dy / scale)];
      place();
    } else {
      x = startX + dx;
      y = startY + dy;
      redraw();
    }
  }
  function endDrag() {
    if (!drag) return;
    drag.over?.classList.remove('drop');
    drag.path?.remove();
    drag.card?.classList.remove('moving');
    pad.classList.remove('moving', 'wiring');
    drag = null;
  }
  function release(e) {
    touches.delete(e.pointerId);
    if (touches.size < 2) pinch = null;
    if (!drag || drag.id !== e.pointerId) return;
    const { kind, moved, key, over, start } = drag;
    endDrag();
    if (e.type !== 'pointerup') {
      if (kind === 'node' && moved) {
        positions[key] = start;
        place();
      }
      return;
    }
    if (kind === 'link') {
      const target = over?.dataset.key || over?.dataset.insert;
      if (target && target !== key) connect(key, target);
      else notify('从输出端拖到目标节点，或拖到上方节点工具。');
    } else if (kind === 'node') {
      if (moved) moveDone();
      else {
        choose(key);
        cards.get(key)?.querySelector('button').focus({ preventScroll: true });
      }
    }
  }
  pad.addEventListener('pointerdown', startDrag);
  pad.addEventListener('pointermove', track);
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture'])
    pad.addEventListener(type, release);
  blocks.addEventListener('click', (e) => {
    const key = e.target.closest('.gNode')?.dataset.key;
    if (key && e.detail === 0) choose(key);
  });
  pad.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      const r = pad.getBoundingClientRect();
      zoom(
        scale * Math.exp(-clamp(e.deltaY, -120, 120) * 0.002),
        e.clientX - r.left,
        e.clientY - r.top,
      );
    },
    { passive: false },
  );
  pad.addEventListener('keydown', (e) => {
    if (e.key.toLowerCase() === 'f') {
      fit();
      return;
    }
    const key = e.target.closest('.gNode')?.dataset.key;
    const delta = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[
      e.key
    ];
    if (key && delta) {
      e.preventDefault();
      beforeMove();
      positions[key] = positions[key].map((n, i) => snap(n + delta[i] * (e.shiftKey ? 40 : 8)));
      place();
      moveDone();
    }
  });
  $('#graphFit').onclick = fit;
  $('#graphMinus').onclick = () => zoom(scale / 1.2);
  $('#graphPlus').onclick = () => zoom(scale * 1.2);
  $('#graphZoom').onclick = () => zoom(1);
  $('#graphArrange').onclick = () => {
    beforeMove();
    Object.assign(positions, arrange(ids, pad.clientWidth < 580));
    place();
    fit();
    moveDone();
  };
  for (const chip of document.querySelectorAll('[data-insert]')) {
    chip.draggable = true;
    chip.ondragstart = (e) => {
      e.dataTransfer.effectAllowed = 'copy';
      e.dataTransfer.setData('application/x-forma-node', chip.dataset.insert);
    };
  }
  pad.ondragover = (e) => {
    if (editable && e.dataTransfer.types.includes('application/x-forma-node')) e.preventDefault();
  };
  pad.ondrop = (e) => {
    e.preventDefault();
    const kind = e.dataTransfer.getData('application/x-forma-node');
    if (!editable || !['cutout', 'reconstruct', 'refine'].includes(kind)) return;
    const [a, b] = logical(e.clientX, e.clientY);
    insert(kind, [snap(a - W / 2), snap(b - H / 2)]);
  };
  new ResizeObserver(() => {
    if (!drag && pad.offsetWidth) fit();
  }).observe(pad);
  return {
    update,
    fit,
    reset: () => {
      endDrag();
      pinch = null;
      touches.clear();
      stamp = '';
    },
  };
}
