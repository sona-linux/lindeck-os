"""Tests of Sona's changes to LinDeck Classic (SONA-CHANGES.txt). Only stand-ins run: no real
passwd, unix_chkpwd, sudo, pkexec, Sona Manager or screen reader is ever started.

  python3 tests/sona/test_sona.py      (needs PyGObject and GTK 3's typelibs; no display)
"""

import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "..", "src", "lindeck-classic")
sys.path.insert(0, SRC)

from lindeckwm import autostart, security, sona  # noqa: E402

#: sh, tr and cat, which the stand-ins use, each linked into a folder of their own: nothing else
#: of the system's is on PATH (on Arch /usr/bin has passwd, sudo and the rest).
TOOLS = [tempfile.mkdtemp(prefix="lindeck-sona-tools-")]
atexit.register(shutil.rmtree, TOOLS[0], True)
for _name in ("sh", "tr", "cat"):
	os.symlink(os.path.realpath(shutil.which(_name)), os.path.join(TOOLS[0], _name))


def standin(folder, name, body):
	path = os.path.join(folder, name)
	with open(path, "w") as f:
		f.write("#!" + shutil.which("sh") + "\n" + textwrap.dedent(body))
	os.chmod(path, 0o755)
	return path


class Folder(unittest.TestCase):
	def setUp(self):
		self.dir = tempfile.mkdtemp(prefix="lindeck-sona-test-")
		self.wrappers = os.path.join(self.dir, "wrappers")
		self.bin = os.path.join(self.dir, "bin")
		os.makedirs(self.wrappers)
		os.makedirs(self.bin)
		self.old = (sona.NIXOS_WRAPPERS, os.environ.get("PATH"))
		# Only the stand-ins: NixOS's real wrappers and the system's programs are out of reach.
		sona.NIXOS_WRAPPERS = self.wrappers
		self.old_fhs = sona.FHS_DIRS
		sona.FHS_DIRS = ()
		os.environ["PATH"] = ":".join([self.bin] + TOOLS)

	def tearDown(self):
		sona.NIXOS_WRAPPERS, path = self.old
		sona.FHS_DIRS = self.old_fhs
		os.environ["PATH"] = path
		shutil.rmtree(self.dir)


class LockScreen(Folder):
	def test_password_status_from_passwd(self):
		for word, want in (("P", True), ("NP", False), ("L", False)):
			standin(self.wrappers, "passwd", f'echo "$2 {word} 2026-12-24 0 99999 7 -1"\n')
			self.assertEqual(security.password_status("someone"), want, word)
			self.assertEqual(security.has_password("someone"), want, word)

	def test_passwd_for_someone_else_says_nothing(self):
		standin(self.wrappers, "passwd", 'echo "other P"\n')
		self.assertIsNone(security.password_status("someone"))

	def test_unix_chkpwd_in_nixos_wrappers(self):
		# NixOS: /run/wrappers/bin/unix_chkpwd; it reads the password, ending in a zero byte.
		log = os.path.join(self.dir, "asked")
		standin(self.wrappers, "unix_chkpwd", f"""\
			echo "$1 $2" >> {log}
			pw=$(tr -d '\\000')
			[ "$pw" = right ] || exit 7  # PAM_AUTH_ERR, as unix_chkpwd says for a wrong one
			""")
		self.assertTrue(security.check_password("someone", "right"))
		self.assertFalse(security.check_password("someone", "wrong"))
		with open(log) as f:
			self.assertEqual(f.read().split("\n")[0], "someone nonull")

	def test_no_passwd_and_no_shadow_asks_unix_chkpwd(self):
		# Without passwd -S and with /etc/shadow unreadable, an empty password tells.
		if os.access("/etc/shadow", os.R_OK):
			self.skipTest("/etc/shadow is readable here")
		old = security.password_status
		security.password_status = lambda user: None
		self.addCleanup(setattr, security, "password_status", old)
		standin(self.wrappers, "unix_chkpwd", '[ "$2" = nullok ] && [ -z "$(tr -d \'\\000\')" ]\n')
		self.assertFalse(security.has_password("someone"))
		standin(self.wrappers, "unix_chkpwd", "exit 7\n")
		self.assertTrue(security.has_password("someone"))
		# Any other answer (no such account, no information) tells nothing, and never locks the
		# person out: no password is asked for, and one that is checked is not refused for it.
		standin(self.wrappers, "unix_chkpwd", "exit 9\n")
		self.assertIsNone(security.chkpwd("someone", "x"))
		self.assertFalse(security.has_password("someone"))


class ScreenReader(Folder):
	def test_sona_reader_entry_runs_on_sona(self):
		self.assertTrue(autostart.skipped("linda.desktop"))
		standin(self.bin, "sona-reader", "exit 0\n")
		self.assertFalse(autostart.skipped("linda.desktop"))
		# Orca's own entry (which starts Orca beside Linda) stays out.
		self.assertTrue(autostart.skipped("orca-autostart.desktop"))

	def run_session(self):
		session = os.path.join(SRC, "lindeck-session")
		ran = os.path.join(self.dir, "ran")
		for name in ("linda", "orca", "lindeck-wm"):
			standin(self.bin, name, f'echo "{name} $*" >> {ran}\n')
		runtime = os.path.join(self.dir, "run")
		os.makedirs(runtime, mode=0o700)
		env = {"PATH": os.environ["PATH"], "HOME": self.dir, "XDG_RUNTIME_DIR": runtime}
		# Only the stand-ins are found.
		found = subprocess.run(["sh", "-c", "command -v linda"], env=env, capture_output=True, text=True)
		self.assertEqual(found.stdout.strip(), os.path.join(self.bin, "linda"))
		subprocess.run(["sh", session], env=env, check=True, timeout=30)
		import time
		time.sleep(3)  # LinDeck's own start of the reader waits two seconds
		with open(ran) as f:
			return f.read().split("\n"), env

	def test_session_starts_linda_itself_without_sona(self):
		ran, _ = self.run_session()
		self.assertIn("lindeck-wm ", ran)
		self.assertIn("linda ", ran)

	def test_session_leaves_the_reader_to_sona(self):
		standin(self.bin, "sona-reader", "echo sona-reader-was-run >&2; exit 9\n")
		ran, env = self.run_session()
		self.assertIn("lindeck-wm ", ran)
		self.assertNotIn("linda ", ran)
		self.assertFalse(any(line.startswith(("linda", "orca")) for line in ran), ran)
		self.assertTrue(os.path.exists(os.path.join(env["XDG_RUNTIME_DIR"], "lindeck-session-env")))


