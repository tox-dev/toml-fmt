"""Keep CLI behavior identical across the TOML formatters."""

from __future__ import annotations

__lazy_modules__ = [
    "collections.abc",
    "copy",
    "difflib",
    "functools",
    "io",
    "pathlib",
    "string",
]

import difflib
import os
import string
import sys
from abc import ABC, abstractmethod
from argparse import (
    Action,
    ArgumentDefaultsHelpFormatter,
    ArgumentParser,
    ArgumentTypeError,
    Namespace,
)
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from functools import partial
from io import TextIOWrapper
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Final,
    Generic,
    NamedTuple,
    Protocol,
    TypeAlias,
    TypeVar,
    cast,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator


class ArgumentGroup(Protocol):  # ruff: ignore[non-empty-init-module]  # preserve the public definition path
    """The argument-group operations formatter plugins use to add their flags."""

    def add_argument(self, *name_or_flags: str, **kwargs: object) -> Action:
        """
        Register one argument and return its parser action.

        :param name_or_flags: the option strings, or the positional name, of the argument.
        :param kwargs: the keyword arguments of :meth:`argparse.ArgumentParser.add_argument`.
        :returns: the parser action that the argument creates.
        """
        ...


#: A value read from TOML: a scalar, an array of values, or a table of them.
TomlValue: TypeAlias = (  # ruff: ignore[non-empty-init-module]  # original public path
    "bool | int | float | str | Sequence[TomlValue] | Mapping[str, TomlValue]"
)


class FmtNamespace(Namespace):  # ruff: ignore[non-empty-init-module]  # original public path
    """
    The options both formatters parse, typed for the attributes the shared CLI reads.

    :ivar inputs: files to format, where ``None`` is standard input.
    :ivar stdout: write to standard output.
    :ivar check: fail instead of writing.
    :ivar no_print_diff: hide diffs in check mode.
    :ivar config: shared configuration file, if given.
    :ivar column_width: maximum line width.
    :ivar indent: spaces per indentation level.
    :ivar table_format: ``short`` or ``long`` tables.
    :ivar sub_table_spacing: newlines between sub-tables.
    :ivar separate_root_table: newlines between root table groups.
    :ivar expand_tables: tables always expanded.
    :ivar collapse_tables: tables always collapsed.
    :ivar skip_wrap_for_keys: key patterns never wrapped.
    """

    inputs: list[Path | None]
    stdout: bool
    check: bool
    no_print_diff: bool
    config: Path | None

    column_width: int
    indent: int
    table_format: str
    sub_table_spacing: str
    separate_root_table: str
    expand_tables: Sequence[str]
    collapse_tables: Sequence[str]
    skip_wrap_for_keys: Sequence[str]


_NAMESPACE_T = TypeVar("_NAMESPACE_T", bound=FmtNamespace)  # ruff: ignore[non-empty-init-module]  # root implementation


class TOMLFormatter(ABC, Generic[_NAMESPACE_T]):  # ruff: ignore[non-empty-init-module]  # original public path
    """
    Supply the tool-specific parts of the shared CLI: the names, the extra flags and the TOML reader.

    :param opt: the options namespace the shared CLI parses into.
    """

    def __init__(self, opt: _NAMESPACE_T) -> None:
        self.opt: _NAMESPACE_T = opt

    @property
    @abstractmethod
    def prog(self) -> str:
        """The distribution name, used to look up the version and to name the program."""
        raise NotImplementedError

    @property
    @abstractmethod
    def filename(self) -> str:
        """The file name a directory argument resolves to, such as ``pyproject.toml``."""
        raise NotImplementedError

    @property
    @abstractmethod
    def override_cli_from_section(self) -> tuple[str, ...]:
        """The table of a TOML file whose settings apply to that file and override the command line."""
        raise NotImplementedError

    @staticmethod
    @abstractmethod
    def add_format_flags(parser: ArgumentGroup) -> None:
        """
        Add the options that the shared settings do not cover.

        :param parser: the argument group the shared settings were added to.
        """
        raise NotImplementedError

    @staticmethod
    @abstractmethod
    def settings_in(text: str, path: Sequence[str]) -> dict[str, TomlValue] | None:
        """
        Return the settings the text writes under path, read with the parser that reads the file itself.

        :param text: the TOML document to read.
        :param path: the table names that lead to the settings.
        :returns: the settings, or ``None`` when the document writes none under that table.
        """
        # A second reader of an older TOML would drop a file's own configuration on a value it cannot
        # read, and format the file as though none had been written.
        raise NotImplementedError

    @staticmethod
    @abstractmethod
    def format(text: str, opt: _NAMESPACE_T) -> str:
        """
        Return the text rewritten with the settings in opt.

        :param text: the TOML document to rewrite.
        :param opt: the options to rewrite the document with.
        :returns: the rewritten document.
        """
        raise NotImplementedError


