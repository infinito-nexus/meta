#!/bin/sh
set -eu

if ! grep -q '^0\{31\}1 ' /proc/net/if_inet6 2>/dev/null; then
  echo "[e2e] The container has no IPv6 loopback, so IPv6 is not asked"
  exit 0
fi

curl -gsSf -o /dev/null 'http://[::1]/'
echo "[e2e] The container answers over IPv6"
