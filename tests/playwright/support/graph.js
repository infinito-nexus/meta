const { expect } = require('@playwright/test');
const { pickView } = require('./tables');
const { withinTest } = require('./waits');

async function bootGraph(page, query) {
  await page.goto(`/${query}`);
  await page.waitForFunction(() => Boolean(window.__mig?.graph), null, { timeout: withinTest() });
  await page.evaluate(() => {
    window.__mig.uiManager.autoResolver.stop();
    window.ticks = 0;
    window.__mig.graph.onEngineTick(() => { window.ticks += 1; });
  });
}

const frame = page => page.evaluate(() => window.__mig.graph.renderer().info.render.frame);

async function draws(page, why) {
  const before = await frame(page);
  await expect.poll(() => frame(page), { message: why }).toBeGreaterThan(before + 2);
}

async function rests(page, why) {
  const drawn = await page.evaluate(async () => {
    const { info } = window.__mig.graph.renderer();
    const before = info.render.frame;
    for (let shown = 0; shown < 10; shown += 1) await new Promise(requestAnimationFrame);
    return info.render.frame - before;
  });
  expect(drawn, why).toBe(0);
}

async function settle(page) {
  const limit = await page.evaluate(() => {
    const { graph } = window.__mig;
    const usual = graph.cooldownTime();
    graph.cooldownTime(0);
    return usual;
  });
  await draws(page, 'a frame past the limit ends the layout');
  await page.evaluate(usual => window.__mig.graph.cooldownTime(usual), limit);
}

async function dragNode(page) {
  const { x, y } = await page.evaluate(() => {
    const { graph } = window.__mig;
    const [node] = graph.graphData().nodes;
    return graph.graph2ScreenCoords(node.x, node.y, node.z);
  });
  await page.mouse.move(x, y);
  await draws(page, 'the graph sees what the mouse is on');
  await page.mouse.down();
  await page.mouse.move(x + 40, y + 30, { steps: 5 });
  await page.mouse.up();
}

// Returns:
//   how often the layout moves the nodes once the graph is opened a minute
//   later by the page's clock, longer than the library lays out for.
async function ticksOnReturn(page) {
  const now = await page.evaluate(() => Date.now());
  await page.clock.setSystemTime(now + 60000);
  await page.evaluate(() => { window.ticks = 0; });
  await pickView(page, 'graph');
  await draws(page, 'the graph is back');
  return page.evaluate(() => window.ticks);
}

module.exports = { bootGraph, dragNode, draws, rests, settle, ticksOnReturn };
