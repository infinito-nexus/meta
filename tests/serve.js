// Minimal static server mirroring the container: serves src/ at the root and
// exposes the infinito roles/ tree with a JSON autoindex plus the repository's
// meta/ directory, so the Playwright suite drives the exact code paths the
// nginx image does. No dependencies.
const http = require('http');
const fs = require('fs');
const path = require('path');

const PORT = Number(process.argv[2] || 8099);
const SRC = path.resolve(__dirname, '../src');
const ROLES = path.resolve(
  __dirname,
  '..',
  process.env.INFINITO_ROLES_DIR || '../infinito-nexus-core/roles'
);
const ENV_FILE = path.resolve(
  __dirname,
  process.env.INFINITO_ENV_FILE || '../../infinito-nexus-core/default.env'
);

const META = path.resolve(
  __dirname,
  '..',
  process.env.INFINITO_META_DIR || '../infinito-nexus-core/meta'
);

const TESTS = path.resolve(
  __dirname,
  '..',
  process.env.INFINITO_TESTS_DIR || '../infinito-nexus-core/tests'
);

const MIME = {
  '.html': 'text/html',
  '.js': 'application/javascript',
  '.css': 'text/css',
  '.yml': 'text/yaml',
  '.yaml': 'text/yaml',
  '.json': 'application/json',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
};

function send(res, file, listing) {
  // Read before answering: a missing file or directory must reach the catch
  // in the handler, not throw after the 200 head is already on the wire.
  const body = listing ? autoindex(file) : fs.readFileSync(file);
  res.writeHead(200, {
    'Content-Type': listing ? 'application/json' : MIME[path.extname(file)] || 'text/plain',
  });
  return res.end(body);
}

function serve(res, root, rel, listing) {
  const clean = rel.replace(/^[/\\]+/, '');
  if (!clean) return send(res, root, listing);
  const target = path.resolve(root, clean);
  if (!target.startsWith(root + path.sep)) throw new Error('outside the served tree');
  return send(res, target, listing);
}

function autoindex(dir) {
  return JSON.stringify(
    fs.readdirSync(dir, { withFileTypes: true }).map(d => ({
      name: d.name,
      type: d.isDirectory() ? 'directory' : 'file',
    }))
  );
}

http
  .createServer((req, res) => {
    const url = decodeURIComponent(req.url.split('?')[0]);
    try {
      if (url === '/infinito.env') {
        const body = fs.readFileSync(ENV_FILE);
        res.writeHead(200, { 'Content-Type': 'text/plain' });
        return res.end(body);
      }
      if (url === '/gh-config.json') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ proxy: Boolean(process.env.MIG_GITHUB_TOKEN) }));
      }
      const listing = url.endsWith('/');
      if (url.startsWith('/roles/')) return serve(res, ROLES, url.slice('/roles/'.length), listing);
      if (url.startsWith('/infinito_tests/')) {
        return serve(res, TESTS, url.slice('/infinito_tests/'.length), listing);
      }
      if (url.startsWith('/infinito_meta/')) {
        return serve(res, META, url.slice('/infinito_meta/'.length), false);
      }
      return serve(res, SRC, url === '/' ? 'index.html' : url, false);
    } catch {
      res.writeHead(404);
      res.end('not found');
    }
  })
  .listen(PORT, () => console.log(`serve.js on ${PORT} (roles: ${ROLES})`));
