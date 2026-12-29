// Args:
//   name: one folder or file of a repository; a byte of it that is no UTF-8
//     stands there as half a surrogate pair, U+DC00 plus the byte.
// Returns: the name as an address spells it.
function spelled(name) {
  return [...name]
    .map(one => (/^[\udc80-\udcff]$/.test(one)
      ? `%${(one.charCodeAt(0) - 0xdc00).toString(16).toUpperCase()}`
      : encodeURIComponent(one)))
    .join('');
}

// Args:
//   repo: owner/name.
//   ref: the commit or branch the file is read at.
//   path: the file, as the repository names it.
//   line: the line to jump to.
// Returns: the page of that line on GitHub, or '' for a path that leads out of
//   the repository.
export function blob(repo, ref, path, line) {
  const names = path.split('/');
  if (names.some(name => name === '.' || name === '..')) return '';
  return `https://github.com/${repo}/blob/${ref}/${names.map(spelled).join('/')}#L${line}`;
}
