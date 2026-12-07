#!/bin/sh
set -e

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
UMASK="${UMASK:-022}"

umask "$UMASK"

if [ -n "$TZ" ] && [ -f "/usr/share/zoneinfo/$TZ" ]; then
    ln -snf "/usr/share/zoneinfo/$TZ" /etc/localtime
    echo "$TZ" > /etc/timezone
fi

if ! getent group mediaarker >/dev/null 2>&1; then
    groupadd -o -g "$PGID" mediaarker
else
    groupmod -o -g "$PGID" mediaarker
fi

if ! id -u mediaarker >/dev/null 2>&1; then
    useradd -o -u "$PUID" -g "$PGID" -M -s /bin/sh mediaarker
else
    usermod -o -u "$PUID" -g "$PGID" mediaarker
fi

mkdir -p /app/config
chown -R "${PUID}:${PGID}" /app/config

exec gosu mediaarker "$@"
