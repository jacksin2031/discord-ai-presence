#!/data/data/com.termux/files/usr/bin/sh
# Termux start script for one identity. Copy this directory per
# identity (~/agent-one, ~/agent-two, ...) and run start.sh in each.
cd "$(dirname "$0")" || exit 1
termux-wake-lock 2>/dev/null
exec python3 receiver.py >> receiver.log 2>&1
