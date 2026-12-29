const { test, expect } = require('@playwright/test');
const { boot } = require('./support/mirror');
const { pickView } = require('./support/tables');
const { withinTest } = require('./support/waits');

async function open(page, query = '') {
  await page.route('https://api.github.com/**', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    headers: { 'access-control-allow-origin': '*' },
    body: JSON.stringify([]),
  }));
  await boot(page, [], query);
}

test('the app carries its own name and no toggle beside it', async ({ page }) => {
  await open(page);
  await expect(page.locator('.navbar-brand')).toContainText('Meta.Infinito.Nexus');
  expect(await page.title()).toBe('Meta.Infinito.Nexus');
  await expect(page.locator('.navbar [data-bs-target="#sidebar"]'), 'the left toggle is gone')
    .toHaveCount(0);
  await expect(page.locator('#btn-filter'), 'the filter button still opens the panel').toBeVisible();
});

test('security holds alerts, warnings and CSP; items holds pulls and todos', async ({ page }) => {
  await open(page);
  await expect(page.locator('#btn-security + .view-menu label'), 'each entry names where it reads from')
    .toHaveText(['GitHub Alerts', 'CI Warnings', 'CSP']);
  await expect(page.locator('#btn-items + .view-menu label')).toHaveText(['PR', 'Todos', 'Updates']);
  await expect(page.locator('#view-warnings'), 'warnings is no longer a tab of its own')
    .toHaveCount(1);
  await expect(page.locator('.navbar input[name="view"][value="warnings"] + label.btn')).toHaveCount(0);

  await pickView(page, 'security');
  await expect(page.locator('#btn-security')).toHaveText('Security · GitHub Alerts');
  await expect.poll(() => page.evaluate(() => window.location.search), 'an old link still lands here')
    .toContain('view=security');

  await pickView(page, 'pulls');
  await expect(page.locator('#btn-items')).toHaveText('Items · PR');
});

test('the CSP view lists every exception a role declares, worst first', async ({ page }) => {
  // Every role's meta/csp.yml is read before the table draws, which outlasts
  // the default timeout on a loaded machine.
  test.slow();
  await open(page, '?view=csp');
  const rows = page.locator('table.csp-table tbody tr');
  await expect.poll(() => rows.count(), { timeout: withinTest() }).toBeGreaterThan(50);
  await expect(page.locator('#btn-security')).toHaveText('Security · CSP');
  await expect(page.locator('.table-note')).toContainText('exceptions to the default policy');

  const kinds = await page.locator('table.csp-table tbody td:first-child').allInnerTexts();
  // Anything a role writes that this app did not classify sorts after the
  // classes it knows, so a new token never jumps the queue.
  const known = ['unsafe-eval', 'unsafe-inline', 'wildcard', 'scheme', 'host'];
  const seen = kinds.map(text => (known.indexOf(text.trim()) + 1 || 6) - 1);
  expect(kinds.filter(text => text.trim() === 'unsafe-eval').length, 'the loudest flag is listed')
    .toBeGreaterThan(10);
  expect(kinds.filter(text => text.trim() === 'unsafe-inline').length).toBeGreaterThan(50);
  expect(seen, 'the loudest exceptions come first').toEqual([...seen].sort((a, b) => a - b));

  const inline = rows.filter({ hasText: 'unsafe-inline' }).first();
  await expect(inline, 'a flag names the directive it opens').toContainText('script-src');
  await expect(inline, 'the reason the nocheck marker carries survives the parse')
    .toContainText('historical');

  await page.locator('select[data-filter="kind"]').selectOption('wildcard');
  await expect.poll(() => rows.count()).toBeGreaterThan(0);
  const narrowed = await page.locator('table.csp-table tbody td:first-child').allInnerTexts();
  expect([...new Set(narrowed.map(text => text.trim()))]).toEqual(['wildcard']);
  await expect(rows.first()).toContainText('*');
});

test('the todos view lists code markers and TODO.md lines together', async ({ page }) => {
  await open(page, '?view=todos');
  const rows = page.locator('table.todo-table tbody tr');
  await expect.poll(() => rows.count(), { timeout: withinTest() }).toBe(3);
  await expect(page.locator('#btn-items')).toHaveText('Items · Todos');
  await expect(page.locator('.table-note')).toContainText('3 open items across 3 files');

  await expect(rows.filter({ hasText: 'FIXME' })).toHaveCount(1);
  await expect(rows.filter({ hasText: 'TODO.md' }), 'a note file line is an item too').toHaveCount(1);
  await expect(rows.filter({ hasText: 'TODO.md' }).locator('a')).toHaveAttribute(
    'href', 'https://github.com/infinito-nexus/core/blob/HEAD/roles/dev-npm/TODO.md#L3'
  );

  await page.locator('.feed-search').fill('lockfile');
  await expect.poll(() => rows.count()).toBe(1);
  await expect(page.locator('.table-note')).toContainText('1 is left after the filters');
});

test('the line of a todo is linked whatever its file is called', async ({ page }) => {
  await open(page, '?view=todos');
  await expect.poll(() => page.locator('table.todo-table tbody tr').count(), { timeout: withinTest() }).toBe(3);
  const named = {
    'roles/a#b.py': 'roles/a%23b.py',
    'roles/line\nbreak?.py': 'roles/line%0Abreak%3F.py',
    'roles/raw\udcff.py': 'roles/raw%FF.py',
    'roles/ü 😀/%2e%2e/x.py': 'roles/%C3%BC%20%F0%9F%98%80/%252e%252e/x.py',
  };
  const items = Object.keys(named).map(path => ({ path, line: 7, kind: 'todo', text: 'one' }));
  await page.route('**/git/todos*', route => route.fulfill({
    contentType: 'application/json', body: JSON.stringify({ items }),
  }));
  await page.reload();
  const links = page.locator('table.todo-table tbody a');
  await expect(links).toHaveCount(items.length, { timeout: withinTest() });
  expect(await links.evaluateAll(all => all.map(one => one.getAttribute('href'))))
    .toEqual(Object.values(named).map(path => `https://github.com/infinito-nexus/core/blob/HEAD/${path}#L7`));
});

test('a mirror that names its failure is quoted, not reduced to its status', async ({ page }) => {
  await open(page, '?view=todos');
  await expect.poll(() => page.locator('table.todo-table tbody tr').count(), { timeout: withinTest() }).toBe(3);

  // Registered after boot, whose own stub would otherwise win, and reached
  // through a reload because the view keeps what it already read.
  await page.route('**/git/todos*', route => route.fulfill({
    status: 502, contentType: 'application/json',
    body: JSON.stringify({ error: "git grep: fatal: not a valid object name: 'origin/HEAD'" }),
  }));
  await page.reload();

  await expect(page.locator('.table-note'), 'the mirror names the cause, the status does not')
    .toContainText('not a valid object name', { timeout: withinTest() });
  await expect(page.locator('.table-note')).not.toContainText('HTTP 502');
});
