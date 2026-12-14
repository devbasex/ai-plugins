"""API キーの消費を読む管理用の資格情報（`ant` の `org:admin` のサインインか Admin API キー）と、組織の API の読み出し（#5935）。

- 資格情報は登録簿（`api-keys.json`）の `orgs.<組織>` が持つ。`profile`（`ant` のプロファイルの名前）か `admin_key`（Console で作った値）
- `ant` の設定の保存先は `<アカウントの保存先>/.ant` に分ける。`ant auth login` はサインインしたプロファイルを既定にするので、
  利用者の `ant` の既定を管理の権限に替えないためである
- 読むのは `GET /v1/organizations/api_keys`（登録したキーの `api_key_id`）と `GET /v1/organizations/analytics/cost`（消費）だけ

キーの値・トークンは、要求のヘッダーと登録簿の外へ出さない。
"""

from __future__ import annotations

import platform
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional

import httpx

from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_effective import PROFILE_DIR
from ndf.domains.relay.account_metered import PROFILE_OPT, MeteredError, key_row

API = "https://api.anthropic.com/v1/organizations"
API_VERSION = "2023-06-01"
COST_BETA = "analytics-usage-cost-2026-08-24"
POLICY = "relay.admin-api"
LOGIN_POLICY = "relay.ant-login"
ANT = "ant"
ANT_DOC = "https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart#installation"
ANT_VERSION = "2.19.0"
LOCAL_BIN = Path(".local") / "bin"  # ホームの下の導入先（sudo を使わない）
HOUR = 3600.0
SPAN = 31 * 86400.0  # 消費を 1 回で読める期間の上限


class Refused(Exception):
    """管理用の資格情報が無い・切れた・権限が無い。サインインし直すまで直らない。"""


class Unread(Exception):
    """一時的に読めない（通信の失敗・形の違う応答）。"""


class Spent(NamedTuple):
    """Analytics API の消費。`usd` は `until`（Unix 秒）までの分で、それより後は含まれていないことがある。"""

    usd: float
    until: float


def profile_of(org: str) -> str:
    return f"ndf-admin-{org}"


def _ant() -> Optional[str]:
    home = Path.home() / LOCAL_BIN / ANT
    return shutil.which(ANT) or (str(home) if home.is_file() else None)


def install_command() -> str:
    """`ant` の導入のコマンド（公式の手順。Linux はチェックサムを確かめ、sudo を使わずホームの下へ置く）。"""
    if platform.system() == "Darwin":
        return "brew install anthropics/tap/ant"
    arch = "arm64" if platform.machine() in ("aarch64", "arm64") else "amd64"
    base, name = f"https://github.com/anthropics/anthropic-cli/releases/download/v{ANT_VERSION}/ant_{ANT_VERSION}", f"linux_{arch}.tar.gz"
    return (
        f'cd "$(mktemp -d)" && curl -fsSLO "{base}_{name}" && curl -fsSL "{base}_checksums.txt" | grep "{name}" | sha256sum -c - >&2'
        f' && mkdir -p "$HOME/{LOCAL_BIN}" && tar -xzf ant_*.tar.gz -C "$HOME/{LOCAL_BIN}" {ANT}'
    )


