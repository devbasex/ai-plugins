"""#2944: 起動のモデルと effort を選ぶ処理（同梱の表と優先の順）。"""

from __future__ import annotations

import pytest

from ndf import identity
from ndf.adapters import model_choice as mc
from ndf.contracts import facts, internal

from model_tables import based

MODEL_ENV = identity.env_name("launch-model")
EFFORT_ENV = identity.env_name("launch-effort")
CODEX_EFFORT_ENV = identity.env_name("launch-codex-effort")
INHERITED_ENV = identity.env_name("claude-effort-level")


@pytest.fixture
def base(monkeypatch):
    """工程の基準の組の一部を差し替える。"""
    return lambda changes: monkeypatch.setattr(mc, "bases", lambda: based(changes))


def _pick(layer: str = "worker", name: str = "impl", runtime: str = "claude", **kw) -> mc.Choice:
    kw.setdefault("environ", {})
    return mc.launch_choice(layer, name, runtime, **kw)


def _stopped(call) -> str:
    with pytest.raises(internal.InternalError) as got:
        call()
    assert got.value.kind == "precondition"
    return str(got.value)


# --- bases ---


def test_every_bundled_base_is_accepted_by_its_runtime():
    """同梱の値は起動のたびに照らさないので、順位に無い effort や空のモデルが無いことをここで確かめる。"""
    efforts = {r["id"]: r["efforts"] for r in facts.rows(mc.TABLE, kind="order")}
    for by in mc.bases().values():
        for runtime, base in by.items():
            assert set(base) <= {"model", "effort"} and base.get("effort", efforts[runtime][0]) in efforts[runtime]
            assert base.get("model", "m").strip()


@pytest.mark.parametrize(
    ("layer", "name", "runtime", "values"),
    [
        *[(layer, name, "claude", (None, None)) for layer, name in (("worker", "impl"), ("skill", "design"), ("judge", "ask"))],
        ("worker", "worktree", "claude", (None, None)),
        ("seat", "review", "claude", (None, None)),
        ("seat", "review", "codex", (None, "low")),
        ("seat", "delegate", "codex", (None, "medium")),
        ("seat", "delegate", "claude", (None, None)),
    ],
)
def test_a_launch_without_any_instruction_takes_the_bundled_base(layer, name, runtime, values):
    got = _pick(layer, name, runtime)
    assert (got.model, got.effort) == values
    assert got.effort_source == (mc.Source.DEFAULT if values[1] is None else mc.Source.BASE)


# --- stage_of ---


@pytest.mark.parametrize(
    ("layer", "name", "stage"),
    [
        ("worker", "design-detail", "design"),
        ("skill", "requirements-design", "design"),
        ("worker", "impl", "impl"),
        ("worker", "ci-fix", "fix"),
        ("worker", "worktree", "mechanical"),
        ("judge", "ask", "judge"),
        ("seat", "review", "review"),
        ("seat", "delegate", "delegate"),
        ("seat", "fix", None),
        ("worker", "release", None),
    ],
)
def test_stage_of(layer, name, stage):
    assert mc.stage_of(layer, name) == stage


def test_stage_of_an_unknown_layer_stops():
    _stopped(lambda: mc.stage_of("lane", "impl"))


# --- raised ---


@pytest.mark.parametrize(
    ("runtime", "before", "after"),
    [
        ("claude", (None, "low"), (None, "medium")),
        ("claude", ("sonnet", "medium"), ("sonnet", "high")),
        ("claude", ("haiku", "high"), ("sonnet", "high")),
        ("claude", ("sonnet", None), ("opus", None)),
        ("claude", ("opus", "high"), ("opus", "xhigh")),
        ("claude", ("claude-opus-9", "high"), ("claude-opus-9", "xhigh")),
        ("claude", (None, "high"), (None, "xhigh")),
        ("claude", ("opus", "xhigh"), ("opus", "xhigh")),
        ("claude", ("opus", "max"), ("opus", "max")),
        ("claude", (None, None), (None, None)),
        ("codex", (None, "medium"), (None, "high")),
        ("codex", ("gpt-9", "high"), ("gpt-9", "xhigh")),
        ("codex", (None, "xhigh"), (None, "xhigh")),
        ("codex", (None, None), (None, None)),
    ],
)
def test_raised(runtime, before, after):
    assert mc.raised(runtime, *before) == after


# --- pick ---


def test_a_launch_without_any_choice_adds_no_arguments():
    got = _pick()
    assert (got.model, got.effort, got.model_source, got.effort_source) == (None, None, mc.Source.DEFAULT, mc.Source.DEFAULT)
    assert got.cli_args() == [] and got.env_changes() == {}


def test_a_base_choice_launches_with_its_values(base):
    base({"design": {"claude": {"model": "opus", "effort": "high"}}})
    got = _pick(name="design-detail")
    assert (got.model_source, got.effort_source, got.stage) == (mc.Source.BASE, mc.Source.BASE, "design")
    assert got.cli_args() == ["--model", "opus", "--effort", "high"]


def test_an_argument_on_one_side_takes_the_base_value_on_the_other(base):
    base({"impl": {"claude": {"model": "sonnet", "effort": "medium"}}})
    got = _pick(argument=(None, "high"), environ={MODEL_ENV: "opus", INHERITED_ENV: "low"})
    assert (got.model, got.model_source, got.effort, got.effort_source) == ("opus", mc.Source.ENVIRONMENT, "high", mc.Source.ARGUMENT)
    assert got.env_changes() == {INHERITED_ENV: None}  # NDF が effort を渡すので、子の中で優先する変数を外す


