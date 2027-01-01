"""リリースの形の表と、設定のスキーマの `release.form` の列挙（#3615 の決定 1・受け入れ条件 1・13）。"""

from __future__ import annotations

import pytest

from ndf import contracts
from ndf.contracts import facts
from ndf.core import production_delivery
from ndf.domains.release import forms_decide

SCHEMA = "schemas/ndf-settings/project.schema.json"


def _schema_forms() -> set[str]:
    doc = contracts.load_json(SCHEMA)
    return set(doc["$defs"]["BranchStrategy"]["properties"]["release"]["properties"]["form"]["enum"])


def test_table_rows_match_the_schema_enum() -> None:
    """表の行の id の集合と、スキーマの列挙が一致する（片方だけに足すと落ちる）。"""
    table, schema = set(facts.ids(forms_decide.TABLE)), _schema_forms()
    assert table - schema == set(), f"表にだけある形: {sorted(table - schema)}"
    assert schema - table == set(), f"スキーマにだけある形: {sorted(schema - table)}"


@pytest.mark.parametrize("name", ["package-plugin", "service", "mobile", "procedure", "document"])
def test_supported_forms_return_their_row(name: str) -> None:
    form = forms_decide.form_of(name)
    assert form.id == name and form.supported
    section = {"branches": {"base": "develop", "production": "main"}, "release": {"form": name}}
    assert forms_decide.reach_line(forms_decide.facts_of(section, "main")).startswith(f"- 届き方: {form.label}: main へマージ")


def test_only_service_has_approve_and_only_package_plugin_has_pickup_and_no_row_has_reach() -> None:
    """#4795 の決定 1: 列 approve は自動の反映を述べる service だけ、受け取り方 pickup は package-plugin だけが持ち、列 reach は無い。"""
    rows = {fid: facts.row(forms_decide.TABLE, fid) for fid in facts.ids(forms_decide.TABLE)}
    assert {fid for fid, row in rows.items() if row.get("approve")} == {"service"}
    assert {fid for fid, row in rows.items() if row.get("pickup")} == {"package-plugin"}
    assert not [fid for fid, row in rows.items() if "reach" in row]


def test_documents_share_one_value() -> None:
    """今の NDF のスライド・文書・表計算・ページは document の 1 行で受ける。"""
    assert "スライド" in forms_decide.form_of("document").label


def test_unsupported_form_stops_with_the_name_table_and_reason() -> None:
    """受け入れ条件 13・I1: 扱わない形は形の名前・表の在りか・理由を出して止まる。"""
    with pytest.raises(forms_decide.FormUnsupported) as got:
        forms_decide.form_of("desktop")
    text = str(got.value)
    assert "desktop" in text and "release-forms.json" in text and "11.x" in text


def test_unknown_form_lists_the_known_forms() -> None:
    with pytest.raises(forms_decide.FormUnsupported, match="取れる形: package-plugin"):
        forms_decide.form_of("kiosk")


# --- #4513: 本番に届く届け先の行を 1 つ選ぶ ----------------------------------------------------------------------------------

PROD = {"target": "本番", "kind": "manual", "trigger": "手で出す", "channel": "production", "versioned": False}


@pytest.mark.parametrize(("channel", "want"), [("production", True), (None, True), ("base", False)])
def test_reaches_takes_the_production_and_the_unset_channel(channel, want):
    assert forms_decide.reaches({"channel": channel}, "production") is want
    assert forms_decide.reaches({}, "production") is True


@pytest.mark.parametrize(
    "rows",
    [
        [PROD],
        [{**PROD, "channel": "base", "target": "検証"}, PROD],
        [{**PROD, "branch": "main"}],
    ],
)
def test_production_delivery_is_the_one_row_that_reaches_production(rows):
    want = [r for r in rows if r["channel"] != "base"][0]
    assert production_delivery.production_delivery(_settings(rows)) == want


@pytest.mark.parametrize("rows", [[], [PROD, {**PROD, "target": "別"}], [{**PROD, "target": ""}], "x"])
def test_production_delivery_is_none_unless_one_row_fits_the_context(rows):
    assert production_delivery.production_delivery(_settings(rows)) is None


def _settings(rows) -> dict:
    return {"release": {"version_store": {"kind": "none"}, "deliveries": rows}}


# --- #4795: 質問と資料が問う操作（`facts_of`・`operation`）-------------------------------------------------------------

