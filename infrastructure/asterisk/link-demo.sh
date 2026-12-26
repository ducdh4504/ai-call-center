#!/bin/sh
set -eu
[ "$#" -eq 2 ] || exit 1
case "$1" in ''|*[!0-9a-f]*) exit 1;; esac
[ "${#1}" -eq 32 ] || exit 1
case "$2" in ''|*[!a-zA-Z0-9.-]*|.*) exit 1;; esac
target="/recordings/demo-$1.link"
# Publish only for the authenticated test context and valid run token.
temp=$(mktemp "/recordings/.demo-$1.XXXXXX")
trap 'rm -f -- "$temp"' EXIT
printf '%s\n' "$2" > "$temp"
chmod 0644 "$temp"
mv -- "$temp" "$target"
