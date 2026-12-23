"""``penpath machine``: answers in, one file per machine out (#451)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from penpath.cli.commands import machine as command
from penpath.cli.main import main
from penpath.core.machine import build_machine, questions
from penpath.core.machine_files import check_new_name, create_machine, open_machine
from penpath.core.profiles import (
    InvalidProfileError,
    ProfileFileError,
    get_machines_dir,
    get_user_profiles_path,
    list_profile_sources,
    list_profiles,
    load_profile,
    profile_template,
    save_profile_template,
)

SVG = Path(__file__).parents[2] / "fixtures" / "svg" / "gcode" / "simple.svg"
PRINTER = ("--set", "type=printer", "--set", "firmware=marlin", "--set", "bed=220x200")
SERVO = {
    "type": "plotter",
    "name": "mine",
    "firmware": "marlin",
    "area": "300x200",
    "homes": "no",
    "lift": "servo",
    "servo_up": 30,
    "servo_down": 90,
}

Run = Callable[..., Result]


@pytest.fixture(autouse=True)
def _own_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


@pytest.fixture
def run() -> Run:
    def invoke(*args: str, typed: str | None = None) -> Result:
        return CliRunner().invoke(main, ["machine", *args], input=typed)

    return invoke


@pytest.fixture
def at_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "_can_ask", lambda: True)


def _ok(result: Result) -> str:
    assert result.exit_code == 0, result.output
    return result.output


# -- the files -----------------------------------------------------------------------


def test_a_saved_machine_loads_as_the_same_profile() -> None:
    setup = build_machine(SERVO)
    path = create_machine(setup)
    assert path == get_machines_dir() / "mine.yaml"
    assert load_profile("mine") == setup.profile
    assert list_profile_sources()["mine"] == "user"
    assert "M280 P0 S30\n" in path.read_text(encoding="utf-8")  # readable, not one long string


def test_an_explicit_profiles_file_leaves_the_machines_out(tmp_path: Path) -> None:
    create_machine(build_machine(SERVO))
    assert "mine" not in list_profiles(tmp_path / "none.yaml")


def test_the_file_keeps_answers_apart_from_defaults() -> None:
    create_machine(build_machine(SERVO))
    saved = open_machine("mine")
    assert saved.answers["area"] == [300.0, 200.0]
    assert "margin" in saved.assumed
    assert "margin" not in saved.answers
    assert not saved.by_hand


@pytest.mark.parametrize("change", ["  margin_mm: 7\n", "# my note\n"])
def test_a_hand_edit_is_noticed(change: str) -> None:
    path = create_machine(build_machine(SERVO))
    with path.open("a", encoding="utf-8") as handle:
        handle.write(change)
    assert open_machine("mine").by_hand


def test_windows_line_endings_are_not_a_hand_edit() -> None:
    path = create_machine(build_machine(SERVO))
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert not open_machine("mine").by_hand


@pytest.mark.parametrize("name", ["", " x", "x.", "a/b", "../x", "CON", "nul.txt", "a:b", "x" * 61])
def test_names_that_cannot_be_files_are_refused(name: str) -> None:
    with pytest.raises(InvalidProfileError, match="can't be a machine's name"):
        check_new_name(name)


@pytest.mark.parametrize("name", ["my_printer", "Pared del salón", "v2.1", "3"])
def test_ordinary_names_are_taken(name: str) -> None:
    create_machine(build_machine(SERVO | {"name": name}))
    assert load_profile(name).name == name


@pytest.mark.parametrize("name", ["aquila", "MINE"])
def test_a_taken_name_is_refused(name: str) -> None:
    create_machine(build_machine(SERVO))
    with pytest.raises(InvalidProfileError, match="already a profile"):
        create_machine(build_machine(SERVO | {"name": name}))


def test_the_same_name_in_both_places_is_an_error() -> None:
    create_machine(build_machine(SERVO))
    with pytest.raises(ProfileFileError, match="already exists"):
        save_profile_template("servo", "mine")
    get_user_profiles_path().write_text(
        profile_template("servo", "mine", get_machines_dir() / "none.yaml"), encoding="utf-8"
    )
    with pytest.raises(InvalidProfileError, match=r"two profiles called 'mine'"):
        load_profile("mine")


def test_a_machine_can_be_copied_into_profiles_yaml() -> None:
    create_machine(build_machine(SERVO))
    save_profile_template("mine", "copy")
    assert load_profile("copy").pen == load_profile("mine").pen


def test_a_machine_file_without_a_profile_says_so() -> None:
    path = create_machine(build_machine(SERVO))
    path.write_text("answers: {}\n", encoding="utf-8")
    with pytest.raises(ProfileFileError, match="'profile:' section"):
        load_profile("mine")


# -- machine new ---------------------------------------------------------------------


def test_new_from_options(run: Run) -> None:
    output = _ok(run("new", *PRINTER, "--as", "my_printer"))
    assert "pen_offset = 0,0 mm" in output
    assert "Home with no pen in the holder" in output
    assert load_profile("my_printer").bed.size_mm == (220.0, 200.0)


def test_new_without_a_terminal_names_what_is_missing(run: Run) -> None:
    result = run("new", "--set", "type=printer", "--set", "firmware=marlin")
    assert result.exit_code == 2
    assert "Missing answers: name" in result.output
    assert "bed (" in result.output
    assert not get_machines_dir().exists()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("--set", "bed"), "expected KEY=VALUE"),
        (("--set", "colour=red"), "Unknown answer colour"),
        ((*PRINTER, "--set", "name=a", "--as", "b"), "not both"),
        ((*PRINTER, "--as", "aquila"), "already a profile"),
        ((*PRINTER, "--as", "x", "--set", "lift=servo"), "not asked for this machine"),
    ],
)
def test_new_refuses_wrong_options(run: Run, args: tuple[str, ...], message: str) -> None:
    result = run("new", *args)
    assert result.exit_code != 0
    assert message in result.output


def test_new_never_replaces_a_machine(run: Run) -> None:
    _ok(run("new", *PRINTER, "--as", "mine"))
    before = (get_machines_dir() / "mine.yaml").read_bytes()
    assert run("new", *PRINTER, "--as", "mine", "--set", "margin=1").exit_code == 1
    assert (get_machines_dir() / "mine.yaml").read_bytes() == before


@pytest.mark.usefixtures("at_terminal")
def test_new_asks_again_after_a_wrong_answer(run: Run) -> None:
    # A choice by number, a taken name, no answer, a wrong size, then the defaults.
    typed = "1\naquila\nmine\nmarlin\n\nbig\n220x200\n-20,-30\n\n\n\n\n"
    output = _ok(run("new", typed=typed))
    assert "already a profile called 'aquila'" in output
    assert "This one needs an answer" in output
    assert "expected width x height" in output
    saved = open_machine("mine")
    assert saved.answers["pen_offset"] == [-20.0, -30.0]
    assert saved.assumed == ("pen_press", "travel_speed", "draw_speed", "margin")


@pytest.mark.usefixtures("at_terminal")
def test_new_asks_again_only_what_does_not_fit_together(run: Run) -> None:
    # A margin of 150 mm leaves nothing of a 220 x 200 bed; the second time it is 10.
    typed = "220x200\n\n\n\n\n150\n" + "\n\n10\n"
    output = _ok(run("new", *PRINTER[:4], "--as", "mine", typed=typed))
    assert "Nothing is left to draw in" in output
    assert output.count("How fast should it draw?") == 1
    assert load_profile("mine").bed.margin_mm == 10.0


@pytest.mark.usefixtures("at_terminal")
def test_stopping_saves_nothing(run: Run) -> None:
    assert run("new", typed="printer\nmine\n").exit_code == 1
    assert "mine" not in list_profiles()


@pytest.mark.usefixtures("at_terminal")
def test_new_asks_nothing_when_all_is_given(run: Run) -> None:
    _ok(run("new", *PRINTER, "--as", "mine", typed=""))


def test_code_answers_can_have_several_lines(run: Run) -> None:
    answers = {k: v for k, v in SERVO.items() if not k.startswith("servo_")}
    answers |= {"firmware": "other", "pause_code": "M0", "up_code": r"M400\nM280 P0 S1"}
    answers |= {"down_code": "M280 P0 S9"}
    _ok(run("new", *(part for k, v in answers.items() for part in ("--set", f"{k}={v}"))))
    assert load_profile("mine").pen.up_code == "M400\nM280 P0 S1\n"


# -- machine edit --------------------------------------------------------------------


def test_edit_changes_one_answer_and_keeps_the_rest(run: Run) -> None:
    _ok(run("new", *PRINTER, "--as", "mine", "--set", "margin=3"))
    _ok(run("edit", "mine", "--set", "pen_offset=-22.7,-28.6"))
    profile = load_profile("mine")
    assert profile.bed.pen_offset_mm == (-22.7, -28.6)
    assert profile.bed.margin_mm == 3.0
    assert "pen_offset" not in open_machine("mine").assumed


def test_edit_drops_answers_that_mean_something_else_on_another_firmware(run: Run) -> None:
    create_machine(build_machine(SERVO))
    result = run("edit", "mine", "--set", "firmware=grbl")
    assert result.exit_code == 2
    assert "dropped: servo_up, servo_down" in result.output
    assert "Missing answers: servo_up" in result.output
    assert "Marlin" in load_profile("mine").description
    values = ("firmware=grbl", "servo_up=100", "servo_down=500")
    _ok(run("edit", "mine", *(part for value in values for part in ("--set", value))))
    assert "M3 S100" in (load_profile("mine").pen.up_code or "")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ((), "Nothing to change"),
        (("--set", "type=vplotter"), "type: can't be changed"),
        (("--set", "name=other"), "can't be renamed"),
    ],
)
def test_edit_refuses(run: Run, args: tuple[str, ...], message: str) -> None:
    create_machine(build_machine(SERVO))
    result = run("edit", "mine", *args)
    assert result.exit_code == 2
    assert message in result.output


def test_edit_does_not_undo_hand_edits_silently(run: Run) -> None:
    path = create_machine(build_machine(SERVO))
    path.write_text(path.read_text(encoding="utf-8") + "# mine\n", encoding="utf-8")
    refused = run("edit", "mine", "--set", "margin=2")
    assert refused.exit_code == 1
    assert "changed by hand" in refused.output
    assert "# mine" in path.read_text(encoding="utf-8")
    _ok(run("edit", "mine", "--set", "margin=2", "--force"))
    assert load_profile("mine").bed.margin_mm == 2.0


def test_edit_explains_a_profile_without_answers(run: Run) -> None:
    result = run("edit", "aquila", "--set", "margin=2")
    assert "was not made with 'penpath machine new'" in result.output
    assert "Unknown machine 'nope'" in run("edit", "nope").output


@pytest.mark.usefixtures("at_terminal")
def test_edit_asks_with_the_current_answers(run: Run) -> None:
    _ok(run("new", *PRINTER, "--as", "mine"))
    output = _ok(run("edit", "mine", typed="\n\n-20,-30\n\n\n\n\n"))
    assert "bed [220x200 mm]" in output
    assert "What do you want to call it?" not in output
    assert load_profile("mine").bed.pen_offset_mm == (-20.0, -30.0)


@pytest.mark.usefixtures("at_terminal")
def test_edit_asks_only_what_a_change_leaves_open(run: Run) -> None:
    create_machine(build_machine(SERVO))
    output = _ok(run("edit", "mine", "--set", "firmware=grbl", typed="100\n500\n"))
    assert "How big is the area" not in output
    assert "M3 S500" in (load_profile("mine").pen.down_code or "")


# -- machine questions, gcode --------------------------------------------------------


def test_questions_as_json_can_be_answered_with_set(run: Run) -> None:
    listed = json.loads(_ok(run("questions", "--type", "vplotter", "--json")))
    keys = [question["key"] for question in listed]
    assert keys == [question.key for question in questions({"type": "vplotter"})]
    by_key = {question["key"]: question for question in listed}
    assert by_key["motor_distance"]["required"] is True
    assert by_key["margin"]["default"] == "10"
    assert by_key["type"]["choices"]["vplotter"].startswith("V-plotter")


def test_every_default_reads_back_as_itself() -> None:
    for kind in ("printer", "plotter", "vplotter"):
        for question in questions({"type": kind, "firmware": "marlin"}):
            if question.default is not None:
                text = command.answer_text(question, question.default)
                assert command.parse_answer(question, text) == question.default


def test_questions_as_text(run: Run) -> None:
    output = _ok(run("questions", "--type", "printer"))
    assert "bed (needed: WIDTHxHEIGHT, for example 220x220 mm): How big is the bed?" in output
    assert "margin (default 10 mm)" in output
    assert run("questions", "--type", "boat").exit_code == 2


def test_gcode_says_which_facts_nobody_gave(run: Run, tmp_path: Path) -> None:
    def plot() -> str:
        target = str(tmp_path / "out.gcode")
        return _ok(CliRunner().invoke(main, ["gcode", str(SVG), "--profile", "mine", "-o", target]))

    _ok(run("new", *PRINTER, "--as", "mine"))
    assert "nobody has given pen_offset for mine" in plot()
    _ok(run("edit", "mine", "--set", "pen_offset=0,0"))
    assert "nobody has given" not in plot()


# -- test and offset -----------------------------------------------------------------


@pytest.fixture
def tested(run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A printer called mine and its test drawing, whose cross is at 139, 83."""
    monkeypatch.chdir(tmp_path)
    _ok(run("new", *PRINTER, "--as", "mine"))
    _ok(run("test", "mine"))
    path = tmp_path / "mine_test.gcode"
    assert "cross=139.000,83.000 machine=mine\n" in path.read_text(encoding="utf-8")
    return path