def run(  # ruff: ignore[non-empty-init-module]  # original public path
    formatter: TOMLFormatter[_NAMESPACE_T], args: Sequence[str] | None = None
) -> int:
    """
    Format each input with its own options and return 1 after a change or rejection.

    :param formatter: the formatter that supplies the tool-specific parts of the CLI.
    :param args: the command line arguments, or ``None`` to read ``sys.argv``.
    :returns: 1 when an input changed or was rejected, otherwise 0.
    """
    # TOML is UTF-8, but before Python 3.15 a redirected stream has the encoding of the locale on Windows
    if isinstance(sys.stdout, TextIOWrapper):
        # a new encoding resets the error handler, and a diff can name a path that only this one can print
        sys.stdout.reconfigure(encoding="utf-8", errors=sys.stdout.errors)
    # A supplied argument list supports embedding; the console script falls back to ``sys.argv``.
    configs = _cli_args(formatter, sys.argv[1:] if args is None else args)
    # collect first: any() over a generator stops at the first changed input and leaves the rest unformatted
    results = [_handle_one(formatter, config) for config in configs]
    return int(any(results))


def _cli_args(  # ruff: ignore[non-empty-init-module]  # root implementation
    formatter: TOMLFormatter[_NAMESPACE_T], args: Sequence[str]
) -> list[_Config[_NAMESPACE_T]]:
    parser, type_conversion, actions = _make_cli(formatter)
    parser.parse_args(namespace=formatter.opt, args=args)
    if (explicit_config := formatter.opt.config) is not None and not explicit_config.is_file():
        parser.error(f"config file does not exist: {explicit_config}")
    if not (formatter.opt.stdout or formatter.opt.check):
        for toml_path in formatter.opt.inputs:
            if toml_path is not None and not os.access(toml_path, os.W_OK):
                parser.error(f"argument inputs: cannot write path {toml_path}")
    # Infer plugin settings from defaults because formatters can add flags outside ``SHARED_SETTINGS``.
    named = {setting.name(): setting.takes for setting in SHARED_SETTINGS}
    constraints = _Constraints(
        conversion=type_conversion,
        # a value read from a file has to be one the command line would have accepted
        allowed={action.dest: action.choices for action in actions if action.choices},
        accepts={
            key: named.get(key) or _written_as(parser.get_default(key)) for key in {action.dest for action in actions}
        },
    )
    return [_config_of(parser, formatter, constraints, toml_path) for toml_path in formatter.opt.inputs]


@dataclass(frozen=True, slots=True, kw_only=True)  # ruff: ignore[non-empty-init-module]  # root implementation
class _Constraints:
    conversion: Mapping[str, Callable[[TomlValue], TomlValue]]
    allowed: Mapping[str, Iterable[TomlValue]]
    accepts: Mapping[str, type]


def _written_as(default: TomlValue) -> type:  # ruff: ignore[non-empty-init-module]  # root implementation
    if isinstance(default, bool):
        return bool
    return list if isinstance(default, list) else str


