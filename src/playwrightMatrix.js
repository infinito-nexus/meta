import { t } from './i18n.js';
import { Suite } from './tests/suite.js';
export class PlaywrightMatrix {
  // Args:
  //   harness: helper name -> { skip, branch }, from parseHarness(). Specs
  //     reach most of their gates through these shared persona flows.
  constructor(harness = {}) {
    this.harness = harness;
  }

  static SKIP_CALLS = ['skipUnlessServiceEnabled', 'safeSkipUnlessEnabled', 'requireService'];

  static BRANCH_CALLS = ['isServiceEnabled', 'safeIsEnabled', 'isServiceDisabledReason'];

  static ADDON_SKIP_CALLS = ['skipUnlessAddonEnabled'];

  static ADDON_BRANCH_CALLS = ['isAddonEnabled', 'addonDisabledReason'];

  static ADDON = 'addons.';

  // Mirrors envKey() in roles/test-e2e-playwright/files/service-gating.js.
  static envKey(name) {
    return PlaywrightMatrix._flag(name, '_SERVICE_ENABLED');
  }

  // Args:
  //   gate: a service's name, or an addon's id behind PlaywrightMatrix.ADDON.
  // Returns: the env key its gating helper reads.
  static gateKey(gate) {
    return gate.startsWith(PlaywrightMatrix.ADDON)
      ? PlaywrightMatrix._flag(gate.slice(PlaywrightMatrix.ADDON.length), '_ADDON_ENABLED')
      : PlaywrightMatrix.envKey(gate);
  }

  static _flag(name, suffix) {
    return `${name.toUpperCase().replace(/[^A-Z0-9]+/g, '_')}${suffix}`;
  }

