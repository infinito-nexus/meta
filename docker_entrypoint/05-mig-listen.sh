#!/bin/sh
# Listens on IPv6 next to IPv4 where the kernel offers it: nginx refuses to
# start on an address family the host does not have.
set -eu

: > /etc/nginx/mig-listen.conf
[ -e /proc/net/if_inet6 ] || exit 0

echo "listen [::]:80 default_server;" > /etc/nginx/mig-listen.conf
