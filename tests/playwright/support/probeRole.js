const fs = require('fs');
const path = require('path');

const FIXTURE = path.resolve(__dirname, '../../fixtures/probe');

const NAME = 'web-app-probe';

const TODAY = { playwright: 'tests/e2e/playwright', cli: 'tests/e2e/cli' };

const PAST = { playwright: 'files/playwright', cli: 'files/test' };

// Args:
//   layout: the folder core keeps each suite of a role in, TODAY or PAST.
// Returns:
//   path inside the role -> its text, for every file of the fixture.
function probe(layout) {
  return Object.fromEntries(
    fs.readdirSync(FIXTURE, { recursive: true, withFileTypes: true })
      .filter(entry => entry.isFile())
      .map(entry => {
        const file = path.join(entry.parentPath, entry.name);
        const [folder, ...rest] = path.relative(FIXTURE, file).split(path.sep);
        return [[layout[folder] || folder, ...rest].join('/'), fs.readFileSync(file, 'utf8')];
      })
  );
}

function listing(files, dir) {
  const found = new Map();
  for (const file of Object.keys(files)) {
    if (!file.startsWith(dir)) continue;
    const [name, ...rest] = file.slice(dir.length).split('/');
    found.set(name, rest.length ? 'directory' : 'file');
  }
  return [...found].map(([name, type]) => ({ name, type }));
}

// Args:
//   files: path inside the role -> its text; everything else of it is a 404.
async function serveProbe(page, files) {
  await page.route(url => url.pathname === '/roles/', async route => {
    const answer = await route.fetch();
    await route.fulfill({ json: [...await answer.json(), { name: NAME, type: 'directory' }] });
  });
  await page.route(url => url.pathname.startsWith(`/roles/${NAME}/`), route => {
    const file = decodeURIComponent(new URL(route.request().url()).pathname).slice(`/roles/${NAME}/`.length);
    if (file === '' || file.endsWith('/')) {
      const entries = listing(files, file);
      return entries.length ? route.fulfill({ json: entries }) : route.fulfill({ status: 404 });
    }
    return file in files
      ? route.fulfill({ contentType: 'text/plain', body: files[file] })
      : route.fulfill({ status: 404 });
  });
}

module.exports = { NAME, PAST, TODAY, probe, serveProbe };
