"""Run a nine-second click/flash test on the current audio output and real rig."""

from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv

from light_show.calibration import run_calibration_test


ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Flash the real lights with audible clicks to tune output latency."
    )
    parser.add_argument(
        "--latency-ms",
        type=float,
        required=True,
        help="Candidate delay from audio playback to audible sound, in milliseconds.",
    )
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    try:
        run_calibration_test(ROOT, args.latency_ms / 1000)
    except Exception as error:
        print(f"ERROR: {type(error).__name__}: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
