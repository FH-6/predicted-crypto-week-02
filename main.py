"""Offline make.fun artifact entrypoint; no credentials or network access."""
from pathlib import Path
import shutil
import sys


def main() -> int:
    source = Path(__file__).resolve().parent / "PREDICTED.json"
    destination = Path("/output/PREDICTED.json")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    except OSError as error:
        print(f"Could not copy PREDICTED.json: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
