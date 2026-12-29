const DECLARED = /^([ \t]*)(?:async\s+)?function\s+(\w+)\s*\(/;
const REGISTERS = /^[ \t]*test\s*\(/;
const CALL = /(?<![.\w])(?:(\w+)\.)?(\w+)(?=\s*\()/g;
const LOCAL = /^const\s+(\w+)\s*=\s*require\(\s*['"](\.{1,2}\/[^'"]+)['"]/gm;

// Args:
//   rows: the lines of one file.
// Returns: (mark, at) -> the first line below at that registers a test, or is
//   the closing line the mark spells; at may only grow from call to call.
function below(rows) {
  const found = new Map();
  for (let at = rows.length - 1; at >= 0; at -= 1) {
    const mark = REGISTERS.test(rows[at]) ? REGISTERS : rows[at];
    if (mark !== REGISTERS && !/^[ \t]*\}$/.test(mark)) continue;
    if (!found.has(mark)) found.set(mark, []);
    found.get(mark).push(at);
  }
  return (mark, at) => {
    const places = found.get(mark) || [];
    while (places.at(-1) <= at) places.pop();
    return places.at(-1);
  };
}

class Source {
  // Args:
  //   module: its path below the suite's folder.
  //   text: the source of one file of the suite, without comments.
  //   resolve: a path as the file requires it -> the file below the suite's folder.
  constructor(module, text, resolve) {
    this.helpers = new Map();
    this.spaces = new Map([...text.matchAll(LOCAL)].map(([, space, path]) => [space, resolve(path)]));
    const rows = text.split(/\r?\n/);
    const next = below(rows);
    const rest = [];
    for (let at = 0; at < rows.length; at += 1) {
      const [, indent, name] = rows[at].match(DECLARED) || [];
      const end = name && (rows[at].endsWith('}') ? at : next(`${indent}}`, at));
      if (end === undefined || this.helpers.has(name) || next(REGISTERS, at) <= end) {
        rest.push(rows[at]);
      } else {
        this.helpers.set(name, { module, source: rows.slice(at, end + 1).join('\n') });
        at = end;
      }
    }
    this.rest = rest.join('\n');
  }
}

export class Suite {
  // Args:
  //   files: path below the suite's folder -> source without comments, already
  //     closed over the local requires.
  //   resolve: (path, module) -> the file that module requires by that path.
  //   requires: (text, module) -> every file that module requires.
  constructor(files, resolve, requires) {
    this.files = new Map(Object.entries(files)
      .map(([module, text]) => [module, new Source(module, text, path => resolve(path, module))]));
    this.requires = new Map(Object.entries(files).map(([module, text]) => [module, requires(text, module)]));
    const all = [...this.files.values()];
    this.helpers = new Map(all.flatMap(file => [...file.helpers]));
    this.spaces = new Map(all.flatMap(file => [...file.spaces]));
    this.called = new Map();
  }

  // Returns: [[module, the source of that file without its helpers]].
  modules() {
    return [...this.files].map(([module, file]) => [module, file.rest]);
  }

  // Args:
  //   module: the file that holds the call.
  //   space: what stands before the dot of the call, if anything does; a file
  //     may be handed one that only another file requires.
  // Returns: the helper the call reaches, or undefined.
  _helper(module, space, name) {
    const required = this.files.get(module).spaces.get(space) ?? this.spaces.get(space);
    if (space && space !== 'exports' && !required) return undefined;
    const near = required ? [required] : [module, ...this.requires.get(module)];
    return near.map(one => this.files.get(one)?.helpers.get(name)).find(Boolean) ?? this.helpers.get(name);
  }

  _calls(one) {
    if (!this.called.has(one)) {
      const calls = new Map([...one.source.matchAll(CALL)].map(([call, space, name]) => [call, [space, name]]));
      this.called.set(one, [...calls.values()]
        .map(([space, name]) => this._helper(one.module, space, name)).filter(Boolean));
    }
    return this.called.get(one);
  }

  // Args:
  //   module: the file the test stands in.
  //   source: the source of the test.
  // Returns: that source and the one of every helper it reaches.
  reach(module, source) {
    const reached = new Set([{ module, source }]);
    for (const one of reached) {
      for (const helper of this._calls(one)) reached.add(helper);
    }
    return [...reached].map(one => one.source);
  }
}
