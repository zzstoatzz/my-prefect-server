#!/usr/bin/env bash
# Run from deploy/prefect-blood in the extracted repository of the specified main revision.
set -euo pipefail
[[ ${1:-} =~ ^[a-f0-9]{40}$ ]]
root=$HOME/.local/share/prefect-home/blood
units=$HOME/.config/systemd/user
mkdir -p "$root" "$units"
test ! -e "$root/$1"
test ! -e "$HOME/.local/state/prefect-home/blood.active"
for journal in "$HOME"/.local/state/prefect-home/blood.active.*; do test ! -e "$journal"; done
sha256sum -c ops/presence.sha256
blood check
blood test pilot
blood build pilot -o worker
mkdir "$root/$1"
install -m 755 worker "$root/$1/worker"
install -d -m 755 "$root/$1/adapters"
install -m 644 adapters/*.py "$root/$1/adapters/"
install -d -m 755 "$root/$1/adapters/mps"
install -m 644 ../../packages/mps/src/mps/{analytics,lock,lighting,home_lighting,wind_down,atproto,atproto_oauth,presence,db,email,email_triage,likes,spend,github,tangled,ingest,email_sweep,strata,strata_snapshot,docket,observability,phi,morning,phi_atlas}.py "$root/$1/adapters/mps/"
install -m 644 ops/routes.json "$root/$1/routes.json"
install -m 644 ops/prefect-blood.service "$root/$1/prefect-blood.service"
sha256sum "$root/$1/worker"
ln -s "$1" "$root/.next-$$"
mv -Tf "$root/.next-$$" "$root/current"
install -m 644 "$root/current/prefect-blood.service" "$units/"
systemctl --user daemon-reload
systemctl --user enable prefect-blood.service
systemctl --user restart prefect-blood.service
systemctl --user is-active prefect-blood.service
