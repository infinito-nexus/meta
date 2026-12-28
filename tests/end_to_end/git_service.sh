#!/usr/bin/env bash
# Args: the command that runs its own arguments inside the served container.
set -euo pipefail

BASE_URL="${BASE_URL:?}"
MIRROR="${MIRROR:?}"
WAIT_SECONDS=300

echo "[e2e] Waiting for the git service, clone included"
until answer="$(curl -sf --max-time 60 "${BASE_URL}/git/checkout")"; do
  if ((SECONDS > WAIT_SECONDS)); then
    echo "[e2e] The git service gave no checkout within ${WAIT_SECONDS} seconds" >&2
    exit 1
  fi
  sleep 5
done

path="$(grep -oE '/at/[0-9a-f]{40}/' <<<"${answer}")"
curl -sSf "${BASE_URL}${path}roles/" | grep '"type":"directory"' >/dev/null

processes="$("$@" ps -o user,args)"
if ! grep -qE '^mig +python3 .*/mig/git\.py$' <<<"${processes}" ||
  grep -qE '^root .*(git|serve\.sh)( |$|\.py)' <<<"${processes}"; then
  echo "[e2e] The git service does not run as its own user:" >&2
  echo "${processes}" >&2
  exit 1
fi

"$@" test -d "${MIRROR}"
if ! strangers="$("$@" find "${MIRROR}" ! -user mig)"; then
  echo "[e2e] A fetch removed files while the mirror was read"
fi
if [[ -n "${strangers}" ]]; then
  echo "[e2e] The mirror does not belong to the user of the service:" >&2
  head -n 5 <<<"${strangers}" >&2
  exit 1
fi

echo "[e2e] The git service serves a checkout as its own user"
