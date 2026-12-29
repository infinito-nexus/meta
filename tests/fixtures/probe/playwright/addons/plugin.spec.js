const { test } = require("@playwright/test");
const { skipUnlessAddonEnabled } = require("../addon-gating");
const plugins = require("./_plugins");
require("../login");

test("addon pinned on and off", async ({ page }) => {
  skipUnlessAddonEnabled("switched");
  await page.goto("/");
});

function gateOptional() {
  skipUnlessAddonEnabled("optional");
}

test("addon gated through a function of the suite", async ({ page }) => {
  gateOptional();
  await page.goto("/");
});

test("addon gated through a function of another file", async ({ page }) => {
  await plugins.gatePlugin();
  await page.goto("/");
});

test("gate function that is only named", async ({ page }) => {
  await page.exposeFunction("gate", gateOptional);
  await page.goto("/");
});

test("addon that follows a service of its role", async ({ page }) => {
  skipUnlessAddonEnabled("follows");
  await page.goto("/");
});

test("addon that follows another addon", async ({ page }) => {
  skipUnlessAddonEnabled("chained");
  await page.goto("/");
});

test("addon that follows itself", async ({ page }) => {
  skipUnlessAddonEnabled("circular");
  await page.goto("/");
});

test("addon that follows another role", async ({ page }) => {
  skipUnlessAddonEnabled("foreign");
  await page.goto("/");
});

test("addon that needs its partner role", async ({ page }) => {
  skipUnlessAddonEnabled("bridged");
  await page.goto("/");
});

test("addon whose file cannot be read", async ({ page }) => {
  skipUnlessAddonEnabled("unreadable");
  await page.goto("/");
});

test("optional addon nobody turns on", async ({ page }) => {
  skipUnlessAddonEnabled("optional");
  await page.goto("/");
});

test("addon the role does not have", async ({ page }) => {
  skipUnlessAddonEnabled("absent");
  await page.goto("/");
});

exports.register = () => {
  function gateInside() {
    skipUnlessAddonEnabled("optional");
  }

  test("addon gated through a function beside the test", async ({ page }) => {
    gateInside();
    await page.goto("/");
  });
};

function registerMore() {
  test("registered by a function", async ({ page }) => {
    await page.goto("/");
  });
}

registerMore();
