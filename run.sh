#!/bin/sh
# Run from source on Linux/macOS:  ./run.sh [file.pdf]
cd "$(dirname "$(readlink -f "$0")")"
exec .venv/bin/python main.py "$@"
