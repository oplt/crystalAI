"""Export the deterministic OpenAPI contract consumed by the frontend."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.api.main import app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--profile",
        choices=("all", "runtime"),
        default="all",
        help="Contract profile to export. Optional routers stay registered in both profiles.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    schema = app.openapi()
    # Keep the committed contract independent of a deployment's APP_NAME override.
    schema["info"]["title"] = "Crystal AI"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
