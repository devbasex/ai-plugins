"""環境定義の受け方と、環境定義から作る compose の定義・状態の判定・渡すコードを、Docker を使わずに確かめる。"""

from __future__ import annotations

import copy
import json
import subprocess
import tarfile
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from ndf import contracts
from ndf.domains.local_env import LocalEnvError, compose, definition, source, state

ASSETS = Path(__file__).resolve().parents[3] / "skills/local-env/assets"
WEB = ASSETS / "web/.ndf/local-env.json"


def _web(change: Callable[[dict[str, Any]], object] = lambda _: None) -> dict[str, Any]:
    found = copy.deepcopy(contracts.read_json(WEB))
    change(found["services"])
    return found


@pytest.mark.parametrize("path", [WEB, *sorted((ASSETS / "mobile").glob("*.json"))], ids=lambda p: p.name)
def test_every_template_is_accepted(path: Path) -> None:
    assert definition.parse(contracts.read_json(path)).services


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s["web"].update(privileged=True),
        lambda s: s["web"].update(volumes={"host": "/run/docker.sock"}),
        lambda s: s["web"].update(caches={"up": "/app/../proc/x"}),
        lambda s: s["web"].update(volumes={"mount": "/etc:/host"}),
        lambda s: s["web"].update(dockerfile="Dockerfile"),
        lambda s: s["web"].pop("image"),
        lambda s: s["web"].update(memory_mb=8192),
        lambda s: s["web"].update(needs=["cache"]),
        lambda s: s["db"].update(needs=["web"]),
        lambda s: s["web"].pop("port"),
        lambda s: s["web"].update(volumes={"again": "/app/node_modules"}),
    ],
    ids=["unknown-item", "socket", "dot-dot", "host-path", "image-and-dockerfile", "no-image", "memory", "unknown-need", "loop", "open-without-port",
         "same-path"],
)  # fmt: skip
def test_unsafe_or_broken_definitions_are_refused(change: Callable[[dict[str, Any]], object]) -> None:
    with pytest.raises(LocalEnvError) as got:
        definition.parse(_web(change))
    assert got.value.kind == "invalid"


def test_a_secret_shaped_value_is_refused_without_showing_it() -> None:
    secret = "ghp_" + "a1B2" * 9
    with pytest.raises(LocalEnvError) as got:
        definition.parse(_web(lambda s: s["web"]["env"].update(TOKEN=secret)))
    assert "services.web.env.TOKEN" in got.value.detail and secret not in got.value.detail


@pytest.mark.parametrize(
    "value",
    [
        "postgres://postgres:example@db:5432/app",
        "redis://default:example@db",
        "mongodb://root:example@db:27017,web:27017/app?authSource=admin",
        "postgres://a:example@db/one postgres://b:example@db/two",
    ],
    ids=["port", "no-port", "two-hosts", "two-urls"],
)
def test_a_url_to_a_service_of_the_definition_may_carry_a_made_up_password(value: str) -> None:
    made = definition.parse(_web(lambda s: s["web"]["env"].update(DATABASE_URL=value)))
    assert made.services["web"].env["DATABASE_URL"] == value


@pytest.mark.parametrize(
    "value",
    [
        "postgres://app:example@db.example.com:5432/app",
        "postgres://app:example@db:5432@prod.example.com/app",
        "mongodb://app:example@db:27017,prod.example.com:27017/app",
        "postgres://a:example@db/one postgres://b:example@prod.example.com/two",
        "https://bot:ghp_" + "a1B2" * 9 + "@db/app",
    ],
    ids=["other-host", "second-at-sign", "one-other-host", "second-url", "real-token"],
)
def test_a_url_with_credentials_for_elsewhere_or_a_real_key_is_refused(value: str) -> None:
    with pytest.raises(LocalEnvError) as got:
        definition.parse(_web(lambda s: s["web"]["env"].update(DATABASE_URL=value)))
    assert "services.web.env.DATABASE_URL" in got.value.detail and value not in got.value.detail


