"""`ndf self` が利用者のファイル・秘密・保存先を壊さないことの確かめ（#5214、PR 5245 のレビューの r1-1〜r2-3）。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from self_support import last_result, put

from ndf import cli, identity
from ndf.domains.entry import cli as entry_cli, place as places


# 差し替える前の本物（出力の読み取りだけを確かめる）
REAL_FILE_ACL = places.mac_file_acl_free


@pytest.fixture(autouse=True)
def no_mac_ls(monkeypatch):
    """macOS の ACL の判定（実物の /bin/ls）を既定で差し替え、呼ばれたパスを記録する。確かめたいテストは上書きする。"""
    calls = {"acl": [], "tmp": []}
    monkeypatch.setattr(places, "mac_acl_free", lambda real: calls["acl"].append(real) or True)
    monkeypatch.setattr(places, "mac_file_acl_free", lambda tmp: calls["tmp"].append(tmp) or True)
    return calls


def test_self_is_dispatched_before_the_state_dir_is_prepared(monkeypatch):
    # r1-1: `ndf self` は状態の保存先を用意しない（`--dry-run` と `status` が保存先を退避・作成しない）
    monkeypatch.setattr(identity, "prepare_state_dir", lambda ident: pytest.fail("状態の保存先を用意した"))
    calls = []
    monkeypatch.setattr(entry_cli, "main", lambda argv: calls.append(argv) or 0)
    assert cli.main(["self", "status"]) == 0 and cli.main(["self", "install", "--dry-run"]) == 0
    assert calls == [["status"], ["install", "--dry-run"]]


@pytest.mark.parametrize(
    "stderr",
    [
        "error: Failed to fetch: `https://alice:pa55w0rd-xyz@pypi.example.com/simple/?access_token=tok-abc123`\n",
        "error: invalid value 'alice:pa55w0rd-xyz@pypi.example.com:99999' for '--index <INDEX>': invalid port number\n",
        "warning: x\n  caused by: pa55w0rd-xyz\n",
    ],
)
def test_uv_error_does_not_copy_uv_diagnostics(tmp_path, stderr):
    # r1-2・r6-2: uv の診断は形が決まらず伏せきれないので転記しない
    # r7-1: uv を直に打たせず、実際に使った保存先と、オーナーの確かめを通る ndf self の打ち直しを案内する
    place = places.Place(tmp_path / "tools", tmp_path / "bin", tmp_path / "python", tmp_path / "ndf.sh", (), tmp_path / "l", None)
    rerun = "/p/bin/ndf self install"
    got = entry_cli._uv_error(subprocess.CompletedProcess(["/usr/bin/uv", "tool", "install"], 2, "", stderr), place, rerun)
    assert "pa55w0rd-xyz" not in got and "alice" not in got and "tok-abc123" not in got
    assert "終了コード 2" in got and all(str(d) in got for d in (tmp_path / "tools", tmp_path / "bin", tmp_path / "python"))
    assert f"{rerun} を打ち直す" in got and "uv tool" not in got


@pytest.mark.parametrize(
    ("argv", "tail"),
    [
        (["install"], "self install"),
        (["install", "--dry-run", "--no-claude-function"], "self install --dry-run --no-claude-function"),
        (["uninstall", "--dry-run"], "self uninstall --dry-run"),
    ],
)
def test_rerun_line_keeps_the_subcommand_and_options(argv, tail):
    # r8-6: 打ち直しの案内は元のサブコマンドとオプションを保つ（予告のつもりが実際に変える・claude 関数が入るのを防ぐ）
    assert entry_cli._rerun_line(entry_cli._parser().parse_args(argv)) == f"{entry_cli._rerun_command()} {tail}"


def test_ndf_sh_with_commands_after_the_path_is_not_shipped(tmp_path):
    # r1-5: 実行ファイルの保存先の代入は、引用した 1 つの絶対パスだけを配った形とみなす
    lines = places.rc_body(tmp_path / "a b", True).splitlines()
    sh = put(tmp_path / "ndf.sh", "\n".join(lines) + "\n")
    assert places.shipped_form(sh, "ndf.sh") == (True, 0)
    for tail in ["; export EVIL=1", " && curl x", "'$(id)'"]:
        put(sh, "\n".join([lines[0], lines[1] + tail, *lines[2:]]) + "\n")
        assert places.shipped_form(sh, "ndf.sh")[0] is False, tail
    put(sh, "\n".join([lines[0], "_ndf_bin=relative/bin", *lines[2:]]) + "\n")
    assert places.shipped_form(sh, "ndf.sh")[0] is False


@pytest.mark.parametrize("case", ["link", "content"])
def test_owner_marker_must_be_ndf_regular_file(devbase, case):
    # r1-6: owner.json は NDF が書いた中身の通常のファイルのときだけ、.ndf を NDF のものとみなす
    rc, _ = devbase
    top = rc / ".ndf"
    top.mkdir()
    if case == "link":
        good = put(rc / "elsewhere.json", json.dumps({"by": "ndf self install"}))
        (top / "owner.json").symlink_to(good)
    else:
        put(top / "owner.json", "{}")
    assert places.dir_owner(places.self_place(dict(os.environ))) == "other"


def test_recorded_python_outside_the_own_dir_is_not_removed(devbase, box, capsys):
    # r1-6: 記録の名前は NDF が作る直下の名前だけ。`..` を含む名前の先は消さない
    rc, _ = devbase
    entry_cli.main(["install"])
    victim = box / "victim"
    put(victim / "keep.txt", "mine\n")
    st = os.stat(victim)
    record = rc / ".ndf" / "python.json"
    data = json.loads(record.read_text())
    data["installed"].append({"name": "../../../victim", "dev": st.st_dev, "ino": st.st_ino})
    record.write_text(json.dumps(data))
    capsys.readouterr()
    entry_cli.main(["uninstall"])
    assert (victim / "keep.txt").exists()


def test_python_dir_that_is_a_link_is_not_followed(devbase, box, capsys):
    # r1-6: `.ndf/python` 自体がリンクなら、その先の中身を消さず、導入もしない
    rc, uv = devbase
    entry_cli.main(["install"])
    home = uv.named("tool install")[0][1]["python_home"]
    moved = box / "moved"
    (rc / ".ndf" / "python").rename(moved)
    (rc / ".ndf" / "python").symlink_to(moved)
    capsys.readouterr()
    entry_cli.main(["uninstall"])
    assert (moved / home.name).is_dir()
    assert entry_cli.main(["install"]) != 0
    assert last_result(capsys)["out"]["cause"]["kind"] == "precondition"


def test_rc_removal_keeps_other_bytes_and_drops_crlf_line(plain, capsys):
    # r1-7: UTF-8 でないバイトと CRLF の行を、管理の 1 行を除いた後もそのまま残す。CRLF の管理の行も除く
    home, _ = plain
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    line = places.rc_line(sh).encode()
    bashrc = home / ".bashrc"
    bashrc.write_bytes(b"export A=\xff\xfe\r\n" + line + b"\r\nalias b=c\r\n")
    capsys.readouterr()
    entry_cli.main(["uninstall"])
    assert bashrc.read_bytes() == b"export A=\xff\xfe\r\nalias b=c\r\n"


def test_rc_saved_by_an_editor_after_reading_is_not_overwritten(plain, monkeypatch, capsys):
    # r1-8: 読んだ後に rc が置き換わったら、古い本文を書き戻さずに残す
    home, _ = plain
    entry_cli.main(["install"])
    bashrc = home / ".bashrc"
    saved = bashrc.read_text() + "export NEW=1\n"
    real = places._acl_free

    def editor_saves(path, seen):
        if path == bashrc:
            put(home / "saved.tmp", saved)
            os.replace(home / "saved.tmp", bashrc)
        return real(path, seen)

    monkeypatch.setattr(places, "_acl_free", editor_saves)
    capsys.readouterr()
    entry_cli.main(["uninstall"])
    assert bashrc.read_text() == saved
    assert any(i["path"] == str(bashrc) and i["action"] == "kept" for i in last_result(capsys)["out"]["items"])


@pytest.mark.parametrize("platform", ["linux", "macos"])
def test_new_ndf_sh_is_0600_and_existing_mode_and_group_are_kept(devbase, monkeypatch, capsys, platform, no_mac_ls):
    # r1-9: 新しい ndf.sh は 0600。置き直すときは元の権限と所有グループを保つ
    # r5-4・r6-1: macOS の ACL の判定は差し替え、実物の /bin/ls を起動しない（Linux では呼ばない）
    if platform == "macos":
        monkeypatch.delattr(os, "listxattr", raising=False)
    rc, _ = devbase
    entry_cli.main(["install"])
    sh = rc / "ndf.sh"
    assert sh.stat().st_mode & 0o777 == 0o600
    sh.chmod(0o640)
    assert entry_cli.main(["install", "--dry-run", "--no-claude-function"]) == 0
    entry_cli.main(["install", "--no-claude-function"])
    assert sh.stat().st_mode & 0o777 == 0o640 and "function claude" not in sh.read_text()
    # macOS: 新しく置くときは作った一時ファイルを 1 回、置き直しは表示と変える時で使い回して ndf.sh を見る
    assert set(no_mac_ls["acl"]) == ({sh} if platform == "macos" else set())
    assert len(no_mac_ls["tmp"]) == (1 if platform == "macos" else 0)


def test_same_ndf_sh_is_left_as_is_without_acl_check(devbase, monkeypatch, capsys):
    # r7-3・r8-8: 今の ndf.sh が置く中身と同じなら書き換えず、macOS でも ACL を確かめる /bin/ls を起動しない
    # 初めての導入の前から macOS として差し替え、準備でも実物の /bin/ls を起動しない
    rc, _ = devbase
    monkeypatch.delattr(os, "listxattr", raising=False)
    entry_cli.main(["install"])
    sh = rc / "ndf.sh"
    ident = os.stat(sh).st_ino
    monkeypatch.setattr(places, "mac_acl_free", lambda real: pytest.fail("同じ中身の ndf.sh で既存の ACL を確かめた"))
    monkeypatch.setattr(places, "mac_file_acl_free", lambda tmp: pytest.fail("同じ中身の ndf.sh で一時ファイルを作った"))
    capsys.readouterr()
    assert entry_cli.main(["install", "--dry-run"]) == 0 and entry_cli.main(["install"]) == 0
    assert os.stat(sh).st_ino == ident
    assert any(i["path"] == str(sh) and i["action"] == "placed" for i in last_result(capsys)["out"]["items"])


def test_same_ndf_sh_of_another_owner_is_not_registered(plain, monkeypatch, capsys):
    # r8-1: 中身が同じでも、オーナーが自分でない ndf.sh を起動ファイルから読ませない（書き換えを省く判定と分ける）
    home, _ = plain
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    bashrc = home / ".bashrc"
    bashrc.write_text("export A=1\n")
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    capsys.readouterr()
    entry_cli.main(["install"])
    assert places.rc_line(sh) not in bashrc.read_text()
    assert {"path": str(sh), "action": "kept", "reason": places.KEEP_SH} in last_result(capsys)["out"]["items"]


def test_new_ndf_sh_that_inherits_an_acl_on_macos_is_not_published(devbase, monkeypatch, capsys):
    # r7-2・r8-2〜r8-4: macOS では実際に作った一時ファイルが ACL を受け継いでいれば、新しい ndf.sh を公開しない
    rc, _ = devbase
    monkeypatch.delattr(os, "listxattr", raising=False)
    monkeypatch.setattr(places, "mac_file_acl_free", lambda tmp: False)
    entry_cli.main(["install"])
    assert not (rc / "ndf.sh").exists() and not [p for p in rc.iterdir() if p.name.endswith(".tmp")]
    assert {"path": str(rc / "ndf.sh"), "action": "kept", "reason": places.KEEP_NEW_SH} in last_result(capsys)["out"]["items"]


def test_mac_file_acl_free_reads_the_plus_of_the_temporary_file(tmp_path, monkeypatch):
    # r8-2: 一時ファイルそのものの `ls -lde` の権限の欄で、受け継いだ ACL（`+`）を見る（子のプロセスは起動しない）
    tmp = str(tmp_path / ".ndf.sh.x.tmp")
    for mode, want in (("-rw-------", True), ("-rw-------+", False), ("odd", None)):
        body = f"{mode} 1 u  staff  10 Dec  1 10:00 {tmp}\n"
        monkeypatch.setattr(places.subprocess, "run", lambda argv, b=body, **k: subprocess.CompletedProcess(argv, 0, b, ""))
        assert REAL_FILE_ACL(tmp) is want, mode


def test_ndf_sh_with_an_acl_on_macos_is_kept(devbase, monkeypatch, capsys):
    # r6-1: macOS で ACL のある ndf.sh は、置き換えると ACL（書き込みの拒否など）が外れるので残す
    rc, _ = devbase
    entry_cli.main(["install"])
    sh = rc / "ndf.sh"
    before = sh.read_text()
    monkeypatch.delattr(os, "listxattr", raising=False)
    monkeypatch.setattr(places, "mac_acl_free", lambda real: real != sh)
    capsys.readouterr()
    entry_cli.main(["install", "--no-claude-function"])
    assert sh.read_text() == before
    assert {"path": str(sh), "action": "kept", "reason": places.KEEP_SH} in last_result(capsys)["out"]["items"]


@pytest.mark.parametrize("case", ["saved", "appeared"])
def test_ndf_sh_saved_after_judging_is_not_overwritten(devbase, monkeypatch, capsys, case):
    # r5-1: 判定の後に利用者が保存した ndf.sh（新しく置くと判定した後に現れたものも）を、置き換える直前に確かめ直して残す
    rc, _ = devbase
    sh = rc / "ndf.sh"
    if case == "saved":
        entry_cli.main(["install"])
    mine = "# 利用者が保存した中身\n"
    real = places.signals.replace_text

    def user_saves(path, text, **kw):
        if path == sh:
            put(rc / "saved.tmp", mine)
            os.replace(rc / "saved.tmp", sh)
        return real(path, text, **kw)

    monkeypatch.setattr(places.signals, "replace_text", user_saves)
    capsys.readouterr()
    entry_cli.main(["install", "--no-claude-function"])
    assert sh.read_text() == mine
    assert {"path": str(sh), "action": "kept", "reason": places.CHANGED} in last_result(capsys)["out"]["items"]


@pytest.mark.parametrize("body", ["broken", "link", "bad-item", "bad-pending"])
def test_unverifiable_python_record_is_kept_and_install_stops(devbase, box, capsys, body):
    # r5-2: python.json を確かめられなければ上書きせず、Python の保存先を作る前に止まる
    rc, uv = devbase
    entry_cli.main(["install"])
    record = rc / ".ndf" / "python.json"
    if body == "broken":
        record.write_text("{not json")
    elif body in ("bad-item", "bad-pending"):
        # r6-4: 項目が 1 つでも NDF の書く形でなければ、記録を確かめられないものとする
        data = json.loads(record.read_text())
        data["installed" if body == "bad-item" else "pending"] = [{"name": 3}] if body == "bad-item" else {"name": "x"}
        record.write_text(json.dumps(data))
    else:
        record.unlink()
        record.symlink_to(put(box / "elsewhere.json", json.dumps({"installed": []})))
    before = os.readlink(record) if body == "link" else record.read_text()
    dirs = sorted(p.name for p in (rc / ".ndf" / "python").iterdir())
    calls = len(uv.named("tool install"))
    capsys.readouterr()
    assert entry_cli.main(["install"]) != 0
    assert last_result(capsys)["out"]["cause"]["kind"] == "precondition"
    assert (os.readlink(record) if body == "link" else record.read_text()) == before
    assert sorted(p.name for p in (rc / ".ndf" / "python").iterdir()) == dirs and len(uv.named("tool install")) == calls


def test_ndf_sh_of_another_owner_is_kept(devbase, monkeypatch, capsys):
    # r1-9: 所有者が自分でない ndf.sh は置き換えない
    rc, _ = devbase
    entry_cli.main(["install"])
    before = (rc / "ndf.sh").read_text()
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    capsys.readouterr()
    entry_cli.main(["install", "--no-claude-function"])
    out = last_result(capsys)["out"]
    assert (rc / "ndf.sh").read_text() == before
    assert any(i["path"] == str(rc / "ndf.sh") and i["action"] == "kept" for i in out["items"])


def test_writes_do_not_follow_a_link_at_the_old_temporary_name(devbase, box, capsys):
    # r1-10: ndf.sh・python.json・self.json の書き込みは、予測できる一時の名前のリンクをたどって別のファイルを切り詰めない
    rc, _ = devbase
    entry_cli.main(["install"])
    victim = put(box / "victim.txt", "keep\n")
    for target in (rc / "ndf.sh", rc / ".ndf" / "python.json"):
        target.with_name(f".{target.name}.{os.getpid()}.tmp").symlink_to(victim)
    capsys.readouterr()
    assert entry_cli.main(["install", "--no-claude-function"]) == 0
    assert victim.read_text() == "keep\n" and "function claude" not in (rc / "ndf.sh").read_text()


def test_self_json_write_does_not_follow_a_link(plain, box, capsys):
    home, _ = plain
    victim = put(box / "victim.txt", "keep\n")
    record = home / ".config" / "ndf" / "self.json"
    record.parent.mkdir(parents=True)
    record.with_name(f".self.json.{os.getpid()}.tmp").symlink_to(victim)
    entry_cli.main(["install"])
    assert victim.read_text() == "keep\n" and record.exists()


@pytest.mark.parametrize("case", ["absent", "foreign"])
def test_status_does_not_run_uv_in_an_unowned_ndf_dir(devbase, capsys, case):
    # r1-12: devbase で .ndf が NDF のものと確かめられなければ、uv を打たず（.lock を作らず）確かめられる項目だけを出す
    rc, uv = devbase
    if case == "foreign":
        put(rc / ".ndf" / "notes.txt", "mine\n")
    before = sorted(p.name for p in rc.rglob("*"))
    assert entry_cli.main(["status"]) == 0
    out = last_result(capsys)["out"]
    assert uv.calls == [] and sorted(p.name for p in rc.rglob("*")) == before
    assert any(i["path"] == str(rc / "ndf.sh") for i in out["items"])


def test_status_takes_ndf_only_from_the_ndf_cli_group(devbase, capsys, monkeypatch):
    # r1-13: ndf-cli の見出しから次の見出しまでの `- ndf` だけを採る
    rc, uv = devbase
    entry_cli.main(["install"])
    tool = rc / ".ndf" / "tools" / "ndf-cli"
    other = rc / ".ndf" / "bin" / "ndf"
    listing = f"ndf-cli v1.0.0 ({tool})\n- ndf-extra ({tool}/x)\nother v2.0 ({rc}/other)\n- ndf ({other})\n"
    monkeypatch.setattr(entry_cli, "run_uv", lambda args, place, environ, home=None: subprocess.CompletedProcess(args, 0, listing, ""))
    capsys.readouterr()
    entry_cli.main(["status"])
    items = last_result(capsys)["out"]["items"]
    assert items[0]["action"] == "absent" and items[0]["path"] != str(other)


def test_failed_uv_uninstall_keeps_shell_settings_in_devbase(devbase, capsys):
    # r2-2: uv の撤去が失敗して導入が残れば、それが使う ndf.sh を外さない
    rc, uv = devbase
    entry_cli.main(["install"])
    uv.fail = "tool uninstall"
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    assert (rc / "ndf.sh").exists() and (rc / ".ndf" / "tools" / "ndf-cli").exists() and (rc / ".ndf" / "bin" / "ndf").is_symlink()
    assert {"path": str(rc / "ndf.sh"), "action": "kept", "reason": entry_cli.KEEP_SHELL} in out["items"]


def test_failed_uv_uninstall_keeps_rc_line_outside_devbase(plain, capsys):
    home, uv = plain
    put(home / ".bashrc", "export A=1\n")
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    uv.fail = "tool uninstall"
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    assert sh.exists() and places.rc_line(sh) in (home / ".bashrc").read_text()


def test_recheck_reports_busy_uv_lock(box, monkeypatch):
    # uv の錠をほかの処理が持っていれば、待たずに止まる（錠の取り方を filelock の記述子の錠へ寄せた後も同じ）
    place = places.Place(box / "tools", box / "bin", None, box / "ndf.sh", (), box / "l", None)
    before = entry_cli.uv_snapshot(place, places.receipt_of(place.tool_dir))
    monkeypatch.setattr(entry_cli, "lock_descriptor", lambda fd, blocking=True: False)
    with pytest.raises(entry_cli.Stop) as stop:
        entry_cli.recheck_uv(place, before)
    assert "使用中" in str(stop.value)


def test_group_writable_ndf_sh_is_not_registered(plain, capsys):
    # r9-1: オーナーが自分で ACL が無くても、グループかほかの利用者が書き込める ndf.sh は起動ファイルから読ませない
    home, _ = plain
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    bashrc = home / ".bashrc"
    bashrc.write_text("export A=1\n")
    sh.chmod(0o664)
    capsys.readouterr()
    entry_cli.main(["install"])
    assert places.rc_line(sh) not in bashrc.read_text()
    assert {"path": str(sh), "action": "kept", "reason": places.KEEP_SH_WRITABLE} in last_result(capsys)["out"]["items"]


@pytest.mark.parametrize("line_left", [True, False])
def test_same_ndf_sh_on_macos_checks_acl_only_when_a_line_is_added(plain, monkeypatch, capsys, no_mac_ls, line_left):
    # r9-2・r9-5: macOS で中身が同じ ndf.sh は、起動ファイルへ 1 行を足すと決めた読み取りのときだけ ACL を確かめ、だめなら足さない
    # 確かめる /bin/ls は、変える前の表示と変える時で使い回して 1 回だけ起動する
    home, _ = plain
    monkeypatch.delattr(os, "listxattr", raising=False)
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    bashrc = home / ".bashrc"
    if not line_left:
        bashrc.write_text("export A=1\n")
    checked = []
    monkeypatch.setattr(places, "mac_file_acl_free", lambda path: checked.append(path) or False)
    capsys.readouterr()
    entry_cli.main(["install"])
    items = last_result(capsys)["out"]["items"]
    if line_left:
        assert checked == [] and any(i["path"] == str(sh) and i["action"] == "placed" for i in items)
    else:
        assert checked == [str(sh)] and places.rc_line(sh) not in bashrc.read_text()
        assert {"path": str(sh), "action": "kept", "reason": places.KEEP_SH} in items


def test_ndf_sh_check_that_fails_with_oserror_keeps_it(plain, monkeypatch, capsys):
    # r9-3: 同じ中身の ndf.sh でも、確かめる途中の OSError（一時的に見えない）は例外で止めず kept で返す
    home, _ = plain
    entry_cli.main(["install"])

    def gone(real, seen):
        raise FileNotFoundError(str(real))

    monkeypatch.setattr(places, "_acl_free", gone)
    capsys.readouterr()
    assert entry_cli.main(["install"]) == 0
    sh = home / ".config" / "ndf" / "ndf.sh"
    assert {"path": str(sh), "action": "kept", "reason": places.KEEP_SH} in last_result(capsys)["out"]["items"]


def test_new_ndf_sh_whose_acl_cannot_be_checked_does_not_suggest_removing_acls(devbase, monkeypatch, capsys):
    # r9-6: 確かめられなかったときは、ACL を外す案内でなく、確かめられなかったことを出す
    rc, _ = devbase
    monkeypatch.delattr(os, "listxattr", raising=False)
    monkeypatch.setattr(places, "mac_file_acl_free", lambda tmp: None)
    entry_cli.main(["install"])
    item = {"path": str(rc / "ndf.sh"), "action": "kept", "reason": places.KEEP_NEW_SH_UNKNOWN}
    assert not (rc / "ndf.sh").exists() and item in last_result(capsys)["out"]["items"]


def test_preview_of_a_new_ndf_sh_says_the_acl_is_checked_when_placing(devbase, capsys):
    # r9-4: 一時ファイルを作るまで決まらない条件は、予告の項目と表示の最後の注記で「置く時に確かめる」と示す
    rc, _ = devbase
    assert entry_cli.main(["install", "--dry-run"]) == 0
    got = last_result(capsys)
    item = next(i for i in got["out"]["items"] if i["path"] == str(rc / "ndf.sh"))
    assert item["action"] == "placed" and item["reason"].endswith(places.NEW_SH_PENDING)
    assert entry_cli.UNLINK_NOTE in got["err"]


def test_login_file_linked_to_bashrc_gets_one_line(plain, capsys):
    # r10-1: ログイン用のファイルが .bashrc を指すリンクなら、同じ実体として 1 回だけ読み、1 行だけ足す
    home, _ = plain
    bashrc = put(home / ".bashrc", "export A=1\n")
    (home / ".bash_profile").symlink_to(bashrc)
    entry_cli.main(["install"])
    line = places.rc_line(home / ".config" / "ndf" / "ndf.sh")
    assert bashrc.read_text().splitlines().count(line) == 1


def test_rc_saved_after_reading_is_not_appended_to(plain, monkeypatch, capsys):
    # r10-2: 読んだ後に利用者が末尾に改行の無い内容で保存したら、既存の最終行に続けて書かず残す
    home, _ = plain
    bashrc = put(home / ".bashrc", "export A=1\n")
    real = places.legacy._read_nofollow
    saved = "export B=2"
    reads = []

    def read_then_user_saves(path, dir_fd=None):
        got = real(path, dir_fd)
        if Path(path) == bashrc:
            reads.append(path)
            if len(reads) == 2:  # 1 回目は変える前の表示、2 回目が追記するステップの読み取り
                put(home / "saved.tmp", saved)
                os.replace(home / "saved.tmp", bashrc)
        return got

    monkeypatch.setattr(places.legacy, "_read_nofollow", read_then_user_saves)
    entry_cli.main(["install"])
    assert bashrc.read_text() == saved
    assert any(i["path"] == str(bashrc) and i["action"] == "kept" for i in last_result(capsys)["out"]["items"])


def test_same_ndf_sh_replaced_during_the_deferred_check_is_not_registered(plain, monkeypatch, capsys):
    # r10-3: macOS で後回しにした確かめは、本文を読んだ実体と権限を確かめた実体が同じかを見て、違えば 1 行を足さない
    home, _ = plain
    monkeypatch.delattr(os, "listxattr", raising=False)
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    bashrc = home / ".bashrc"
    bashrc.write_text("export A=1\n")
    body = sh.read_text()

    def swapped(path):
        put(sh.with_name("swap.tmp"), body, 0o600)
        os.replace(sh.with_name("swap.tmp"), sh)
        return True

    monkeypatch.setattr(places, "mac_file_acl_free", swapped)
    capsys.readouterr()
    entry_cli.main(["install"])
    assert places.rc_line(sh) not in bashrc.read_text()
    assert {"path": str(sh), "action": "kept", "reason": places.CHANGED} in last_result(capsys)["out"]["items"]


def test_unreadable_rc_guidance_also_needs_the_acl_check(plain, monkeypatch, capsys):
    # r10-4: 読めない起動ファイルへ手で足す案内も、macOS で同じ中身の ndf.sh の ACL を確かめてから出す
    home, _ = plain
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    bashrc = home / ".bashrc"
    bashrc.unlink()
    bashrc.mkdir()  # 通常のファイルでないので読めない
    monkeypatch.delattr(os, "listxattr", raising=False)
    monkeypatch.setattr(places, "mac_file_acl_free", lambda path: False)
    capsys.readouterr()
    entry_cli.main(["install"])
    items = last_result(capsys)["out"]["items"]
    assert {"path": str(sh), "action": "kept", "reason": places.KEEP_SH} in items
    assert not any("手で足す" in i["reason"] for i in items)


def test_reused_ndf_sh_on_macos_checks_only_its_own_acl(plain, monkeypatch, capsys):
    # r11-1: そのまま読ませる ndf.sh は、ファイル自体の ACL だけを見る（親の file_inherit は置き換えないので関係しない）
    home, _ = plain
    monkeypatch.delattr(os, "listxattr", raising=False)
    entry_cli.main(["install"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    bashrc = home / ".bashrc"
    bashrc.write_text("export A=1\n")
    monkeypatch.setattr(places, "mac_acl_free", lambda real: pytest.fail("親の継承の指定まで見た"))
    capsys.readouterr()
    entry_cli.main(["install"])
    assert places.rc_line(sh) in bashrc.read_text().splitlines()


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("dry", [True, False])
def test_hardlinked_login_file_is_listed_with_the_line_it_gets(plain, capsys, dry, hidden):
    # r11-2・r12-1: ハードリンクで同じ実体を指す起動ファイルは 1 回だけ追記し、予告と結果には両方のパスを出す
    # r13-1: 起動ファイルの候補の外の名前とも共有する実体には足さず、候補の両方のパスに手で足す案内を出す
    home, _ = plain
    bashrc = put(home / ".bashrc", "export A=1\n")
    profile = home / ".bash_profile"
    os.link(bashrc, profile)
    if hidden:
        os.link(bashrc, home / "other-shell-rc")
    entry_cli.main(["install", *(["--dry-run"] if dry else [])])
    items = {i["path"]: i for i in last_result(capsys)["out"]["items"]}
    line = places.rc_line(home / ".config" / "ndf" / "ndf.sh")
    if hidden:
        for path in (bashrc, profile):
            assert items[str(path)] == {"path": str(path), "action": "kept", "reason": f"{places.KEEP_RC_HIDDEN_LINK}: {line}"}
        assert line not in bashrc.read_text().splitlines()
        return
    assert items[str(bashrc)]["action"] == items[str(profile)]["action"] == "placed"
    assert items[str(profile)]["reason"] == f"{bashrc} と同じ実体。足す 1 行: {line}"
    assert bashrc.read_text().splitlines().count(line) == (0 if dry else 1)


def test_login_file_kept_in_preview_stays_kept_when_hidden_link_goes_away(plain, monkeypatch, capsys):
    # r14-1: 表示で kept とした起動ファイルは、uv の処理中に候補の外のリンクが外れても足さない（表示の範囲を超えない）
    home, _ = plain
    bashrc = put(home / ".bashrc", "export A=1\n")
    os.link(bashrc, home / ".bash_profile")
    other = home / "other-shell-rc"
    os.link(bashrc, other)
    uv_install = entry_cli._Work.uv_install

    def drop_other(self, snap):
        uv_install(self, snap)
        other.unlink()

    monkeypatch.setattr(entry_cli._Work, "uv_install", drop_other)
    entry_cli.main(["install"])
    items = {i["path"]: i for i in last_result(capsys)["out"]["items"]}
    line = places.rc_line(home / ".config" / "ndf" / "ndf.sh")
    assert items[str(bashrc)] == {"path": str(bashrc), "action": "kept", "reason": f"{places.KEEP_RC_UNSHOWN}: {line}"}
    assert line not in bashrc.read_text().splitlines()


def test_hardlinked_rc_keeps_its_link_through_install_and_uninstall(plain, capsys):
    # r12-2: 撤去は、ハードリンクで共有する起動ファイルを置き換えず（リンクが切れる）、手で消す案内を両方の名前に出す
    home, _ = plain
    bashrc = put(home / ".bashrc", "export A=1\n")
    profile = home / ".bash_profile"
    os.link(bashrc, profile)
    entry_cli.main(["install"])
    for dry in (True, False):
        capsys.readouterr()
        entry_cli.main(["uninstall", *(["--dry-run"] if dry else [])])
        items = last_result(capsys)["out"]["items"]
        for path in (bashrc, profile):
            assert {"path": str(path), "action": "kept", "reason": places.KEEP_RC_LINKED} in items
    assert os.path.samefile(bashrc, profile)
    assert bashrc.stat().st_nlink == 2


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("unmarked", "NDF のマーカーが無い（利用者のファイル）ので書かない"),
        ("edited", "配った形と違う行が 1 行ある。NDF の行を手で外す"),
        ("unwritable", places.KEEP_SH),
    ],
)
def test_ndf_sh_that_is_not_ours_or_cannot_be_written_is_kept(devbase, monkeypatch, capsys, case, reason):
    # 現状固定（#7324）: 利用者のファイル・手を加えたファイル・置き換えの OSError は、中身を変えずに kept で返す
    rc, _ = devbase
    sh = rc / "ndf.sh"
    entry_cli.main(["install"])
    if case == "unmarked":
        put(sh, "# 利用者のファイル\n")
    if case == "edited":
        put(sh, sh.read_text() + "echo mine\n")
    if case == "unwritable":

        def full(*args, **kw):
            raise OSError("No space left on device")

        monkeypatch.setattr(places, "write_keeping_owner", full)
    before = sh.read_text()
    capsys.readouterr()
    entry_cli.main(["install", "--no-claude-function"])
    assert sh.read_text() == before
    assert {"path": str(sh), "action": "kept", "reason": reason} in last_result(capsys)["out"]["items"]
