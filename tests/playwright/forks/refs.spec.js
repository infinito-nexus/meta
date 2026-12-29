const { test, expect } = require('@playwright/test');
const { CATALOG, mirror } = require('../support/mirror');
const { withinTest } = require('../support/waits');

const NAME = 'raw\ufffdbyte';
const TIPS = ['a', 'b', 'c'].map(digit => digit.repeat(40));

function json(body) {
  return { status: 200, contentType: 'application/json', body: JSON.stringify(body) };
}

// Args:
//   remote, branches: whose branches are replaced by [name, tip] pairs.
//   asked: collects the ref of each question for a history or a checkout.
async function serve(page, remote, branches, asked) {
  await mirror(page, []);
  const prefix = remote === 'origin' ? '' : `${remote}/`;
  const refs = branches.map(([name, tip]) => ({ name, ref: `${prefix}${name}`, tip, date: '2026-03-01T00:00:00Z' }));
  await page.route('**/git/catalog', route => route.fulfill(json({
    ...CATALOG,
    repos: CATALOG.repos.map(repo => (repo.remote === remote ? { ...repo, refs } : repo)),
  })));
  await page.route('**/git/log*', route => {
    const ref = new URL(route.request().url()).searchParams.get('ref');
    asked.push(ref);
    return route.fulfill(json(TIPS.includes(ref)
      ? [{ sha: ref, parents: [], date: '2026-09-01T00:00:00Z', message: `on ${ref}` }] : []));
  });
  await page.route('**/git/checkout*', route => {
    asked.push(new URL(route.request().url()).searchParams.get('ref'));
    return route.fallback();
  });
}

async function open(page, query) {
  await page.goto(query);
  await expect.poll(() => page.evaluate(() => Boolean(window.__mig)), { timeout: withinTest() }).toBe(true);
}

const boxes = page => page.locator('#range-sources .range-ref', { hasText: NAME }).locator('input');

test('two branches whose names read the same each show their own history', async ({ page }) => {
  const asked = [];
  await serve(page, 'f1', [[NAME, TIPS[0]], [NAME, TIPS[1]]], asked);
  await open(page, '/?refs=main&view=commits');
  for (const place of [0, 1]) {
    await boxes(page).nth(place).evaluate(one => one.click());
    const row = page.locator('table.commits-table tbody tr', { hasText: `on ${TIPS[place]}` });
    await row.waitFor({ timeout: withinTest() });
    await expect(row.locator('.commits-ref'), 'the name stays what is shown').toHaveText(`f1/${NAME}`);
    expect(await boxes(page).evaluateAll(all => all.map(box => box.checked))).toEqual([true, place === 1]);
  }
  expect(asked, 'the decoded name finds no branch').not.toContain(`f1/${NAME}`);
});

test('a link names the branch, so it still finds it once the branch has moved', async ({ page }) => {
  for (const tip of [TIPS[0], TIPS[2]]) {
    await serve(page, 'f1', [[NAME, tip]], []);
    await open(page, `/?refs=${encodeURIComponent(`f1/${NAME}`)}&view=commits`);
    await page.locator('table.commits-table tbody tr', { hasText: `on ${tip}` }).waitFor({ timeout: withinTest() });
    await expect(boxes(page)).toBeChecked();
  }
});

test('the tables read a branch of the root whose name lost bytes by its tip', async ({ page }) => {
  const asked = [];
  await serve(page, 'origin', [['main', 'abc'], [NAME, TIPS[1]]], asked);
  await open(page, `/?refs=${encodeURIComponent(NAME)}`);
  expect(asked[0]).toBe(TIPS[1]);
});
