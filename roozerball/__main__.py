"""Primary CLI / GUI launcher: ``python -m roozerball``."""
from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch Roozerball")
    parser.add_argument(
        "--quality",
        choices=("low", "medium", "high"),
        default="high",
        help="Graphics quality preset for the Pygame GUI (default: high)",
    )
    parser.add_argument(
        "--tk",
        action="store_true",
        help="Force the zero-dependency Tkinter fallback GUI",
    )
    parser.add_argument(
        "--season",
        action="store_true",
        help="Launch interactive CLI League / Season Mode (or press L in the GUI for Graphical Season Mode)",
    )
    parser.add_argument(
        "--host",
        nargs="?",
        const=8765,
        type=int,
        default=None,
        metavar="PORT",
        help="Host an online/LAN 2-player match on PORT (default: 8765) and join as Home (v1.1)",
    )
    parser.add_argument(
        "--join",
        default=None,
        metavar="HOST[:PORT]",
        help="Join an online/LAN 2-player match at HOST[:PORT] (default port: 8765) (v1.1)",
    )
    args = parser.parse_args()

    if args.season:
        from roozerball.season_cli import main as season_main
        raise SystemExit(season_main([]))

    if not args.tk:
        try:
            from roozerball.gui_tier4.app import launch
            launch(quality=args.quality, host_port=args.host, join_addr=args.join)
            return
        except ImportError:
            pass

    from roozerball.gui.app import launch as tk_launch
    tk_launch()


if __name__ == "__main__":
    main()
