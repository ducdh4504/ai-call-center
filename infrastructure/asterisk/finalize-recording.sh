#!/bin/sh
set -eu
[ "$#" -eq 6 ] || exit 1
case "$1" in ''|*[!a-zA-Z0-9.-]*|.*) exit 1;; esac
case "$2:$3" in
    100[1-8]:100[1-8]) [ "$2" != "$3" ] || exit 1;;
    100[1-8]:7000|9101:7000|9101:9102) ;;
    *) exit 1;;
esac
for stamp in "$4" "$5" "$6"; do
    case "$stamp" in ''|*[!0-9]*) exit 1;; esac
done
base="/recordings/$1"
# A PCM WAV with only a header has no media to process.
[ -f "$base.wav" ] && [ "$(wc -c < "$base.wav")" -gt 44 ] || exit 0
printf '{"id":"%s","caller":"%s","callee":"%s","started":%s,"answered":%s,"ended":%s}\n' "$@" > "$base.tmp"
mv -f -- "$base.tmp" "$base.ready"
