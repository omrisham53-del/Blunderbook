#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 &>/dev/null; then
    echo "Could not find Python on this computer."
    echo "Install it first -- see the manual's \"Install Python\" step -- then run this again."
    echo
    read -p "Press Enter to close this window..."
    exit 1
fi
if [ ! -x ".venv/bin/python3" ]; then
    echo "Setting up a private Python environment for this project (one-time, a few seconds)..."
    python3 -m venv .venv
fi
./.venv/bin/python3 setup_wizard.py
echo
read -p "Press Enter to close this window..."
