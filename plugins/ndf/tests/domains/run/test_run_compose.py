"""`ndf run` の作業場所の compose のプロジェクト名（#5862）: リポジトリごとに違い、リポジトリの決めた名前を優先する。"""

from __future__ import annotations

from pathlib import Path

from ndf.domains.run import compose


def test_同じ番号でもリポジトリが違えば名前が違う() -> None:
    assert compose.project_name("o/api", 84) != compose.project_name("o/web", 84)
    assert compose.project_name("Volare/My.App", 84) == "my-app-run-84"


def test_リポジトリが_env_か_name_で決めていれば渡さない(tmp_path: Path) -> None:
    assert compose.env(tmp_path, "o/r", 7) == {"COMPOSE_PROJECT_NAME": "r-run-7"}
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: x\n    name: inner\n")  # 最上位でない name は数えない
    assert compose.env(tmp_path, "o/r", 7) == {"COMPOSE_PROJECT_NAME": "r-run-7"}
    (tmp_path / ".env").write_text("A=1\nCOMPOSE_PROJECT_NAME=mine\n")
    assert compose.env(tmp_path, "o/r", 7) == {}
    (tmp_path / ".env").unlink()
    (tmp_path / "compose.yaml").write_text("name: mine\nservices: {}\n")
    assert compose.env(tmp_path, "o/r", 7) == {}
