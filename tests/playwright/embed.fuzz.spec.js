const { test, expect } = require('@playwright/test');
const fc = require('fast-check');

const YOUTUBE = ['youtu.be', 'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtube-nocookie.com'];

const video = fc.oneof(
  fc.webUrl({ withQueryParameters: true, withFragments: true }),
  fc.string(),
  fc.tuple(
    fc.constantFrom('https:', 'http:', 'javascript:', 'data:', 'file:', 'blob:', 'vbscript:'),
    fc.constantFrom('//', ''),
    fc.oneof(fc.constantFrom(...YOUTUBE), fc.domain()),
    fc.constantFrom('/w/', '/videos/watch/', '/watch?v=', '/playlist?list=', '/embed/', '/'),
    fc.string(),
  ).map(parts => parts.join('')),
);

test('an embedded video is always an http(s) frame, on youtube-nocookie for youtube', async ({ page }) => {
  await page.goto('/');
  await page.waitForFunction(() => typeof RoleInfo === 'function');

  await fc.assert(fc.asyncProperty(video, async input => {
    const out = await page.evaluate(value => RoleInfo.embedUrl(value), input);
    if (out === null) return;
    const frame = new URL(out);
    expect(['http:', 'https:']).toContain(frame.protocol);
    let source = null;
    try {
      source = new URL(input).hostname.toLowerCase();
    } catch {
      return;
    }
    if (YOUTUBE.includes(source)) expect(frame.origin).toBe('https://www.youtube-nocookie.com');
  }), { numRuns: 500 });
});