  // Returns: the text without its comments; a comment never begins inside a
  //   word or right after a quote, as in "image/*".
  static _strip(text) {
    const closed = text.lastIndexOf('*/') + 2;
    const opened = /(?<=^|[\s;{}(,])\/\*[\s\S]*?\*\//gm;
    const code = text.slice(0, closed).replace(opened, '') + text.slice(closed);
    return code.replace(/^[^\S\n\r\u2028\u2029]*\/\/.*$/gm, '');
  }

  static _calls(body, names) {
    const found = new Set();
    for (const name of names) {
      const call = new RegExp(`\\b${name}\\s*\\(\\s*['"]([^'"]+)['"]`, 'g');
      let match = call.exec(body);
      while (match) {
        found.add(match[1]);
        match = call.exec(body);
      }
    }
    return found;
  }

  // Args:
  //   text: a role's playwright.env.j2.
  //   addons: the addons whose flags its addon_env_flags lookup writes.
  // Returns: flag key -> the applications config path it reads, or null when
  //   the value comes from a role variable this parser cannot follow.
  static parseEnv(text, addons = []) {
    const flags = {};
    for (const id of addons) {
      const gate = `${PlaywrightMatrix.ADDON}${id}`;
      flags[PlaywrightMatrix.gateKey(gate)] = `${gate}.enabled`;
    }
    for (const line of PlaywrightMatrix._strip(text || '').split('\n')) {
      const flag = line.match(/^\s*([A-Z][A-Z0-9_]*_SERVICE_ENABLED)\s*=(.*)$/);
      if (!flag) continue;
      const lookup = flag[2].match(/lookup\(\s*'config'\s*,\s*application_id\s*,\s*'([^']+)'/);
      flags[flag[1]] = lookup ? lookup[1] : null;
    }
    return flags;
  }

  static listsAddons(text) {
    return /lookup\(\s*'addon_env_flags'/.test(text || '');
  }

  // Args:
  //   files: helper name -> the source of the file that exports it.
  static parseHarness(files) {
    const harness = {};
    for (const [name, text] of Object.entries(files || {})) {
      const body = PlaywrightMatrix._strip(text || '');
      const { skip, branch } = PlaywrightMatrix._gates(body);
      harness[name] = { skip: [...skip].sort(), branch: [...branch].sort() };
    }
    return harness;
  }

  static _gates(body) {
    const gates = (services, addons) => new Set([
      ...PlaywrightMatrix._calls(body, services),
      ...[...PlaywrightMatrix._calls(body, addons)].map(id => `${PlaywrightMatrix.ADDON}${id}`),
    ]);
    return {
      skip: gates(PlaywrightMatrix.SKIP_CALLS, PlaywrightMatrix.ADDON_SKIP_CALLS),
      branch: gates(PlaywrightMatrix.BRANCH_CALLS, PlaywrightMatrix.ADDON_BRANCH_CALLS),
    };
  }

  gatesOf(body) {
    const { skip, branch } = PlaywrightMatrix._gates(body);
    for (const [name, gates] of Object.entries(this.harness)) {
      if (!new RegExp(`\\b${name}\\s*\\(`).test(body)) continue;
      for (const service of gates.skip) skip.add(service);
      for (const service of gates.branch) branch.add(service);
    }
    return { skip: [...skip].sort(), branch: [...branch].sort() };
  }

  // Most specs are a manifest of `require("./test-…")` siblings rather than a
  // file of tests, so the suite is the closure over those local requires.
  //
  // Args:
  //   text: the source of one file of the suite.
  //   module: the path of that file below the suite's folder.
  // Returns: the files it requires, as paths below the suite's folder.
  static localRequires(text, module = '') {
    const local = /require\(\s*['"](\.{1,2}\/[A-Za-z0-9_./-]+)['"]\s*\)/g;
    return [...new Set([...PlaywrightMatrix._strip(text || '').matchAll(local)]
      .map(([, path]) => PlaywrightMatrix._required(path, module)))];
  }

  // Args:
  //   path: a local path as module requires it.
  //   module: the path of the requiring file below the suite's folder.
  // Returns: the required file, as its path below the suite's folder.
  static _required(path, module) {
    const at = module.split('/').slice(0, -1);
    for (const piece of path.split('/')) {
      if (piece === '..') at.pop();
      else if (piece && piece !== '.') at.push(piece);
    }
    return at.join('/').replace(/\.js$/, '');
  }

  // Splits at every `test(` that opens a line. Indentation is allowed because
  // a role may register its tests from inside an exports.register wrapper.
  // `test.use(`, `test.describe(` and friends carry a dot and never match.
  //
  // Args:
  //   text: the source of one file, without comments and helpers.
  //   gatesOf: the source of a test -> its gates.
  parseSpec(text, gatesOf) {
    const tests = [];
    for (const part of text.split(/^(?=[ \t]*test\s*\()/m)) {
      const title = part.match(/^[ \t]*test\s*\(\s*(['"`])([\s\S]*?)\1/);
      if (title) tests.push({ name: title[2], ...gatesOf(part) });
    }
    return tests;
  }

  // Args:
  //   files: module name -> source, already closed over the local requires.
  parseSuite(files) {
    const sources = Object.entries(files || {}).map(([module, text]) => [module, PlaywrightMatrix._strip(text || '')]);
    const suite = new Suite(
      Object.fromEntries(sources), PlaywrightMatrix._required, PlaywrightMatrix.localRequires
    );
    const known = new Map();
    const gatesOf = source => {
      if (!known.has(source)) known.set(source, this.gatesOf(source));
      return known.get(source);
    };
    const union = gates => [...new Set(gates.flat())].sort();
    return suite.modules().flatMap(([module, rest]) => this.parseSpec(rest, body => {
      const gates = suite.reach(module, body).map(gatesOf);
      return { skip: union(gates.map(one => one.skip)), branch: union(gates.map(one => one.branch)) };
    }).map(test => ({ ...test, module })));
  }

  // Returns: true, false, or null when only the deployed closure settles it.
  //   MetaTables._isExplicitTruth() collapses that null to true because the
  //   bond CLI it mirrors counts a group_names flag as on.
  static truth(value) {
    if (value === true || value === 'true') return true;
    if (value === false || value === 'false') return false;
    return null;
  }

  static _at(payload, path) {
    let node = payload;
    for (const step of path.split('.')) {
      if (!node || typeof node !== 'object') return undefined;
      node = node[step];
    }
    return node;
  }

  // Args:
  //   role: the role the payload belongs to.
  //   path: where the payload holds a value or a config lookup of one.
  // Returns: the path that holds the value, lookups of the same role followed.
  static _source(role, payload, path) {
    const own = /^\{\{\s*lookup\(\s*'config'\s*,\s*'([^']+)'\s*,\s*'([^']+)'\s*\)\s*(?:\|\s*bool\s*)?\}\}$/;
    const seen = new Set();
    let at = path;
    while (!seen.has(at)) {
      seen.add(at);
      const lookup = String(PlaywrightMatrix._at(payload, at)).trim().match(own);
      if (lookup && lookup[1] === role) [, , at] = lookup;
    }
    return at;
  }

  // Args:
  //   role: the role the payload belongs to.
  //   gate: the service or addon gate, as gatesOf() names it.
  //   payload: the variant's meta topics, e.g. { services: …, mcp: … }.
  //   flags: parseEnv() output for the role.
  // Returns: { state, why } with state true, false or null.
  state(role, gate, payload, flags) {
    const key = PlaywrightMatrix.gateKey(gate);
    if (!(key in flags)) return { state: false, why: t('tests.why.undeclared', { key }) };
    if (!flags[key]) return { state: null, why: t('tests.why.variable', { key }) };
    const path = PlaywrightMatrix._source(role, payload, flags[key]);
    const value = PlaywrightMatrix._at(payload, path);
    if (value === undefined) {
      return { state: null, why: t('tests.why.missing', { path }) };
    }
    const state = PlaywrightMatrix.truth(value);
    const bridges = `${gate}.bridges`;
    if (state && gate.startsWith(PlaywrightMatrix.ADDON) && PlaywrightMatrix._at(payload, bridges)?.length) {
      return { state: null, why: t('tests.why.closure', { path: bridges }) };
    }
    return { state, why: state === null ? t('tests.why.closure', { path }) : path };
  }

  // Args:
  //   role, variant: the row's coordinates; variant is null for a role
  //     without meta/variants.yml.
  //   payload: the variant's merged meta topics.
  //   flags, tests: parseEnv() and parseSpec() output for the role.
  rows(role, variant, payload, flags, tests) {
    return tests.map(test => {
      const reasons = [];
      let status = 'runs';
      for (const gate of test.skip) {
        const { state, why } = this.state(role, gate, payload, flags);
        if (state === true) continue;
        reasons.push(`${gate}: ${why}`);
        if (state === false) status = 'skipped';
        else if (status !== 'skipped') status = 'unknown';
      }
      return { role, variant, test: test.name, status, reasons, ...test };
    });
  }
}
