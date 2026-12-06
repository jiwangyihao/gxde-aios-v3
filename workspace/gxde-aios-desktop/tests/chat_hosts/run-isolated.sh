#!/usr/bin/env bash
# Build-independent entry point; the driver creates the private namespaces and display.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec /usr/bin/python3 -B "$here/desktop.py" "$@"
