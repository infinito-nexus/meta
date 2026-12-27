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

if python3 /usr/local/lib/mig/git.py fetch; then
  echo "mig-git: mirror up to date"
else
  echo "mig-git: the first fetch failed, the service tries again by itself" >&2
fi
