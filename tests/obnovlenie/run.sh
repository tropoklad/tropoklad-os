#!/usr/bin/env bash
# Usage: bash tests/obnovlenie/run.sh [YYYY-MM-DD] [result-directory]
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd -- "$here/../.." && pwd)
asof="${1:-$(date -u +%F)}"
[[ "$asof" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && "$(date -u -d "$asof" +%F)" == "$asof" ]] || { echo "Нужна дата YYYY-MM-DD" >&2; exit 2; }
today=$(date -u +%F)
[[ "$asof" < "$today" || "$asof" == "$today" ]] || { echo "Дата в будущем" >&2; exit 2; }
out="${2:-$here/results/$asof-$(date -u +%H%M%S)}"
mkdir -p "$out"
out=$(cd "$out" && pwd)
[[ -z "$(ls -A "$out")" ]] || { echo "Папка результатов должна быть пустой: $out" >&2; exit 2; }
engine="${CONTAINER_ENGINE:-}"
if [[ -z "$engine" ]]; then
    if command -v docker >/dev/null; then engine=docker
    elif command -v podman >/dev/null; then engine=podman
    else echo "Нужен Docker или Podman. Хост не изменён." >&2; exit 2; fi
fi
command -v "$engine" >/dev/null
"$engine" info >/dev/null
for tool in curl python3 zstd sha256sum date; do command -v "$tool" >/dev/null; done
target='https://geo.mirror.pkgbuild.com/$repo/os/$arch'
if [[ "$asof" != "$today" ]]; then
    target="https://archive.archlinux.org/repos/${asof//-//}/\$repo/os/\$arch"
fi
mkdir "$out/input"
awk 'NF && $1 !~ /^#/ {print $1}' "$repo/iso/packages" "$repo/install/desktop.packages" |
    { cat; echo base; } | sort -u > "$out/input/all-packages.txt"
# tropoklad-voice is project-local, not an Arch archive package.
grep -v -x 'tropoklad-voice' "$out/input/all-packages.txt" > "$out/input/packages.txt"
grep -x 'tropoklad-voice' "$out/input/all-packages.txt" > "$out/input/excluded-local-packages.txt" || true
cp "$here/container.sh" "$out/input/container.sh"
curl -fsSL --retry 2 --retry-all-errors --max-time 60 https://archlinux.org/feeds/news/ -o "$out/news.xml" ||
    printf 'news feed unavailable\n' > "$out/news-error.txt"
printf '%s\n' "$asof" > "$out/as-of.txt"
printf '%s\n' "$target" > "$out/target-mirror.txt"
tmp=$(mktemp -d)
container='' image=''
cleanup() {
    if [[ -n "$container" ]]; then "$engine" rm -f "$container" >/dev/null 2>&1 || true; fi
    if [[ -n "$image" ]]; then "$engine" image rm "$image" >/dev/null 2>&1 || true; fi
    rm -rf -- "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
result=0
for days in 30 90; do
    old=$(date -u -d "$asof - $days days" +%F)
    month="${old:0:7}-01"; iso="${month//-/.}"
    row="$out/$days"; mkdir "$row"
    printf '%s\n' "$old" > "$row/old-date.txt"
    url="https://archive.archlinux.org/iso/$iso"
    archive="archlinux-bootstrap-$iso-x86_64.tar.zst"
    echo "=== $days дней: $old → $asof ==="
    if ! curl -fsSL --retry 2 --max-time 300 "$url/$archive" -o "$tmp/$archive" ||
       ! curl -fsSL --retry 2 --max-time 60 "$url/sha256sums.txt" -o "$tmp/sha256sums.txt"; then
        printf 'bootstrap_download\t1\n' > "$row/status.tsv"; result=1; continue
    fi
    # Match exact official name and require exactly one checksum, never skip.
    awk -v file="$archive" '$2==file || $2=="*"file {print $1"  "file}' "$tmp/sha256sums.txt" > "$tmp/checksum"
    if [[ "$(wc -l < "$tmp/checksum")" != 1 ]] || ! (cd "$tmp" && sha256sum -c checksum | tee "$row/bootstrap-check.log"); then
        printf 'bootstrap_checksum\t1\n' > "$row/status.tsv"; result=1; continue
    fi
    cp "$tmp/checksum" "$row/bootstrap.sha256"
    # Isolated images, no privileged mode or host root mount.
    image="tropo-obnovlenie-$days:$$-$(date +%s)"
    if ! zstd -dc "$tmp/$archive" | python3 "$here/strip_bootstrap.py" | "$engine" import - "$image" > "$row/image.log"; then
        printf 'bootstrap_import\t1\n' > "$row/status.tsv"; result=1
        "$engine" image rm "$image" >/dev/null 2>&1 || true; image=''; continue
    fi
    rm -f "$tmp/$archive"
    container="tropo-obnovlenie-$days-$$-$(date +%s)"
    if ! "$engine" create --security-opt=no-new-privileges --name "$container" --env "OLD_DATE=$old" --env "TARGET_MIRROR=$target" --env "STAGE_TIMEOUT=${STAGE_TIMEOUT:-45m}" --mount "type=bind,source=$out/input,target=/input,readonly" "$image" /bin/bash /input/container.sh > "$row/container-id.txt"; then
        printf 'container_create\t1\n' > "$row/status.tsv"; result=1
    else
        set +e
        "$engine" start -a "$container" 2>&1 | tee "$row/console.log"
        rc=${PIPESTATUS[0]}
        state=$("$engine" inspect --format '{{.State.ExitCode}}' "$container" 2>/dev/null)
        "$engine" cp "$container:/results/." "$row/" 2>/dev/null
        copy_rc=$?
        set -e
        printf 'container_start\t%s\ncontainer_exit\t%s\ncopy_results\t%s\n' "$rc" "${state:-unknown}" "$copy_rc" >> "$row/status.tsv"
        if [[ "$rc" != 0 || "$state" != 0 || "$copy_rc" != 0 ]]; then result=1; fi
    fi
    "$engine" rm -f "$container" >/dev/null 2>&1 || true; container=''
    "$engine" image rm "$image" >/dev/null 2>&1 || true; image=''
done
PYTHONPATH="$repo/src" python3 "$here/report.py" "$out" | tee "$out/table.md"
echo "Результаты: $out"
exit "$result"
