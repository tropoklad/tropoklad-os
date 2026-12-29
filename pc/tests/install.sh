#!/bin/bash
# Только для одноразовой UEFI-ВМ с пустым virtio-диском 36 ГиБ и серийным номером TROPO_TEST_VM.
set -euo pipefail
test -d /sys/firmware/efi
export TERM=dumb SYSTEMD_COLORS=0 NO_COLOR=1
rc=0
trap 'rc=$?;echo "@@INSTALL_FAILED $rc line $LINENO";tail -20 /tmp/installation.log 2>/dev/null || true;exit $rc' ERR
test -d /run/archiso/airootfs
test "$(systemd-detect-virt -v)" = kvm
D=$(lsblk -dnro PATH,SERIAL |awk '$2=="TROPO_TEST_VM"{print $1}')
[[ $D =~ ^/dev/vd[abc]$ ]]
test "$(blockdev --getsize64 "$D")" = 38654705664
test -z "$(wipefs --no-act --noheadings "$D")"
echo "@@TARGET $D"
if [[ -d /sys/firmware/efi ]];then
    sgdisk --clear -n 1:0:+300M -t 1:ef00 -c 1:ESP -n 2:0:+4G -t 2:0700 -c 2:WindowsTest -n 3:-1024M:0 -t 3:2700 -c 3:Recovery "$D"
    partprobe "$D"
    udevadm settle
    mkfs.fat -F32 -n WINDOWS_EFI "$D"1
    mkntfs -F -Q -L WindowsTest "$D"2 >/dev/null
    printf 'Tropoklad fixture. Keep me!' >/tmp/keep.txt
    ntfscp "$D"2 /tmp/keep.txt /keep.txt
    dd if=/tmp/keep.txt of="$D"3 bs=1 conv=notrunc status=none
    mkdir /tmp/win
    mount "$D"1 /tmp/win
    mkdir -p /tmp/win/EFI/{Microsoft/Boot,Boot}
    # A test EFI binary in the Windows path. No Windows binaries or installation media are used.
    printf 'serial --unit=0 --speed=115200\nterminal_output console serial\necho @@CHAIN_ORIGINAL_OK\nsleep 2\nhalt\n' >/tmp/old.cfg
    grub-mkstandalone -O x86_64-efi --locales="" --fonts="" -o /tmp/win/EFI/Microsoft/Boot/bootmgfw.efi boot/grub/grub.cfg=/tmp/old.cfg
    cp /tmp/win/EFI/Microsoft/Boot/bootmgfw.efi /tmp/win/EFI/Boot/bootx64.efi
    sha256sum /tmp/win/EFI/{Microsoft/Boot/bootmgfw.efi,Boot/bootx64.efi} >/tmp/efi.sha
    umount /tmp/win
    sha256sum "$D"2 "$D"3 >/tmp/part.sha
    sfdisk --json "$D" >/tmp/old.json
    echo @@FIXTURE_READY
fi
echo @@CHECK
tropo-install --check
echo @@INSTALLING
python3 -IB - "$D" >/tmp/installation.log 2>&1 <<'PY'
import os,sys,secrets
sys.path.insert(0,"/usr/lib/tropoklad/install")
import installer as i
d=next(x for x in i.disks() if x["path"]==sys.argv[1])
assert d["serial"]=="TROPO_TEST_VM"
table,pristine=i.inventory(d)
esp,areas=i.candidates(d,table,pristine,"alongside")
choice=max(areas,key=lambda a:a.size)
if i.UEFI:assert esp[0]["path"]==d["path"]+"1"
t=i.plan(d["path"],d["size"],d["log-sec"],table,"alongside",i.UEFI,choice,23*i.GIB,esp[0]["path"] if esp else "","",pristine)
for line in t.summary():print(line,flush=True)
try:
    i.prepare(d,"incorrect disk identity",t)
except i.Unsafe:
    assert i.raw_table(d)==table
else:raise AssertionError("changed disk was accepted")
try:
    i.install(d,i.fingerprint(d,table),t,secrets.token_urlsafe(27),False,"")
except i.Unsafe:
    assert i.raw_table(d)==table
else:raise AssertionError("empty confirmation was accepted")
print("@@REJECTED_MISMATCHES",flush=True)
i.install(d,i.fingerprint(d,table),t,secrets.token_urlsafe(27),False,t.confirmation)
PY
grep -F @@REJECTED_MISMATCHES /tmp/installation.log
tail -12 /tmp/installation.log
lsblk -o NAME,TYPE,SIZE,FSTYPE,PARTTYPE "$D"
if [[ -d /sys/firmware/efi ]];then
    sha256sum -c /tmp/part.sha
    mount -o ro "$D"1 /tmp/win
    sha256sum -c /tmp/efi.sha
    test -s /tmp/win/EFI/Tropoklad/grubx64.efi
    umount /tmp/win
    test "$(ntfscat "$D"2 /keep.txt)" = 'Tropoklad fixture. Keep me!'
    sfdisk --json "$D" >/tmp/new.json
    python3 - <<'PY'
import json
old,new=[json.load(open("/tmp/"+s+".json"))["partitiontable"] for s in ("old","new")]
assert old["id"]==new["id"]
assert all(p in new["partitions"] for p in old["partitions"])
assert len(new["partitions"])==len(old["partitions"])+1
assert new["partitions"][-1]["size"]*new["sectorsize"]==23*1024**3
print("@@PRESERVED_NTFS_EFI_GPT")
PY
    mkdir /tmp/installed
    mount -o ro,subvol=@ "$D"4 /tmp/installed
    grep -F "Windows Boot Manager" /tmp/installed/boot/grub/grub.cfg
    test ! -e /tmp/installed/etc/pam.d/systemd-user
    umount /tmp/installed
fi
echo @@INSTALL_OK
trap - ERR
