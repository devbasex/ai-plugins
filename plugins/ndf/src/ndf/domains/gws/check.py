"""gws の確認（`ndf gws check`）: gws の有無と認証の状態を確かめ、gws の状態と次の手を返す。

| 状態 | status | 終了コード | 次の手 |
| --- | --- | --- | --- |
| authenticated | ok | 0 | 操作へ進む |
| missing | gate | 10 | 承認資料を示して同意を求め、同意を得たら `--install` で打ち直す（routes の approved） |
| unauthenticated | gate | 11 | 利用者に `gws auth login` を頼み、終えたら打ち直す（routes の retry） |
| uninstallable | stopped | 3 | npm（Node.js）を入れてから打ち直す |

- 導入の同意のフラグ（`--install`）があるときだけ `npm install -g @googleworkspace/cli` を打つ（利用者の環境へ入れるため）。`sudo` を打たず、PATH と
  設定のファイルを書き換えない
- gws のサブコマンドは `auth status` だけを打つ。読み取りと認証済みかの判定は records の gws の部品が持ち、結果へ写すのは
  3 つのキーだけである。資格情報のファイルは開かない（秘密を読まない）
- 状態を決められない（`auth status` を読めない）ときは `stopped`（invalid）で返し、未認証に倒さない
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping
from typing import Any, Optional

from ndf import identity
from ndf.contracts import exit_codes, limits, result
from ndf.domains.gws import GwsStop, Outcome, call, login_request, material, unauthenticated_gate
from ndf.domains.gws import report_decide as rd
from ndf.domains.records import gws as records_gws

PACKAGE = "@googleworkspace/cli"
PACKAGE_URL = "https://www.npmjs.com/package/@googleworkspace/cli"
# npm の後ろに付ける引数
INSTALL_ARGS = ("install", "-g", PACKAGE)
# 上限の設定（contracts/limits/）の名前
CALL_LIMIT = "google-workspace.call"
INSTALL_LIMIT = "google-workspace.install"
# 利用者に `gws auth login` を頼む案内の文
_LOGIN = login_request("`ndf gws check`")


def run(tool: str, install: bool) -> Outcome:
    """gws の有無・npm の有無・導入の同意のフラグから次の処理を選び、gws の確認の結果と終了コードを返す。"""
    if shutil.which("gws"):
        return _report(tool)
    npm = shutil.which("npm")
    if not npm:
        raise GwsStop(
            "precondition",
            "gws も npm も PATH に無く、gws を導入できない",
            summary="gws も npm も PATH に無い。npm（Node.js）を入れてから `ndf gws check` を打ち直す",
            metrics={"state": rd.UNINSTALLABLE},
        )
    if not install:
        return _present(tool, npm)
    _install(npm)
    if not shutil.which("gws"):
        bin_dir = _npm_location(npm, "`npm prefix -g` の bin", sub="/bin")
        raise GwsStop(
            "unknown",
            "gws を入れたが PATH に見つからない",
            summary=f"gws を入れたが PATH に見つからない。{bin_dir} を PATH へ足すよう利用者に案内する（NDF は PATH も設定のファイルも書き換えない）",
        )
    return _report(tool)


def _report(tool: str) -> Outcome:
    """認証の状態を読み、records の gws の部品の判定で authenticated か unauthenticated の結果を組む。"""
    status = _read_status()
    # 結果へ写すのは 3 つのキーだけ（ほかのキーは写さない）
    keys = records_gws.public_keys(status)
    if records_gws.authenticated(status):
        return result.result(tool, result.OK, "gws は認証済み", metrics={"state": rd.AUTHENTICATED, **keys}), exit_codes.first_code(
            result.OK
        )
    return unauthenticated_gate(tool, _unauthenticated_summary(keys), ("gws", "check"), metrics=keys)


def _read_status() -> dict[str, Any]:
    """`gws auth status` を読む。読めなければ標準エラーの末尾を添えて `GwsStop`（invalid）。"""
    try:
        return records_gws.auth_status(CALL_LIMIT)
    except records_gws.GwsError as exc:
        stderr = rd.tail(exc.stderr)
        items = [{"name": "gws auth status の標準エラーの末尾", "result": "stderr", "detail": stderr}] if stderr else None
        raise GwsStop("invalid", f"gws の認証の状態を読めない: {exc}", items=items) from exc


def _unauthenticated_summary(keys: Mapping[str, Any]) -> str:
    """未認証の案内の文。OAuth クライアントが無ければ、その用意を先に案内する。"""
    if not keys["client_config_exists"]:
        return (
            "gws はあるが未認証で、OAuth クライアントが無い。先に `gws auth setup`（gcloud が要る）か、OAuth クライアントの "
            "client_secret.json の用意を利用者に案内する。そのうえで " + _LOGIN
        )
    return "gws はあるが未認証。" + _LOGIN


def _present(tool: str, npm: str) -> Outcome:
    """導入の承認資料を書き、missing の承認ゲートの結果を組む。"""
    where = _npm_location(npm, "`npm prefix -g` が示す場所（値を読めなかった）", note="（`npm prefix -g` の値）")
    text = material.render(package=PACKAGE, package_url=PACKAGE_URL, command=("npm", *INSTALL_ARGS), where=where)
    try:
        path = material.write(text, identity.load().state_dir)
    except OSError as exc:
        raise GwsStop("unknown", f"導入の承認資料を書けない: {exc}") from exc
    routes = {"approved": result.command("gws", "check", "--install"), "rejected": None}
    summary = "gws が PATH に無い。承認資料を示して導入の同意を求める（同意を得たら routes の approved、断られたら止まる）"
    out = result.result(tool, result.GATE, summary, metrics={"state": rd.MISSING}, presentation_path=str(path), routes=routes)
    return out, exit_codes.first_code(result.GATE)


def _install(npm: str) -> None:
    """`npm install -g @googleworkspace/cli` を 1 回打つ。失敗したら止まる（`sudo` で打ち直さない）。"""
    no_sudo = "出力を利用者に示して止まる。sudo で打ち直さない"
    done = call([npm, *INSTALL_ARGS], INSTALL_LIMIT, "npm install -g", summary=no_sudo)
    if done.returncode != 0:
        raise GwsStop(
            "unknown",
            f"npm install -g が終了コード {done.returncode} で終わった",
            summary=f"npm install -g が終了コード {done.returncode} で終わった。{no_sudo}",
            items=[{"name": "npm の出力の末尾", "result": "failed", "detail": rd.output_tail(done.stdout, done.stderr)}],
        )


def _npm_location(npm: str, fallback: str, *, sub: str = "", note: str = "") -> str:
    """npm の全体インストールの保存先を示す文（`` `<保存先><sub>`<note> ``）。保存先を読めなければ `fallback`。"""
    prefix = _npm_prefix(npm)
    return f"`{prefix}{sub}`{note}" if prefix else fallback


def _npm_prefix(npm: str) -> Optional[str]:
    """npm の全体インストールの保存先（読むだけ）。読めなければ None。"""
    try:
        done = subprocess.run([npm, "prefix", "-g"], capture_output=True, text=True, timeout=limits.seconds(CALL_LIMIT), check=False)
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: 読めない保存先は承認資料と案内の文を変えるだけ
        return None
    out = done.stdout.strip()
    return out if done.returncode == 0 and out else None
