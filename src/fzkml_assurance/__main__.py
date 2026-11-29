from __future__ import annotations

import argparse

from . import authenticity, golden


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["golden", "proof"])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.command == "golden":
        return golden.run(args.write)
    if args.write:
        parser.error("--write is only supported for golden fixture regeneration")
    return authenticity.run()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, TypeError):
        print("Assurance command failed closed; inspect its bounded manifest/status.")
        raise SystemExit(1) from None
