#!/bin/sh
set -eu
if [ "$#" -eq 0 ]; then
    set -- /usr/sbin/sshd -D -e
fi

case "$1" in
    sshd|/usr/sbin/sshd)
        mkdir -p /run/sshd
        /usr/bin/ssh-keygen -A
        /usr/sbin/sshd -t
        if [ "${SAFELENS_FRONTEND_AUTOSTART:-1}" = 1 ]; then
            SAFELENS_MANAGE_SSHD=0 /opt/venv/bin/python \
                /opt/safelens/deploy/explorer/run_frontend.py &
        fi
        # Keep the platform-facing primary process as sshd. Web/tunnel issues
        # must not prevent SSH access to the development environment.
        shift
        exec /usr/sbin/sshd "$@"
        ;;
    *)
        # Preserve explicit platform commands (shells, diagnostics, etc.).
        exec "$@"
        ;;
esac
