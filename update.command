#!/bin/bash
cd "$(dirname "$0")"
if [ -x ".venv/bin/python3" ]; then
    PYTHON="./.venv/bin/python3"
elif command -v python3 &>/dev/null; then
    PYTHON="python3"
else
    echo "Could not find Python on this computer."
    echo "Install it first -- see the manual's \"Install Python\" step -- then run this again."
    echo
    read -p "Press Enter to close this window..."
    exit 1
fi
"$PYTHON" run_session.py
echo
read -p "Press Enter to close this window..."