def ensure_ant(install: bool) -> None:
    """`ant` があることを確かめる。無ければ、`install`（利用者の同意）が真のときだけ入れる。偽なら手順と出典を添えて止まる。"""
    if _ant() is not None:
        return
    command = install_command()
    if not install:
        raise MeteredError(
            "input_missing",
            f"消費を読む管理用のサインインには ant CLI が必要。導入のコマンド: {command}（出典: {ANT_DOC}）。"
            "入れてよければ --install-ant を付けて実行し直す。ant を使えなければ --admin-key で Console の Admin API キーを貼る",
        )
    try:
        done = subprocess.run(
            ["bash", "-o", "pipefail", "-c", command], stdin=subprocess.DEVNULL, stdout=2, timeout=limits.seconds(LOGIN_POLICY)
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MeteredError("precondition", f"ant CLI を入れられない（{type(exc).__name__}）。手順: {ANT_DOC}") from exc
    if done.returncode != 0 or _ant() is None:
        raise MeteredError("precondition", f"ant CLI を入れられない（終了コード {done.returncode}）。手順: {ANT_DOC}")


def _ant_env(store: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """`ant` の環境。親の認証と接続先の変数はプロファイルより優先されるので外し、設定の保存先を NDF の下に分ける。"""
    return {**{k: v for k, v in environ.items() if not k.startswith("ANTHROPIC_")}, PROFILE_DIR: str(store.absolute() / ".ant")}


def _admin_token(store: Path, environ: Mapping[str, str], profile: str) -> str:
    """プロファイルのアクセストークン（期限が近ければ `ant` が更新する）。取り出せなければ `Refused`。"""
    ant = _ant()
    if ant is None:
        raise Refused("ant CLI が無い")
    try:
        done = subprocess.run(
            [ant, "auth", "print-credentials", PROFILE_OPT, profile, "--access-token"],
            env=_ant_env(store, environ), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=limits.seconds(POLICY),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unread(f"ant を打てない（{type(exc).__name__}）") from exc
    token = done.stdout.strip()
    if done.returncode != 0 or not token:
        raise Refused(f"プロファイル {profile} のサインインが無いか切れた")
    return token


def _signed_in(store: Path, environ: Mapping[str, str], profile: str) -> bool:
    try:
        return bool(_admin_token(store, environ, profile))
    except Refused:  # noqa: NDF401 外部コマンド: サインインが無いか切れている（呼び手がサインインする）
        return False
    except Unread as exc:
        raise MeteredError("precondition", str(exc)) from exc


def sign_in(store: Path, environ: Mapping[str, str], org: str) -> str:
    """組織 `org` の管理用のプロファイルの名前。使えるサインインがあれば使い回し、無ければ `ant auth login` を打つ。

    認可の URL と案内は `ant` が標準エラーへ出し、コードは端末（標準入力）から `ant` が直に受け取る。
    """
    profile = profile_of(org)
    if _signed_in(store, environ, profile):
        return profile
    try:
        done = subprocess.run(
            [str(_ant()), "auth", "login", PROFILE_OPT, profile, "--no-browser", "--admin"],
            env=_ant_env(store, environ), stdout=2, timeout=limits.seconds(LOGIN_POLICY),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MeteredError("refused", f"管理用のサインイン（{profile}）が終わらなかった（{type(exc).__name__}）") from exc
    if done.returncode != 0 or not _signed_in(store, environ, profile):
        raise MeteredError("refused", f"管理用のサインイン（{profile}）が終わらなかった")
    return profile


def headers_of(store: Path, environ: Mapping[str, str], cred: Any) -> dict[str, str]:
    """登録簿の組織の資格情報 `cred` の認証のヘッダー。無い・切れていれば `Refused`。"""
    cred = cred if isinstance(cred, dict) else {}
    if cred.get("admin_key"):
        return {"x-api-key": str(cred["admin_key"])}
    if cred.get("profile"):
        return {"authorization": f"Bearer {_admin_token(store, environ, str(cred['profile']))}"}
    raise Refused("管理用の資格情報が無い")


def orgs(book: Mapping[str, Any]) -> Mapping[str, Any]:
    """登録簿の組織の名前 → 管理用の資格情報（`profile` か `admin_key`）。"""
    found = book.get("orgs")
    return found if isinstance(found, dict) else {}


def _admin_page(client: httpx.Client, path: str, params: Mapping[str, Any]) -> dict[str, Any]:
    try:
        resp = client.get(f"{API}/{path}", params=dict(params))
        body = resp.json() if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError) as exc:
        raise Unread(f"{path} を読めない（{type(exc).__name__}）") from exc
    if resp.status_code in (401, 403):
        raise Refused(f"{path} を断られた（HTTP {resp.status_code}）")
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise Unread(f"{path} を読めない（HTTP {resp.status_code}）")
    return body


def _client(headers: Mapping[str, str], transport: Optional[httpx.BaseTransport]) -> httpx.Client:
    common = {"anthropic-version": API_VERSION, "anthropic-beta": COST_BETA}
    return httpx.Client(transport=transport, timeout=limits.seconds(POLICY), follow_redirects=False, headers={**common, **headers})


def _hinted(hint: Any, key: str) -> bool:
    """一覧の手がかり（`sk-ant-api03-R2D...igAA`）の前後がキーの値と合うか。"""
    head, sep, tail = hint.partition("...") if isinstance(hint, str) else ("", "", "")
    return bool(sep and tail) and key.startswith(head) and key.endswith(tail)


def find_key_id(headers: Mapping[str, str], key: str, transport: Optional[httpx.BaseTransport] = None) -> str:
    """組織のキーの一覧のうち、手がかりが `key` と合う 1 本の `api_key_id`。1 本に決まらなければ `MeteredError`。"""
    found: list[str] = []
    params: dict[str, Any] = {"limit": 100, "status": "active"}
    with _client(headers, transport) as client:
        while True:
            body = _admin_page(client, "api_keys", params)
            found += [str(r["id"]) for r in body["data"] if isinstance(r, dict) and r.get("id") and _hinted(r.get("partial_key_hint"), key)]
            if not body.get("has_more") or not body.get("last_id"):
                break
            params["after_id"] = body["last_id"]
    if len(found) != 1:
        raise MeteredError(
            "refused", f"組織の API キーの一覧に、登録したキーと手がかりの合うものが {len(found)} 本ある。サインインした組織を確かめる"
        )
    return found[0]


def _floor(at: float) -> float:
    return at // HOUR * HOUR


def _cost_window(client: httpx.Client, key_id: str, start: float, end: float) -> tuple[float, Optional[float]]:
    """期間の費用（USD。応答の額はセント）と、応答の `data_refreshed_at`（期間の分がまだ 1 つも無ければ None）。"""
    params = {
        "starting_at": reg.iso_utc(start), "ending_at": reg.iso_utc(end),
        "api_key_ids[]": key_id, "group_by[]": "api_key_id", "limit": 100,
    }  # fmt: skip
    cents = 0.0
    while True:
        body = _admin_page(client, "analytics/cost", params)
        try:
            cents += sum(float(r["cost"]["amount"]) for r in body["data"])
            at = body.get("data_refreshed_at")
            refreshed = datetime.fromisoformat(at).timestamp() if at else None
        except (KeyError, TypeError, ValueError) as exc:
            raise Unread("analytics/cost の応答の形が違う") from exc
        if not body.get("has_more") or not body.get("next_page"):
            return cents / 100, refreshed
        params["page"] = body["next_page"]


def read_spent(headers: Mapping[str, str], key_id: str, start: float, now: float, transport: Optional[httpx.BaseTransport] = None) -> Spent:
    """`start` から今までのキー `key_id` の費用（クレジットを引く前）。期間は 31 日ごとに分けて読む。

    時間の刻みを指定しない集計は正時に切り下げた期間だけを含むので、`until` は応答の `data_refreshed_at` と今の正時の早いほうにする。
    """
    usd, at = 0.0, _floor(start)
    until = at
    with _client(headers, transport) as client:
        while at < _floor(now):
            end = min(at + SPAN, now)
            part, refreshed = _cost_window(client, key_id, at, end)
            usd += part
            if refreshed is None:
                break
            until = max(until, min(refreshed, _floor(end)))
            at += SPAN
    return Spent(usd, until)


def _save_link(store: Path, org: str, cred: Mapping[str, str], name: str, key_id: str) -> None:
    """登録簿へ、組織の資格情報と「API キーの名前 → 組織・`api_key_id`」を書く。"""
    with reg.locked(store, reg.BOOK_LOCK):
        book = reg.read_book(store)
        row = key_row(book, name)
        book.setdefault("orgs", {})[org] = dict(cred)
        row.update(org=org, api_key_id=key_id)
        reg.write(reg.book_path(store), book)


class Ask(NamedTuple):
    """管理用の資格情報の用意のしかた。`org` は組織の名前（省けばキーに結び付いた組織か、キーの名前）、`admin_key` は貼った Admin API キー。"""

    org: Optional[str] = None
    admin_key: Optional[str] = None
    install: bool = False


def link(store: Path, environ: Mapping[str, str], name: str, ask: Ask, transport: Optional[httpx.BaseTransport] = None) -> dict[str, Any]:
    """登録済みの API キー `name` を組織の管理用の資格情報に結び付ける（サインイン → `api_key_id` → 登録簿）。

    Admin API キーを貼らず、同じ組織の Admin API キーが登録簿にあれば、それを使い回す。"""
    book = reg.read_book(store)
    row = key_row(book, name)
    key = reg.row_key(row)
    if key is None:
        raise MeteredError("refused", f"キーの値が登録簿に無い: {name}")
    org = ask.org or row.get("org") or name
    if not reg.valid_name(org):
        raise MeteredError("invalid", "組織の名前は英小文字・数字・- と _ の 32 字まで（入力値は表示しない）")
    saved = orgs(book).get(org)
    if ask.admin_key:
        cred = {"admin_key": ask.admin_key}
    elif isinstance(saved, dict) and saved.get("admin_key"):
        cred = {"admin_key": str(saved["admin_key"])}
    else:
        ensure_ant(ask.install)
        cred = {"profile": sign_in(store, environ, org)}
    try:
        key_id = find_key_id(headers_of(store, environ, cred), key, transport)
    except (Refused, Unread) as exc:
        raise MeteredError("refused", f"組織 {org} の API キーの一覧を読めない（{exc}）") from exc
    _save_link(store, org, cred, name, key_id)
    return {"name": name, "kind": "api_key", "org": org, "profile": cred.get("profile"), "api_key_id": key_id}
