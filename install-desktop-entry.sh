#!/bin/sh
# Adds Atlas to your app launcher. Use --make-default to also make it your default file manager.
cd "$(dirname "$(readlink -f "$0")")" && exec python3 -m atlas "${1:---install}"
