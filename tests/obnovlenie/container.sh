#!/usr/bin/env bash
# Runs only in the disposable historical container.
set -uo pipefail
export LC_ALL=C LANG=C
mkdir -p /results
[[ -f /input/packages.txt && -n "${OLD_DATE:-}" && -n "${TARGET_MIRROR:-}" ]] || exit 2
# Keep signature checks exactly as supplied by Arch; do not change clock.
printf 'Server = https://archive.archlinux.org/repos/%s/$repo/os/$arch\n' "${OLD_DATE//-//}" > /etc/pacman.d/mirrorlist
stage() {
    local name="$1" rc
    shift
    printf '\n### %s\n' "$name"
    "$@" 2>&1 | tee "/results/$name.log"
    rc=${PIPESTATUS[0]}
    printf '%s\t%s\n' "$name" "$rc" >> /results/status.tsv
    return "$rc"
}
pacnew() { find /etc -type f -name '*.pacnew' -print | sort; }
printf '%s\n' "$OLD_DATE" > /results/old-date.txt
printf '%s\n' "$TARGET_MIRROR" > /results/target-mirror.txt
date -u +%FT%TZ > /results/started-utc.txt
pacman -Q > /results/bootstrap-packages.txt
# Keyring originates from the historical bootstrap, not the current image.
if ! stage init-keyring pacman-key --init; then exit 1; fi
if ! stage populate-keyring pacman-key --populate archlinux; then exit 1; fi
mapfile -t packages < /input/packages.txt
if ! stage baseline timeout "${STAGE_TIMEOUT:-45m}" pacman -Syyu --needed --noconfirm "${packages[@]}"; then
    pacman -Q > /results/partial-baseline-packages.txt
    exit 1
fi
pacman -Q > /results/before-packages.txt
pacnew > /results/before-pacnew.txt
cp /var/log/pacman.log /results/baseline-pacman.log
# Drop only caches in this disposable container to keep disk use bounded.
pacman -Scc --noconfirm > /results/cache-clean.log 2>&1
printf 'Server = %s\n' "$TARGET_MIRROR" > /etc/pacman.d/mirrorlist
# Ordinary full update, default answers; do not pre-update keys for this run.
stage update timeout "${STAGE_TIMEOUT:-45m}" pacman -Syu --noconfirm
update_rc=$?
pacman -Q > /results/after-packages.txt
pacnew > /results/after-pacnew.txt
pacman -Slq > /results/known-packages.txt
cp /var/log/pacman.log /results/after-pacman.log
date -u +%FT%TZ > /results/finished-utc.txt
exit "$update_rc"
