#!/usr/bin/env python3
"""Set the main-task presence text for a receiver identity.

Writes current_task.txt in the receiver directory (local path, or
scp/ssh it to the phone receiver dir). Presence then shows e.g.
online/dnd + "正在製作 AriaOS". Clear with --clear so normal
online shows no stale "working" text.

  python3 set_current_task.py "正在製作 Discord 相關" [receiver_dir]
  python3 set_current_task.py --clear [receiver_dir]
"""
import os, sys


def main():
    args = [a for a in sys.argv[1:]]
    clear = "--clear" in args
    args = [a for a in args if a != "--clear"]
    text = "" if clear else (args[0] if args else "")
    directory = args[1] if len(args) > 1 else os.getcwd()
    path = os.path.join(directory, "current_task.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + ("\n" if text else ""))
    print(f"task set: {text or '(cleared)'} -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