def _config_of(  # ruff: ignore[non-empty-init-module]  # root implementation
    parser: ArgumentParser,
    formatter: TOMLFormatter[_NAMESPACE_T],
    constraints: _Constraints,
    toml_path: Path | None,
) -> _Config[_NAMESPACE_T]:
    explicit_config = formatter.opt.config
    raw, eol = _read_input(parser, toml_path)
    source = _display_name(toml_path)
    try:
        config = formatter.settings_in(raw, formatter.override_cli_from_section)
    except SyntaxError:
        # the formatter reads the same source next and reports on it in its own words, against
        # the file rather than against one setting
        config = None
    except (TypeError, ValueError) as exc:
        parser.error(f"{source}: {exc}")
    override_opt = deepcopy(formatter.opt)
    if explicit_config is not None:
        shared = _load_shared_config(parser, formatter, explicit_config)
        _apply_config(parser, override_opt, shared, str(explicit_config), constraints)
    else:
        start = (toml_path.parent if toml_path is not None else Path.cwd()).resolve()
        if found := next(
            (
                path
                for path in (directory / f"{formatter.prog}.toml" for directory in (start, *start.parents))
                if path.is_file()
            ),
            None,
        ):
            _apply_config(
                parser,
                override_opt,
                _load_shared_config(parser, formatter, found),
                str(found),
                constraints,
            )
    if config is not None:
        _apply_config(parser, override_opt, config, source, constraints)
    return _Config(
        toml_filename=toml_path,
        toml=raw,
        stdout=formatter.opt.stdout,
        check=formatter.opt.check,
        no_print_diff=formatter.opt.no_print_diff,
        opt=override_opt,
        eol=eol,
    )


def _read_input(  # ruff: ignore[non-empty-init-module]  # root implementation
    parser: ArgumentParser, path: Path | None
) -> tuple[str, str]:
    if path is None:
        if isinstance(sys.stdin, TextIOWrapper):
            sys.stdin.reconfigure(encoding="utf-8")
        try:
            return sys.stdin.read(), "\n"
        except UnicodeDecodeError as exc:
            parser.error(f"{_display_name(path)}: {exc}")
    try:
        with path.open(encoding="utf-8", newline="") as file_handler:
            raw = file_handler.read()
    except UnicodeDecodeError as exc:
        parser.error(f"{path}: {exc}")
    crlf = raw.count("\r\n")
    # a carriage return TOML does not read is left for the formatter to reject, and a mixed file
    # gets the ending it uses most, ties going to LF
    return raw.replace("\r\n", "\n"), "\r\n" if crlf > raw.count("\n") - crlf else "\n"


def _display_name(path: Path | None) -> str:  # ruff: ignore[non-empty-init-module]  # root implementation
    if path is None:
        return "<stdin>"
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def _load_shared_config(  # ruff: ignore[non-empty-init-module]  # root implementation
    parser: ArgumentParser, formatter: TOMLFormatter[_NAMESPACE_T], path: Path
) -> dict[str, TomlValue]:
    try:
        return formatter.settings_in(path.read_text(encoding="utf-8"), ()) or {}
    except (SyntaxError, TypeError, ValueError) as exc:
        parser.error(f"{path}: {exc}")


def _apply_config(  # ruff: ignore[non-empty-init-module]  # root implementation
    parser: ArgumentParser,
    opt: _NAMESPACE_T,
    config: dict[str, TomlValue],
    source: str,
    constraints: _Constraints,
) -> None:
    for key, raw in config.items():
        if key not in constraints.accepts:
            parser.error(f"{source}: {key}: unknown setting")
        wants = constraints.accepts[key]
        # Python treats `True` as an integer; flags reject other integers.
        if not isinstance(raw, wants) or (wants is not bool and isinstance(raw, bool)):
            parser.error(f"{source}: {key}: {raw!r} is not written as {wants.__name__}")
        try:
            value = constraints.conversion[key](raw) if key in constraints.conversion else raw
        except (ArgumentTypeError, TypeError, ValueError) as exc:
            parser.error(f"{source}: {key}: {exc}")
        if key in constraints.allowed and value not in constraints.allowed[key]:
            choices = ", ".join(repr(choice) for choice in constraints.allowed[key])
            parser.error(f"{source}: {key}: invalid choice: {value!r} (choose from {choices})")
        setattr(opt, key, value)


