#!/bin/sh
set -eu
umask 022

validate_secret() {
    secret=$1
    case "$secret" in ''|*[!a-zA-Z0-9_-]*) echo "Invalid Asterisk credential format" >&2; exit 1;; esac
    [ "${#secret}" -ge 16 ] || { echo "Generate Asterisk credentials using scripts/setup.ps1" >&2; exit 1; }
}
validate_secret "$ARI_STATUS_PASSWORD"
validate_secret "$ARI_AVA_PASSWORD"

human_config=/etc/asterisk/human-pjsip.conf
umask 077
for extension in 1001 1002 1003 1004 1005 1006 1007 1008; do
    # Only fixed extension numbers become variable names.
    eval 'password=${SIP_'"$extension"'_PASSWORD:-}'
    validate_secret "$password"
    cat <<EOF
[$extension](phone)
context=from-human
aors=$extension
auth=auth$extension
callerid=Extension $extension <$extension>

[$extension](phone-aor)

[auth$extension]
type=auth
auth_type=userpass
username=$extension
password=$password

EOF
done > "$human_config"
unset secret password
chown asterisk:asterisk "$human_config"
chmod 0640 "$human_config"
umask 022
for port in "$SIP_PORT" "$RTP_START" "$RTP_END"; do
    case "$port" in ''|*[!0-9]*) echo "Invalid SIP/RTP port" >&2; exit 1;; esac
    [ "$port" -ge 1024 ] && [ "$port" -le 65535 ] || exit 1
done
[ "$RTP_START" -lt "$RTP_END" ] && [ "$((RTP_START % 2))" -eq 0 ] && [ "$((RTP_END % 2))" -eq 1 ]
case "$SIP_ADVERTISE_IP" in ''|*[!0-9.]*) echo "SIP_ADVERTISE_IP must be an IPv4 address" >&2; exit 1;; esac
case "$SIP_LOCAL_NET" in ''|*[!0-9./]*) echo "Invalid SIP_LOCAL_NET" >&2; exit 1;; esac

INSTANCE_ID=$(cut -c1-12 /proc/sys/kernel/random/uuid)
export INSTANCE_ID
case "$DEMO_APP_IP" in ''|*[!0-9.]*) echo "Invalid DEMO_APP_IP" >&2; exit 1;; esac
if [ "${DEMO_ENABLED:-0}" = 1 ]; then
    demo_seed=${DEMO_SIP_SECRET:-$ARI_AVA_PASSWORD}
    [ "${#demo_seed}" -ge 16 ] || exit 1
    DEMO_PASSWORD_9101=$(printf '%s:%s' "$demo_seed" 9101 | sha256sum | cut -d' ' -f1)
    DEMO_PASSWORD_9102=$(printf '%s:%s' "$demo_seed" 9102 | sha256sum | cut -d' ' -f1)
    export DEMO_PASSWORD_9101 DEMO_PASSWORD_9102
else
    rm -f /etc/asterisk/demo-pjsip.conf
fi
for source in /templates/*.conf; do
    if [ "$source" = /templates/demo-pjsip.conf ] && [ "${DEMO_ENABLED:-0}" != 1 ]; then continue; fi
    target=/etc/asterisk/${source##*/}
    envsubst '${INSTANCE_ID} ${SIP_LOCAL_NET} ${SIP_ADVERTISE_IP} ${SIP_PORT} ${RTP_START} ${RTP_END} ${ARI_STATUS_PASSWORD} ${ARI_AVA_PASSWORD} ${DEMO_APP_IP} ${DEMO_PASSWORD_9101} ${DEMO_PASSWORD_9102}' < "$source" > "$target"
    chown asterisk:asterisk "$target"
    chmod 0640 "$target"
done
chown asterisk:asterisk /recordings /var/run/asterisk /var/log/asterisk /var/spool/asterisk /var/lib/asterisk
exec gosu asterisk asterisk -f -T
