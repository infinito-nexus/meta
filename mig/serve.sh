#!/bin/sh
# Param: MIG_GIT_ROOT, MIG_GIT_HOME, MIG_GIT_FORKS, MIG_GITHUB_TOKEN  see
#   docker_entrypoint/20-mig-git.sh
set -eu

ROOT="$MIG_GIT_ROOT"
MIRROR="$MIG_GIT_HOME/mirror.git"
FORKS="$MIG_GIT_FORKS"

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

# Args: $1 the forks the mirror follows from now on, as an owner/name list
register() {
  index=0
  failed=""
  for fork in $1; do
    index=$((index + 1))
    name="f$index"
    url="https://github.com/$fork.git"
    if ! {
      { git --git-dir "$MIRROR" remote add "$name" "$url" || git --git-dir "$MIRROR" remote set-url "$name" "$url"; } &&
        git --git-dir "$MIRROR" config "remote.$name.promisor" true &&
        git --git-dir "$MIRROR" config "remote.$name.partialclonefilter" blob:none
    } 2>/dev/null; then
      failed=yes
    fi
  done
  git --git-dir "$MIRROR" remote \
    | awk -v kept="$index" '/^f[0-9]+$/ && substr($0, 2) + 0 > kept' \
    | xargs -r -n 1 git --git-dir "$MIRROR" remote remove 2>/dev/null || failed=yes
  if [ -n "$failed" ]; then
    echo "mig-git: updating the list of forks failed, /git/ serves those it has" >&2
  else
    echo "mig-git: $index forks registered"
  fi
}

case "$FORKS" in
  off) register "" ;;
  auto) ;;
  *) register "$FORKS" ;;
esac

python3 /usr/local/lib/mig/git.py &

if [ "$FORKS" = auto ]; then
  listed=$(python3 /usr/local/lib/mig/git.py forks) || true
  [ -z "$listed" ] || register "$listed"
fi

if python3 /usr/local/lib/mig/git.py fetch; then
  echo "mig-git: mirror up to date"
else
  echo "mig-git: the first fetch failed, the service tries again by itself" >&2
fi
