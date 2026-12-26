const { test, expect } = require('@playwright/test');
const { NAME, PAST, TODAY, probe, serveProbe } = require('../support/probeRole');

async function read(page, files) {
  await serveProbe(page, files);
  await page.goto('/');
  await page.waitForFunction(() => Boolean(window.__mig?.dataLoader), null, { timeout: 60000 });
  return page.evaluate(async role => {
    const { dataLoader } = window.__mig;
    return { playwright: await dataLoader.loadPlaywright(role), cli: await dataLoader.loadCli(role) };
  }, NAME);
}

const LAYOUTS = {
  today: { files: probe(TODAY), folder: TODAY.playwright, script: 'tests/e2e/cli/test.sh' },
  'a past commit': { files: probe(PAST), folder: PAST.playwright, script: 'files/test/test.sh' },
};

for (const [layout, { files, folder, script }] of Object.entries(LAYOUTS)) {
  test(`both suites are read from where ${layout} keeps them`, async ({ page }) => {
    const { playwright, cli } = await read(page, files);
    expect(playwright.entries).toEqual(['entry.spec']);
    expect(Object.keys(playwright.files), 'the closure of the entry, nothing beside it')
      .toEqual(['entry.spec', 'gates']);
    expect(playwright.files.gates).toBe(files[`${folder}/gates.js`]);
    expect(playwright.env).toBe(files['templates/playwright.env.j2']);
    expect(cli).toEqual({ path: script, flags: ['SSO_ENABLED'], shared: ['mcp'], timeout: 900 });
  });

  test(`the card of a CLI run names the script ${layout} has`, async ({ page }) => {
    await serveProbe(page, files);
    await page.goto('/?view=cli');
    const line = page.locator('table.tests-matrix tbody tr', { has: page.locator(`[data-role-name="${NAME}"]`) });
    await line.locator('td[data-cell]').click({ timeout: 60000 });
    await expect(page.locator('.test-card .role-card-desc')).toHaveText(script);
  });
}

test('a role with both layouts is read once, from the one of today', async ({ page }) => {
  const files = { ...probe(PAST), ...probe(TODAY), 'files/playwright/old.spec.js': '' };
  const { playwright, cli } = await read(page, files);
  expect(playwright.entries).toEqual(['entry.spec']);
  expect(cli.path).toBe('tests/e2e/cli/test.sh');
});

test('a role without a suite has none in either layout', async ({ page }) => {
  const { 'meta/main.yml': main } = probe(TODAY);
  expect(await read(page, { 'meta/main.yml': main })).toEqual({ playwright: null, cli: null });
});
