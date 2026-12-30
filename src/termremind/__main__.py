"""Allow running as `python -m termremind`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
