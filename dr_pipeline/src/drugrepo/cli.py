"""Command line entry point: `drugrepo build-dataset`."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import MISSING, fields

from .data.pipeline import DatasetConfig, build_pretrain_dataset
from .errors import describe_error


def _add_dataclass_args(parser: argparse.ArgumentParser, cls: type) -> None:
    for f in fields(cls):
        flag = "--" + f.name.replace("_", "-")
        if f.default is MISSING:
            parser.add_argument(flag, required=True)
        elif isinstance(f.default, bool):
            parser.add_argument(flag, action=argparse.BooleanOptionalAction, default=f.default)
        else:
            parser.add_argument(flag, type=type(f.default), default=f.default)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="drugrepo")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build-dataset", help="stage 1: build the pre-training dataset")
    _add_dataclass_args(p, DatasetConfig)

    args = parser.parse_args(argv)
    cfg = DatasetConfig(**{k: v for k, v in vars(args).items() if k != "command"})
    try:
        summary = build_pretrain_dataset(cfg)
    except Exception as error:
        # Never let Python print the error itself: it can quote a patient's value.
        print(describe_error(error), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        # Python would also print the error that was being handled when Ctrl-C arrived.
        print("error: interrupted", file=sys.stderr)
        sys.exit(130)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
