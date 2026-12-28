import errno
import hashlib
import io
import json
import os
import plistlib
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from install import flash


class Inventory(unittest.TestCase):
    def test_linux(self):
        usb = dict(name="sdb", type="disk", size=8192, rm=True, tran="usb", model="USB", serial="123")
        root = {"mountpoints": ["/"]}
        for kind in ("lvm", "crypt", "part"):
            root = dict(name=kind, type=kind, children=[root])
        devices = [dict(usb, name="sda", children=[root]), dict(usb, rm=False), dict(usb, tran=None),
                   dict(usb, children=[dict(name="sdb1", label="Photos", fstype="vfat")])]
        with patch.object(flash, "run", return_value=json.dumps({"blockdevices": devices})):
            disk, = flash.linux_disks()
            self.assertEqual(disk["path"], "/dev/sdb")
            self.assertIn("Photos", disk["content"])

    def test_skipped_disks(self):
        usb = dict(type="disk", size=16_000_000_000, rm=True, tran="usb", serial="123")
        devices = [dict(usb, name="sda", rm=False, tran="ata"), dict(usb, name="sdb", rm=False),
                   dict(usb, name="sdc", tran=None), dict(usb, name="sdd", ro=True),
                   dict(usb, name="sde", children=[dict(mountpoints=["/home"])]),
                   dict(usb, name="sdf", serial=""), dict(usb, name="sdg")]
        with (patch.object(flash.sys, "platform", "linux"), redirect_stdout(io.StringIO()) as out,
              patch.object(flash, "run", return_value=json.dumps({"blockdevices": devices}))):
            self.assertEqual(flash.main(["list"]), 0)
            self.assertEqual([d["path"] for d in flash.disks()], ["/dev/sdf", "/dev/sdg"])
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 6)
        for letter, reason in zip("bcdef", ("съёмн", "не по USB", "чтения", "систем", "серийн"), strict=True):
            line, = [line for line in lines if "sd" + letter in line]
            self.assertIn("16.0 ГБ", line)
            self.assertIn(reason, line)
            self.assertRegex(line, "возьми|подключи|сними")
        self.assertIn("/dev/sdg |", out.getvalue())

    def test_mac(self):
        entries = [{"DeviceIdentifier": f"disk{i}"} for i in range(4)]
        usb = dict(Internal=False, RemovableMedia=True, BusProtocol="USB", TotalSize=8192, MediaName="USB")
        replies = [{"AllDisksAndPartitions": entries}, {"DeviceIdentifier": "disk0s1"},
                   usb, dict(usb, Internal=True), dict(usb, RemovableMedia=False), usb]
        with patch.object(flash.subprocess, "run", side_effect=[Mock(stdout=plistlib.dumps(r)) for r in replies]):
            self.assertEqual([d["path"] for d in flash.mac_disks()], ["/dev/disk3"])


