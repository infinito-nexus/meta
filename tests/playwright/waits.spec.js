const { test, expect } = require('@playwright/test');
const { withinTest } = require('./support/waits');

test('a wait for what never comes ends before its test does and names it', async ({ page }) => {
  test.setTimeout(10000);
  const error = await page.locator('#never').waitFor({ timeout: withinTest() }).catch(failed => failed);
  expect(error.message).toContain('#never');
});