AUTO = [
    {
        "target": "main ブランチ（install.sh が取得）",
        "kind": "auto",
        "trigger": "main へのマージ",
        "branch": "main",
        "channel": "production",
    },
    {"target": "GitHub Pages のインストーラ", "kind": "auto", "trigger": "pages.yml", "branch": "main", "channel": "production"},
]
PORTAL = {"target": "社内ポータル", "kind": "manual", "trigger": "手で載せる", "channel": "production"}
STORE = {"target": "App Store", "kind": "manual", "trigger": "審査に出す", "channel": "production"}
STAGING = {"target": "クラウド検証環境", "kind": "auto", "trigger": "develop へのマージ", "channel": "base"}


def _facts(form: str = "package-plugin", tag=None, github_release: bool = False, deliveries=(), base: str = "main"):
    release = {
        "form": form,
        "version_store": {"kind": "none"},
        "tag": tag,
        "github_release": github_release,
        "deliveries": list(deliveries),
    }
    return forms_decide.facts_of({"branches": {"base": "develop", "production": "main"}, "release": release}, base)


def _op(**kw) -> str:
    return forms_decide.operation(_facts(**kw))


def test_4795_1_2_a_tag_less_release_asks_the_branch_and_every_automatic_target_without_tags() -> None:
    """受け入れ条件 1・2: tag が null で github_release が偽なら、タグ・GitHub Release を問わず、マージ先と自動の届け先をすべて問う。"""
    for form in ("package-plugin", "service"):
        got = _op(form=form, deliveries=AUTO)
        assert got == "main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）"
        assert "タグ" not in got and "GitHub Release" not in got


def test_4795_1_a_github_release_without_a_tag_is_not_asked() -> None:
    """受け入れ条件 1（github_release だけが真）: タグの書式が無ければ GitHub Release も作らないので問わない。"""
    got = _op(github_release=True, deliveries=AUTO)
    assert "GitHub Release" not in got and "タグ" not in got


def test_4795_3_ai_plugins_asks_the_merge_the_targets_and_the_tag_and_release() -> None:
    """受け入れ条件 3: tag と github_release がそろう package-plugin（ai-plugins と同じ）は、マージ先・届け先・タグと GitHub Release を含む。"""
    got = _op(tag="ndf--v{version}", github_release=True, deliveries=AUTO)
    assert (
        got
        == "main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）し、タグと GitHub Release を作って公開"
    )
    assert _op(tag="v{version}", github_release=True) == "main へマージし、タグと GitHub Release を作って公開"


def test_4795_a_pull_to_another_branch_asks_only_that_merge() -> None:
    """条件 1・2（マージ先）: 本番でないマージ先の PR は、そのマージ先へのマージだけを問う。"""
    got = _op(tag="v{version}", github_release=True, deliveries=[*AUTO, PORTAL], base="develop")
    assert got == "develop へマージ"


@pytest.mark.parametrize(
    ("kw", "want"),
    [
        ({"tag": "v{version}"}, "main へマージし、タグを作って公開"),
        (
            {"form": "service", "tag": "v{version}", "github_release": True, "deliveries": AUTO},
            "main へマージして環境へ反映（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）し、タグと GitHub Release を作成",
        ),
        (
            {"form": "service", "tag": "v{version}", "deliveries": AUTO},
            "main へマージして環境へ反映（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）し、タグを作成",
        ),
        ({"form": "service", "tag": "v{version}", "github_release": True}, "main へマージし、タグと GitHub Release を作成"),
        (
            {"form": "service", "tag": "v{version}", "github_release": True, "deliveries": [PORTAL]},
            "main へマージし、タグと GitHub Release を作成し、マージの後に手動でリリース（届け先: 社内ポータル）",
        ),
        (
            {"form": "service", "tag": "v{version}", "deliveries": [PORTAL]},
            "main へマージし、タグを作成し、マージの後に手動でリリース（届け先: 社内ポータル）",
        ),
    ],
    ids=[
        "package-tag-only",
        "service-tag-release-auto",
        "service-tag-auto",
        "service-no-delivery",
        "service-manual-only",
        "service-tag-manual",
    ],
)
def test_4795_combinations_outside_condition_3(kw, want) -> None:
    """条件 3 の外の組み合わせ: タグだけならタグだけを質問し、approve は自動の届け先がある service だけが使う。"""
    assert _op(**kw) == want


def test_4795_a_tagged_service_names_the_branch_and_each_production_target() -> None:
    """r1-3: タグ付きの service でも、実際の本番のブランチ名と設定の target を質問に入れ、届け先が違えば質問も変わる。"""
    tokyo = {"target": "本番（東京）", "kind": "auto", "trigger": "deploy.yml", "branch": "release", "channel": "production"}
    osaka = {**tokyo, "target": "本番（大阪）"}
    section = {"base": "develop", "production": "release"}
    got = [
        forms_decide.operation(
            forms_decide.facts_of({"branches": section, "release": {"form": "service", "tag": "v{version}", "deliveries": rows}}, "release")
        )
        for rows in ([tokyo], [tokyo, osaka])
    ]
    assert got == [
        "release へマージして環境へ反映（届く先: 本番（東京））し、タグを作成",
        "release へマージして環境へ反映（届く先: 本番（東京）・本番（大阪））し、タグを作成",
    ]