class SonaManager(Folder):
	def test_search_rows(self):
		out = textwrap.dedent("""\
			Searching. The first search takes about 15 seconds.
			hello: A program that produces a familiar, friendly greeting
			flatpak:org.example.App: Example, from Flathub
			bare-name
			And 12 more. Try more words to narrow it down.
			To install one: sona add NAME. To try one: sona try NAME.
			""")

		def run(argv, **_kw):
			self.assertEqual(argv, ["sona", "find", "hello", "world"])
			return subprocess.CompletedProcess(argv, 0, out, "")

		rows = sona.search_rows("hello world", run=run)
		self.assertEqual(rows, [("hello", "A program that produces a familiar, friendly greeting"),
								("flatpak:org.example.App", "Example, from Flathub"), ("bare-name", "")])

	def test_as_root_uses_pkexec_when_sudo_wants_a_password(self):
		standin(self.wrappers, "sudo", "exit 1\n")
		standin(self.wrappers, "pkexec", "exit 0\n")
		standin(self.bin, "sona", "exit 0\n")
		old = sona.on_nixos
		sona.on_nixos = lambda: True
		try:
			argv = sona.as_root(["add", "hello"])
		finally:
			sona.on_nixos = old
		self.assertEqual(argv, [os.path.join(self.wrappers, "pkexec"), os.path.realpath(os.path.join(self.bin, "sona")),
								"add", "hello"])

	def test_as_root_on_arch_confirms_and_uses_usr_bin_sona(self):
		standin(self.wrappers, "sudo", "exit 0\n")
		standin(self.bin, "sona", "exit 0\n")
		old = sona.on_nixos, sona.sona_manager
		sona.on_nixos = lambda: False
		sona.sona_manager = lambda: "/usr/bin/sona"
		try:
			self.assertEqual(sona.as_root(["remove", "hello"]),
							 [os.path.join(self.wrappers, "sudo"), "-n", "/usr/bin/sona", "remove", "--confirmed", "hello"])
			self.assertEqual(sona.as_root(["set", "time.timeZone", '"Europe/Berlin"']),
							 [os.path.join(self.wrappers, "sudo"), "-n", "/usr/bin/sona", "set", "time.timeZone",
							  '"Europe/Berlin"'])
		finally:
			sona.on_nixos, sona.sona_manager = old

	def test_failure_reasons_are_said(self):
		self.assertIn("password window was closed", sona.root_failed_reason(126, ""))
		self.assertIn("No password window", sona.root_failed_reason(127, ""))
		self.assertEqual(sona.root_failed_reason(1, "Building\nError: There is no program called x.\n"),
						 "Error: There is no program called x.")

	def test_password_change_goes_to_sona_manager(self):
		standin(self.wrappers, "sudo", "exit 1\n")
		got = os.path.join(self.dir, "got")
		standin(self.wrappers, "pkexec", f'echo "$*" > {got}; cat >> {got}; echo "The password is changed."\n')
		standin(self.bin, "sona", "exit 0\n")
		standin(self.bin, "sona-reader", "exit 0\n")
		self.assertIsNone(security.set_password("someone", "new secret"))
		with open(got) as f:
			argv, pw = f.read().split("\n")[:2]
		self.assertTrue(argv.endswith(" password someone"), argv)
		self.assertEqual(pw, "new secret")
		self.assertIn("can't be removed", security.set_password("someone", ""))

	def test_nix_owner(self):
		store = os.path.join(self.dir, "nix", "store")
		os.makedirs(os.path.join(store, "abc123-hello-2.12.2", "share", "applications"))
		entry = os.path.join(store, "abc123-hello-2.12.2", "share", "applications", "hello.desktop")
		open(entry, "w").close()
		listing = os.path.join(self.dir, "installed.json")
		with open(listing, "w") as f:
			f.write('[{"name": "hello", "version": "2.12.2"}, {"name": "other", "version": "1"}]')
		old = sona.NIXOS_INSTALLED
		sona.NIXOS_INSTALLED = listing
		try:
			self.assertEqual(sona.nix_owner(entry), "")  # not in /nix/store
			link = os.path.join(self.dir, "hello.desktop")  # as the system's profile has it
			os.symlink(entry, link)
			self.assertEqual(sona.nix_owner(link, store=store + "/"), "hello")
			os.makedirs(os.path.join(store, "def456-unknown-1", "x"))
			self.assertEqual(sona.nix_owner(os.path.join(store, "def456-unknown-1", "x"), store=store + "/"), "")
		finally:
			sona.NIXOS_INSTALLED = old


if __name__ == "__main__":
	unittest.main(verbosity=2)