def test_test_writes_a_file_and_says_what_to_look_at(run: Run, tested: Path) -> None:
    shown = _ok(run("test", "mine", "--size", "80x80", "-o", str(tested)))
    assert "40.0 mm on every side and 56.6 mm" in shown
    assert "penpath machine offset mine" in shown
    lifted = _ok(run("test", "mine", "--lifted"))
    assert "X 10 to 210, Y 10 to 190 mm" in lifted
    assert (tested.parent / "mine_lifted.gcode").is_file()


def test_only_a_printer_is_told_to_measure(run: Run, tested: Path) -> None:
    create_machine(build_machine(SERVO | {"name": "servo one"}))
    assert "offset" not in _ok(run("test", "servo one"))
    result = run("offset", "servo one", str(tested), "--nozzle", "1,1")
    assert result.exit_code == 2
    assert "not a 3D printer" in result.output


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (("nothing",), 2, "nothing"),
        (("laser_grbl",), 1, "laser"),
        (("mine", "--size", "500x500"), 1, "doesn't fit"),
        (("mine", "--size", "big"), 2, "expected"),
        (("mine", "--size", "50x50", "--lifted"), 2, "leave out --size"),
        (("mine", "-o", "missing/x.gcode"), 1, "Cannot write"),
    ],
)
def test_test_refuses(
    run: Run, tested: Path, args: tuple[str, ...], code: int, message: str
) -> None:
    result = run("test", *args)
    assert result.exit_code == code
    assert message in result.output


