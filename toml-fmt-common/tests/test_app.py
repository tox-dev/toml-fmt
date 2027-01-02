from __future__ import annotations

import os
import tomllib
from argparse import ArgumentTypeError
from importlib.metadata import version
from io import BytesIO, StringIO, TextIOWrapper
from typing import TYPE_CHECKING, ClassVar, Final

import pytest

import toml_fmt_common
from toml_fmt_common import (
    ArgumentGroup,
    FmtNamespace,
    TOMLFormatter,
    TomlValue,
    build_cli,
    list_argument,
    name_list_argument,
    run,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path

    from pytest_mock import MockerFixture


class DumpNamespace(FmtNamespace):
    extra: str
    tuple_magic: tuple[str, ...]
    loud: bool


class Dumb(TOMLFormatter[DumpNamespace]):
    last_format_opt: ClassVar[DumpNamespace | None] = None

    def __init__(self) -> None:
        super().__init__(DumpNamespace())
        Dumb.last_format_opt = None

    @property
    def prog(self) -> str:
        return "toml-fmt-common"

    @property
    def filename(self) -> str:
        return "dumb.toml"

    @property
    def override_cli_from_section(self) -> tuple[str, ...]:
        return "start", "sub"

    @staticmethod
    def add_format_flags(parser: ArgumentGroup) -> None:
        parser.add_argument("extra", help="extra value")
        parser.add_argument("-t", "--tuple-magic", default=(), type=lambda text: tuple(text.split(".")))
        parser.add_argument("--loud", action="store_true", help="enable verbose output")

    @staticmethod
    def settings_in(text: str, path: Sequence[str]) -> dict[str, TomlValue] | None:
        try:
            held: TomlValue = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise SyntaxError(str(exc)) from exc
        for part in path:
            if not isinstance(held, dict) or part not in held:
                return None
            held = held[part]
        if not isinstance(held, dict):
            return None
        for name, value in held.items():
            if not isinstance(value, str | int | bool | list):
                # the loader reads a malformed setting as a value error, whatever went wrong in it
                msg = f"{name}: {value} is not a setting"
                raise TypeError(msg)
        return held

    @staticmethod
    def format(text: str, opt: DumpNamespace) -> str:
        Dumb.last_format_opt = opt
        if os.environ.get("NO_FMT"):
            return text
        return "\n".join([
            text,
            f"extras = {opt.extra!r}",
            *([f"magic = {','.join(opt.tuple_magic)!r}"] if opt.tuple_magic else []),
        ])


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("ArgumentGroup", id="argument-group"),
        pytest.param("FmtNamespace", id="namespace"),
        pytest.param("Setting", id="setting"),
        pytest.param("TOMLFormatter", id="formatter"),
        pytest.param("build_cli", id="build-cli"),
        pytest.param("list_argument", id="list-argument"),
        pytest.param("name_list_argument", id="name-list-argument"),
        pytest.param("run", id="run"),
    ],
)
def test_public_api_is_defined_in_the_package(name: str) -> None:
    assert getattr(toml_fmt_common, name).__module__ == "toml_fmt_common"


def test_dumb_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        run(Dumb(), ["--help"])

    assert exc.value.code == 0

    out, err = capsys.readouterr()
    assert not err
    assert "extra value" in out


def test_dumb_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        run(Dumb(), ["-V"])

    assert exc.value.code == 0
    assert capsys.readouterr() == (f"toml-fmt-common ({version('toml-fmt-common')})\n", "")


def test_build_cli_returns_a_parser_without_reading_arguments() -> None:
    parser, _ = build_cli(Dumb())

    assert parser.parse_args(["E", "-"]).extra == "E"


_GREEN: Final[str] = "\x1b[32m"
_RED: Final[str] = "\x1b[31m"
_RESET: Final[str] = "\x1b[0m"