def test_the_argument_comes_before_the_environment():
    got = _pick(argument=("haiku", None), environ={MODEL_ENV: "opus", EFFORT_ENV: "low"})
    assert (got.model, got.model_source, got.effort, got.effort_source) == ("haiku", mc.Source.ARGUMENT, "low", mc.Source.ENVIRONMENT)


def test_the_runtimes_own_effort_variable_is_inherited_and_not_passed(base):
    base({"impl": {"claude": {"model": "sonnet", "effort": "medium"}}})
    got = _pick(environ={INHERITED_ENV: "whatever"})  # 値は検証しない
    assert (got.effort, got.effort_source, got.model_source) == (None, mc.Source.ENVIRONMENT, mc.Source.BASE)
    assert got.cli_args() == ["--model", "sonnet"] and got.env_changes() == {INHERITED_ENV: "whatever"}


def test_codex_takes_its_own_variables_and_argument_form():
    got = _pick("seat", "review", "codex", environ={EFFORT_ENV: "max"})  # claude の変数は効かない
    assert (got.effort, got.effort_source) == ("low", mc.Source.BASE) and got.cli_args() == ["-c", "model_reasoning_effort=low"]
    got = _pick("seat", "review", "codex", argument=("gpt-9", None), environ={CODEX_EFFORT_ENV: "high"})
    assert got.cli_args() == ["-c", "model_reasoning_effort=high", "-m", "gpt-9"] and got.env_changes() == {}


def test_a_model_name_with_a_backslash_is_passed_as_written():
    """受理したモデル名は置換の構文として解釈せず、そのまま 1 語で渡す。"""
    assert _pick(argument=(r"a\1\nb", None)).cli_args() == ["--model", r"a\1\nb"]
    assert _pick("seat", "review", "codex", argument=(r"g\g<0>", None)).cli_args()[-2:] == ["-m", r"g\g<0>"]


def test_a_wrong_lower_value_does_not_stop_when_a_higher_one_is_given():
    """引数が上書きする環境変数の値は使わないので、誤っていても止めない。"""
    got = _pick(argument=("opus", "high"), environ={MODEL_ENV: "a\nb", EFFORT_ENV: "turbo"})
    assert (got.model, got.effort) == ("opus", "high")


def test_a_launch_without_a_stage_takes_only_the_manual_values():
    assert _pick("seat", "fix").cli_args() == []
    assert _pick("seat", "fix", environ={EFFORT_ENV: "high"}).cli_args() == ["--effort", "high"]


def test_a_retry_raises_the_chosen_values_once(base):
    base({"fix": {"claude": {"model": "sonnet", "effort": "medium"}}})
    got = _pick(name="fix", retry="test_failed")
    assert (got.model, got.effort, got.raised, got.effort_source) == ("sonnet", "high", True, mc.Source.BASE)
    assert got.row_fields()["raised"] is True


def test_a_retry_does_not_raise_manual_values_or_the_top(base):
    base({"fix": {"claude": {"model": "opus", "effort": "max"}}})
    assert not _pick(name="fix", retry="test_failed").raised
    got = _pick(name="fix", retry="test_failed", argument=(None, "low"))
    assert (got.effort, got.raised) == ("low", False)


@pytest.mark.parametrize(
    "kw",
    [
        {"retry": "flaky"},
        {"argument": (None, "turbo")},
        {"argument": ("a\nb", None)},
        {"environ": {EFFORT_ENV: "turbo"}},
        {"runtime": "kiro"},
    ],
)
def test_a_wrong_value_stops_before_the_launch(kw):
    assert "turbo" not in _stopped(lambda: _pick(**kw))


def test_row_fields_hold_only_present_values():
    got = _pick(mode="light")
    assert got.row_fields() == {
        "layer": "worker",
        "name": "impl",
        "runtime": "claude",
        "mode": "light",
        "model_source": mc.Source.DEFAULT,
        "effort_source": mc.Source.DEFAULT,
        "raised": False,
    }


def test_row_fields_fit_the_usage_log_row(base):
    """使用量ログの行の形（usage.schema.json）に、選んだ値の欄がそのまま入る。"""
    from ndf.contracts import internal as rows

    base({"fix": {"claude": {"model": "sonnet", "effort": "medium"}}})
    fields = _pick(name="fix", retry="test_failed", mode="standard").row_fields()
    assert rows.write_record("usage", {"caller": "claude-p", "usage": "unknown", **fields})["raised"] is True


def test_codex_reads_the_process_environment_without_an_inherited_variable(monkeypatch):
    """環境変数を渡さない起動（os.environ を読む）でも、自身の effort の変数を持たないランタイムは止まらない。"""
    monkeypatch.delenv(CODEX_EFFORT_ENV, raising=False)
    got = mc.launch_choice("seat", "review", "codex")
    assert got.effort == "low" and got.env_changes() == {}


def test_the_mode_of_the_plan_step_is_taken_when_no_mode_is_given():
    """#2944: プランの実行が渡した工程のモードを行に残す。引数の mode が先に効き、選ぶ値は変えない。"""
    env = {identity.env_name("workflow-mode"): "light"}
    assert _pick(environ=env).row_fields()["mode"] == "light"
    assert _pick(environ=env, mode="standard").row_fields()["mode"] == "standard"
    assert "mode" not in _pick().row_fields()
    assert _pick(environ=env).cli_args() == _pick().cli_args()