@dataclass(frozen=True, slots=True, kw_only=True)  # ruff: ignore[non-empty-init-module]  # root implementation
class _Config(Generic[_NAMESPACE_T]):
    toml_filename: Path | None
    toml: str
    stdout: bool
    check: bool
    no_print_diff: bool
    opt: _NAMESPACE_T
    eol: str


def _handle_one(  # ruff: ignore[non-empty-init-module]  # root implementation
    formatter: TOMLFormatter[_NAMESPACE_T], config: _Config[_NAMESPACE_T]
) -> bool:
    try:
        formatted = formatter.format(config.toml, config.opt)
    except ValueError as exc:  # the formatter rejected the content, e.g. an invalid project.version
        print(  # ruff: ignore[print]  # the CLI reports rejected input on stderr
            f"{_display_name(config.toml_filename)}: {exc}", file=sys.stderr
        )
        return True
    before = config.toml
    changed = before != formatted
    if config.toml_filename is None or config.stdout:
        print(formatted, end="")  # ruff: ignore[print]  # the CLI writes formatted output to stdout
        return changed

    if changed and not config.check:
        config.toml_filename.write_text(formatted, encoding="utf-8", newline=config.eol)
    if config.no_print_diff:
        return changed
    name = _display_name(config.toml_filename)
    if changed:
        print(  # ruff: ignore[print]  # the CLI shows changes as a diff
            "\n".join(
                _color_diff(
                    difflib.unified_diff(before.splitlines(), formatted.splitlines(), fromfile=name, tofile=name)
                )
            )
        )
    else:
        print(f"no change for {name}")  # ruff: ignore[print]  # the CLI reports unchanged input
    return changed


def _color_diff(diff: Iterable[str]) -> Iterable[str]:  # ruff: ignore[non-empty-init-module]  # root implementation
    if os.environ.get("NO_COLOR"):  # https://no-color.org
        yield from diff
        return
    green: str = "\u001b[32m"
    red: str = "\u001b[31m"
    reset: str = "\u001b[0m"
    for line in diff:
        if line.startswith("+"):
            yield f"{green}{line}{reset}"
        elif line.startswith("-"):
            yield f"{red}{line}{reset}"
        else:
            yield line


def build_cli(  # ruff: ignore[non-empty-init-module]  # original public path
    formatter: TOMLFormatter[_NAMESPACE_T],
) -> tuple[ArgumentParser, Mapping[str, Callable[[TomlValue], TomlValue]]]:
    """
    Return the shared CLI parser, built without reading arguments, and the readers of its settings.

    :param formatter: the formatter that supplies the tool-specific parts of the CLI.
    :returns: the parser, and the reader that converts each setting's TOML value to its command line type.
    """
    # The conversion mapping applies the same readers to settings loaded from TOML.
    parser, type_conversion, _ = _make_cli(formatter)
    return parser, type_conversion


class _Cli(NamedTuple):  # ruff: ignore[non-empty-init-module]  # root implementation
    parser: ArgumentParser
    type_conversion: Mapping[str, Callable[[TomlValue], TomlValue]]
    actions: Sequence[Action]