def test_offset_is_measured_and_saved(run: Run, tested: Path) -> None:
    shown = _ok(run("offset", "mine", str(tested), "--nozzle", "116.3,54.4"))
    assert "22.7 mm to the left of the nozzle and 28.6 mm in front of it" in shown
    assert load_profile("mine").bed.pen_offset_mm == (-22.7, -28.6)
    assert "pen_offset" not in open_machine("mine").assumed
    # The file says where the cross was, so measuring again gives the same.
    _ok(run("offset", "mine", str(tested), "--nozzle", "116.3,54.4"))
    assert load_profile("mine").bed.pen_offset_mm == (-22.7, -28.6)


@pytest.mark.usefixtures("at_terminal")
def test_offset_asks_where_the_nozzle_is(run: Run, tested: Path) -> None:
    shown = _ok(run("offset", "mine", str(tested), typed="over there\n116.3,54.4\n"))
    assert "expected" in shown
    assert load_profile("mine").bed.pen_offset_mm == (-22.7, -28.6)


def test_offset_refuses_what_cannot_be_right(run: Run, tested: Path) -> None:
    before = load_profile("mine")
    create_machine(build_machine(open_machine("mine").answers | {"name": "other"}))
    tested.with_name("plain.gcode").write_text("G0 X1\n", encoding="utf-8")
    for args, message in (
        (("mine", str(tested)), "add --nozzle"),
        (("mine", str(tested), "--nozzle", "-300,54"), "nothing was saved"),
        (("other", str(tested), "--nozzle", "116,54"), "test of 'mine'"),
        (("mine", str(tested.with_name("plain.gcode")), "--nozzle", "1,1"), "no test cross"),
    ):
        result = run("offset", *args)
        assert result.exit_code != 0
        assert message in result.output
    assert load_profile("mine") == before