@pytest.mark.parametrize(
    ("start", "added", "hunk"),
    [
        pytest.param("[start.sub]\nextra = 'B'", ["extras = 'B'"], "@@ -1,2 +1,3 @@", id="override-reaches-the-key"),
        pytest.param(
            "[start.sub]\ntuple_magic = '1.2.3'",
            ["extras = 'E'", "magic = '1,2,3'"],
            "@@ -1,2 +1,4 @@",
            id="a-setting-of-its-own-type",
        ),
        pytest.param("[start]\nsub = 'B'", ["extras = 'E'"], "@@ -1,2 +1,3 @@", id="the-table-holds-a-value"),
        pytest.param("start = 'B'", ["extras = 'E'"], "@@ -1 +1,2 @@", id="the-root-holds-a-value"),
    ],
)
def test_a_formatted_file_is_written_back_and_the_change_printed(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    start: str,
    added: list[str],
    hunk: str,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    dumb = tmp_path / "dumb.toml"
    dumb.write_text(start)

    exit_code = run(Dumb(), ["E", str(dumb)])

    assert exit_code == 1
    assert dumb.read_text() == "\n".join([start, *added])
    out, err = capsys.readouterr()
    assert not err
    assert out.splitlines() == [
        f"{_RED}--- {dumb}",
        f"{_RESET}",
        f"{_GREEN}+++ {dumb}",
        f"{_RESET}",
        hunk,
        "",
        *(f" {line}" for line in start.splitlines()),
        *(f"{_GREEN}+{line}{_RESET}" for line in added),
    ]


@pytest.mark.parametrize(
    ("no_color", "colors"),
    [
        pytest.param("", (_RED, _GREEN, _RESET), id="empty-enables-color"),
        pytest.param("1", ("", "", ""), id="one-disables-color"),
        pytest.param("0", ("", "", ""), id="zero-disables-color"),
        pytest.param("false", ("", "", ""), id="false-disables-color"),
    ],
)
def test_no_color_controls_diff_color(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_color: str,
    colors: tuple[str, str, str],
) -> None:
    monkeypatch.setenv("NO_COLOR", no_color)  # https://no-color.org
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("[start.sub]\nextra = 'B'")

    assert run(Dumb(), ["E", str(dumb), "--check"]) == 1

    red, green, reset = colors
    out, err = capsys.readouterr()
    assert not err
    assert dumb.read_text() == "[start.sub]\nextra = 'B'"
    assert out.splitlines() == [
        f"{red}--- {dumb}",
        reset,
        f"{green}+++ {dumb}",
        reset,
        "@@ -1,2 +1,3 @@",
        "",
        " [start.sub]",
        " extra = 'B'",
        f"{green}+extras = 'B'{reset}",
    ]


def test_dumb_format_no_print_diff(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("[start.sub]\nextra = 'B'")

    exit_code = run(Dumb(), ["E", str(dumb), "--no-print-diff"])
    assert exit_code == 1

    assert dumb.read_text() == "[start.sub]\nextra = 'B'\nextras = 'B'"

    out, err = capsys.readouterr()
    assert not err
    assert out.splitlines() == []


def test_dumb_format_already_good(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NO_FMT", "1")
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("[start.sub]\nextra = 'B'")

    exit_code = run(Dumb(), ["E", str(dumb)])
    assert exit_code == 0

    assert dumb.read_text() == "[start.sub]\nextra = 'B'"

    out, err = capsys.readouterr()
    assert not err
    assert out.splitlines() == [f"no change for {dumb}"]


def test_dumb_format_via_folder(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.chdir(tmp_path)
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")

    exit_code = run(Dumb(), ["E", "."])
    assert exit_code == 1

    assert dumb.read_text() == "\nextras = 'E'"

    out, err = capsys.readouterr()
    assert not err
    assert out.splitlines() == [
        f"{_RED}--- dumb.toml",
        f"{_RESET}",
        f"{_GREEN}+++ dumb.toml",
        f"{_RESET}",
        "@@ -0,0 +1,2 @@",
        "",
        f"{_GREEN}+{_RESET}",
        f"{_GREEN}+extras = 'E'{_RESET}",
    ]


def test_every_input_is_formatted_after_an_earlier_one_changes(tmp_path: Path) -> None:
    first, second = tmp_path / "a" / "dumb.toml", tmp_path / "b" / "dumb.toml"
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("ok = 1")

    assert run(Dumb(), ["E", str(first), str(second), "--no-print-diff"]) == 1

    assert [first.read_text(), second.read_text()] == ["ok = 1\nextras = 'E'"] * 2


def test_every_input_is_formatted_after_an_earlier_one_is_rejected(tmp_path: Path, mocker: MockerFixture) -> None:
    first, second = tmp_path / "a" / "dumb.toml", tmp_path / "b" / "dumb.toml"
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("ok = 1")
    mocker.patch.object(Dumb, "format", autospec=True, side_effect=[ValueError("bad version"), "ok = 2"])

    assert run(Dumb(), ["E", str(first), str(second), "--no-print-diff"]) == 1

    assert [first.read_text(), second.read_text()] == ["ok = 1", "ok = 2"]


def test_dumb_stdin(capsys: pytest.CaptureFixture[str], mocker: MockerFixture) -> None:
    mocker.patch("sys.stdin", StringIO("ok = 1"))

    exit_code = run(Dumb(), ["E", "-"])
    assert exit_code == 1

    out, err = capsys.readouterr()
    assert not err
    assert out.splitlines() == ["ok = 1", "extras = 'E'"]


def test_stdin_and_stdout_are_utf_8_whatever_the_locale(mocker: MockerFixture) -> None:
    written = BytesIO()
    mocker.patch("sys.stdin", TextIOWrapper(BytesIO('ok = "Şule 🚀"'.encode()), encoding="cp1254"))
    mocker.patch("sys.stdout", TextIOWrapper(written, encoding="cp1254", newline="", write_through=True))

    run(Dumb(), ["E", "-"])

    assert written.getvalue().decode() == "ok = \"Şule 🚀\"\nextras = 'E'"


def test_a_replaced_stdout_receives_the_output(mocker: MockerFixture) -> None:
    mocker.patch("sys.stdin", StringIO("ok = 1"))
    stdout = mocker.patch("sys.stdout", StringIO())

    run(Dumb(), ["E", "-"])

    assert stdout.getvalue() == "ok = 1\nextras = 'E'"


def test_stdout_keeps_its_error_handler(mocker: MockerFixture) -> None:
    stdout = TextIOWrapper(BytesIO(), encoding="cp1254", errors="surrogateescape")
    mocker.patch("sys.stdin", StringIO("ok = 1"))
    mocker.patch("sys.stdout", stdout)

    run(Dumb(), ["E", "-"])

    assert stdout.errors == "surrogateescape"


def test_stdin_that_is_not_utf_8_is_rejected(capsys: pytest.CaptureFixture[str], mocker: MockerFixture) -> None:
    mocker.patch("sys.stdin", TextIOWrapper(BytesIO('ok = "Ş"'.encode("cp1254")), encoding="cp1254"))

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", "-"])

    assert "error: <stdin>: 'utf-8' codec can't decode byte 0xde" in capsys.readouterr().err


def test_a_path_is_formatted_after_the_caller_read_from_stdin(mocker: MockerFixture, tmp_path: Path) -> None:
    stdin = TextIOWrapper(BytesIO(b"first\nsecond\n"), encoding="utf-8")
    stdin.readline()
    mocker.patch("sys.stdin", stdin)
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("ok = 1", encoding="utf-8")

    run(Dumb(), ["E", str(dumb)])

    assert dumb.read_text(encoding="utf-8") == "ok = 1\nextras = 'E'"


def _leave_missing(_path: Path) -> None: ...


def _write_unreadable(path: Path) -> None:
    path.write_text("", encoding="utf-8")
    path.chmod(0o000)


def _write_read_only(path: Path) -> None:
    path.write_text("", encoding="utf-8")
    path.chmod(0o400)


@pytest.fixture
def target(tmp_path: Path) -> Iterator[Path]:
    # A path the run is pointed at, restored to a mode the fixture can clean up.
    path = tmp_path / "dumb.toml"
    yield path
    if path.exists():
        path.chmod(0o600)


@pytest.mark.parametrize(
    ("prepare", "message"),
    [
        pytest.param(_leave_missing, "argument inputs: path does not exist\n", id="missing"),
        pytest.param(os.mkfifo, "argument inputs: path is not a file\n", id="not-a-file"),
        pytest.param(_write_unreadable, "argument inputs: cannot read path\n", id="unreadable"),
        pytest.param(_write_read_only, "cannot write path", id="read-only"),
    ],
)
def test_a_path_the_run_cannot_use_is_named_in_the_error(
    capsys: pytest.CaptureFixture[str],
    target: Path,
    prepare: Callable[[Path], None],
    message: str,
) -> None:
    prepare(target)

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", str(target)])

    out, err = capsys.readouterr()
    assert message in err
    assert not out


@pytest.mark.parametrize("mode", [pytest.param("--check", id="check"), pytest.param("--stdout", id="stdout")])
def test_a_read_only_path_is_fine_for_a_run_that_writes_nothing(
    capsys: pytest.CaptureFixture[str], target: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("NO_FMT", "1")
    _write_read_only(target)

    exit_code = run(Dumb(), ["E", mode, str(target)])

    assert exit_code == 0
    _out, err = capsys.readouterr()
    assert not err


def test_writes_lf_line_endings(tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")

    run(Dumb(), ["E", str(dumb)])

    raw = dumb.read_bytes()
    assert b"\r\n" not in raw
    assert b"\n" in raw


def test_config_flag_explicit(tmp_path: Path) -> None:
    config_file = tmp_path / "toml-fmt-common.toml"
    config_file.write_text("extra = 'FROM_CONFIG'")
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")

    exit_code = run(Dumb(), ["E", str(dumb), "--config", str(config_file)])
    assert exit_code == 1
    assert dumb.read_text() == "\nextras = 'FROM_CONFIG'"


def test_config_flag_nonexistent(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", str(dumb), "--config", str(tmp_path / "missing.toml")])

    out, err = capsys.readouterr()
    assert "config file does not exist" in err
    assert not out


def test_config_auto_discovery(tmp_path: Path) -> None:
    (tmp_path / "toml-fmt-common.toml").write_text("extra = 'DISCOVERED'")
    sub = tmp_path / "sub"
    sub.mkdir()
    dumb = sub / "dumb.toml"
    dumb.write_text("")

    exit_code = run(Dumb(), ["E", str(dumb)])
    assert exit_code == 1
    assert dumb.read_text() == "\nextras = 'DISCOVERED'"


def test_config_auto_discovery_not_found(tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")

    exit_code = run(Dumb(), ["E", str(dumb)])
    assert exit_code == 1
    assert dumb.read_text() == "\nextras = 'E'"


def test_config_per_file_overrides_shared(tmp_path: Path) -> None:
    (tmp_path / "toml-fmt-common.toml").write_text("extra = 'SHARED'")
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("[start.sub]\nextra = 'IN_FILE'")

    exit_code = run(Dumb(), ["E", str(dumb)])
    assert exit_code == 1
    assert dumb.read_text() == "[start.sub]\nextra = 'IN_FILE'\nextras = 'IN_FILE'"


def test_config_stdin_uses_cwd(mocker: MockerFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "toml-fmt-common.toml").write_text("extra = 'CWD_CONFIG'")
    mocker.patch("sys.stdin", StringIO("ok = 1"))

    exit_code = run(Dumb(), ["E", "-"])
    assert exit_code == 1


def test_config_shared_custom_type(tmp_path: Path) -> None:
    config_file = tmp_path / "toml-fmt-common.toml"
    config_file.write_text("tuple_magic = '1.2.3'")
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")

    exit_code = run(Dumb(), ["E", str(dumb), "--config", str(config_file)])
    assert exit_code == 1
    assert dumb.read_text() == "\nextras = 'E'\nmagic = '1,2,3'"


def test_shared_args_in_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        run(Dumb(), ["--help"])
    out = capsys.readouterr().out
    for arg in (
        "--table-format",
        "--sub-table-spacing",
        "--separate-root-table",
        "--expand-tables",
        "--collapse-tables",
        "--skip-wrap-for-keys",
    ):
        assert arg in out


@pytest.fixture
def formatting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Dumb, Path]:
    monkeypatch.setenv("NO_FMT", "1")
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")
    return Dumb(), dumb


def test_shared_args_defaults(formatting: tuple[Dumb, Path]) -> None:
    fmt, dumb = formatting
    run(fmt, ["E", str(dumb)])

    expected: dict[str, TomlValue] = {
        "table_format": "short",
        "sub_table_spacing": "",
        "separate_root_table": "\n",
        "expand_tables": [],
        "collapse_tables": [],
        "skip_wrap_for_keys": [],
    }
    assert {key: getattr(fmt.opt, key) for key in expected} == expected


def test_shared_args_cli_override(formatting: tuple[Dumb, Path]) -> None:
    fmt, dumb = formatting
    run(
        fmt,
        [
            "E",
            str(dumb),
            "--table-format",
            "long",
            "--sub-table-spacing",
            r"\n",
            "--separate-root-table",
            r"\n\n",
            "--expand-tables",
            "a,b",
            "--collapse-tables",
            "c",
            "--skip-wrap-for-keys",
            "*.parse",
        ],
    )
    expected: dict[str, TomlValue] = {
        "table_format": "long",
        "sub_table_spacing": "\n",
        "separate_root_table": "\n\n",
        "expand_tables": ["a", "b"],
        "collapse_tables": ["c"],
        "skip_wrap_for_keys": ["*.parse"],
    }
    assert {key: getattr(fmt.opt, key) for key in expected} == expected


def test_shared_args_config_file(formatting: tuple[Dumb, Path], tmp_path: Path) -> None:
    fmt, dumb = formatting
    config = tmp_path / "toml-fmt-common.toml"
    config.write_text('table_format = "long"\nsub_table_spacing = "\\n"\nexpand_tables = ["x", "y"]')

    run(fmt, ["E", str(dumb), "--config", str(config)])

    assert fmt.last_format_opt is not None
    expected: dict[str, TomlValue] = {
        "table_format": "long",
        "sub_table_spacing": "\n",
        "expand_tables": ["x", "y"],
    }
    assert {key: getattr(fmt.last_format_opt, key) for key in expected} == expected


def test_build_cli_underscore_alias_preserved() -> None:
    # Releases through 1.3.2 import the old name (tox-dev/toml-fmt#355).
    assert toml_fmt_common.__dict__["_build_cli"] is build_cli


def test_legacy_consumer_reregistering_flags_does_not_crash(tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("")
    # Must not raise argparse.ArgumentError on the duplicate --table-format/--expand-tables.
    assert run(LegacyDumb(), ["E", str(dumb), "--table-format", "long"]) == 1


class LegacyDumb(Dumb):
    # Mirrors pyproject-fmt <=2.21.2, which re-registers the shared format flags that
    # build_cli now also defines (tox-dev/toml-fmt#355).
    @staticmethod
    def add_format_flags(parser: ArgumentGroup) -> None:
        Dumb.add_format_flags(parser)
        parser.add_argument("--table-format", choices=["short", "long"], default="short")
        parser.add_argument("--expand-tables", default=[])


def test_format_rejection_reported(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dumb.toml").write_text("ok = 1")
    mocker.patch.object(Dumb, "format", autospec=True, side_effect=ValueError("bad version"))

    assert run(Dumb(), ["E", "dumb.toml"]) == 1

    out, err = capsys.readouterr()
    assert not out
    assert err == "dumb.toml: bad version\n"


def test_format_rejection_reported_for_stdin(
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    mocker.patch("sys.stdin", StringIO("ok = 1"))
    mocker.patch.object(Dumb, "format", autospec=True, side_effect=ValueError("bad version"))

    assert run(Dumb(), ["E", "-"]) == 1

    out, err = capsys.readouterr()
    assert not out
    assert err == "<stdin>: bad version\n"


@pytest.mark.parametrize("eol", [pytest.param("\r\n", id="crlf"), pytest.param("\n", id="lf")])
def test_dumb_format_keeps_line_ending(tmp_path: Path, eol: str) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_bytes(f"[start.sub]{eol}extra = 'B'".encode())

    assert run(Dumb(), ["E", str(dumb), "--no-print-diff"]) == 1

    assert dumb.read_bytes() == f"[start.sub]{eol}extra = 'B'{eol}extras = 'B'".encode()


def test_dumb_format_mixed_line_endings_take_the_majority(tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_bytes(b"other = 1\r\nmore = 2\r\nkeep = 3\n[start.sub]\r\nextra = 'B'")

    assert run(Dumb(), ["E", str(dumb), "--no-print-diff"]) == 1

    assert dumb.read_bytes() == b"other = 1\r\nmore = 2\r\nkeep = 3\r\n[start.sub]\r\nextra = 'B'\r\nextras = 'B'"


def test_dumb_format_crlf_alone_is_not_a_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_FMT", "1")
    dumb = tmp_path / "dumb.toml"
    dumb.write_bytes(b"[start.sub]\r\nextra = 'B'")

    assert run(Dumb(), ["E", str(dumb), "--no-print-diff"]) == 0

    assert dumb.read_bytes() == b"[start.sub]\r\nextra = 'B'"


@pytest.mark.parametrize(
    "written",
    [
        pytest.param("-1", id="negative"),
        pytest.param("two", id="not-a-number"),
        # `True` is an integer to Python, and a file that writes one there names no count
        pytest.param(True, id="boolean"),
    ],
)
def test_a_count_the_formatter_cannot_hold(written: str | int) -> None:
    with pytest.raises(ArgumentTypeError):
        build_cli(Dumb())[1]["indent"](written)


def test_a_count_reads_what_it_is_given() -> None:
    assert build_cli(Dumb())[1]["indent"]("4") == 4


@pytest.mark.parametrize(
    "written",
    [
        # no reader accepts this, so the formatter is the one that says so
        pytest.param("key =\n", id="not-a-document"),
        # TOML 1.1, which the formatter reads and this reader may not
        pytest.param("value = 12:30\n", id="a-time-without-seconds"),
    ],
)
def test_a_target_the_settings_reader_cannot_read(tmp_path: Path, written: str) -> None:
    # The formatter is the one that reports on a file this reader cannot get the settings out of.
    dumb = tmp_path / "dumb.toml"
    dumb.write_text(written)

    assert run(Dumb(), ["E", str(dumb)]) == 1
    assert dumb.read_text() == f"{written}\nextras = 'E'"


def test_a_setting_written_in_a_form_no_setting_takes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dumb = tmp_path / "dumb.toml"
    start = "[start.sub]\nextra = 1979-05-27\n"
    dumb.write_text(start)

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", str(dumb)])

    assert "extra: 1979-05-27 is not a setting" in capsys.readouterr().err
    assert dumb.read_text() == start


def test_a_flag_the_file_turns_on_is_read(tmp_path: Path) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("[start.sub]\nextra = 'B'\nloud = true\n")

    assert run(Dumb(), ["E", str(dumb), "--no-print-diff"]) == 1


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        pytest.param('loud = "yes"', "is not written as bool", id="a-flag-written-as-text"),
        pytest.param("indent = true", "is not written as int", id="a-count-written-as-a-flag"),
        pytest.param("louder = true", "unknown setting", id="a-setting-of-no-name"),
        pytest.param("check = true", "unknown setting", id="a-run-mode-key"),
    ],
)
def test_a_setting_read_against_the_type_its_flag_takes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    setting: str,
    message: str,
) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text(f"[start.sub]\nextra = 'B'\n{setting}\n")

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", str(dumb)])
    assert message in capsys.readouterr().err


def test_a_count_wider_than_any_line() -> None:
    with pytest.raises(ArgumentTypeError, match="must be at most"):
        build_cli(Dumb())[1]["indent"](10_001)


def test_a_spacing_reads_the_newline_it_writes() -> None:
    assert build_cli(Dumb())[1]["sub_table_spacing"](r"\n") == "\n"


def test_a_spacing_written_as_a_number_is_no_spacing() -> None:
    with pytest.raises(ArgumentTypeError, match="invalid spacing"):
        build_cli(Dumb())[1]["sub_table_spacing"](1)


@pytest.mark.parametrize(
    ("written", "names"),
    [
        pytest.param("a, b", ["a", "b"], id="separated-by-commas"),
        pytest.param(["a"], ["a"], id="written-as-a-list"),
        # a name TOML quotes may hold a comma of its own, which separates nothing
        pytest.param('tool."a,b"', ['tool."a,b"'], id="a-comma-inside-quotes"),
        pytest.param("tool.'a,b', other", ["tool.'a,b'", "other"], id="a-quoted-name-beside-another"),
    ],
)
def test_a_list_reads_the_names_in_it(written: TomlValue, names: list[str]) -> None:
    assert list_argument(written) == names


def test_a_list_entry_written_as_a_number_names_nothing() -> None:
    with pytest.raises(ArgumentTypeError, match="every entry names one thing"):
        list_argument([1])


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        pytest.param("fix, type", ["fix", "type"], id="plain-names"),
        pytest.param('"a,b"', ["a,b"], id="a-comma-inside-a-name"),
        pytest.param("'a,b', c", ["a,b", "c"], id="a-literal-name"),
        pytest.param(r'"a\",b"', ['a",b'], id="an-escaped-quote"),
        pytest.param(r'"a\\", b', ["a\\", "b"], id="an-escaped-backslash"),
        pytest.param(r'"\t\n\r\f\b\e"', ["\t\n\r\f\b\x1b"], id="the-named-escapes"),
        pytest.param(r'"\u0041\U00000042\x43"', ["ABC"], id="the-numbered-escapes"),
        pytest.param(r'"\uD7FF\uE000\U0010FFFF"', ["\ud7ff\ue000\U0010ffff"], id="unicode-scalar-boundaries"),
        pytest.param(r'"\\u0041"', [r"\u0041"], id="escaped-backslash-before-u"),
        pytest.param('"", a', ["a"], id="empty-quoted-name-ignored"),
        pytest.param('"a\tb"', ["a\tb"], id="literal-tab"),
        pytest.param('"it\'s", fix', ["it's", "fix"], id="quoted-apostrophe"),
        pytest.param(["it's", "fix"], ["it's", "fix"], id="apostrophe-in-array"),
        pytest.param(["already", "read"], ["already", "read"], id="a-list-the-file-wrote"),
    ],
)
def test_a_name_list_reads_one_name_per_entry(written: str | list[str], expected: list[str]) -> None:
    assert name_list_argument(written) == expected


@pytest.mark.parametrize(
    ("written", "match"),
    [
        pytest.param('"', "malformed quote", id="lone-double-quote"),
        pytest.param("'", "malformed quote", id="lone-single-quote"),
        pytest.param('fix",type', "quote the whole name", id="double-quote-before-comma"),
        pytest.param("fix',type", "quote the whole name", id="single-quote-before-comma"),
        pytest.param('"a,b', "malformed quote", id="unclosed-double-quote"),
        pytest.param("'a,b", "malformed quote", id="unclosed-single-quote"),
        pytest.param('"a,b"c', "malformed quote", id="trailing-after-closing-quote"),
        pytest.param('"a"b"', "unescaped quote", id="unescaped-double-quote"),
        pytest.param("'a'b'", "unescaped quote", id="unescaped-single-quote"),
        pytest.param(r'"a\"', "unterminated escape", id="trailing-backslash"),
        pytest.param(r'"a\\\"', "unterminated escape", id="triple-trailing-backslash"),
        pytest.param(r'"a\q"', "unknown escape", id="unknown-escape"),
        pytest.param('"a\nb"', "unescaped control character", id="newline-in-basic-name"),
        pytest.param("'a\x7fb'", "unescaped control character", id="delete-in-literal-name"),
        pytest.param(r'"\x4"', "expected 2 hex digits", id="truncated-hex-2"),
        pytest.param(r'"\u41"', "expected 4 hex digits", id="truncated-hex-4"),
        pytest.param(r'"\U0041"', "expected 8 hex digits", id="truncated-hex-8"),
        pytest.param(r'"\u00_1"', "expected 4 hex digits", id="underscore-in-hex"),
        pytest.param(r'"\u+041"', "expected 4 hex digits", id="plus-sign-in-hex"),
        pytest.param('"\\u\uff10\uff10\uff14\uff11"', "expected 4 hex digits", id="fullwidth-digits"),
        pytest.param(r'"\uZZZZ"', "expected 4 hex digits", id="non-hex-digits"),
        pytest.param(r'"\uD800"', "invalid Unicode scalar value", id="high-surrogate"),
        pytest.param(r'"\U0000DFFF"', "invalid Unicode scalar value", id="low-surrogate"),
        pytest.param(r'"\U00110000"', "invalid Unicode scalar value", id="above-unicode-max"),
    ],
)
def test_a_name_list_rejects_malformed_quoted_names(written: str, match: str) -> None:
    with pytest.raises(ArgumentTypeError, match=match):
        name_list_argument(written)


@pytest.mark.parametrize(
    "bad_value",
    [
        pytest.param(r'"a\"', id="trailing-backslash"),
        pytest.param(r'"a\q"', id="unknown-escape"),
        pytest.param(r'"\uD800"', id="surrogate"),
    ],
)
def test_cli_reports_malformed_name_list_as_usage_error(
    capsys: pytest.CaptureFixture[str],
    bad_value: str,
) -> None:
    with pytest.raises(SystemExit) as exc:
        run(_NamedDumb(), ["E", "--names", bad_value, "-"])

    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert not out
    assert f"argument --names: invalid name: {bad_value!r}" in err


class _NamedDumb(Dumb):
    @staticmethod
    def add_format_flags(parser: ArgumentGroup) -> None:
        Dumb.add_format_flags(parser)
        parser.add_argument("--names", type=name_list_argument, default=[])


@pytest.mark.parametrize(
    "written",
    [
        pytest.param(b"indent =\n", id="not-a-document"),
        pytest.param(b"indent = '\xff'\n", id="not-utf-8"),
    ],
)
def test_a_shared_config_the_reader_cannot_read_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], written: bytes
) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text("[start.sub]\nextra = 'B'\n")
    shared = tmp_path / "toml-fmt-common.toml"
    shared.write_bytes(written)

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", "--config", str(shared), str(dumb)])

    assert str(shared) in capsys.readouterr().err


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        pytest.param("indent = -1", "must not be negative", id="a-count-it-cannot-hold"),
        pytest.param('table_format = "wide"', "invalid choice", id="a-format-it-does-not-know"),
    ],
)
def test_a_configured_setting_the_formatter_cannot_hold(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    setting: str,
    message: str,
) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_text(f"[start.sub]\nextra = 'B'\n{setting}\n")

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", str(dumb)])

    assert message in capsys.readouterr().err


def test_a_target_that_is_not_utf_8(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dumb = tmp_path / "dumb.toml"
    dumb.write_bytes(b"extra = '\xff'\n")

    with pytest.raises(SystemExit):
        run(Dumb(), ["E", str(dumb)])

    assert str(dumb) in capsys.readouterr().err
    assert dumb.read_bytes() == b"extra = '\xff'\n"


def test_a_carriage_return_toml_does_not_read(tmp_path: Path) -> None:
    # A `\r` not followed by `\n` is a syntax error, which normalizing it away would hide.
    dumb = tmp_path / "dumb.toml"
    dumb.write_bytes(b"[start.sub]\rextra = 'B'\n")

    assert run(Dumb(), ["E", str(dumb)]) == 1

    assert dumb.read_bytes() == b"[start.sub]\rextra = 'B'\n\nextras = 'E'"
