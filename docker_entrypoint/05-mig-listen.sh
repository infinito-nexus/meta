#!/bin/sh
set -eu

: > /etc/nginx/mig-listen.conf
[ -e /proc/net/if_inet6 ] || exit 0

echo "listen [::]:80 default_server;" > /etc/nginx/mig-listen.conf
