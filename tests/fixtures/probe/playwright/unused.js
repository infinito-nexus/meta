const { test } = require("@playwright/test");

test("required by nobody", async ({ page }) => {
  await page.goto("/");
});
