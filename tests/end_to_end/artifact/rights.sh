#!/usr/bin/env bash
# Args: the command that runs its own arguments inside the served container.
set -euo pipefail

BASE_URL="${BASE_URL:?}"
ARTIFACTS="${ARTIFACTS:?}"
FOLDER="${ARTIFACTS}/rights-probe"
PAGE="report/page.html"
INSIDE=("$@")

fail() {
  echo "[e2e] $1" >&2
  exit 1
}

answered() {
  curl -s -o /dev/null -w '%{http_code}' "${BASE_URL}/artifacts/rights-probe/$1"
}

# Args: a user of the container, and a path below the artifact.
# Returns: yes or no; nothing at all when the container could not be asked.
reads() {
  "${INSIDE[@]}" su -s /bin/sh "$1" -c "if test -r '${FOLDER}/$2'; then echo yes; else echo no; fi"
}

"$@" rm -rf "${FOLDER}"
trap '"${INSIDE[@]}" rm -rf "${FOLDER}"' EXIT
"$@" su -s /bin/sh mig -c "exec env PYTHONPATH=/usr/local/lib/mig python3 - '${FOLDER}'" \
  <"$(dirname "${BASH_SOURCE[0]}")/probe.py"

[[ "$(answered "${PAGE}")" == 200 ]] || fail "nginx cannot read what the service opened to its group"
[[ "$(answered report/)" == 403 ]] || fail "nginx lists a folder of an artifact"
LOOSE="$("$@" find "${FOLDER}" -perm /027)" || fail "the rights of the artifact could not be read"
[[ -z "${LOOSE}" ]] || fail "an artifact is open to more than its group's reading"
[[ "$(reads nginx "${PAGE}")" == yes ]] || fail "the group cannot read an artifact"
[[ "$(reads nginx report)" == no ]] || fail "the group may list a folder, which serving never needs"
[[ "$(reads nobody "${PAGE}")" == no ]] || fail "a user outside the group reads an artifact"
"$@" chmod g-r "${FOLDER}/${PAGE}"
[[ "$(answered "${PAGE}")" == 403 ]] || fail "nginx reads an artifact without the right of the group"

echo "[e2e] The group's right to read is what serves an artifact, and nobody else has it"
