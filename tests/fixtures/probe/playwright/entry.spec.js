const { test } = require("@playwright/test");
require("./gates");

test("no gate", async ({ page }) => {
  await page.goto("/");
});
