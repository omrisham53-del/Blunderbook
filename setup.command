#!/bin/bash
cd "$(dirname "$0")"
if command -v python3 &>/dev/null; then
    python3 setup_wizard.py
else
    echo "Could not find Python on this computer."
    echo "Install it first -- see the manual's \"Install Python\" step -- then run this again."
fi
echo
read -p "Press Enter to close this window..."
