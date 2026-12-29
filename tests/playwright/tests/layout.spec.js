const { test, expect } = require('@playwright/test');
const { NAME, PAST, TODAY, probe, serveProbe } = require('../support/probeRole');
const { withinTest } = require('../support/waits');

async function read(page, files) {
  await serveProbe(page, files);
  await page.goto('/');
  await page.waitForFunction(() => Boolean(window.__mig?.dataLoader), null, { timeout: withinTest() });
  return page.evaluate(async role => {
    const { dataLoader } = window.__mig;
    return { playwright: await dataLoader.loadPlaywright(role), cli: await dataLoader.loadCli(role) };
  }, NAME);
}

async function openCli(page, files) {
  await serveProbe(page, files);
  await page.goto('/?view=cli');
  const line = page.locator('table.tests-matrix tbody tr', { has: page.locator(`[data-role-name="${NAME}"]`) });
  await line.locator('td[data-cell]').click({ timeout: withinTest() });
}

const LAYOUTS = {
  today: { files: probe(TODAY), folder: TODAY.playwright, script: 'tests/e2e/cli/test.sh' },
  'a past commit': { files: probe(PAST), folder: PAST.playwright, script: 'files/test/test.sh' },
};

for (const [layout, { files, folder, script }] of Object.entries(LAYOUTS)) {
  test(`both suites are read from where ${layout} keeps them`, async ({ page }) => {
    const { playwright, cli } = await read(page, files);
    expect(playwright.entries).toEqual(['entry.spec', 'addons/plugin.spec']);
    expect(Object.keys(playwright.files), 'the closure of the entries, nothing beside it')
      .toEqual(['entry.spec', 'addons/plugin.spec', 'gates', 'addons/_plugins', 'login']);
    expect(playwright.files.gates).toBe(files[`${folder}/gates.js`]);
    expect(playwright.env).toBe(files['templates/playwright.env.j2']);
    expect(cli).toEqual({ path: script, flags: ['MCP_TEST_ENABLED', 'SSO_ENABLED'], shared: ['mcp'], timeout: 900 });
  });

  test(`the card of a CLI run names the script ${layout} has`, async ({ page }) => {
    await openCli(page, files);
    await expect(page.locator('.test-card .role-card-desc')).toHaveText(script);
  });
}

test('the note under the CLI tab names the script its cards name', async ({ page }) => {
  await openCli(page, probe(TODAY));
  const script = await page.locator('.test-card .role-card-desc').textContent();
  await expect(page.locator('.table-note')).toContainText(script);
});

test('a role with both layouts is read once, from the one of today', async ({ page }) => {
  const files = { ...probe(PAST), ...probe(TODAY), 'files/playwright/old.spec.js': '' };
  const { playwright, cli } = await read(page, files);
  expect(playwright.entries).toEqual(['entry.spec', 'addons/plugin.spec']);
  expect(cli.path).toBe('tests/e2e/cli/test.sh');
});

test('a template outside the roles tree is not asked for', async ({ page }) => {
  const asked = [];
  page.on('request', request => asked.push(new URL(request.url()).pathname));
  await read(page, probe(TODAY));
  expect(asked).toContain(`/roles/${NAME}/templates/shared.env.j2`);
  expect(asked).not.toContain('/outside.env.j2');
});

test('a folder is read under the name the listing gives it', async ({ page }) => {
  const suite = TODAY.playwright;
  const files = {
    'meta/main.yml': probe(TODAY)['meta/main.yml'],
    [`${suite}/top.spec.js`]: '',
    [`${suite}/#x/hash.spec.js`]: '',
    [`${suite}/%2e%2e/dots.spec.js`]: '',
    [`${suite}/what?/query.spec.js`]: '',
  };
  const { playwright } = await read(page, files);
  expect(playwright.entries.sort()).toEqual(['#x/hash.spec', '%2e%2e/dots.spec', 'top.spec', 'what?/query.spec']);
});

