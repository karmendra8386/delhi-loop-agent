"""CLI entry point. Subcommands are added stage by stage during the build."""

from __future__ import annotations

import sys

from .state_machine import Stage


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "stages":
        print(" → ".join(s.value for s in Stage if s not in (Stage.DONE, Stage.HALTED)))
        return 0
    print("delhi-loop-agent — see README.md. Try: delhi-loop-agent stages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
