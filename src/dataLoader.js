import { PlaywrightMatrix } from './playwrightMatrix.js';
import { RoleFiles } from './role/files.js';

export class DataLoader extends RoleFiles {
  static PLAYWRIGHT_DIRS = ['tests/e2e/playwright', 'files/playwright'];

  static CLI_SCRIPTS = ['tests/e2e/cli/test.sh', 'files/test/test.sh'];

  // Args:
  //   candidates: the paths to try, the layout core uses today first and the
  //     one a past commit or a fork still has after it.
  //   read: path -> promise of what lies there, null for nothing.
  // Returns:
  //   the first answer that is not null, or null.
  static _firstOf(candidates, read) {
    return candidates.reduce(
      (found, path) => found.then(answer => (answer === null ? read(path) : answer)),
      Promise.resolve(null)
    );
  }

  // Args:
  //   role: the role whose Playwright suite to read.
  // Returns: { entries, files, env, addons } where files is the closure of
  //   every *.spec.js / *.test.js in the role, those in folders below
  //   included, and the local requires they pull in, and addons the role's
  //   meta/addons/*.yml by id.
  //   A require that misses is a shared harness module the deploy copies in,
  //   not a role file, so it is skipped rather than treated as an error.
  loadPlaywright(role) {
    return DataLoader._firstOf(
      DataLoader.PLAYWRIGHT_DIRS.map(dir => `${role}/${dir}`),
      dir => this._loadSuite(role, dir)
    );
  }

  // Args:
  //   dir: the folder of the suite.
  //   below: the folder under it to list, with its leading slash.
  // Returns: every script as its path below dir, without the .js.
  _listScripts(dir, below = '') {
    return this.listDir(`${dir}${below}`).then(entries => Promise.all(entries
      .filter(entry => entry.type === 'directory')
      .map(entry => this._listScripts(dir, `${below}/${entry.name}`)))
      .then(nested => [
        ...entries
          .filter(entry => entry.type === 'file' && /\.js$/.test(entry.name))
          .map(entry => `${below}/${entry.name}`.slice(1).replace(/\.js$/, '')),
        ...nested.flat(),
      ]));
  }

  // Args:
  //   role: the role whose meta/addons/*.yml to read.
  // Returns: addon id -> its file, enabled as core defaults it, or {} for a
  //   file that could not be read.
  _loadAddons(role) {
    return this.listDir(`${role}/meta/addons`)
      .then(entries => Promise.all(entries
        .filter(entry => entry.type === 'file' && entry.name.endsWith('.yml'))
        .map(entry => entry.name.slice(0, -4))
        .map(id => this.loadSideFile(role, `addons/${id}`)
          .then(addon => [id, addon ? { enabled: Boolean(addon.required), ...addon } : {}]))))
      .then(Object.fromEntries);
  }

  _loadSuite(role, dir) {
    return this._listScripts(dir).then(names => {
      const entries = names.filter(name => /\.(spec|test)$/.test(name));
      if (!entries.length) return null;
      const files = Object.create(null);
      const walk = pending => {
        const missing = pending.filter(name => !(name in files) && names.includes(name));
        if (!missing.length) return Promise.resolve();
        for (const name of missing) files[name] = null;
        return Promise.all(missing.map(name => this.loadText(`${dir}/${name}.js`)
          .then(text => {
            files[name] = text || '';
            return PlaywrightMatrix.localRequires(files[name], name);
          })))
          .then(nested => walk(nested.flat()));
      };
      return walk(entries)
        .then(() => this.loadText(`${role}/templates/playwright.env.j2`))
        .then(env => (PlaywrightMatrix.listsAddons(env) ? this._loadAddons(role) : Promise.resolve({}))
          .then(addons => ({ entries, files, env: env || '', addons })));
    });
  }

  // The CI ranking is declared in the core checkout's default.env, mounted
  // beside the roles tree. Absent, the view falls back to name order.
  loadSettings() {
    return fetch('/infinito.env')
      .then(res => (res.ok ? res.text() : ''))
      .catch(() => '');
  }