def test_offset_does_not_undo_hand_edits_silently(run: Run, tested: Path) -> None:
    path = get_machines_dir() / "mine.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "# mine\n", encoding="utf-8")
    result = run("offset", "mine", str(tested), "--nozzle", "116.3,54.4")
    assert result.exit_code == 1
    assert "--force" in result.output
    _ok(run("offset", "mine", str(tested), "--nozzle", "116.3,54.4", "--force"))


def test_offset_for_a_profile_without_answers_says_what_to_write(run: Run, tested: Path) -> None:
    _ok(run("test", "marlin_pen", "-o", str(tested)))
    shown = _ok(run("offset", "marlin_pen", str(tested), "--nozzle", "139,83"))
    assert "pen_offset_mm: [0, -10]" in shown


# -- the machine's own report --------------------------------------------------------

M115 = "FIRMWARE_NAME:Marlin 2.1.2\narea:{full:{},work:{min:{x:0,y:0},max:{x:220,y:200}}}\nok\n"
GRBL = "\nGrbl 1.1h ['$' for help]\n\n$20=0\n$22=1\n$130=300.000\n$131=200.000\nok\n"


def test_a_report_answers_questions(run: Run, tmp_path: Path) -> None:
    file = tmp_path / "m115.txt"
    file.write_text(M115, encoding="utf-8")
    out = _ok(run("new", "--set", "type=printer", "--as", "mine", "--report", str(file)))
    assert "firmware = marlin" in out
    assert "bed = 220x200 mm" in out
    assert (
        load_profile("mine")
        == build_machine(
            {"type": "printer", "name": "mine", "firmware": "marlin", "bed": "220x200"}
        ).profile
    )


