#!/usr/bin/env bash
# Runs tests/sona/test_sona.py with a Python that has PyGObject and GTK 3, from Nix (any computer
# with Nix; Sona's own package runs the same tests while it is built). No display is needed.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
exec nix-shell -I nixpkgs=flake:nixpkgs --pure -p 'python3.withPackages (ps: [ ps.pygobject3 ps.xlib ps.pycairo ])' \
	gtk3 gobject-introspection pango gdk-pixbuf at-spi2-core coreutils \
	--run "python3 -I -B '$HERE/test_sona.py' $*"
