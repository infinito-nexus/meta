#!/bin/sh
# Param: MIG_GIT_ROOT     owner/name of the root repository
# Param: MIG_GIT_HOME     where the mirror and the worktrees live
# Param: MIG_GIT_FORKS    "auto" to discover forks through the API, "off" for
#                         the root alone, or a space separated owner/name list
# Param: MIG_GITHUB_TOKEN used for the one fork listing call, for cloning, and
#                         for the Playwright artifacts, which GitHub only hands
#                         to a token
# Param: MIG_GIT_PORT     where mig/git.py listens and nginx proxies /git/ to
set -eu

ROOT="${MIG_GIT_ROOT:?set in .env}"
HOME_DIR="${MIG_GIT_HOME:?set in .env}"
MIRROR="$HOME_DIR/mirror.git"
FORKS="${MIG_GIT_FORKS:?set in .env}"

cat > /etc/nginx/mig-git.conf <<CONFIG
  location /git/ {
    proxy_pass http://127.0.0.1:${MIG_GIT_PORT}/;
    limit_except GET { deny all; }
    proxy_pass_request_body off;
    proxy_set_header Content-Length "";
    proxy_read_timeout 900s;
    add_header Cache-Control "no-store";
  }

  location /at/ {
    alias ${HOME_DIR}/worktrees/;
    disable_symlinks on from=${HOME_DIR}/worktrees;
    autoindex on;
    autoindex_format json;
    add_header Content-Security-Policy "sandbox" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Cache-Control "no-store" always;
  }

  # CI output any pull request can shape, served from this origin: sandboxed,
  # or its report script would read the visitor's token from localStorage.
  location /artifacts/ {
    alias ${HOME_DIR}/artifacts/;
    add_header Content-Security-Policy "sandbox allow-scripts" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Cache-Control "private, max-age=86400" always;
  }
CONFIG

rm -rf "$HOME_DIR/worktrees"
mkdir -p "$HOME_DIR/worktrees" "$HOME_DIR/artifacts"

# Backgrounded, clone included: nginx only starts once this script returns, so
# any network call made here in the foreground holds the whole page back.
(
  if [ ! -d "$MIRROR" ]; then
    echo "mig-git: cloning $ROOT"
    staging="$(mktemp -d "$MIRROR.incoming.XXXXXX")"
    git clone --bare --filter=blob:none "https://github.com/$ROOT.git" "$staging" || {
      status=$?
      rm -rf "$staging"
      echo "mig-git: cloning $ROOT failed with $status, /git/ stays unavailable" >&2
      exit 1
    }
    git --git-dir "$staging" config remote.origin.promisor true
    git --git-dir "$staging" config remote.origin.partialclonefilter blob:none
    mv "$staging" "$MIRROR" 2>/dev/null || rm -rf "$staging"
  fi

  python3 /usr/local/lib/mig/git.py &

  listed=""
  case "$FORKS" in
    off) ;;
    auto)
      auth=""
      [ -n "${MIG_GITHUB_TOKEN:-}" ] && auth="--header=Authorization: Bearer $MIG_GITHUB_TOKEN"
      listed=$(wget -T 30 -qO- ${auth:+"$auth"} \
        "https://api.github.com/repos/$ROOT/forks?per_page=100&sort=oldest" 2>/dev/null \
        | sed -n 's/.*"full_name": *"\([^"]*\)".*/\1/p' | grep -v "^$ROOT$" || true)
      ;;
    *) listed="$FORKS" ;;
  esac

  index=0
  for fork in $listed; do
    index=$((index + 1))
    name="f$index"
    git --git-dir "$MIRROR" remote add "$name" "https://github.com/$fork.git" 2>/dev/null || \
      git --git-dir "$MIRROR" remote set-url "$name" "https://github.com/$fork.git"
    git --git-dir "$MIRROR" config "remote.$name.promisor" true
    git --git-dir "$MIRROR" config "remote.$name.partialclonefilter" blob:none
  done
  echo "mig-git: $(echo "$listed" | grep -c . || true) forks registered"

  git --git-dir "$MIRROR" fetch --prune origin >/dev/null 2>&1 || true
  remotes=$(git --git-dir "$MIRROR" remote | grep -v '^origin$' || true)
  # shellcheck disable=SC2086  # one argument per remote name
  [ -n "$remotes" ] && git --git-dir "$MIRROR" fetch --multiple --prune --no-tags $remotes >/dev/null 2>&1
  echo "mig-git: mirror up to date"
) &
