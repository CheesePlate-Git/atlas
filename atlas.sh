#!/bin/sh
# Start Atlas. Optional argument: a folder to scan first.
cd "$(dirname "$(readlink -f "$0")")" && exec python3 -m atlas "$@"