def _make_cli(  # ruff: ignore[non-empty-init-module]  # root implementation
    formatter: TOMLFormatter[_NAMESPACE_T],
) -> _Cli:
    parser = ArgumentParser(
        formatter_class=ArgumentDefaultsHelpFormatter,
        prog=formatter.prog,
    )
    parser.add_argument(
        "-V",
        "--version",
        action=_VersionAction,
        help=f"print package version of {formatter.prog}",
        nargs=0,
    )

    mode_group = parser.add_argument_group("run mode")
    mode = mode_group.add_mutually_exclusive_group()
    msg = "write formatted TOML to stdout; implied for stdin"
    mode.add_argument("-s", "--stdout", action="store_true", help=msg)
    msg = "fail when an input needs formatting and print its diff"
    mode.add_argument("--check", action="store_true", help=msg)
    mode_group.add_argument(
        "-n",
        "--no-print-diff",
        action="store_true",
        help="suppress diffs in check mode",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help=f"path to a shared {formatter.prog}.toml config file",
        metavar="path",
    )

    # conflict_handler="resolve": released consumers (pyproject-fmt <=2.21.2) re-register
    # these same flags in their add_format_flags, since 1.3.2 didn't define them here.
    # Resolving lets the consumer's identical definition override ours instead of raising
    # ArgumentError, so a fresh resolve of toml-fmt-common doesn't break them
    # (tox-dev/toml-fmt#355).
    format_group = _ArgumentRecorder(
        group=cast("ArgumentGroup", parser.add_argument_group("formatting behavior", conflict_handler="resolve"))
    )
    for setting in SHARED_SETTINGS:
        setting.add_to(format_group)
    formatter.add_format_flags(format_group)
    type_conversion: Mapping[str, Callable[[TomlValue], TomlValue]] = {
        action.dest: cast("Callable[[TomlValue], TomlValue]", action.type)
        for action in format_group.actions
        if action.type and action.dest
    }
    msg = f"{formatter.filename} file(s) to format, use '-' to read from stdin"
    parser.add_argument(
        "inputs",
        nargs="+",
        type=partial(_toml_path_creator, formatter.filename),
        help=msg,
    )
    return _Cli(parser, type_conversion, format_group.actions)


class _VersionAction(Action):  # ruff: ignore[non-empty-init-module]  # root implementation
    def __call__(
        self,
        parser: ArgumentParser,
        namespace: Namespace,
        values: str | Sequence[str] | None,
        option_string: str | None = None,
    ) -> None:
        del namespace, values, option_string
        from importlib.metadata import version  # ruff: ignore[import-outside-top-level]  # only needed for -V

        sys.stdout.write(f"{parser.prog} ({version(parser.prog)})\n")
        parser.exit()


@dataclass(kw_only=True, frozen=True, slots=True)  # ruff: ignore[non-empty-init-module]  # root implementation
class _ArgumentRecorder:
    group: ArgumentGroup
    actions: list[Action] = field(default_factory=list)

    def add_argument(self, *name_or_flags: str, **kwargs: object) -> Action:
        action = self.group.add_argument(*name_or_flags, **kwargs)
        self.actions.append(action)
        return action


def _toml_path_creator(  # ruff: ignore[non-empty-init-module]  # root implementation
    filename: str, argument: str
) -> Path | None:
    if argument == "-":
        return None
    path = Path(argument).absolute()
    if path.is_dir():
        path /= filename
    if not path.exists():
        msg = "path does not exist"
        raise ArgumentTypeError(msg)
    if not path.is_file():
        msg = "path is not a file"
        raise ArgumentTypeError(msg)
    if not os.access(path, os.R_OK):
        msg = "cannot read path"
        raise ArgumentTypeError(msg)
    return path


# A larger count asks the formatter to allocate a string no line can hold.
def _count_argument(value: TomlValue) -> int:  # ruff: ignore[non-empty-init-module]  # root implementation
    # `True` is an integer to Python, and a file that writes one there names no count
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        msg = f"invalid count: {value!r}"
        raise ArgumentTypeError(msg)
    try:
        count = int(value)
    except ValueError as exc:
        msg = f"invalid count: {value!r} due {exc!r}"
        raise ArgumentTypeError(msg) from exc
    if count < 0:
        msg = f"invalid count: {count}, must not be negative"
        raise ArgumentTypeError(msg)
    count_limit: int = 10_000
    if count > count_limit:
        msg = f"invalid count: {count}, must be at most {count_limit}"
        raise ArgumentTypeError(msg)
    return count


def _spacing_argument(value: TomlValue) -> str:  # ruff: ignore[non-empty-init-module]  # root implementation
    if not isinstance(value, str):
        msg = f"invalid spacing: {value!r}"
        raise ArgumentTypeError(msg)
    return value.replace("\\n", "\n")


def list_argument(value: TomlValue) -> list[str]:  # ruff: ignore[non-empty-init-module]  # original public path
    """
    Return the names in a comma list or a TOML array, rejecting any entry that is not a string.

    :param value: the names as written on the command line or in a file.
    :returns: the names.
    :raises ArgumentTypeError: when the value is neither a string nor an array of strings.
    """
    if isinstance(value, str):
        return [name for part in _split_outside_quotes(value) if (name := part.strip())]
    read = [item for item in value if isinstance(item, str)] if isinstance(value, Sequence) else []
    if not isinstance(value, Sequence) or len(read) != len(value):
        msg = f"invalid list: {value!r}, every entry names one thing"
        raise ArgumentTypeError(msg)
    return read


