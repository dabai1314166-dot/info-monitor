"""Single front door for the desktop and its isolated background jobs."""
import sys


def main():
    if len(sys.argv) == 1:
        from dashboard import Dashboard
        Dashboard().mainloop()
        return 0

    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", line_buffering=True)

    mode = sys.argv.pop(1)
    if mode == "--streamlink-cli":
        from streamlink_cli.main import main as streamlink_main
        return streamlink_main()
    if mode != "--worker" or len(sys.argv) < 2:
        return 2

    source = sys.argv.pop(1)
    if source == "douyin":
        from recorder import main as run
    elif source == "bilibili":
        from bfm.monitor import main as run
    elif source == "x":
        from xfm.monitor import main as run
    else:
        return 2
    try:
        return run()
    except Exception as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
