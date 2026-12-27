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
        help="Launch interactive League / Season Mode (v0.7)",
    )
    args = parser.parse_args()

    if args.season:
        from roozerball.season_cli import main as season_main
        raise SystemExit(season_main([]))

    if not args.tk:
        try:
            from roozerball.gui_tier4.app import launch
            launch(quality=args.quality)
            return
        except ImportError:
            pass

    from roozerball.gui.app import launch as tk_launch
    tk_launch()


if __name__ == "__main__":
    main()