def _split_outside_quotes(  # ruff: ignore[non-empty-init-module]  # root implementation
    value: str,
) -> Iterator[str]:
    # Split on the commas between names, since a name TOML quotes may hold one of its own.
    quote: str | None = None
    escaped = False
    start = 0
    for at, character in enumerate(value):
        if quote is not None:
            # Basic strings use backslashes for escapes; a doubled backslash consumes itself.
            if escaped:
                escaped = False
            elif quote == '"' and character == "\\":
                escaped = True
            elif character == quote:
                quote = None
        elif character in {'"', "'"}:
            quote = character
        elif character == ",":
            yield value[start:at]
            start = at + 1
    yield value[start:]


def name_list_argument(  # ruff: ignore[non-empty-init-module]  # original public path
    value: TomlValue,
) -> list[str]:
    """
    Return the names in a comma list, keeping commas and spaces inside TOML-quoted names.

    :param value: the names as written on the command line or in a file.
    :returns: the names.
    :raises ArgumentTypeError: for malformed quoted names or values other than a string or an array of strings.
    """
    if not isinstance(value, str):
        return list_argument(value)
    return [name for part in _split_outside_quotes(value) if (name := _read_name(part.strip()))]


def _read_name(name: str) -> str:  # ruff: ignore[non-empty-init-module]  # root implementation
    quote = name[:1]
    if quote not in {'"', "'"}:
        if '"' in name or "'" in name:
            msg = f"invalid name: {name!r}, quote the whole name"
            raise ArgumentTypeError(msg)
        return name
    if name == quote or name[-1] != quote:
        msg = f"invalid name: {name!r}, malformed quote"
        raise ArgumentTypeError(msg)
    body = name[1:-1]
    if any((character < " " and character != "\t") or character == "\x7f" for character in body):
        msg = f"invalid name: {name!r}, unescaped control character"
        raise ArgumentTypeError(msg)
    if quote == "'":
        if "'" in body:
            msg = f"invalid name: {name!r}, unescaped quote"
            raise ArgumentTypeError(msg)
        return body
    read: list[str] = []
    at = 0
    while at < len(body):
        character = body[at]
        if character == '"':
            msg = f"invalid name: {name!r}, unescaped quote"
            raise ArgumentTypeError(msg)
        if character != "\\":
            read.append(character)
            at += 1
            continue
        decoded, at = _read_escape(body, at, name)
        read.append(decoded)
    return "".join(read)


def _read_escape(  # ruff: ignore[non-empty-init-module]  # root implementation
    body: str, at: int, name: str
) -> tuple[str, int]:
    if at + 1 >= len(body):
        msg = f"invalid name: {name!r}, unterminated escape"
        raise ArgumentTypeError(msg)
    escape = body[at + 1]
    escapes: Mapping[str, str] = {
        "b": "\b",
        "e": "\x1b",
        "t": "\t",
        "n": "\n",
        "f": "\f",
        "r": "\r",
        '"': '"',
        "\\": "\\",
    }
    if escape in escapes:
        return escapes[escape], at + 2
    hex_widths: Mapping[str, int] = {"x": 2, "u": 4, "U": 8}
    if escape not in hex_widths:
        msg = f"invalid name: {name!r}, unknown escape"
        raise ArgumentTypeError(msg)
    width = hex_widths[escape]
    digits = body[at + 2 : at + 2 + width]
    if len(digits) != width or any(ch not in string.hexdigits for ch in digits):
        msg = f"invalid name: {name!r}, expected {width} hex digits after '\\{escape}'"
        raise ArgumentTypeError(msg)
    code = int(digits, 16)
    surrogate_start, surrogate_end = 0xD800, 0xDFFF
    if surrogate_start <= code <= surrogate_end or code > sys.maxunicode:
        msg = f"invalid name: {name!r}, invalid Unicode scalar value '\\{escape}{digits}'"
        raise ArgumentTypeError(msg)
    return chr(code), at + 2 + width


