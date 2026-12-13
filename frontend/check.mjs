// Called by tests/test_browser.py with a temporary loopback server and three models.
import assert from 'node:assert/strict';
import { chromium } from 'playwright-core';

const [executablePath, origin, original, small, large] = process.argv.slice(2);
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
  page.setDefaultTimeout(10000);
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/*', (route) => {
    const req = route.request(),
      u = new URL(req.url());
    if (['data:', 'blob:'].includes(u.protocol)) return route.continue();
    if (
      u.origin === origin &&
      (req.method() === 'GET' || u.pathname === '/api/jobs/' + large + '/annotation')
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
  await click('#history');
  await visible('#drawer');
  const row = '.libraryRow[data-job="' + large + '"]';
  await click(row + ' .editVersion');
  await get('#versionName').fill('原面数 · 80 mm');
  await get('#versionNote').fill('薄处复核');
  await get('#versionFavorite').check();
  await click('#saveVersion');
  await get('#versionEditor').waitFor({ state: 'hidden' });
  assert.equal(await get('#title').innerText(), '原面数 · 80 mm');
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
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
