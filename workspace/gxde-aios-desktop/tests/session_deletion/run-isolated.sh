#!/usr/bin/env bash
# Only the Python launcher may establish the private desktop and Host namespace.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec /usr/bin/python3 -B "$here/ui.py" "$@"