def test_only_the_opened_service_publishes_a_port_and_only_on_loopback() -> None:
    made = compose.to_compose("shop", definition.parse(_web()), 18080)
    assert made.services["web"]["ports"] == ["127.0.0.1:18080:3000"]
    assert "ports" not in made.services["db"]


def test_data_and_rebuildable_volumes_are_told_apart() -> None:
    made = compose.to_compose("shop", definition.parse(_web()), 18080)
    kinds = {name: volume["labels"][compose.KIND_LABEL] for name, volume in made.volumes.items()}
    assert kinds == {"web._code": compose.REBUILDABLE, "web.modules": compose.REBUILDABLE, "db.data": compose.DATA}


def test_a_dollar_in_the_definition_reaches_the_container_as_written() -> None:
    made = compose.to_compose("shop", definition.parse(_web(lambda s: s["web"].update(command=["sh", "-c", "echo $HOME"]))), 18080)
    assert made.services["web"]["command"][2] == "echo $$HOME"


def _row(status: str, now: str = "running") -> state.Container:
    return state.Container("web", "web-1", now, status)


@pytest.mark.parametrize(
    ("rows", "by_user", "expected"),
    [
        ([], False, (state.STOPPED, None)),
        ([_row("Up 3 seconds (healthy)"), _row("Up 3 seconds")], False, (state.RUNNING, None)),
        ([_row("Up 1 second (health: starting)"), _row("Up 3 seconds (healthy)")], False, (state.PREPARING, None)),
        ([_row("Created", "created")], False, (state.PREPARING, None)),
        ([_row("Up 1 minute (unhealthy)")], False, (state.FAILED, None)),
        ([_row("Exited (1) 2 seconds ago", "exited"), _row("Up 3 seconds (healthy)")], False, (state.FAILED, None)),
        ([_row("Exited (143) 1 hour ago", "exited"), _row("Exited (0) 1 hour ago", "exited")], True, (state.STOPPED, state.USER)),
        ([_row("Exited (255) 1 hour ago", "exited")], False, (state.STOPPED, state.MACHINE)),
    ],
)
def test_state_is_decided_from_the_containers(rows: list[state.Container], by_user: bool, expected: tuple[str, Optional[str]]) -> None:
    assert state.decide(rows, by_user) == expected


@pytest.mark.parametrize(("text", "expected"), [("540MiB / 1GiB", 540), ("1.5GiB", 1536), ("1.048576MB", 1), ("N/A", 0)])
def test_docker_sizes_become_megabytes(text: str, expected: float) -> None:
    assert state.megabytes(text) == pytest.approx(expected)


def test_ignored_files_are_not_handed_over(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text(".env\n", encoding="utf-8")
    for name in (".env", "new.txt", "gone.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "gone.txt"], cwd=tmp_path, check=True)
    (tmp_path / "gone.txt").unlink()

    names = source.files(tmp_path)
    assert "new.txt" in names and not {".env", "gone.txt"} & set(names)


def test_the_archive_belongs_to_the_image_user_and_stays_under_the_code_path(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.js").write_text("x", encoding="utf-8")
    out = tmp_path / "out.tar"
    source.pack(out, tmp_path, ["src/a.js"], "/srv/app", (1000, 1001), ["/srv/app/node_modules"])
    with tarfile.open(out) as tar:
        assert {m.name: (m.uid, m.gid) for m in tar.getmembers()} == dict.fromkeys(
            ["srv/app", "srv/app/src", "srv/app/node_modules", "srv/app/src/a.js"], (1000, 1001)
        )


def test_the_verify_environment_in_the_skill_fits_the_settings_schema() -> None:
    skill = (ASSETS.parent / "SKILL.md").read_text(encoding="utf-8")
    value = json.loads(skill.split("verify.environments '", 1)[1].split("'", 1)[0])
    schema = contracts.load_json("schemas/ndf-settings/scoped-settings.schema.json")
    found = schema["properties"]["verify"]["properties"]["environments"]["additionalProperties"]
    assert list(value) == ["local-env"] and set(found["required"]) <= set(value["local-env"]) <= set(found["properties"])
