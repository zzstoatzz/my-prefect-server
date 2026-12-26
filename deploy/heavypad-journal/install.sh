#!/usr/bin/env bash
# Run as root on heavypad: ssh root@heavypad bash -s < deploy/heavypad-journal/install.sh
set -euo pipefail
if mountpoint -q /var/log/journal; then
    echo 'The journal is already on the data drive.'
    exit 0
fi
mountpoint -q /data
[ -f /etc/systemd/system/var-log-journal.mount ]
copy() { ionice -c3 rsync -aAX --delete --bwlimit=100M /var/log/journal/ /data/journal/; }
copy
systemctl daemon-reload
journalctl --sync
trap 'journalctl --flush' EXIT
journalctl --relinquish-var
copy
systemctl enable --now var-log-journal.mount
mountpoint /var/log/journal
