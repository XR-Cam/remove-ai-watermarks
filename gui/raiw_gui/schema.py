"""Read the command-line interface's own option definitions.

The GUI never hard-codes the full option list. It asks the installed
``remove-ai-watermarks`` package to describe its click commands as JSON, so the
"All options" panel always matches the CLI the user actually has. A snapshot
taken from the CLI ships in ``data/cli_schema.json`` and is used until the live
description arrives, or when the live one cannot be read.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

# Executed by the CLI's own interpreter (fed on stdin), never inside the GUI process.
DUMP_SCRIPT = r"""
import json, sys
import click
from remove_ai_watermarks import cli

try:
    from importlib.metadata import version
    _version = version("remove-ai-watermarks")
except Exception:
    _version = "unknown"


def _type(p):
    t = p.type
    if isinstance(t, click.Choice):
        return {"kind": "choice", "choices": [str(c) for c in t.choices]}
    if isinstance(t, click.IntRange):
        return {"kind": "int", "min": t.min, "max": t.max}
    if isinstance(t, click.FloatRange):
        return {"kind": "float", "min": t.min, "max": t.max}
    if isinstance(t, click.types.IntParamType):
        return {"kind": "int"}
    if isinstance(t, click.types.FloatParamType):
        return {"kind": "float"}
    if isinstance(t, click.Path):
        return {"kind": "path", "dir": bool(t.dir_okay and not t.file_okay)}
    if isinstance(t, click.types.BoolParamType):
        return {"kind": "bool"}
    return {"kind": "str"}


def _default(p):
    d = p.default
    if callable(d) or type(d).__name__ == "Sentinel" or "UNSET" in repr(d):
        return None
    try:
        json.dumps(d)
    except TypeError:
        return str(d)
    return d


def _walk(cmd, path):
    if isinstance(cmd, click.Group):
        out = []
        for name, sub in cmd.commands.items():
            out += _walk(sub, path + [name])
        return out
    params = []
    for p in cmd.params:
        params.append({
            "name": p.name,
            "param": p.param_type_name,
            "opts": list(p.opts),
            "secondary": list(getattr(p, "secondary_opts", []) or []),
            "flag": bool(getattr(p, "is_flag", False)),
            "multiple": bool(p.multiple),
            "required": bool(p.required),
            "help": getattr(p, "help", None),
            "hidden": bool(getattr(p, "hidden", False)),
            "default": _default(p),
            **_type(p),
        })
    return [{"path": path, "help": (cmd.help or "").strip(), "short": cmd.get_short_help_str(200), "params": params}]


json.dump({"version": _version, "commands": _walk(cli.main, [])}, sys.stdout)
"""


@dataclass(frozen=True)
class Param:
    """One click parameter of a command."""

    name: str
    param: str  # "option" or "argument"
    opts: tuple[str, ...]
    secondary: tuple[str, ...]
    flag: bool
    multiple: bool
    required: bool
    help: str | None
    hidden: bool
    default: Any
    kind: str
    choices: tuple[str, ...] = ()
    min: float | None = None
    max: float | None = None
    is_dir: bool = False

    @property
    def is_option(self) -> bool:
        return self.param == "option"

    @property
    def long_opt(self) -> str:
        """The most descriptive spelling, e.g. ``--output`` rather than ``-o``."""
        longs = [o for o in self.opts if o.startswith("--")]
        return longs[0] if longs else self.opts[0]

    @property
    def label(self) -> str:
        text = self.long_opt.lstrip("-").replace("-", " ")
        return text[:1].upper() + text[1:]

    @property
    def is_toggle(self) -> bool:
        """A ``--x/--no-x`` pair (tri-state when its default is None)."""
        return self.flag and bool(self.secondary)


@dataclass(frozen=True)
class Command:
    path: tuple[str, ...]
    help: str
    short: str
    params: tuple[Param, ...] = field(default_factory=tuple)

    @property
    def options(self) -> tuple[Param, ...]:
        return tuple(p for p in self.params if p.is_option and not p.hidden)

    def param(self, name: str) -> Param | None:
        for p in self.params:
            if p.name == name:
                return p
        return None

    def has(self, opt: str) -> bool:
        return any(opt in p.opts or opt in p.secondary for p in self.params)

    def choices(self, name: str) -> tuple[str, ...]:
        p = self.param(name)
        return p.choices if p else ()


@dataclass(frozen=True)
class CliSchema:
    version: str
    commands: dict[tuple[str, ...], Command]
    live: bool  # True when read from the installed CLI, False for the bundled snapshot

    def get(self, *path: str) -> Command | None:
        return self.commands.get(tuple(path))


def parse_schema(raw: dict[str, Any], *, live: bool) -> CliSchema:
    commands: dict[tuple[str, ...], Command] = {}
    for c in raw.get("commands", []):
        params = tuple(
            Param(
                name=p["name"],
                param=p["param"],
                opts=tuple(p["opts"]),
                secondary=tuple(p.get("secondary") or ()),
                flag=bool(p.get("flag")),
                multiple=bool(p.get("multiple")),
                required=bool(p.get("required")),
                help=p.get("help"),
                hidden=bool(p.get("hidden")),
                default=p.get("default"),
                kind=p.get("kind", "str"),
                choices=tuple(p.get("choices") or ()),
                min=p.get("min"),
                max=p.get("max"),
                is_dir=bool(p.get("dir")),
            )
            for p in c["params"]
        )
        path = tuple(c["path"])
        commands[path] = Command(path=path, help=c.get("help", ""), short=c.get("short", ""), params=params)
    return CliSchema(version=str(raw.get("version", "unknown")), commands=commands, live=live)


def bundled_schema() -> CliSchema:
    text = resources.files("raiw_gui").joinpath("data/cli_schema.json").read_text(encoding="utf-8")
    return parse_schema(json.loads(text), live=False)


def _write_snapshot(target: str) -> None:
    """Regenerate ``data/cli_schema.json``. Run with the CLI's interpreter (see README)."""
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        exec(DUMP_SCRIPT, {"__name__": "__raiw_dump__"})  # noqa: S102 - our own constant
    data = json.loads(buffer.getvalue())
    with open(target, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    import sys

    _write_snapshot(sys.argv[1] if len(sys.argv) > 1 else "gui/raiw_gui/data/cli_schema.json")
