#!/data/data/com.termux/files/usr/bin/sh
# Termux:Boot script: save as ~/.termux/boot/start-agent-one
# (install the Termux:Boot app and open it once to authorize).
# Also set Termux + Tailscale to autostart / battery-unrestricted in
# your phone settings, or the OS may kill background receivers.
termux-wake-lock
nohup sh "$HOME/agent-one/start.sh" >/dev/null 2>&1 &