@pytest.mark.parametrize(
    ("kw", "want"),
    [
        ({"form": "mobile", "deliveries": [STORE]}, "main へマージし、マージの後に手動でリリース（届け先: App Store）"),
        ({"form": "mobile"}, "main へマージ"),
        (
            {"form": "mobile", "deliveries": [{**STORE, "target": "社内のダウンロードサイト"}]},
            "main へマージし、マージの後に手動でリリース（届け先: 社内のダウンロードサイト）",
        ),
        (
            {"form": "service", "tag": "v{version}", "github_release": True, "deliveries": [AUTO[0], PORTAL]},
            "main へマージして環境へ反映（届く先: main ブランチ（install.sh が取得））し、タグと GitHub Release を作成し、マージの後に手動でリリース（届け先: 社内ポータル）",
        ),
        (
            {"deliveries": [AUTO[0], PORTAL]},
            "main へマージ（届く先: main ブランチ（install.sh が取得））し、マージの後に手動でリリース（届け先: 社内ポータル）",
        ),
        (
            {"tag": "v{version}", "github_release": True, "deliveries": [AUTO[0], PORTAL]},
            "main へマージ（届く先: main ブランチ（install.sh が取得））し、タグと GitHub Release を作って公開し、マージの後に手動でリリース（届け先: 社内ポータル）",
        ),
    ],
    ids=["mobile-store", "mobile-none", "mobile-site", "service-mixed", "package-mixed", "package-tag-mixed"],
)
def test_4795_manual_targets_come_from_the_settings_not_the_form(kw, want) -> None:
    """手動の届け先: 形の固定の文（ストアの審査に提出）でなく、設定の手動の行を、マージとタグの後に問う。"""
    got = _op(**kw)
    assert got == want and "審査" not in got


def test_4795_facts_keep_only_the_production_rows_in_their_order() -> None:
    """facts_of: 本番チャネルに当たる行（channel が null の行を含む）だけを、自動と手動に分けて設定の並びのまま持つ。"""
    unset = {**PORTAL, "target": "チャネルの無い手動", "channel": None}
    f = _facts(deliveries=[STAGING, AUTO[1], PORTAL, AUTO[0], unset])
    assert [d.target for d in f.automatic] == [AUTO[1]["target"], AUTO[0]["target"]]
    assert [d.target for d in f.manual] == ["社内ポータル", "チャネルの無い手動"]
    assert (f.base, f.production, f.tag, f.github_release) == ("main", "main", None, False)


def _cd_only(cd, deliveries=None) -> str:
    release = {"form": "service", "version_store": {"kind": "none"}, "tag": "v{version}", "github_release": True, "cd": cd}
    if deliveries is not None:
        release["deliveries"] = deliveries
    return forms_decide.operation(
        forms_decide.facts_of({"branches": {"base": "develop", "production": "main"}, "release": release}, "main")
    )


def test_4795_a_cd_without_deliveries_asks_the_automatic_reflection() -> None:
    """deliveries が無く cd が値を持つ設定は、production_merge.judge と同じく自動の反映として問う（PR 4854 の r1-3）。"""
    want = "main へマージして環境へ反映（届く先: CD のワークフロー ndf-release.yml が反映する環境）し、タグと GitHub Release を作成"
    assert _cd_only({"workflow": "ndf-release.yml"}) == want
    assert _cd_only(None) == "main へマージし、タグと GitHub Release を作成"
    assert _cd_only({"workflow": "ndf-release.yml"}, deliveries=[]) == "main へマージし、タグと GitHub Release を作成"


def test_4795_the_same_facts_give_the_same_operation() -> None:
    assert _op(deliveries=AUTO) == _op(deliveries=AUTO)


@pytest.mark.parametrize("form", [None, "nosuch", "desktop"])
def test_4795_4_facts_of_an_unusable_form_stop(form) -> None:
    """受け入れ条件 4: 形が無い・表に無い・扱わない形は FormUnsupported（既定の文へ落とさない）。"""
    release = {"version_store": {"kind": "none"}} if form is None else {"form": form, "version_store": {"kind": "none"}}
    with pytest.raises(forms_decide.FormUnsupported):
        forms_decide.facts_of({"branches": {"base": "main", "production": "main"}, "release": release}, "main")
