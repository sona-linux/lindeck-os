"""Sona's part of LinDeck Classic (SONA-CHANGES.txt at the top of this repository).

Sona (sonalinux.com) is a Linux for blind people, on NixOS and on Arch. There LinDeck Classic is one
of the desktops a person can choose, and some things are done Sona's way, not LinDeck Go's:

- the screen reader is started by Sona's own startup entries (sona-reader), never by LinDeck, so
  that only one runs, and it is the one the person chose;
- programs are added and removed by Sona Manager (sona add, sona remove, sona find), which knows
  how Sona is built (on NixOS a program is part of the system's configuration);
- the time zone and passwords are changed by Sona Manager too, as root through the desktop's
  password window (pkexec) when a password is needed, and every failure is shown.

Nothing here is used outside Sona: on_sona() is false there, and LinDeck works as it always did.
This file is Sona's, under LinDeck's own licence (GPL-3.0-or-later).
"""

import json
import os
import shutil
import subprocess
import threading

#: Where NixOS keeps its setuid programs (unix_chkpwd, pkexec, sudo, passwd).
NIXOS_WRAPPERS = "/run/wrappers/bin"
#: Where other systems keep them, looked in after PATH.
FHS_DIRS = ("/usr/bin", "/usr/sbin", "/sbin", "/bin")
#: Sona Manager's list of what this NixOS system was built with (sona-tools.nix).
NIXOS_INSTALLED = "/etc/sona/installed.json"


def on_sona():
	"""True on a Sona computer (NixOS or Arch): Sona Manager and Sona's screen reader starter are
	installed."""
	return bool(shutil.which("sona") and shutil.which("sona-reader"))


def on_nixos():
	return os.path.exists("/etc/NIXOS") or os.path.isdir("/run/current-system")


def find_program(name):
	"""A program by name: NixOS's setuid wrappers first, then PATH, then the usual folders."""
	for d in (NIXOS_WRAPPERS,):
		p = os.path.join(d, name)
		if os.path.exists(p):
			return p
	p = shutil.which(name)
	if p:
		return p
	for d in FHS_DIRS:
		p = os.path.join(d, name)
		if os.path.exists(p):
			return p
	return None


def sona_manager():
	"""Sona Manager's own program, as Sona Manager runs itself as root: on Arch only /usr/bin/sona
	(it refuses other copies as root), on NixOS the file in the store the system's sona leads to."""
	if not on_nixos() and os.path.exists("/usr/bin/sona"):
		return "/usr/bin/sona"
	p = shutil.which("sona")
	return os.path.realpath(p) if p else None


#: Sona Manager's actions on Arch that its root part takes only with --confirmed after the action
#: (sona_arch.py, change_cli): the question was asked by the window that started it.
ARCH_CONFIRMED = {"add", "install", "remove", "uninstall"}


def no_password_needed():
	"""True when this account may make changes without a password (sudo -n works), as Sona
	Manager asks (no_password_needed in sona-tools/sona)."""
	sudo = find_program("sudo")
	if not sudo:
		return False
	try:
		return subprocess.run([sudo, "-n", "true"], capture_output=True, timeout=10).returncode == 0
	except (OSError, subprocess.SubprocessError):
		return False


def as_root(args):
	"""The command line that runs Sona Manager as root with these arguments: sudo -n when no
	password is needed, else pkexec, which asks for the password in the desktop's password window
	(sona-password). None when Sona Manager is missing."""
	me = sona_manager()
	if not me:
		return None
	args = list(args)
	if not on_nixos() and args[:1] and args[0] in ARCH_CONFIRMED:
		args = [args[0], "--confirmed", *args[1:]]
	if no_password_needed():
		return [find_program("sudo") or "sudo", "-n", me, *args]
	return [find_program("pkexec") or "pkexec", me, *args]


def root_failed_reason(code, output):
	"""What to show when Sona Manager as root failed: its own last words, or why pkexec stopped."""
	lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
	for line in reversed(lines):
		if line.startswith(("Error", "Couldn't", "That didn't", "There is no", "You can't")):
			return line
	if code == 126:
		return "The password window was closed, or the password was not accepted. Nothing was changed."
	if code == 127:
		return ("No password window is running in this session (sona-password), so nothing could be "
				"changed. Log out and in again, or use Sona Manager.")
	return lines[-1] if lines else f"Sona Manager stopped with error {code}."


def run_waiting(argv, stdin=None, timeout=3600):
	"""subprocess.run, while the GTK main loop goes on. The window manager (lindeck-wm) runs the
	Change Password dialog itself, and must go on managing windows while it waits: the password
	window (pkexec's) comes up meanwhile and has to be shown and given the keyboard."""
	from gi.repository import GLib

	result = {}
	done = threading.Event()

	def work():
		try:
			result["r"] = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
		except (OSError, subprocess.SubprocessError) as e:
			result["e"] = e
		done.set()
		GLib.idle_add(lambda: False)  # wakes the loop below

	t = threading.Thread(target=work, daemon=True)
	t.start()
	ctx = GLib.MainContext.default()
	while not done.is_set():
		ctx.iteration(True)
	t.join()
	if "e" in result:
		raise result["e"]
	return result["r"]


