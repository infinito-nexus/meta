#!/bin/sh
# Param: MIG_GIT_ROOT     owner/name of the root repository
# Param: MIG_GIT_HOME     where the mirror and the worktrees live
# Param: MIG_GIT_FORKS    "auto" to discover forks through the API, "off" for
#                         the root alone, or a space separated owner/name list
# Param: MIG_GITHUB_TOKEN used for the one fork listing call, for cloning, and
#                         for the Playwright artifacts, which GitHub only hands
#                         to a token
# Param: MIG_GIT_PORT     where mig/git.py listens and nginx proxies /git/ to
# Param: MIG_ARTIFACT_GROUP  the group that may read the unpacked artifacts, one
#                         that mig and nginx both belong to
set -eu

: "${MIG_GIT_ROOT:?set in .env}"
HOME_DIR="${MIG_GIT_HOME:?set in .env}"
: "${MIG_GIT_FORKS:?set in .env}"
: "${MIG_ARTIFACT_GROUP:?set in .env}"

for reader in mig nginx; do
  groups="$(id -Gn "$reader")"
  if ! printf '%s\n' $groups | grep -Fqx -- "$MIG_ARTIFACT_GROUP"; then
    echo "mig-git: MIG_ARTIFACT_GROUP is $MIG_ARTIFACT_GROUP, but the user $reader is not in it, only in: $groups" >&2
    exit 1
  fi
done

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

rm -rf "$HOME_DIR/worktrees" "$HOME_DIR/grown.json" "$HOME_DIR"/artifacts/.gone-* "$HOME_DIR"/artifacts/.staging-*
mkdir -p "$HOME_DIR/worktrees" "$HOME_DIR/artifacts"

# Backgrounded, clone included: nginx only starts once this script returns, so
# any network call made here in the foreground holds the whole page back.
{ chown -hR mig "$HOME_DIR" && exec su -s /bin/sh mig -c 'exec sh /usr/local/lib/mig/serve.sh'; } &