def test_a_report_from_a_pipe_and_an_answer_that_wins(run: Run) -> None:
    given = ("--set", "type=printer", "--set", "bed=200x200", "--as", "mine", "--report", "-")
    out = _ok(run("new", *given, typed=M115))
    assert "bed = 220" not in out
    assert open_machine("mine").answers["bed"] == [200.0, 200.0]


@pytest.mark.usefixtures("at_terminal")
def test_a_pasted_report_then_only_the_open_questions(run: Run) -> None:
    # The kind, the report and its empty lines, then the name and the area.
    typed = f"plotter\n{GRBL}\n\nmine\n300x210\n" + "\n" * 2 + "servo\n30\n90\n" + "\n" * 8
    out = _ok(run("new", "--report", "-", typed=typed))
    assert "homes = yes" in out
    assert "soft limits" in out
    assert "Which firmware" not in out
    assert "find X0 Y0 by itself" not in out
    answers = open_machine("mine").answers
    assert (answers["firmware"], answers["homes"]) == ("grbl", True)
    assert answers["area"] == [300.0, 210.0]


def test_a_report_changes_a_machine(run: Run, tmp_path: Path) -> None:
    _ok(run("new", *PRINTER, "--as", "mine"))
    file = tmp_path / "m115.txt"
    file.write_text(M115.replace("x:220", "x:235"), encoding="utf-8")
    _ok(run("edit", "mine", "--report", str(file)))
    assert open_machine("mine").answers["bed"] == [235.0, 200.0]


def test_a_report_needs_the_kind_and_something_to_read(run: Run) -> None:
    result = run("new", "--as", "mine", "--report", "-", typed=M115)
    assert result.exit_code == 2
    assert "type=TYPE" in result.output
    result = run("new", "--set", "type=printer", "--as", "mine", "--report", "-", typed="hello")
    assert result.exit_code == 2
    assert "M115" in result.output
