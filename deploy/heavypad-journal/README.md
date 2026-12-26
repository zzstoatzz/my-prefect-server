# heavypad journal

The systemd journal lives on the 4 TB drive, in `/data/journal`.
`var-log-journal.mount` attaches it at `/var/log/journal`, so `journalctl` and
everything that reads it work as before.

journald rewrites whole index blocks for each entry. In December 2026 that was
about 40 GB a day for about 200,000 lines, on the drive heavypad boots from.
rsyslog receives the same messages, writes under 0.1 GB a day and stays on the
boot drive, so each drive keeps a log if the other one drops out.

If the 4 TB drive is missing at boot, startup can wait up to 90 seconds for it.
The journal then stays in memory and `/var/log/syslog` and `/var/log/kern.log`
have the copy on disk.

## Install

```sh
scp deploy/heavypad-journal/var-log-journal.mount root@heavypad:/etc/systemd/system/
ssh root@heavypad bash -s < deploy/heavypad-journal/install.sh
```

## Undo

The journal up to the move is still on the boot drive, under the mount.

```sh
ssh root@heavypad 'journalctl --relinquish-var && systemctl disable --now var-log-journal.mount && journalctl --flush'
```

Entries written since the move stay readable with `journalctl -D /data/journal`.