@dataclass(frozen=True, slots=True, kw_only=True)  # ruff: ignore[non-empty-init-module]  # root implementation
class Setting:
    """
    One formatting setting, named once for the command line and for the file that may hold it.

    :param flag: the command line flag, such as ``--column-width``.
    :param help: the help text shown for the flag.
    :param takes: the Python type the setting holds.
    :param default: the value used when no source sets the setting.
    :param convert: the reader that turns a TOML value into the setting's type, if any.
    :param choices: the values the setting accepts, if it is restricted.
    :param metavar: the placeholder shown for the value in the help text, if any.
    """

    flag: str
    help: str
    takes: type
    default: TomlValue
    convert: Callable[[TomlValue], TomlValue] | None = None
    choices: tuple[str, ...] | None = None
    metavar: str | None = None

    def name(self) -> str:
        """
        Return the argparse destination of the flag, which is also the TOML key.

        :returns: the flag without its leading dashes, with dashes replaced by underscores.
        """
        return self.flag.removeprefix("--").replace("-", "_")

    def add_to(self, parser: ArgumentGroup) -> None:
        """
        Register the flag on the parser with its default, its help and its conversion for TOML values.

        :param parser: the argument group to add the flag to.
        """
        action = parser.add_argument(self.flag, default=self.default, help=self.help)
        if self.convert is not None:
            action.type = self.convert
        if self.choices is not None:
            action.choices = list(self.choices)
        if self.metavar is not None:
            action.metavar = self.metavar


#: One declaration keeps CLI and file settings under the same constraints.
SHARED_SETTINGS: Final[tuple[Setting, ...]] = (  # ruff: ignore[non-empty-init-module]  # original public path
    Setting(
        flag="--column-width",
        help="max column width in the TOML file",
        takes=int,
        default=120,
        convert=_count_argument,
        metavar="count",
    ),
    Setting(
        flag="--indent",
        help="number of spaces to use for indentation",
        takes=int,
        default=2,
        convert=_count_argument,
        metavar="count",
    ),
    Setting(
        flag="--table-format",
        help="table format: 'short' collapses sub-tables, 'long' expands to [table.subtable]",
        takes=str,
        default="short",
        choices=("short", "long"),
    ),
    Setting(
        flag="--sub-table-spacing",
        help=r"extra newlines between sub-tables in the same group (e.g. '\n' for one blank line, empty for compact)",
        takes=str,
        default="",
        convert=_spacing_argument,
    ),
    Setting(
        flag="--separate-root-table",
        help=r"extra newlines between root table groups (e.g. '\n' for one blank line, '\n\n' for two)",
        takes=str,
        default="\n",
        convert=_spacing_argument,
    ),
    Setting(
        flag="--expand-tables",
        help="comma-separated list of tables to force expand",
        takes=list,
        default=[],
        convert=list_argument,
    ),
    Setting(
        flag="--collapse-tables",
        help="comma-separated list of tables to force collapse",
        takes=list,
        default=[],
        convert=list_argument,
    ),
    Setting(
        flag="--skip-wrap-for-keys",
        help="comma-separated list of key patterns to skip string wrapping (supports wildcards like '*.parse')",
        takes=list,
        default=[],
        convert=list_argument,
    ),
)


#: Alias for releases through 1.3.2, which import the old name; removing it breaks their next
#: dependency resolve (tox-dev/toml-fmt#355).
_build_cli: Final[  # ruff: ignore[non-empty-init-module]  # original public path
    Callable[[TOMLFormatter[FmtNamespace]], tuple[ArgumentParser, Mapping[str, Callable[[TomlValue], TomlValue]]]]
] = build_cli

__all__ = [
    "SHARED_SETTINGS",
    "ArgumentGroup",
    "FmtNamespace",
    "Setting",
    "TOMLFormatter",
    "TomlValue",
    "_build_cli",
    "build_cli",
    "list_argument",
    "name_list_argument",
    "run",
]