class Flash(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.iso, self.sums, self.allowed, self.target = [folder / n for n in ("a.iso", "sum", "keys", "usb")]
        self.data = b"x" * (2**20 + 1)
        self.iso.write_bytes(self.data)
        self.target.write_bytes(b"old")
        self.sums.write_text(hashlib.sha256(self.data).hexdigest() + "  a.iso\n")
        key = folder / "key"
        self.keygen(key)
        subprocess.run(["ssh-keygen", "-Y", "sign", "-n", "file", "-f", key, self.sums], check=True, capture_output=True)
        self.args = (str(self.iso), str(self.sums), str(self.sums) + ".sig", str(self.allowed), "release")
        self.usb = dict(path=str(self.target), name="Stick", serial="A", removable=True, usb=True, root=False, size=2**22)
        self.inventory = Mock(return_value=[self.usb])
        self.tty = Mock()
        self.tty.isatty.return_value = True
        self.answer = Mock(return_value="Stick")
        self.opener = Mock(wraps=os.open)
        self.enterContext(patch.object(flash, "stat_is_device", return_value=True))
        self.enterContext(patch.object(flash.sys, "platform", "linux"))
        self.ioctl = self.enterContext(patch.object(flash.fcntl, "ioctl"))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def keygen(self, key):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
        self.allowed.write_text("release " + key.with_suffix(".pub").read_text())

    def write(self):
        flash.write_image(*self.args, str(self.target), self.inventory, self.opener, self.answer, self.tty)

    def reject(self):
        with self.assertRaises(flash.FlashError):
            self.write()
        self.opener.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"old")

    def test_unsafe_or_duplicate(self):
        for flags in (dict(root=True), dict(removable=False), dict(usb=False)):
            self.inventory.return_value = [dict(self.usb, **flags)]
            self.reject()
        self.inventory.return_value = [self.usb, dict(self.usb, path="other")]
        self.reject()
        self.answer.assert_not_called()

    def test_replug(self):
        self.answer.side_effect = lambda _: self.usb_changed()
        self.reject()

    def usb_changed(self):
        self.inventory.return_value = [dict(self.usb, serial="B")]
        return "Stick"

    def test_confirmation(self):
        self.tty.isatty.return_value = False
        self.reject()
        self.answer.assert_not_called()
        self.tty.isatty.return_value = True
        self.answer.return_value = "stick"
        self.reject()

    def test_foreign_key(self):
        self.keygen(self.iso.parent / "foreign")
        with self.assertRaises(flash.FlashError):
            flash.verify(*self.args)
        self.reject()

    def test_no_signature(self):
        self.args = (*self.args[:2], None, None, None)
        self.write()
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertIn(flash.UNSIGNED, self.output.getvalue())

    def test_no_signature_bad_sum(self):
        self.args = (*self.args[:2], None, None, None)
        self.sums.write_text("0" * 64 + "  a.iso\n")
        self.reject()

    def test_half_signature(self):
        whole = self.args
        for i in (2, 3, 4):
            for empty in (None, ""):
                self.args = (*whole[:i], empty, *whole[i + 1:])
                self.reject()
        self.args = (*whole[:2], "", "", "")  # просили подпись, а переменные пустые: это не «без подписи»
        self.reject()

    def test_empty_path(self):
        for i in (0, 1):
            args = [*self.args[:2], None, None, None]
            args[i] = ""
            with self.assertRaisesRegex(flash.FlashError, "путь к файлу"):
                flash.verify(*args)

    def test_bad_image(self):
        flash.verify(*self.args)
        self.iso.write_bytes(b"broken")
        self.reject()

    def test_same_image_handle(self):
        def swap(path, flags):
            self.iso.rename(self.iso.with_suffix(".original"))
            self.iso.write_bytes(b"replacement")
            return os.open(path, flags)

        self.opener.side_effect = swap
        self.write()
        self.opener.assert_called_once()
        self.ioctl.assert_called_once()
        self.assertEqual(self.ioctl.call_args.args[1], 0x1261)
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_different_handle(self):
        other = self.target.parent / "other"
        other.write_bytes(b"safe")
        self.opener.side_effect = lambda _, flags: os.open(other, flags)
        with self.assertRaises(flash.FlashError):
            self.write()
        self.assertEqual(other.read_bytes(), b"safe")

    def test_short_write_and_readback(self):
        original = os.fdopen
        cases = (
            ("write", 1, "Запись оборвалась"),
            ("read", b"", "Чтение оборвалось"),
            ("read", b"z", "Проверка после записи"),
            ("read", b"x" * 1048576, "Прочитано больше"),
        )
        for method, result, error in cases:
            def broken(*args, method=method, result=result, **kwargs):
                stream = original(*args, **kwargs)
                replies = iter((result * 1048576, result) if result == b"z" else (result, result))
                setattr(stream, method, lambda _: next(replies))
                return stream

            with patch.object(os, "fdopen", broken), self.assertRaisesRegex(flash.FlashError, error):
                self.write()

    def test_cache_failure(self):
        self.ioctl.side_effect = OSError
        with self.assertRaisesRegex(flash.FlashError, flash.UNVERIFIED):
            self.write()
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertNotIn("совпал", self.output.getvalue())

    @patch.object(flash.sys, "platform", "darwin")
    def test_mac_cache_failure(self):
        with (patch.object(flash, "run"), patch.object(flash.fcntl, "fcntl", side_effect=OSError),
              self.assertRaisesRegex(flash.FlashError, flash.UNVERIFIED)):
            self.write()
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertNotIn("совпал", self.output.getvalue())

    def test_busy(self):
        self.opener.side_effect = OSError(errno.EBUSY, "busy")
        with self.assertRaisesRegex(flash.FlashError, "из компьютера не вынимай"):
            self.write()
        self.assertEqual(self.target.read_bytes(), b"old")

    def test_files_only(self):
        for i in range(4):
            args = list(self.args)
            args[i] = "https://example.invalid/file"
            with self.assertRaisesRegex(flash.FlashError, "путь к файлу"):
                flash.verify(*args)

    @patch.object(flash.sys, "platform", "darwin")
    def test_mac_unmount(self):
        with patch.object(flash, "run") as run, patch.object(flash.fcntl, "fcntl") as nocache:
            self.answer.return_value = "no"
            self.reject()
            run.assert_not_called()
            self.answer.return_value = "Stick"
            self.write()
            run.assert_called_once_with("diskutil", "unmountDisk", str(self.target))
            nocache.assert_called_once()
            self.assertEqual(nocache.call_args.args[1:], (48, 1))
            self.ioctl.assert_not_called()

    @patch.object(flash.sys, "platform", "darwin")
    def test_mac_changed_during_unmount(self):
        with patch.object(flash, "run", side_effect=lambda *_: self.usb_changed()):
            self.reject()

    @patch.object(flash.sys, "platform", "darwin")
    def test_mac_busy(self):
        with patch.object(flash, "run", side_effect=flash.FlashError), self.assertRaisesRegex(flash.FlashError, "открыта"):
            self.write()
        self.opener.assert_not_called()
