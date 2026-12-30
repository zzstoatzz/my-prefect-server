# Autofix retirement

Autofix was suspended after the [November outage](incidents/2026-11-06-home-internet-autofix-cascade.md)
and retired December 30, 2026. The HeavyPad deployment was paused, with no
retained runs. Its six standalone automations were disabled. No dedicated
host service, container, public route, or analytics table depended on it.

Revision 7ac48f5 preserves the old flow, policy, deployment and automation
definitions. The encrypted database backups preserve server configuration.
Keep historical events and run records. The pull bridge, hourly watcher and
pi-pr can still emit legacy event names, but no automation launches a
diagnosis, revision, review or merge from them. Explicit Phi reviews and
pi-agent are separate. Keep merge-approved dormant because its test
deployment has been retired.
