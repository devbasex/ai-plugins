"""手順 0 の解析が compose のファイルから推すもの（`compose`。#5469）の単体テスト。"""

from __future__ import annotations

import pytest

from ndf.domains.project import compose

DEV = """
x-app: &app
  build: .
services:
  app:
    <<: *app
    ports: ["8080:80"]
    command: sh -c "php artisan migrate && php-fpm"
  jobs: # キュー
    <<: *app
    command: php artisan queue:work
  cron:
    <<: *app
  subscriber:
    <<: *app
    command: [python, -m, app.consumer]
  db:
    image: mysql:8
  queue:
    image: valkey/valkey:8
  queue-broker:
    image: rabbitmq:4
  opensearch:
    image: opensearchproject/opensearch:2
  mail:
    image: axllent/mailpit
  s3:
    image: minio/minio
  node:
    image: node:22
"""
BUILD = "services:\n  app:\n    build: .\n  worker:\n    build: .\n"
LAYER = "services:\n  app:\n    environment: {A: b}\n"


def test_kinds_cover_workers_schedulers_and_supporting_services():
    (row,) = compose.test_files({"compose.yml": DEV}, [])["compose"]
    assert {s["name"]: s.get("kind") for s in row["services"]} == {
        "app": "web",
        "jobs": "worker",
        "cron": "batch",
        "subscriber": "daemon",
        "db": "db",
        "queue": "cache",
        "queue-broker": "broker",
        "opensearch": "search",
        "mail": "mail",
        "s3": "storage",
        "node": None,
    }


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"docker-compose.yml": BUILD, "docker-compose.dev.yml": DEV}, ["docker-compose.dev.yml"]),
        ({"docker-compose.yml": DEV, "docker-compose.prod.yml": BUILD}, ["docker-compose.yml"]),
        ({"compose.yml": DEV, "compose.override.yml": LAYER, "compose.build.yml": BUILD}, ["compose.yml", "compose.override.yml"]),
    ],
)
def test_the_development_file_is_chosen_over_the_production_build_file(files, expected):
    got = compose.test_files(files, [])
    assert got["compose_files"] == expected
    assert all(r["reasons"] for r in got["compose"] if r["path"] != "compose.override.yml")  # 選んだ根拠が出る


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (compose.Line("docker/Makefile", "docker compose -f ../compose.a.yml run app pytest"), ["compose.a.yml"]),
        (compose.Line("AGENTS.md", "docker compose -f compose.yml -f compose.a.yml run app pytest"), ["compose.yml", "compose.a.yml"]),
        (compose.Line("AGENTS.md", "docker compose exec app pytest"), ["compose.yml"]),
        (compose.Line("AGENTS.md", "docker compose -f other/compose.yml run app pytest"), []),
    ],
)
def test_the_files_the_test_command_uses_win(line, expected):
    files = {"compose.yml": DEV, "compose.a.yml": DEV, "compose.b.yml": DEV}
    assert compose.test_files(files, [line])["compose_files"] == expected


def test_no_file_is_chosen_when_undecided():
    assert compose.test_files({"a/compose.yml": DEV, "b/compose.yml": DEV}, [])["compose_files"] == []
    assert compose.test_files({"compose.prod.yml": BUILD}, [])["compose_files"] == []
    assert compose.test_files({}, []) == {"compose_files": [], "compose": []}


def test_an_unreadable_file_has_no_services():
    assert compose.services("services: {{ x }\n  - :") == {}


def test_deliveries_are_the_services_running_own_code():
    assert compose.deliveries({"compose.build.yml": BUILD, "compose.yml": DEV + "  worker:\n    build: .\n"}) == [
        {"target": "worker", "type": "worker", "evidence": "compose.build.yml・compose.yml"},
        {"target": "app", "type": "web", "evidence": "compose.yml"},
        {"target": "jobs", "type": "worker", "evidence": "compose.yml"},
        {"target": "cron", "type": "batch", "evidence": "compose.yml"},
        {"target": "subscriber", "type": "daemon", "evidence": "compose.yml"},
    ]
