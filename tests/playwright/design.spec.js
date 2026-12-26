const { test, expect } = require('@playwright/test');
const { bootGraph, dragNode, draws, rests, settle, ticksOnReturn } = require('./support/graph');
const { pickView } = require('./support/tables');

test('the theme follows the system and an explicit choice outlives a reload', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'dark');

  await page.locator('#btn-design').click();
  await page.locator('#design-theme').selectOption('light');
  await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'light');

  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-bs-theme', 'light');
});

test('the design panel drives the font, the veil and nothing else', async ({ page }) => {
  await page.goto('/');
  await page.locator('#btn-design').click();
  await expect(page.locator('#design-panel')).toBeVisible();

  const root = () => page.evaluate(() => {
    const style = getComputedStyle(document.documentElement);
    return {
      size: style.getPropertyValue('--mig-font-size').trim(),
      family: style.getPropertyValue('--mig-font-family').trim(),
      veil: style.getPropertyValue('--mig-veil').trim(),
    };
  });
  expect(await root()).toEqual({
    size: '14px',
    family: 'system-ui, -apple-system, "Segoe UI", sans-serif',
    veil: '0.05',
  });

  await page.locator('#design-font-size').fill('20');
  await page.locator('#design-font-size').dispatchEvent('input');
  await page.locator('#design-font-family').selectOption('mono');
  await page.locator('#design-opacity').fill('30');
  await page.locator('#design-opacity').dispatchEvent('input');

  const after = await root();
  expect(after.size).toBe('20px');
  expect(after.family).toContain('monospace');
  expect(after.veil).toBe('0.3');
  await expect(page.locator('#design-font-size-value')).toHaveText('20');
  await expect(page.locator('#design-opacity-value')).toHaveText('30');
});

test('the bottom navigator carries the status and the credits', async ({ page }) => {
  await page.goto('/');
  const nav = page.locator('#bottom-nav');
  await expect(nav).toBeVisible();
  await expect(nav.locator('a[href*="github.com"]')).toHaveText(/Source/);
  await expect(nav.locator('a[href*="veen.world"]')).toHaveText(/Kevin/);
  await expect(nav).toContainText('MIT License');
  await expect(page.locator('#sidebar #status')).toHaveCount(0);
});

test('the graph draws on screen and rests behind a table', async ({ page }) => {
  await bootGraph(page, '');
  await draws(page, 'on screen it draws');

  await pickView(page, 'bond');
  await rests(page, 'behind a table it leaves the page its time');

  await pickView(page, 'graph');
  await draws(page, 'back on screen it draws on');
});

test('a visitor who looks through the table sees the graph move', async ({ page }) => {
  await bootGraph(page, '?view=bond&veil=60');
  await draws(page, 'behind a transparent table it draws');

  await page.locator('#btn-design').click();
  await page.locator('#design-opacity').fill('5');
  await rests(page, 'at the default nobody looks through');

  await page.locator('#design-opacity').fill('6');
  await draws(page, 'above the default it draws again');
});

test('a graph first opened long after the page still spreads its nodes', async ({ page }) => {
  await bootGraph(page, '?view=bond');
  expect(await ticksOnReturn(page)).toBeGreaterThan(1);
});

test('a role picked behind a table spreads its nodes, a settled graph keeps its shape', async ({ page }) => {
  await bootGraph(page, '');
  await settle(page);
  await pickView(page, 'bond');
  expect(await ticksOnReturn(page), 'nothing changed, so nothing moves').toBe(0);

  await pickView(page, 'bond');
  await page.evaluate(() => {
    const { uiManager } = window.__mig;
    const select = document.getElementById('sel-role');
    select.selectedIndex += 1;
    select.dispatchEvent(new Event('change'));
    uiManager.autoResolver.stop();
  });
  expect(await ticksOnReturn(page), 'the nodes of the new role find their places').toBeGreaterThan(1);
});

test('the graph comes back while the nodes of a role are still arriving', async ({ page }) => {
  await bootGraph(page, '?view=bond');
  const added = await page.evaluate(() => {
    const { graph, uiManager } = window.__mig;
    const links = () => graph.graphData().links.length;
    const before = links();
    uiManager.expand(graph.graphData().nodes.at(-1).id);
    const input = document.getElementById('view-graph');
    input.checked = true;
    input.dispatchEvent(new Event('change'));
    return links() - before;
  });
  expect(added, 'the role brings links of its own').toBeGreaterThan(0);
  await draws(page, 'the graph draws on with them');
});

test('a node dragged before a table came up still gets its neighbours in place', async ({ page }) => {
  await bootGraph(page, '');
  await settle(page);
  await dragNode(page);
  await pickView(page, 'bond');
  expect(await ticksOnReturn(page)).toBeGreaterThan(1);
});

test('a resize behind a table keeps the picture and the graph fits once it is back', async ({ page }) => {
  await bootGraph(page, '?view=bond');
  const width = () => page.evaluate(() => document.querySelector('#graph3d canvas').width);
  const before = await width();
  await page.evaluate(() => {
    const renderer = window.__mig.graph.renderer();
    const { setSize } = renderer;
    window.sizes = [];
    renderer.setSize = (...size) => { window.sizes.push(size); setSize.apply(renderer, size); };
  });
  await pickView(page, 'graph');
  await draws(page, 'the graph is back');
  expect(await page.evaluate(() => window.sizes), 'the same window needs no new size').toEqual([]);
  await pickView(page, 'bond');
  await page.setViewportSize({ width: 900, height: 700 });
  await rests(page, 'a resize wakes nothing');
  expect(await width(), 'a canvas that takes a new size loses its picture').toBe(before);

  await pickView(page, 'graph');
  await expect.poll(width).toBe(900);
});
