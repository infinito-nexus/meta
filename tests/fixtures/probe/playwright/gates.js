const { test } = require("@playwright/test");
const { skipUnlessServiceEnabled } = require("./service-gating");

test("pinned on and off", async ({ page }) => {
  skipUnlessServiceEnabled("sso");
  await page.goto("/");
});

test("pinned off in both", async ({ page }) => {
  skipUnlessServiceEnabled("ldap");
  await page.goto("/");
});

test("read from a role variable", async ({ page }) => {
  skipUnlessServiceEnabled("email");
  await page.goto("/");
});

test("pinned on, then left to the closure", async ({ page }) => {
  skipUnlessServiceEnabled("matomo");
  await page.goto("/");
});
