// Offline loopback fixtures supplied by tests/test_browser.py.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright-core';

const [executablePath, origin, original, small, large, batch, interrupted, views, damaged] =
  process.argv.slice(2);
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({
  executablePath,
  args: [
    '--enable-unsafe-swiftshader',
    '--use-angle=swiftshader',
    '--disable-background-networking',
    '--disable-dev-shm-usage',
  ],
});
try {
  const page = await browser.newPage({
    viewport: { width: 1420, height: 880 },
    locale: 'zh-CN',
    serviceWorkers: 'block',
  });
  const errors = [];
  page.setDefaultTimeout(18000);
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/*', (route) => {
    const req = route.request(),
      u = new URL(req.url());
    if (['data:', 'blob:'].includes(u.protocol)) return route.continue();
    if (
      u.origin === origin &&
      (req.method() === 'GET' ||
        (req.method() === 'POST' && u.pathname === '/api/jobs') ||
        u.pathname === '/api/reference/cutout' ||
        u.pathname === '/api/views/check' ||
        u.pathname === '/api/jobs/' + large + '/slice' ||
        u.pathname === '/api/jobs/' + large + '/trials' ||
        u.pathname === '/api/jobs/' + large + '/annotation' ||
        u.pathname === '/api/jobs/' + large + '/backup' ||
        u.pathname === '/api/jobs/' + large + '/base' ||
        u.pathname === '/api/jobs/' + damaged + '/repair' ||
        u.pathname === '/api/jobs/' + interrupted + '/retrieve' ||
        u.pathname === '/api/jobs/' + batch + '/continue')
    )
      return route.continue();
    errors.push(req.method() + ' ' + u.pathname);
    return route.abort();
  });
  const get = (q) => page.locator(q);
  const click = (q) => get(q).click();
  const visible = (q) => get(q).waitFor({ state: 'visible' });
  const ready = async () => {
    await visible('#duoTools');
    await get('#duoLoading').waitFor({ state: 'hidden' });
  };
  await page.goto(origin + '/#' + large);
  await visible('#tools');
  assert.equal(await get('#prompt').inputValue(), 'fixture');
  await page.keyboard.press('v');
  await visible('#saveSheet:enabled');
  assert.match(await get('#sideSize').innerText(), /40\.00 × 60\.00 × 80\.00 mm/);
  // Absolute extents and centroid signs catch independent camera fits, mirror
  // errors and vertical flips. Each tetrahedron projection is a right triangle.
  const rendered = await get('#sideViews canvas').evaluateAll((canvases) =>
    canvases.map((canvas) => {
      const n = canvas.width,
        data = canvas.getContext('2d').getImageData(0, 0, n, n).data;
      let minX = n,
        minY = n,
        maxX = 0,
        maxY = 0,
        sx = 0,
        sy = 0,
        count = 0;
      for (let i = 3; i < data.length; i += 4) {
        if (data[i] < 128) continue;
        const x = (i >> 2) % n,
          y = Math.floor((i >> 2) / n);
        minX = Math.min(x, minX);
        minY = Math.min(y, minY);
        maxX = Math.max(x, maxX);
        maxY = Math.max(y, maxY);
        sx += x;
        sy += y;
        count++;
      }
      return {
        n,
        width: maxX - minX + 1,
        height: maxY - minY + 1,
        direction: [Math.sign(sx / count - n / 2), Math.sign(sy / count - n / 2)],
        first: data[3],
      };
    }),
  );
  const expected = [
    [40, 80, -1, 1],
    [60, 80, -1, 1],
    [40, 80, 1, 1],
    [60, 80, 1, 1],
    [40, 60, -1, 1],
    [40, 60, -1, -1],
  ];
  assert.equal(rendered.length, 6);
  rendered.forEach(({ n, width, height, direction, first }, i) => {
    const [w, h, x, y] = expected[i];
    assert.equal(n, 1024);
    assert.equal(first, 0);
    const unit = n / (80 * 1.14);
    assert(
      Math.abs(width - unit * w) < 3 && Math.abs(height - unit * h) < 3,
      JSON.stringify(rendered),
    );
    assert.deepEqual(direction, [x, y]);
  });
  async function pngSize(q, suffix, width, height) {
    const [download] = await Promise.all([page.waitForEvent('download'), click(q)]);
    assert(download.suggestedFilename().endsWith(suffix));
    const file = await readFile(await download.path());
    assert.equal(file.subarray(1, 4).toString(), 'PNG');
    assert.equal(file.readUInt32BE(16), width);
    assert.equal(file.readUInt32BE(20), height);
  }
  await pngSize('#saveSheet', '-color-views.png', 2880, 2160);
  await click('.sideTile[data-face="back"]');
  await pngSize('#saveFace', '-color-back.png', 1024, 1024);
  await page.keyboard.press('ArrowLeft');
  assert.match(await get('#sideCaption').innerText(), /右侧/);
  await click('#sideClay');
  await visible('#saveFace:enabled');
  assert.match(await get('#sideCaption').innerText(), /右侧/);
  await click('#openOutline');
  await visible('#outlines');
  assert.match(await get('#outlineFace').innerText(), /右侧/);
  assert(await get('#saveOutlines').isDisabled());
  // The original tetrahedron and the metric version have the same proportions.
  await click('#useOriginal');
  await visible('#saveOutlines:enabled');
  assert.equal(await get('#outlineTabs .matched').count(), 6);
  for (const pct of await get('#outlineTabs small').allTextContents())
    assert(parseFloat(pct.replace('>', '')) > 99.4, pct);
  await pngSize('#saveOutlines', '-outlines.png', 2880, 2146);
  await page.keyboard.press('ArrowLeft');
  assert.match(await get('#outlineFace').innerText(), /正面/);
  await click('#clearOutline');
  assert.equal(await get('#outlineTabs .matched').count(), 5);
  const { data, counts } = await page.evaluate(async () => {
    const { normalize, difference } = await import('/static/contours.js?v=13');
    const draw = (x, y, w, h, hole = false) => {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 900;
      const g = canvas.getContext('2d');
      g.fillRect(x, y, w, h);
      if (hole) g.clearRect(x + w / 4, y + h / 4, w / 2, h / 2);
      return canvas;
    };
    const sample = draw(100, 100, 672, 672);
    const a = normalize(sample);
    const counts = [
      difference(a, normalize(draw(17, 9, 336, 336))).areas,
      difference(a, normalize(draw(120, 60, 672, 336))).areas,
      difference(normalize(draw(70, 50, 672, 672, true)), a).areas,
    ];
    return { data: sample.toDataURL('image/png').split(',')[1], counts };
  });
  const area = 672 * 672;
  assert.deepEqual(counts, [
    [area, 0, 0],
    [area / 2, area / 2, 0],
    [(area * 3) / 4, 0, area / 4],
  ]);
  await get('#outlinePhoto').setInputFiles({
    name: 'temporary.png',
    mimeType: 'image/png',
    buffer: Buffer.from(data, 'base64'),
  });
  await visible('#outlineTabs [data-face="front"].matched');
  assert.equal(await get('#outlineSource').innerText(), '透明参考图');
  assert(Math.abs(parseFloat(await get('#outlineScore strong').innerText()) - 25) < 0.6);
  await click('#outlineImages [data-layer="photo"]');
  await click('#outlineImages [data-layer="model"]');
  await click('#outlineImages [data-layer="delta"]');
  await page.setViewportSize({ width: 360, height: 760 });
  assert(await get('#outlines').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await page.keyboard.press('Escape');
  await get('#outlines').waitFor({ state: 'hidden' });
  assert.match(await get('#sideCaption').innerText(), /右侧/);
  await click('#openOutline');
  assert.equal(await get('#outlineTabs .matched').count(), 0);
  await click('#outlines .close');
  await page.setViewportSize({ width: 1420, height: 880 });
  await page.keyboard.press('Escape');
  await visible('#sideViews');
  await page.keyboard.press('Escape');
  await get('#sides').waitFor({ state: 'hidden' });
  await click('#finish');
  await visible('#overhang');
  await click('#basePanel summary');
  await visible('#baseMap');
  assert.equal(await get('#applyBase').isChecked(), false);
  await click('#viewBase');
  await click('#applyBase');
  await get('#baseDepth').fill('80');
  assert(await get('#commitFinish').isDisabled());
  await visible('#finishError');
  await get('#baseDepth').fill('2');
  await visible('#commitFinish:enabled');
  assert.equal(await get('#baseArea').innerText(), '1200.00');
  assert.match(await get('#basePatches').innerText(), /1 块/);
  assert.equal(await get('#dimZ').innerText(), '80.00');
  await click('#pose [data-value="side"]');
  assert.equal(await get('#applyBase').isChecked(), false);
  await visible('#baseMap');
  await page.keyboard.press('Escape');
  await get('#finisher').waitFor({ state: 'hidden' });
  await click('#history');
  await visible('#drawer');
  const row = '.libraryRow[data-job="' + large + '"]';
  await click(row + ' .editVersion');
  await get('#versionName').fill('原面数 · 80 mm');
  await get('#versionTags').fill('试印、PLA Basic，pla basic');
  await get('#versionNote').fill('薄处复核');
  await get('#versionFavorite').check();
  await click('#saveVersion');
  await get('#versionEditor').waitFor({ state: 'hidden' });
  assert.equal(await get('#title').innerText(), '原面数 · 80 mm');
  await click(row + ' .editVersion');
  await click('#privateBackup summary');
  const [archive] = await Promise.all([page.waitForEvent('download'), click('#backupFamily')]);
  assert.equal(archive.suggestedFilename(), 'forma-' + large + '.forma.zip');
  assert.match(await get('#backupStatus').innerText(), /3 条记录/);
  const backup = await readFile(await archive.path());
  assert(backup.includes(Buffer.from('forma-backup.json')));
  assert(backup.includes(Buffer.from(large + '/.version.json')));
  assert(!backup.includes(Buffer.from(batch + '/job.json')));
  assert(!backup.includes(Buffer.from('run.log')));
  await page.keyboard.press('Escape');
  await get('#historySearch').fill('无此条目');
  assert.equal(await get('.record').count(), 0);
  await get('#historySearch').fill('薄处复核');
  assert.equal(await get('.record').count(), 1);
  await get('#historySearch').fill('');
  await get('#historyMode').selectOption('family');
  assert.equal(await get('.record').count(), 3);
  await click('#compareGroup');
  await ready();
  assert.equal(await get('#leftVersion').inputValue(), original);
  assert(await get('#trueScale').isDisabled());
  await get('#leftVersion').selectOption(small);
  await ready();
  assert.equal(await get('#trueScale').getAttribute('aria-pressed'), 'true');
  assert.equal(await get('#pairLayout').getAttribute('aria-pressed'), 'true');
  await click('#pairLayout');
  await visible('#duoSplit');
  await click('#duoWire');
  await click('#trueScale');
  assert.equal(await get('#trueScale').getAttribute('aria-pressed'), 'false');
  await click('#swapVersions');
  await ready();
  assert.equal(await get('#leftVersion').inputValue(), large);
  await page.setViewportSize({ width: 360, height: 760 });
  await page.waitForFunction(() => document.querySelector('#duo').clientWidth <= 360);
  assert(await get('#duo').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await click('#duo .close');
  await click(row + ' .editVersion');
  await click('#copyFinish');
  await visible('#partHome');
  assert.equal(await get('#sizeMm').inputValue(), '80');
  await page.keyboard.press('Escape');
  await page.reload();
  await visible('#tools');
  assert.equal(await get('#title').innerText(), '原面数 · 80 mm');
  await click('#history');
  await get('#historyMode').selectOption('candidates');
  assert.equal(await get('.record').count(), 1);
  await click('.record[data-job="' + batch + '"]');
  await visible('#candidateGrid');
  await click('.candidate[data-index="2"]');
  await click('#viewOne');
  await visible('#photo');
  assert.match(await get('#photo').getAttribute('src'), /candidate-2\.png$/);
  await click('#nextChoice');
  await click('#applyChoice');
  assert.equal(await get('#seed').inputValue(), '1');
  await click('#newCandidates');
  await click('#batchCounts [data-count="3"]');
  assert.match(await get('#batchSeeds').innerText(), /1 \/ 2 \/ 3/);
  await page.keyboard.press('Escape');
  await click('#viewAll');
  await visible('#choiceBar');
  assert(await get('#choiceBar').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  assert(await get('#candidateGrid').evaluate((el) => el.scrollHeight <= el.clientHeight + 1));
  await page.setViewportSize({ width: 1300, height: 800 });
  await click('#reuse');
  await click('.candidate[data-index="1"]');
  assert.match(await get('#thumb').getAttribute('src'), /source\.png$/);
  await click('.candidate[data-index="3"]');
  assert.match(await get('#thumb').getAttribute('src'), /candidate-3\.png$/);
  await click('#flowDetails');
  await visible('#prepareMask');
  assert.match(await get('#detailPreview img').getAttribute('src'), /candidate-3\.png$/);
  assert.equal(await get('#detailFiles a').count(), 4);
  await click('#prepareMask');
  await visible('#flow[data-state="review"]');
  assert(await get('#candidateGrid').isHidden());
  await visible('#tabs');
  await click('#flowDetails');
  await click('#parentJob');
  await visible('#candidateGrid');
  assert.equal(await get('.candidate[aria-pressed="true"]').getAttribute('data-index'), '3');
  await click('#history');
  await get('#historyMode').selectOption('retrieve');
  assert.equal(await get('.record').count(), 1);
  await click('.record[data-job="' + interrupted + '"]');
  await visible('#flow[data-state="cancelled"]');
  await page.setViewportSize({ width: 360, height: 760 });
  await click('#takeNext');
  await visible('#retrieveResult');
  assert.match(await get('#flowFoot').innerText(), /不会重新生图/);
  assert(await get('#flowDialog').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await click('#retrieveResult');
  await visible('#flow[data-state="done"]');
  await visible('#photo');
  assert.match(await get('#stats').innerText(), /取回参考图/);
  await click('#flowDetails');
  assert.equal(await get('#detailStage').innerText(), '取回参考图');
  await click('#parentJob');
  await visible('#flow[data-state="cancelled"]');
  // Preview and corrections stay local. This block cannot create new jobs.
  await page.goto(origin + '/?views=1#' + large);
  await visible('#hullDialog');
  assert.equal(new URL(page.url()).search, '');
  assert(await get('#buildHull').isDisabled());
  await click('#loadHullExample');
  await visible('#buildHull:enabled');
  assert.equal(await get('#hullGrid').innerText(), '128 × 90 × 102 格');
  assert.equal(await get('.hullCardFoot strong').count(), 3);
  await page.setViewportSize({ width: 320, height: 680 });
  assert(await get('#hullDialog').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  const turnRight = async () => {
    await click('#hullViews [data-view=right] [data-fix=rotate]');
    await visible('#hullRes:enabled');
  };
  await turnRight();
  assert(await get('#buildHull').isDisabled());
  assert.match(await get('#hullMsg').innerText(), /右侧图旋转 90/);
  await turnRight();
  await visible('[data-view=top] .hullLoss');
  assert.match(await get('[data-view=top] strong').innerText(), /88\.9%/);
  await turnRight();
  await turnRight();
  await visible('#buildHull:enabled');
  assert.equal(await get('.hullLoss:visible').count(), 0);
  await get('#hullRes').selectOption('96');
  await visible('#buildHull:enabled');
  assert.equal(await get('#hullGrid').innerText(), '96 × 67 × 77 格');
  await click('[data-view=top] [data-fix=remove]');
  assert(await get('#buildHull').isDisabled());
  const top = await page.request.get(origin + '/api/views/example/top');
  const input = get('#hullViews [data-view=top] input');
  await input.setInputFiles({
    name: 'sample.png',
    mimeType: 'image/png',
    buffer: await top.body(),
  });
  await visible('#buildHull:enabled');
  await input.setInputFiles({ name: 'bad.png', mimeType: 'image/png', buffer: Buffer.from('bad') });
  await visible('#hullInspect[data-status=error]');
  // A failed replacement cannot lose the previous valid set of images.
  assert(await get('#buildHull').isEnabled());
  await page.keyboard.press('Escape');
  await click('#openHull');
  assert(await get('#loadHullExample').isVisible());
  assert(await get('#buildHull').isDisabled());
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 1360, height: 830 });
  await click('#history');
  await get('#historyMode').selectOption('hull');
  assert.equal(await get('.record').count(), 1);
  await click('.record[data-job="' + views + '"]');
  await visible('#hullSummary');
  assert.equal(await get('#generate span').innerText(), '调整三视图');
  assert(await get('.modes').isHidden());
  await click('#generate');
  await visible('#buildHull:enabled');
  assert.equal(await get('#buildHull span').innerText(), '生成新版本');
  await page.keyboard.press('Escape');
  await click('#flowNodes [data-stage=views]');
  await click('#hullSwitch [data-input="top.png"]');
  assert.match(await get('#photo').getAttribute('src'), /top\.png$/);
  await click('#tabs [data-file="model.glb"]');
  await visible('#tools');
  assert(await get('#hullSwitch').isHidden());
  await click('#sheetView');
  await click('#openOutline:enabled');
  await click('#useViews');
  await visible('#saveOutlines:enabled');
  assert.equal(await get('#outlineTabs .matched').count(), 3);
  assert.deepEqual(
    await get('#outlineTabs .matched').evaluateAll((nodes) => nodes.map((n) => n.dataset.face)),
    ['front', 'right', 'top'],
  );
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await click('#singleFromViews');
  await visible('#drop');
  assert(await get('#hullSummary').isHidden());
  assert.equal(await get('#generate span').innerText(), '生成模型');
  // Repair previews never add files or open a printer. A size change revokes approval.
  await page.goto(origin + '/?repair=1#' + damaged);
  await visible('#meshDialog[open] #submitMesh:enabled');
  assert.match(await get('#meshName').innerText(), /圆环/);
  await page.keyboard.press('Escape');
  await click('#finish');
  await visible('#repairLegend');
  await visible('#repairList input:disabled');
  await get('#repairLimit').fill('110');
  await visible('#repairList input:enabled');
  await click('#repairList button');
  await visible('#repairOverview');
  await click('#repairAll');
  await visible('#applyRepair:enabled');
  assert(await get('#commitFinish').isDisabled());
  await click('#applyRepair');
  assert.equal(await get('#repairClosed').innerText(), '闭合');
  assert(await get('#package').isChecked());
  assert(await get('#auditAfter').isDisabled());
  await click('#repairOverview');
  await get('#sizeMm').fill('45');
  await visible('#repairList input:enabled');
  assert(!(await get('#applyRepair').isChecked()));
  assert(await get('#package').isDisabled());
  await page.keyboard.press('Escape');
  // The canvas uses only local assets. Loading settings must never submit a job.
  await page.goto(origin + '/?graph=penguin#' + large);
  await visible('#graphDialog[open]');
  assert.equal(await get('.gNode').count(), 5);
  assert.match(await get('#gPrompt').inputValue(), /penguin/);
  await click('#graphLive');
  await visible('#graphTracker[data-state=done]');
  await click('.gNode[data-key=blender] .gCard');
  await click('#graphReplay');
  await visible('#finisher[open] #finishBody');
  assert.equal(Number(await get('#sizeMm').inputValue()), 80);
  await page.keyboard.press('Escape');
  await click('#editGraph');
  await visible('#graphDialog[open]');
  await get('#graphPreset').selectOption('text');
  const card = (key) => '.gNode[data-key=' + key + '] .gCard';
  await visible(card('generate'));
  await get(card('generate')).focus();
  const pos = async () =>
    get('.gNode[data-key=generate]').evaluate((el) => new DOMMatrix(el.style.transform).f);
  const initial = await pos();
  await page.keyboard.press('Shift+ArrowDown');
  assert.equal(await pos(), initial + 40);
  await page.keyboard.press('Control+z');
  assert.equal(await pos(), initial);
  const port = await get('.gNode[data-key=cutout] [data-port=out]').boundingBox();
  const blender = await get(card('blender')).boundingBox();
  await page.mouse.move(port.x + port.width / 2, port.y + port.height / 2);
  await page.mouse.down();
  await page.mouse.move(blender.x + blender.width / 2, blender.y + blender.height / 2, {
    steps: 8,
  });
  await page.mouse.up();
  assert.equal(await get('.gNode').count(), 3);
  assert.equal(await get('#gMode').inputValue(), 'quick');
  await click('#graphTripo');
  await click(card('generate'));
  await get('#gPrompt').fill('local text only');
  await get('#gProvider').selectOption('colab');
  await visible('#graphRun[data-cloud=true]');
  assert.match(await get('#graphWarning').innerText(), /H3/);
  await get('#gProvider').selectOption('local');
  await click('#graphManage');
  await get('#gTemplateName').fill('sample <text>');
  const [download] = await Promise.all([page.waitForEvent('download'), click('#gExportTemplate')]);
  const portable = JSON.parse(await readFile(await download.path(), 'utf8'));
  assert.equal(portable.settings.prompt, '');
  assert.equal(portable.name, 'sample <text>');
  await click('#gSaveTemplate');
  await click('#graphManage');
  await get('#gImportFile').setInputFiles({
    name: 'bad.json',
    mimeType: 'application/json',
    buffer: Buffer.from('{"version":2}'),
  });
  await visible('#gTemplateStatus.issue');
  await click('.gLoadChoice');
  assert.equal(await get('#gPrompt').inputValue(), '');
  assert(await get('#graphRun').isDisabled());
  await get('#graphPreset').selectOption('review');
  await click('#gImageExample');
  await visible('#gImage');
  await click(card('cutout'));
  await get('#gFill').focus();
  await page.keyboard.press('ArrowLeft');
  await click('#graphFinish');
  await get('#gMm').fill('76.5');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForFunction(() => document.querySelector('#graphPad').classList.contains('mini'));
  const layout = await get('.gNode').evaluateAll((nodes) =>
    nodes.map((n) => n.getBoundingClientRect().toJSON()),
  );
  assert.equal(layout.length, 5);
  assert(
    layout.every(
      (a, i) =>
        a.width >= 90 &&
        a.left >= 0 &&
        a.right <= 390 &&
        layout
          .slice(0, i)
          .every(
            (b) => a.left >= b.right || a.right <= b.left || a.top >= b.bottom || a.bottom <= b.top,
          ),
    ),
  );
  await click('#graphRun');
  await visible('#graphTracker[data-state=review]');
  await click(card('cutout'));
  await click('#graphNext');
  assert.equal(await get('#graphInput').inputValue(), 'matte');
  await get('#gMode').selectOption('quick');
  assert.equal(await get('.gNode').count(), 3);
  await click(card('refine'));
  assert.equal(await get('#gMm').inputValue(), '76.5');
  await page.keyboard.press('Escape');
  // Model shelf and history share revisions, filters affect the same version.
  await page.goto(origin + '/?assets=1#' + large);
  await visible('#shelf');
  const asset = '.assetCard[data-id="' + original + '"]';
  await visible(asset);
  const cards = await get('.assetCard').evaluateAll((list) =>
    list.map((e) => e.getBoundingClientRect().toJSON()),
  );
  assert(cards.length >= 4);
  assert(
    cards.every(
      (a, i) =>
        a.width >= 135 &&
        a.left >= 0 &&
        a.right <= 390 &&
        cards
          .slice(0, i)
          .every(
            (b) => a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom,
          ),
    ),
  );
  await get('#shelfTag').selectOption('pla basic');
  assert.equal(await get('.assetCard').count(), 1);
  await click(asset);
  await visible('#shelfBack');
  assert.equal(await get('#shelfTitle').innerText(), '原面数 · 80 mm');
  assert.equal(await get('#shelfTags button').count(), 2);
  assert.equal(await get('.assetVersion').count(), 3);
  assert(await get('#shelfCompare').isEnabled());
  await click('#shelfPeek');
  const view3d = '#shelfQuick[data-view="3d"]';
  await visible(view3d);
  assert.equal(await get('#peekVersion').inputValue(), large);
  await click('#peekWire');
  assert.equal(await get('#peekWire').getAttribute('aria-pressed'), 'true');
  await get('#peekVersion').selectOption(small);
  await visible(view3d);
  assert.match(await get('#peekStats').innerText(), /20 × 30 × 40 mm/);
  assert.equal(await get('#peekWire').getAttribute('aria-pressed'), 'false');
  // Corrupt 3D media falls back to a real PNG from that same version.
  const originalFile = origin + '/files/' + original + '/model.glb';
  await page.route(originalFile, (r) => r.fulfill({ body: 'broken' }), { times: 1 });
  await get('#peekVersion').selectOption(original);
  await visible('#shelfQuick[data-view="image"]');
  assert.match(await get('#peekStats').innerText(), /三维预览不可用/);
  assert.equal(await get('#peekFile').inputValue(), 'preview.png');
  // A late 3D response must not replace the image selected in the meantime.
  let delayed;
  await page.route(
    originalFile,
    (r) => {
      delayed = r;
    },
    { times: 1 },
  );
  const req = page.waitForRequest(originalFile);
  await get('#peekFile').selectOption('model.glb');
  await req;
  await get('#peekFile').selectOption('preview.png');
  await visible('#shelfQuick[data-view="image"]');
  await delayed.fulfill({ body: 'late' });
  assert.equal(await get('#peekFile').inputValue(), 'preview.png');
  await get('#peekVersion').selectOption(large);
  await visible(view3d);
  await page.keyboard.press('Escape');
  await visible('#shelfBack');
  await click('#shelfTrials');
  await visible('#trialMachine:enabled');
  assert.equal(await get('#trialMachine').inputValue(), '');
  assert(await get('#trialGo').isDisabled());
  await get('#trialMachine').selectOption('A1 mini');
  await click('#trialGo');
  await visible('#trialLine[aria-valuenow="2"]');
  assert.equal(await get('.tCard').count(), 2);
  assert.match(await get('#trialDelta').innerText(), /3 分 .*0\.28 m/);
  assert.match(await get('#trialCards').innerText(), /局部悬空/);
  assert(await get('#trialBody').evaluate((e) => e.scrollWidth <= e.clientWidth + 1));
  await click('#trialRealMode');
  await get('#trialX').fill('39.9');
  await click('#trialList .tRow:first-child button');
  assert.equal(await get('#trialDevice').inputValue(), 'A1 mini');
  assert.equal(await get('#trialRealSupport').inputValue(), 'tree');
  assert.equal(await get('#trialX').inputValue(), '39.9');
  await get('#trialZ').fill('80.2');
  assert.match(await get('#trialReferenceText').textContent(), /关联试切 02/);
  await get('#trialLayer').fill('0.1');
  assert.match(await get('#trialReferenceText').textContent(), /设置已变/);
  await get('#trialLayer').fill('0.2');
  await get('#trialMinutes').fill('62.5');
  await get('#trialGrams').fill('10.2');
  await click('#trialSave');
  await visible('#trialCards [data-kind="actual"]');
  assert.match(await get('#trialCards').innerText(), /\+0\.200 mm/);
  assert.match(await get('#trialCards').innerText(), /少用时 30 秒/);
  assert.match(await get('#trialCards').innerText(), /\+0\.260 g/);
  await click('#trialList .tRow:first-child button');
  assert.equal(await get('#trialMinutes').inputValue(), '62.5');
  assert.equal(await get('#trialGrams').inputValue(), '10.2');
  await click('#trialUnlink');
  assert(await get('#trialReference').isHidden());
  await click('#trialNew');
  const [downloadLog] = await Promise.all([page.waitForEvent('download'), click('#trialExport')]);
  const report = JSON.parse(await readFile(await downloadLog.path(), 'utf8'));
  assert.equal(report.entries[2].slice_number, 2);
  assert.deepEqual(report.entries[2].usage_difference, { seconds: -30, grams: 0.26 });
  assert.deepEqual(
    report.entries[2].deviations.map((x) => x?.mm ?? null),
    [-0.1, null, 0.2],
  );
  await page.keyboard.press('Escape');
  await get('#shelfTrials').filter({ hasText: '3' }).waitFor();
  await click('#shelfFilesTab');
  await visible('#shelfFiles a[href*="model.glb"]');
  assert(await get('#shelfPack').isHidden());
  await page.keyboard.press('Escape');
  await visible('#shelfSearch');
  assert.equal(await get('#shelfTag').inputValue(), 'pla basic');
  await get('#shelfSource').selectOption('views');
  await visible('#shelfNone');
  await click('#shelfReset');
  await page.setViewportSize({ width: 1380, height: 840 });
  await click('#shelfStates [data-state=star]');
  assert.equal(await get('.assetCard').count(), 1);
  await click(asset);
  await click('#shelfLineage');
  await click('.assetVersion[data-id="' + small + '"]');
  await click('#shelfEdit');
  await click('#familyJump');
  assert.equal(await get('#historyMode').inputValue(), 'family');
  assert.equal(await get('.record').count(), 3);
  await get('#historySearch').fill('pla basic');
  assert.equal(await get('.record').count(), 1);
  await click('#switchLibrary');
  await visible('#shelfSearch');
  await click(asset);
  await click('.assetVersion[data-id="' + small + '"]');
  await click('#shelfOpen');
  await page.waitForURL((url) => url.hash === '#' + small);
  // Exercise cross-page selection without creating another 50 job directories.
  await page.route(origin + '/api/jobs?scope=history', async (r) => {
    const response = await r.fetch();
    const data = await response.json();
    data.skipped = ['20260201-201530-abc123'];
    const src = data.jobs.find((j) => j.id === small);
    data.jobs = [
      ...Array.from({ length: 50 }, (_, i) => ({
        ...src,
        parent: null,
        id: 'series-' + i,
        created: src.created + 100 + i,
        title: '分页样件 ' + i,
        files: [],
        file_sizes: {},
        size_bytes: 0,
      })),
      { ...src, parent: null },
    ];
    await r.fulfill({ response, json: data });
  });
  await click('#openShelf');
  await visible('#shelfPages');
  await click('#historySkipped summary');
  await visible('#historySkipped code');
  assert.equal(await get('#historySkipped code').innerText(), '20260201-201530-abc123');
  await click('#historySkipped summary');
  assert.equal(await get('#shelfPage').innerText(), '3 / 3');
  assert.equal(await get('.assetCard[aria-pressed=true]').getAttribute('data-id'), small);
  assert(await get('#shelfNext').isDisabled());
  await click('#shelfPrev');
  assert.equal(await get('.assetCard').count(), 24);
  assert.equal(await get('#shelfPage').innerText(), '2 / 3');
  await get('#shelfSearch').fill('分页样件 49');
  assert.equal(await get('.assetCard').count(), 1);
  assert(await get('#shelfPages').isHidden());
  await click('#shelfClear');
  assert.equal(await get('#shelfPage').innerText(), '1 / 3');
  assert(await get('#shelfPrev').isDisabled());
  await page.goto(origin + '/?trial=1#' + large);
  await visible('#trialCards .tCard:nth-child(2)');
  assert.match(await get('#trialCount').textContent(), /2 次试切 · 1 次实印/);
  assert.equal(await get('#trialMachine').inputValue(), '');
  assert(!page.url().includes('trial='));
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