  // Presence of a templates/*compose*.yml.j2 is the signal, not an image key,
  // so a stack built from source still counts.
  loadStack(role) {
    const hunt = (path, depth) => this.listDir(path).then(entries => {
      if (entries.some(e => e.type === 'file' && /compose.*\.yml\.j2$/.test(e.name))) return true;
      if (depth === 0) return false;
      const dirs = entries.filter(e => e.type === 'directory');
      return Promise.all(dirs.map(dir => hunt(`${path}/${dir.name}`, depth - 1)))
        .then(found => found.some(Boolean));
    });
    return hunt(`${role}/templates`, 2);
  }

  loadStackAll(roles, limit = 12) {
    return this._pool(roles, role => this.loadStack(role).then(stack => [role, stack]), limit)
      .then(Object.fromEntries);
  }

  loadPlaywrightAll(roles, limit = 8) {
    return this._pool(roles, role => this.loadPlaywright(role).then(suite => [role, suite]), limit)
      .then(pairs => Object.fromEntries(pairs.filter(([, suite]) => suite)));
  }

  // Args:
  //   path: an env template inside the roles tree.
  //   seen: the templates already read on the way to this one.
  // Returns: its text and that of every template of the roles tree it pulls in.
  _loadEnv(path, seen) {
    if (seen.has(path)) return Promise.resolve('');
    seen.add(path);
    return this.loadText(path).then(text => {
      const shared = (text || '').matchAll(/lookup\(\s*'template'\s*,[^)]{0,200}?'roles\/([^']+)'/g);
      const inside = [...shared].map(([, inner]) => inner).filter(inner => !inner.split('/').includes('..'));
      return Promise.all(inside.map(inner => this._loadEnv(inner, seen)))
        .then(texts => [text || '', ...texts].join('\n'));
    });
  }

  // Args:
  //   role: the role whose CLI test to read.
  // Returns:
  //   null when the role ships no CLI test, else the script's path inside the
  //   role, the timeout from meta/tests.yml, the *_ENABLED keys of
  //   templates/test.env.j2 and the templates it pulls in, and the shared
  //   harnesses the script sources.
  loadCli(role) {
    return DataLoader._firstOf(
      DataLoader.CLI_SCRIPTS,
      path => this.loadText(`${role}/${path}`).then(script => (script ? { path, script } : null))
    ).then(found => {
      if (!found) return null;
      const { path, script } = found;
      return Promise.all([
        this._loadEnv(`${role}/templates/test.env.j2`, new Set()),
        this.loadSideFile(role, 'tests'),
      ]).then(([env, meta]) => ({
        path,
        flags: [...new Set(
          [...env.matchAll(/^([A-Z][A-Z0-9_]*_ENABLED)\s*=/gm)].map(match => match[1])
        )].sort(),
        shared: [...new Set(
          [...script.matchAll(/shared\/([A-Za-z0-9_-]+)/g)].map(match => match[1])
        )].sort(),
        timeout: meta && meta.cli ? meta.cli.timeout : null,
      }));
    });
  }

  loadCliAll(roles, limit = 8) {
    return this._pool(roles, role => this.loadCli(role).then(suite => [role, suite]), limit)
      .then(pairs => Object.fromEntries(pairs.filter(([, suite]) => suite)));
  }

  // The persona flows carry the gates most specs inherit without naming a
  // service themselves, so the matrix is wrong without them.
  loadHarness() {
    const dir = 'test-e2e-playwright/files/personas';
    const flows = { runAdminFlow: 'admin', runBiberFlow: 'biber', runGuestFlow: 'guest' };
    return Promise.all(Object.entries(flows).map(([name, file]) => this
      .loadText(`${dir}/${file}.js`)
      .then(text => [name, text || ''])))
      .then(Object.fromEntries);
  }
}