test('a gate is found in whatever folder the file that declares it stands', async ({ page }) => {
  const suite = TODAY.playwright;
  const folders = ['mit leer', 'ü', '#x', '%2e%2e', 'what?'];
  const files = Object.fromEntries(folders.flatMap(folder => [
    [`${suite}/${folder}/own.spec.js`, 'const { gate } = require("./gate");\ntest("own", async () => { gate(); });'],
    [`${suite}/${folder}/gate.js`, 'function gate() { skipUnlessServiceEnabled("sso"); }'],
  ]));
  const { playwright } = await read(page, { 'meta/main.yml': probe(TODAY)['meta/main.yml'], ...files });
  expect(Object.keys(playwright.files).sort())
    .toEqual(folders.flatMap(folder => [`${folder}/gate`, `${folder}/own.spec`]).sort());
  const skips = await page.evaluate(suiteFiles => new window.PlaywrightMatrix({}).parseSuite(suiteFiles)
    .map(one => one.skip), playwright.files);
  expect(skips).toEqual(folders.map(() => ['sso']));
});

test('a file may be called like what every object has', async ({ page }) => {
  const suite = TODAY.playwright;
  const { playwright } = await read(page, {
    'meta/main.yml': probe(TODAY)['meta/main.yml'],
    [`${suite}/top.spec.js`]: 'const { gate } = require("./constructor");',
    [`${suite}/constructor.js`]: 'function gate() {}',
  });
  expect(Object.keys(playwright.files)).toEqual(['top.spec', 'constructor']);
});

test('a lost connection costs one file until it is back, not the suites', async ({ page }) => {
  await serveProbe(page, probe(TODAY));
  for (const file of ['meta/addons/optional.yml', 'meta/tests.yml']) {
    await page.route(`**/${NAME}/${file}`, route => route.abort());
  }
  await page.goto('/');
  await page.waitForFunction(() => Boolean(window.__mig?.dataLoader), null, { timeout: withinTest() });
  const suites = () => page.evaluate(async role => {
    const { dataLoader } = window.__mig;
    return { playwright: await dataLoader.loadPlaywright(role), cli: await dataLoader.loadCli(role) };
  }, NAME);
  const lost = await suites();
  expect(lost.playwright.entries).toEqual(['entry.spec', 'addons/plugin.spec']);
  expect(lost.playwright.addons.optional).toEqual({});
  expect(lost.playwright.addons.switched).not.toEqual({});
  expect(lost.cli.timeout).toBeNull();
  await page.unroute(`**/${NAME}/meta/addons/optional.yml`);
  await page.unroute(`**/${NAME}/meta/tests.yml`);
  const back = await suites();
  expect(back.playwright.addons.optional).not.toEqual({});
  expect(back.cli.timeout).toBe(900);
});

test('a template of calls that never close does not hold up the page', async ({ page }) => {
  const files = { ...probe(TODAY), 'templates/test.env.j2': "lookup('template',".repeat(25000) };
  await serveProbe(page, files);
  await page.goto('/');
  await page.waitForFunction(() => Boolean(window.__mig?.dataLoader), null, { timeout: withinTest() });
  const spent = await page.evaluate(async role => {
    const began = performance.now();
    await window.__mig.dataLoader.loadCli(role);
    return performance.now() - began;
  }, NAME);
  expect(spent).toBeLessThan(2000);
});

test('no spelling of a template leads out of the roles tree', async ({ page }) => {
  const asked = [];
  page.on('request', request => asked.push(new URL(request.url()).pathname));
  const files = { ...probe(TODAY), 'templates/test.env.j2': "{{ lookup('template', 'roles/%2e%2e/outside.env.j2') }}" };
  await read(page, files);
  expect(asked).toContain(`/roles/${NAME}/templates/test.env.j2`);
  expect(asked).not.toContain('/outside.env.j2');
});

test('a role without a suite has none in either layout', async ({ page }) => {
  const { 'meta/main.yml': main } = probe(TODAY);
  expect(await read(page, { 'meta/main.yml': main })).toEqual({ playwright: null, cli: null });
});
