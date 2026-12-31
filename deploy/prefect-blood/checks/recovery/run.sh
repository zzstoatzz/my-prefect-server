#!/usr/bin/env bash
# Linux. Use the worker's cached Blood packages and a cached hegel-zig.
set -euo pipefail
cd "$(dirname "$0")/../.."
pkg=$(awk -F'"' '/\.hash =/ { print $(NF-1) }' checks/recovery/build.zig.zon)
cache=${ZIG_GLOBAL_CACHE_DIR:-$HOME/.cache/zig}/p
[[ -n $pkg && ( -f $cache/$pkg.tar.gz || -d $cache/$pkg ) ]] || { echo "Cache hegel-zig from build.zig.zon first" >&2; exit 1; }
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
mkdir "$dir/.blood"
cp -R .blood/pkgs "$dir/.blood/"
cp -R pilot workspace.blood package.lock checks/recovery/*.zig checks/recovery/build.zig.zon "$dir/"
cp checks/recovery/probe.blood "$dir/pilot/"
cd "$dir"
# Replace only the CLI entry point. The receipt file and reconciliation are real.
grep -q '^pub fn main()' pilot/main.blood
sed -i '/^pub fn main()/,$d' pilot/main.blood
blood check
blood build pilot -o probe
zig build -j2 -Doptimize=ReleaseFast
./zig-out/bin/recovery