def run_root(args, stdin=None, timeout=3600):
	"""Sona Manager as root, waiting for it: (ok, what it said)."""
	argv = as_root(args)
	if argv is None:
		return False, "Sona Manager (the sona command) is not installed."
	try:
		r = run_waiting(argv, stdin=stdin, timeout=timeout)
	except (OSError, subprocess.SubprocessError) as e:
		return False, str(e)
	out = (r.stdout + r.stderr).strip()
	if r.returncode != 0:
		return False, root_failed_reason(r.returncode, out)
	return True, out


# --- Add or Remove Programs ---------------------------------------------------------------------


def search_rows(query, run=subprocess.run):
	"""(name, description) of what Sona Manager finds for the words (sona find), as the person: on
	NixOS Sona's programs and nixpkgs, on Arch the package lists (and Flathub where it is on)."""
	words = query.split()
	if not words:
		return []
	try:
		r = run(["sona", "find", *words], capture_output=True, text=True, timeout=300)
	except (OSError, subprocess.SubprocessError):
		return []
	rows = []
	for line in r.stdout.splitlines():
		# "name: description", or just "name". Sona Manager's own sentences ("Searching...",
		# "To install one: sona add NAME", "And 12 more...") have spaces before any colon.
		name, sep, desc = line.partition(": ")
		name = name.strip()
		if not name or " " in name or name.endswith("."):
			continue
		rows.append((name, desc.strip() if sep else ""))
	return rows


def installed_names():
	"""The names of what is installed, as Sona Manager names them."""
	if on_nixos():
		try:
			with open(NIXOS_INSTALLED, encoding="utf-8") as f:
				return {item.get("name", "") for item in json.load(f)}
		except (OSError, ValueError, AttributeError):
			return set()
	try:
		r = subprocess.run(["pacman", "-Qq"], capture_output=True, text=True, timeout=60)
		return set(r.stdout.split())
	except (OSError, subprocess.SubprocessError):
		return set()


def nix_owner(path, store="/nix/store/"):
	"""The program a file of the NixOS system belongs to (a desktop entry, say), as Sona Manager
	names it: the store path's name and version matched with installed.json. "" when not found."""
	real = os.path.realpath(path)
	if not real.startswith(store):
		return ""
	part = real[len(store):].split("/", 1)[0]
	stem = part.split("-", 1)[1] if "-" in part else part
	try:
		with open(NIXOS_INSTALLED, encoding="utf-8") as f:
			items = json.load(f)
	except (OSError, ValueError):
		items = []
	for item in items:
		name, version = item.get("name", ""), item.get("version", "")
		if name and (stem == name or (version and stem == f"{name}-{version}")):
			return name
	return ""


# --- The environment of the programs LinDeck starts ---------------------------------------------

#: What Nix's wrapper of LinDeck's programs (wrapGAppsHook) adds to the environment. LinDeck needs
#: it; the programs it starts must not inherit it, as Sona's own session takes care (sona-session,
#: clean_environment): another program's libraries and typelibs could be found in place of its own.
WRAPPER_VARS = ("GI_TYPELIB_PATH", "GDK_PIXBUF_MODULE_FILE", "GIO_EXTRA_MODULES", "XDG_DATA_DIRS")


def session_env():
	"""The session's environment as lindeck-session wrote it down before any wrapper ran
	(LINDECK_SESSION_ENV, Nix only), or None."""
	path = os.environ.get("LINDECK_SESSION_ENV")
	if not path:
		return None
	try:
		with open(path, "rb") as f:
			items = f.read().split(b"\0")
	except OSError:
		return None
	env = {}
	for item in items:
		if b"=" in item:
			k, v = item.split(b"=", 1)
			env[k.decode("utf-8", "surrogateescape")] = v.decode("utf-8", "surrogateescape")
	return env


def restore_session_env():
	"""Puts back the session's values of WRAPPER_VARS once LinDeck is up, after loading now what GTK
	and GLib would otherwise look up later with them (image loaders, settings schemas, typelibs)."""
	env = session_env()
	if env is None:
		return False
	import gi
	from gi.repository import GdkPixbuf, Gio, Gtk

	GdkPixbuf.Pixbuf.get_formats()
	Gio.SettingsSchemaSource.get_default()
	Gtk.IconTheme.get_default()
	for name, version in (("Vte", "2.91"), ("DbusmenuGtk3", "0.4"), ("Pango", "1.0"), ("GdkX11", "3.0")):
		try:
			gi.require_version(name, version)
			__import__("gi.repository." + name)
		except (ValueError, ImportError):
			pass
	for name in WRAPPER_VARS:
		if name in env:
			os.environ[name] = env[name]
		else:
			os.environ.pop(name, None)
	return False
