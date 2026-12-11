# ndf ci queue-setup: 既存のコピーを必須にしているルールセットから必須設定を外す変更 C の詳細設計（#5144）

元の設計書は同じディレクトリの [design.md](./design.md) にある。この文書は、その構成要素をファイルと関数の粒度へ下ろす。変更 A・B・C、既存のコピー、条件 2・3 と B5、廃止の範囲、書き先、呼び出しの回数の記号（P・Q・N・E・F・M・W・U・R・V。意味は設計書の決定 1）、Value の番号、コマンドの段階（読み取り・提示・回答・適用）は、設計書の語をそのまま使う。

## モジュールマップ

この変更はファイルを新設せず、今のモジュールに関数と型を足す。

```text
plugins/ndf/
├── src/ndf/
│   ├── ci_setup.py                 読み取り・提示・回答。C の読み取り・C の対象の解決・C の書き先の確かめを足す
│   ├── ci_setup_apply.py           適用。C の対象の解決を呼び、結果の前の書き先の確かめと手元の結果の記録を足す
│   └── adapters/
│       ├── github_rules.py         ルールセットの読み書き。組織ごとの読み取りの使い回しと、空になった規則の除去を足す
│       └── github_queue.py         固定した定義の読み取り。ID と完全名の対応を受け取る
├── contracts/schemas/result.schema.json
├── skills/release/references/release-workflow.md
└── tests/adapters/
    ├── test_ci_cli_queue_setup.py
    ├── test_ci_cli_queue_setup_apply.py
    └── test_github_rules.py
```

依存の向き: `ci_setup_apply` → `ci_setup` → `adapters.github_rules`・`adapters.github_queue` → `core.ruleset_permission` の一方向で、循環は無い。`ci_setup` は今と同じく `ci_setup_apply` を import しない。

分け方の理由: C の読み取りは B5 と同じ読み取りの結果を使うので、`ci_setup.py` に置く（設計書の「構成要素」）。GitHub の API の形（組織のリポジトリの一覧・ルールセットの条件・規則の本体）を読む部品は、`adapters/github_rules.py` に置く。固定した定義の読み取りは、今の保存先の `adapters/github_queue.py` に置く。適用の手順（意図・書き込み・結果）は `ci_setup_apply.py` だけが持ち、C のために別の適用の経路を作らない（設計書の「解き方の全体像」）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/ci_setup.py` | 変更 | 読み取り・提示・回答で C を作り、確かめ、提示する | `github_rules`・`github_queue`・`ruleset_permission`・`merge_method` | モジュール `ci_setup` | 新設: `JobChecks`・`PerRepo`・`Retire`・`_Reads`・`_survey_c`・`_retire_scope`・`_c_candidates`・`_c_change`・`_c_items`・`_pinned_flows`・`_emits`・`_c_verdict`・`_c_key`・`_b5_fix`・`writer_reached`・`ensure_writer`・`_presentable`・`_present_elsewhere`・`_c_argv`・`c_recompute`・`c_wanted`。変更: `Survey`・`Target`・`resolve_target`・`_job_checks`・`_per_repo`・`b_unmet`・`_reach`・`_survey_a`・`_survey_b`・`survey_setup`・`_change_out`・`_survey_result`・`present`・`queue_setup`・`_apply_command`。呼ぶ引数だけを合わせる: `_has_copy` |
| `plugins/ndf/src/ndf/ci_setup_apply.py` | 変更 | C の適用で、書き先を確かめてから意図と結果を書く | `ci_setup`・`github_rules`・`ruleset_permission` | モジュール `ci_setup_apply` | 新設: `_applied_name`・`_keep_applied`・`_local_applied`・`_result_writable`。変更: `Run`・`apply`・`_already_applied`・`_record_applied`・`_write` |
| `plugins/ndf/src/ndf/adapters/github_rules.py` | 変更 | 組織ごとの読み取りを 1 回にし、空になった必須のチェックの規則を外す | `adapters.github`（`GitHubError`） | モジュール `github_rules` | 新設: `OrgListing`・`org_listing`・`org_ruleset_repos`・`default_branch_only`。変更: `_listed_all`・`_by_property`・`_org_repos`・`ruleset_reach`・`_branches_of`・`with_rules` |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | 変更 | 固定した定義を、ID と完全名の対応を使って読む | `adapters.github` | モジュール `github_queue` | 変更: `rule_workflow_text` |
| `plugins/ndf/contracts/schemas/result.schema.json` | 変更 | `outputs.changes[]` に `removed` を足し、`outputs.applied.record` の説明を直す | — | 契約 | — |
| `plugins/ndf/skills/release/references/release-workflow.md` | 変更 | 「merge queue の検査を置く」の 2 を C の手順に直し、人の承認の質問の表から行を消す | — | 手順書 | — |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py` | 変更 | 読み取り・提示・回答の C の振る舞いと呼び出しの回数を縛る | `ci_setup` | テスト | — |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_setup_apply.py` | 変更 | 適用の C の振る舞いと手元の結果の記録を縛る | `ci_setup_apply` | テスト | — |
| `plugins/ndf/tests/adapters/test_github_rules.py` | 変更 | `with_rules`・`ruleset_reach`・`default_branch_only` を縛る | `github_rules` | テスト | — |

## C の読み取り

満たす決定: 決定 1・決定 2・決定 6、受け入れ条件 1・2・9〜14、不変条件 I3・I4

分け方の理由: 探索（どのルールセットを拾うか、決定 1）と判定（どの項目を外すか、決定 2）を別の関数にする。回答と適用の計算し直し（決定 3）は判定だけを使い、探索を通らないためである。1 回の実行の読み取りの使い回し（決定 1 の「読む回数」）は、引数で辞書を渡し回さず、`_Reads` の 1 つにまとめる。A・B・C の読み取りがどれも同じ `_Reads` を通れば、同じルールセットや組織の一覧を 2 回読まないことを 1 か所で守れるためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_Reads` | `ci_setup.py` | 新設 | `_Reads(hub: GitHub)`。メソッド `ruleset(scope: rp.Scope) -> dict`・`listing(org: str) -> github_rules.OrgListing`・`workflow_text(flow: RuleWorkflow) -> Optional[str]`・`app_id() -> Optional[int]` | 1 回の実行の中で、ルールセットの本体・組織ごとの読み取り・固定した定義・アプリの ID を、それぞれ 1 回だけ読んで使い回す |
| `survey_setup` | `ci_setup.py` | 変更 | `(hub: GitHub, target: Target) -> Survey` | `_Reads` を作って A・B・C に渡す。条件 2・3 の確かめも、固定した定義とアプリの ID を `reads.workflow_text`・`reads.app_id` で読み、`rule_workflow_text`・`actions_app_id` を直接呼ばない。条件 2・3 がそろって B の調べを省くときも、`target.org_scope` があれば `_survey_c` を呼ぶ。変更を A、C（`_c_key` の順）、B の順に並べる。対象のリポジトリに当たらない C があるときだけ、`_present_elsewhere` を呼んで `Survey.elsewhere` に入れる |
| `_survey_a` | `ci_setup.py` | 変更 | `(reads: _Reads, target: Target, rules: Sequence[dict]) -> tuple[list[Change], list[Unmet]]` | 今と同じ。ルールセットの本体を `reads.ruleset` で読む |
| `_survey_b` | `ci_setup.py` | 変更 | `(reads: _Reads, target: Target, app_id: Optional[int]) -> tuple[Optional[Change], list[Unmet], Optional[TemplateFacts], Optional[PerRepo]]` | 今と同じ。組織のルールセットを `reads.ruleset` で、適用範囲を `reads.listing` を渡した `_reach` で読み、`b_unmet` が返した `PerRepo` を C へ渡すために返す |
| `_reach` | `ci_setup.py` | 変更 | `(hub: GitHub, scope: rp.Scope, ruleset: dict, listing: Optional[github_rules.OrgListing] = None, repo_info: Optional[dict] = None) -> rp.RulesetReach` | 読み済みの組織の一覧・リポジトリの情報があれば `ruleset_reach` へ渡し、読み直さない |
| `b_unmet` | `ci_setup.py` | 変更 | `(hub: GitHub, target: Target, template: Optional[TemplateFacts], reach: Optional[rp.RulesetReach] = None) -> tuple[list[Unmet], Optional[PerRepo]]` | 今と同じ判定に加え、`_per_repo` の結果を返す。適用範囲を確定できず `_per_repo` を呼ばないときは None |
| `_per_repo` | `ci_setup.py` | 変更 | `(hub: GitHub, target: Target, repos: dict[str, list[str]]) -> PerRepo` | 今の 4 つの一覧に加え、ブランチの規則の一覧を読んだ結果を（リポジトリ、ブランチ）ごとに残す。読めた組は規則の一覧を、読めなかった組（`GitHubError`）は None を値にする。今と同じく、読めなかった組は B1 を満たさないとする。渡された `repos`（組織のルールセットがリポジトリごとに当たるブランチ）を `branches` に写す |
| `_job_checks` | `ci_setup.py` | 変更 | `(text: Optional[str]) -> Optional[JobChecks]` | 定義が出すチェックの名前に加え、すべてのジョブの名前を定義の文字列から確定できたか（`exact`）を返す |
| `_has_copy` | `ci_setup.py` | 変更 | 変えない | `_job_checks` の返りの `names` だけを見る。既存のコピーの判定は変えない |
| `_survey_c` | `ci_setup.py` | 新設 | `(reads: _Reads, target: Target, per: Optional[PerRepo]) -> tuple[list[Change], list[Unmet], Retire]` | 廃止の範囲を作り、外す候補のルールセットを拾い、ルールセットごとに C か `pending` を作る。返す `Unmet` は、C の探索が出したものすべて（B5・`reach`・条件 2）である。`survey_setup` が `_survey_c` を呼ばなかったとき（B の調べで適用範囲を確定できなかったとき）は、`_b5_fix` に `retire` を None で渡す |
| `_retire_scope` | `ci_setup.py` | 新設 | `(reads: _Reads, target: Target, per: Optional[PerRepo]) -> Retire` | 組織のルールセットが当たるリポジトリのうち、既存のコピーがあるものを集める。あわせて、それらの既定ブランチの名前と、既定ブランチの規則の一覧を集める |
| `_c_candidates` | `ci_setup.py` | 新設 | `(retire: Retire) -> list[tuple[str, str, int]]` | 廃止の範囲の規則の一覧から、`ndf-release-config` を持つ必須のチェックの規則の出所（種類・持ち主・ID）を重複なく拾う |
| `_c_change` | `ci_setup.py` | 新設 | `(reads: _Reads, target: Target, retire: Retire, cand: tuple[str, str, int]) -> Union[Change, Unmet, None]` | 候補 1 つを読み、まず見つけた廃止の範囲の組（`retire.rules` のうち、その候補の規則が現れた組）に決定 2 の判定を当て、`keep` なら範囲の条件を当てずに何も作らない。`keep` でなければ決定 1 の範囲の条件を当て、収まれば適用範囲の組に決定 2 の判定を当てて、C・B5 の `pending`・何も作らない、のどれかを返す |
| `_c_items` | `ci_setup.py` | 新設 | `(rules: Sequence[dict], app_id: int) -> tuple[dict, ...]` | 必須のチェックの規則の項目から、名前が `ndf-release-config` で、発行元が無いか GitHub Actions の項目を、規則に書かれた順で返す |
| `_pinned_flows` | `ci_setup.py` | 新設 | `(rules: Sequence[dict]) -> Optional[tuple[RuleWorkflow, ...]]` | 規則の一覧の `workflows` の規則が指す定義を、ファイル名によらずすべて返す。1 つでも `sha` で固定していない定義（`ref` だけでブランチやタグを指すもの、`sha` が文字列でないもの）があれば None を返す |
| `_emits` | `ci_setup.py` | 新設 | `(reads: _Reads, flows: Optional[Sequence[RuleWorkflow]]) -> Optional[bool]` | 固定した定義のどれかがチェック `ndf-release-config` を出すかを返す。`flows` が None か、どれか 1 つでも読めないか名前を確定できなければ None |
| `_c_verdict` | `ci_setup.py` | 新設 | `(reads: _Reads, own: Sequence[dict], pairs: Mapping[str, Sequence[dict]]) -> tuple[str, list[str]]` | 適用範囲の組ごとに `_emits` を当て、`remove`・`keep`・`mixed`・`unknown` のどれかと、チェックが出ない組（`mixed` のとき）か判定できない組（`unknown` のとき）の一覧を返す |
| `_c_key` | `ci_setup.py` | 新設 | `(c: Change) -> tuple[int, str, int]` | C の並びの鍵（組織が先、所有者の名前の小文字の昇順、ID の昇順）を返す |
| `_b5_fix` | `ci_setup.py` | 新設 | `(unmet: list[Unmet], cs: Sequence[Change], c_unmet: Sequence[Unmet], retire: Optional[Retire]) -> list[Unmet]` | B5 の直し方を、C の有無と、C の探索を終えられたかで決め直す。`c_unmet` は `_survey_c` が返した `Unmet` のすべてで、出力のコードで絞らない。探索を終えられたとは、`retire` が None でなく、`c_unmet` が空のときである |
| `_change_out` | `ci_setup.py` | 変更 | 変えない | 項目に `removed` を足す（A・B は空の配列） |
| `default_branch_only` | `adapters/github_rules.py` | 新設 | `(ref_name: Any, defaults: Mapping[str, str]) -> bool` | ブランチの条件の `include` が既定ブランチだけを指し、`exclude` がその既定ブランチを外さないかを、ブランチの一覧を読まずに決める |
| `OrgListing` | `adapters/github_rules.py` | 新設 | `OrgListing(repos: list[dict], info: Any, properties: Optional[dict] = None)`（dataclass） | 組織のリポジトリの一覧・組織の情報・属性の値（読んだときだけ）を持つ |
| `org_listing` | `adapters/github_rules.py` | 新設 | `(hub: Any, org: str) -> OrgListing` | 組織のリポジトリの一覧の全ページと組織の情報を 1 回ずつ読む |
| `org_ruleset_repos` | `adapters/github_rules.py` | 新設 | `(hub: Any, scope: Any, conditions: Any, listing: OrgListing) -> tuple[list[dict], bool]` | 組織のルールセットの条件に当たるリポジトリ（一覧の項目）と、列挙が完全かを、ブランチを読まずに返す |
| `_org_repos` | `adapters/github_rules.py` | 変更 | `(hub: Any, org: str, conditions: dict, wanted: str = "", listing: Optional[OrgListing] = None) -> tuple[list[dict], bool]` | `listing` があれば一覧と組織の情報を読み直さない |
| `_listed_all` | `adapters/github_rules.py` | 変更 | `(info: Any, repos: list[dict], conditions: dict, wanted: str) -> bool` | 読み済みの組織の情報で判定し、自分では読まない |
| `_by_property` | `adapters/github_rules.py` | 変更 | `(hub: Any, listing: OrgListing, repos: list[dict], cond: Any) -> list[dict]` | 属性の値を `listing.properties` が空のときだけ読み、`listing` に残す |
| `ruleset_reach` | `adapters/github_rules.py` | 変更 | `(hub: Any, scope: Any, conditions: Any, repo_info: Optional[dict] = None, listing: Optional[OrgListing] = None) -> Reached` | `listing` を渡されれば組織の一覧を読み直さない |
| `_branches_of` | `adapters/github_rules.py` | 変更 | 変えない | 字面の名前が既定ブランチと同じなら、有無を読まずに在るとする |
| `rule_workflow_text` | `adapters/github_queue.py` | 変更 | `(hub: GitHub, repository_id: int, path: str, sha: str, full_names: Optional[MutableMapping[int, str]] = None) -> Optional[str]` | `full_names` に ID があれば `GET /repositories/{id}` を送らない。無ければ引き、引けた完全名を `full_names` に足す |

シグネチャを詳細設計で決めた理由:

- `_job_checks` の返りに `exact` を足す。既存のコピーの判定（`_has_copy`）と固定した定義の判定（`_emits`）で、同じ YAML の読み方を使うためである（決定 2 の「この判定は既存のコピーの判定と同じ `_job_checks` に…足して行う」）。別の関数に分けると YAML の読み方が 2 か所になる
- `b_unmet` と `_per_repo` の返りを広げるのは、B の調べの中で読んだブランチの規則の一覧とコピーの有無を、C の探索が読み直さないためである（決定 1 の「読む回数」）
- `rule_workflow_text` の `full_names` は、省略できる引数にする。渡さない呼び手（`queue_guard`・`ci_plan`）の振る舞いを変えないためである。`survey_setup` の条件 2・3 の確かめは `_Reads` を通す。条件 2・3 と C の判定が同じ固定先を読むとき、定義の取得とアプリの ID の問い合わせをそれぞれ 1 回にするためである
- `_pinned_flows` が `sha` の無い定義で None を返すのは、GitHub の `workflows` の規則は `ref` でブランチやタグを指すこともでき、`sha` は省ける（[GitHub REST API の組織のルールセット](https://docs.github.com/en/rest/orgs/rules#create-an-organization-repository-ruleset)）ためである。`ref` が指す定義は後から変わりうるので、読んだ中身でチェックを出さないと決めると、維持すべき項目を外しうる。飛ばすと `_emits` に空の一覧が渡り、確かめていないチェックを「出さない」と判定してしまう
- `_listed_all` から `hub` と `org` を外すのは、組織の情報を読むのを `org_listing` の 1 か所にするためである

事前条件・事後条件・副作用:

- `_Reads`
  - 事後条件: 同じ `scope`（`rp._scope_key` が同じもの）の `ruleset` は 1 回の実行で 1 回だけ `GET` を送る。同じ組織の `listing` は 1 回だけ読む。同じ（`repository_id`・`path`・`sha`）の `workflow_text` は 1 回だけ読む。失敗した読み取りも、結果（例外か None）を残して送り直さない
  - 副作用: ネットワーク（GitHub の REST）
- `_retire_scope`
  - 事前条件: `target.org_scope` が None でない
  - 事後条件: `defaults` と `rules` のキーは、既存のコピーがあると読めたリポジトリのうち既定ブランチの名前と規則の一覧を読めたものだけである。読めなかったリポジトリは `unread` に入る
  - 副作用: ネットワーク。`per` が None のとき（B の調べを省いたとき）は、組織のルールセットの本体（`reads.ruleset`）、`org_ruleset_repos`、リポジトリごとの `_has_copy` を読む。規則の一覧は、`per.rules` に（リポジトリ、既定ブランチ）のキーが無いものだけ読む。キーがあり値が None の組（B の調べで読めなかった組）は読み直さず、そのリポジトリを `unread` に入れる。規則なしとはみなさない
- `_c_change`
  - 副作用: ネットワーク（候補の本体、持ち主が組織の一覧に無いリポジトリの情報、固定した定義）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_Reads` | 読み取りが失敗した | `GitHubError`・応答の形が違う | 各メソッド | 呼び出し元へ返す（例外か None を残し、同じ実行で同じものを求められたら同じ失敗を返す） | 呼び出し元の扱いによる（下の行） | 送り直さない。読み取りの打ち直しで読み直す |
| `_retire_scope` | 組織のルールセットの適用範囲を列挙し切れない | 組織の一覧を読めない・件数が足りない | `org_ruleset_repos` の `whole` が偽 | 既定値で続ける（C を作らない） | `missing` に `reach` の `pending`（A と同じ形）。`ok`・終了コード 0 | 読める状態で読み取りを打ち直す |
| `_retire_scope` | 既存のコピーの有無を読めない | `.github/workflows/` の一覧か定義を読めない | `_has_copy` が None | 既定値で続ける（そのリポジトリを `unread` に入れる） | B5 の `pending`「既存のコピーがあるかを読み切れない」。`fix` は削除の PR へ進めと案内しない | 打ち直せる |
| `_retire_scope` | 既定ブランチの名前か規則の一覧を読めない | 組織の一覧の項目に `default_branch` が無い・`branch_rules` が `GitHubError`・B の調べで読めなかった（`per.rules` の値が None） | `default_branch_of` が空・例外・None の値 | 既定値で続ける（`unread` に入れる。同じ実行では読み直さない） | B5 の `pending`「C の候補を判定できない」と、そのリポジトリ | 打ち直せる |
| `_pinned_flows` | 固定先を確かめられない | `workflows` の規則が `ref` だけで定義を指す・`sha` が文字列でない | `sha` の有無 | None を返す | `_c_verdict` が `unknown` にし、B5 の `pending`「固定したワークフローのチェックの名前を確定できない」に、`sha` で固定していない定義がある理由を添える | 打ち直しても変わらない。利用者に判断を求める |
| `_c_change` | 候補の本体を読めない | 401・403・404 などの `GitHubError` | `reads.ruleset` | 既定値で続ける（C を作らない） | B5 の `pending` に「ルールセット <ID> を読めない」と要る権限（`need_of`） | 権限を整えて打ち直す |
| `_c_change` | 所有者の種類が組織でもリポジトリでもない | `ruleset_source_type` がほかの値 | 候補の種類 | 既定値で続ける | B5 の `pending`「判定できない」 | 打ち直しても変わらない。利用者に判断を求める |
| `_c_change` | 外す必要がある候補が、廃止の範囲の外にも当たる（見つけた組の判定が `keep` の候補はここに来ない） | 適用範囲に既存のコピーの無いリポジトリがある・ブランチの条件が既定ブランチだけでない・`--org` と違う組織のルールセット | `default_branch_only`・適用範囲と `retire.defaults` の突き合わせ | 既定値で続ける | B5 の `pending` にルールセットと範囲の外のリポジトリかブランチの条件 | 利用者に判断を求める（設計書の「影響と危険」） |
| `_c_change` | 適用範囲を解決できない | `ruleset_reach` の `complete` が偽・`rp.UnresolvedReach` | `rp.change_id` | 既定値で続ける | `reach` の `pending` | 打ち直せる |
| `_c_change` | アプリの ID を読めない | Enterprise Server で `/apps/github-actions` を読めない | `reads.app_id()` が None | 既定値で続ける（C を作らない） | `missing` に条件 2 の `pending`（B と同じ文） | 打ち直せる |
| `_emits` | 定義を読めない・名前を確定できない | `rule_workflow_text` が None・`_job_checks` が None か `exact` が偽 | `_emits` | None を返す | `_c_verdict` が `unknown` にし、B5 の `pending`「固定したワークフローのチェックの名前を確定できない」 | 読めないだけなら打ち直せる。確定できない定義は利用者に判断を求める |
| `_c_verdict` | 組ごとに結果が分かれる | 一部の組でだけ固定したワークフローがチェックを出す | `_c_verdict` | `mixed` を返す | B5 の `pending` にルールセットとチェックが出ない組 | 利用者に判断を求める |

`_Reads` が読み取りの失敗も残して送り直さないのは、同じ実行の中で同じ候補を 2 回判定しても結果を変えないためである（Value 3）。打ち直しは、利用者か会話の AI が読み取りを打ち直すことで行う。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `survey_setup` | `--org` 無し | C を探さない（今と同じ） |
| `survey_setup` | `--org` 有り・条件 2・3 がそろう | B の調べを省き、`_survey_c(reads, target, None)` を呼ぶ |
| `survey_setup` | `--org` 有り・条件 2・3 がそろわない | `_survey_b` の後に `_survey_c(reads, target, per)` を呼ぶ。`per` が None（適用範囲を確定できない）なら C を探さない |
| `_c_change` | 候補の `_c_items` が空 | 何も作らない |
| `_c_change` | 見つけた組（`retire.rules` のうち候補の規則が現れた組）の `_c_verdict` が `keep` | 何も作らない。範囲の条件を当てず、適用範囲もブランチも読まない |
| `_c_change` | 組織のルールセットで、組織が `--org` と違う | B5 の `pending`（範囲の外） |
| `_c_change` | `default_branch_only` が偽 | B5 の `pending`（ブランチの条件）。適用範囲は解決しない |
| `_c_change` | 適用範囲のリポジトリに `retire.defaults` に無いものがある | B5 の `pending`（範囲の外のリポジトリ） |
| `_c_change` | 範囲に収まり、適用範囲の組の `_c_verdict` が `remove` | C（`removed` は `_c_items` の全部、`impact` は `_C_IMPACT`） |
| `_c_change` | 範囲に収まり、適用範囲の組の `_c_verdict` が `mixed`・`unknown` | B5 の `pending` |

見つけた組の判定を範囲の条件より先に当てるのは、削除の PR のマージ先で固定したワークフローがチェックを出し続けるルールセットは、書き換えずに維持すればよく、範囲の外に当たっていても削除の PR を止めないためである（設計書の決定 1 の「維持の先の判定」、Value 1）。見つけた組の規則の一覧には候補自身の `workflows` の規則も現れるので、`own` に候補の本体の `workflows` の規則を渡し、`pairs` に見つけた組の規則の一覧を渡せば、適用範囲を解決せずに判定できる。範囲に収まる候補の 2 回目の判定（適用範囲の組）でも、1 回目に読んだ定義は読み直さない（`_Reads` が同じ定義を 1 回だけ読む）。そのため、先に判定しても呼び出しは設計書の決定 1 の上限（固定した定義は W 回）を超えない。
`_b5_fix` は、まず C の探索を終えられたかを見て、終えられていなければ C の有無によらず削除の PR へ進めと案内しない。C の探索を終えられないのは、`retire` が None か、`c_unmet` が 1 つ以上あるときである。`c_unmet` には、判定できない候補の B5 の `pending` のほか、廃止の範囲の外に当たる候補、適用範囲を列挙できない `reach`、アプリの ID を読めない条件 2 も入る。どれも、既定ブランチに必須設定が残りうるか、残るかを確かめられていないことを表す。表は上の行ほど優先する。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_b5_fix` | C の探索を終えられず、C が 1 つ以上 | 既存のコピーの B5 の `fix` を「C をすべて適用し、`missing` に残る C の探索の `pending`（理由を並べる）を解消してから読み取りを打ち直す。削除の PR はまだ出さない」にする |
| `_b5_fix` | C の探索を終えられず、C が無い | 既存のコピーの B5 の `fix` から、削除の PR へ進めとの案内を外し、`missing` に残る C の探索の `pending` を解消してから読み取りを打ち直すと書く |
| `_b5_fix` | C の探索を終え、C が 1 つ以上 | 既存のコピーの B5 の `fix` を「C をすべて適用し、読み取りを打ち直して C も C の探索の `pending` も残らないことを確かめてから、既存のコピーを消す PR を `ndf ci merge` で出す」にする |
| `_b5_fix` | C の探索を終え、C が無い | 今の直し方のまま |
| `_b5_fix` | B の調べを省き、廃止の範囲に既存のコピーがある | 上の行の結果に加え、既存のコピーの B5 の `pending` を B の調べと同じ形で足す |

C が無くても探索を終えられなければ削除へ進めないのは、確かめられなかった候補の必須設定が既定ブランチに残っていると、削除の PR がマージできずに止まるためである。B の調べを省いたときも既存のコピーの B5 を足すのは、C の後に削除の PR を出す順を、出力の `fix` だけで示すためである（設計書の「解き方の全体像」の図の流れ）。

- 繰り返しの終わる条件: 候補は廃止の範囲の規則の一覧から拾った有限の集まりで、1 つずつ 1 回だけ判定する
- 計算量の注意: 呼び出しの回数は、設計書の決定 1 の上限（P・Q・N・E・F・M・W・U・R・V）に収める。B の調べを省いたときは、組織のルールセットの本体を `reads.ruleset` で 1 回読む（適用範囲のリポジトリを決める条件を読むため）。ブランチは解決しない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `JobChecks` | 型（`names: frozenset[str]`・`exact: bool`） | `ci_setup.py` | — |
| `PerRepo` | 型（`not_green`・`copies`・`unread`・`approved`・`rules: dict[tuple[str, str], Optional[tuple[dict, ...]]]`・`branches: dict[str, tuple[str, ...]]`） | `ci_setup.py` | — |
| `Retire` | 型（`defaults: dict[str, str]`・`rules: dict[str, tuple[dict, ...]]`・`copies: tuple[str, ...]`・`unread: tuple[str, ...]`・`org_branches: dict[str, tuple[str, ...]]`） | `ci_setup.py` | — |
| `_C_IMPACT` | 定数 | `ci_setup.py` | 「マージの条件が変わるリポジトリとブランチの一覧は、提示の出力に返す」 |
| `OrgListing` | 型 | `adapters/github_rules.py` | — |

`Retire.rules` は既定ブランチの規則の一覧だけを持つ。廃止の範囲は（リポジトリ、既定ブランチ）の組なので、キーをリポジトリだけにして 2 か所に既定ブランチの名前を持たない。

`PerRepo.rules` は、規則の一覧の読み取りの結果を 3 つに分けて表す。キーが無い組は読んでいない。値が規則の一覧の組は読めた。値が None の組は読めなかった。空の一覧は「規則が無いと読めた」ことだけを表し、読めなかった組に使わない。

`PerRepo.branches` と `Retire.org_branches` は、`--org` の組織のルールセットがリポジトリごとに当たるブランチ（昇順）である。B の調べでは `_reach` が解決した適用範囲から写し、新たに読まない。B の調べを省いたときは空で、`_present_elsewhere` が必要なリポジトリの分だけ求める。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_Reads` | `functools.lru_cache`・`_sibling` | `git grep -n "lru_cache\|cache" plugins/ndf/src/ndf/ci_setup.py` | `lru_cache` は使わない。モジュールの関数に掛けると実行をまたいで値が残るため。`_sibling` は使う |
| `_survey_c` | `_survey_b` | 関数を読んだ | 使えない。B の条件の判定と変更 B の組み立てを持ち、C の探索と分けて呼ぶ必要がある（B の調べを省くときも C を探すため、決定 1） |
| `_retire_scope` | `_per_repo`・`_has_copy`・`default_branch_of` | `git grep -n "def _per_repo\|def _has_copy\|def default_branch_of"` | 使う |
| `_c_change` | `change_a`・`change_b`・`rp.change_id` | 関数を読んだ | `rp.change_id`（`removed` を受ける）を使う。`change_a`・`change_b` は足す規則を作る関数で、外す項目を扱わない |
| `_c_candidates` | `github_rules.find_rulesets` | 関数を読んだ | 使えない。規則の種類しか返さず、必須のチェックの項目を返さない |
| `_c_items` | `merge_method.queue_checkable` | 関数を読んだ | 使えない。満たさない理由の文を返し、外す項目を返さない |
| `_pinned_flows` | `merge_method.queue_workflow`・`merge_method._listed` | 関数を読んだ | 使えない。`queue_workflow` はファイル名で絞って 1 件だけを返し、`_listed` は非公開の関数である |
| `_emits` | `_job_checks`・`github_queue.rule_workflow_text` | `git grep -n "_job_checks\|rule_workflow_text"` | 使う（どちらも上の表のとおり変える） |
| `_c_verdict`・`_c_key`・`_b5_fix` | 無し | `git grep -n "def _.*verdict\|sort.*key" plugins/ndf/src/ndf/ci_setup.py` | 当たる部品が無い |
| `default_branch_only` | `github_rules._patterns`・`_wild`・`_ref_match` | 関数を読んだ | 使う |
| `OrgListing`・`org_listing`・`org_ruleset_repos` | `github_rules._org_repos`・`_listed_all`・`Reached` | 関数を読んだ | `_org_repos`・`_listed_all` を使う（読み取りを外へ出して共有する）。`Reached` はブランチまで解決した結果の型で、ブランチを読まない `org_ruleset_repos` の返りには使わない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `survey_setup` | `--org` 付きで外せる項目があると、A・C・B の順に並ぶ | 条件 2・3 がそろっても、別のリポジトリのコピーと必須設定があれば C が出る。条件 2・3 の確かめと C の判定が同じ（`repository_id`・`path`・`sha`）を読むとき、その定義の取得は 1 回、アプリの ID の問い合わせも 1 回 | `--org` が無ければ C を探さず、出力は `removed: []` を除き今と同じ |
| `_retire_scope` | B の調べの中では、`_per_repo` が読んだ規則の一覧を読み直さない | 組織のルールセットが既定ブランチに当たらないリポジトリでも、既定ブランチの規則を読む | 既定ブランチの名前か規則の一覧を読めないと `unread` に入り、B5 の `pending` になる。B の調べで既定ブランチの規則の取得に失敗した組は、同じ実行で読み直さず（`branch_rules` の呼び出しが増えない）、規則なしとも扱わずに `unread` に入る |
| `_pinned_flows` | `sha` で固定した定義をすべて返す | `workflows` の規則が 2 つあり、どちらも `sha` で固定 | `ref` だけを持つ定義が 1 つでもあると None。その候補は C を出さず、B5 の `pending` になる |
| `_c_candidates` | 組織とリポジトリのルールセットの候補を重複なく拾う | 同じルールセットが複数の組に現れても 1 つ | `ruleset_id` が整数でない規則は拾わない |
| `_c_change` | 適用範囲が廃止の範囲に収まれば C | ブランチの条件が `refs/heads/<既定ブランチ>` だけでも C。既定ブランチと保守ブランチの両方に当たる組織のルールセットでも、見つけたどの既定ブランチでも固定したワークフローがチェックを出せば、C も `pending` も作らず、適用範囲とブランチの一覧を読まない。適用範囲に既存のコピーの無いリポジトリが入る場合も同じ | 外す必要がある候補が、`~ALL`・既定ブランチと保守ブランチの両方・範囲の外のリポジトリ・別の組織のルールセットに当たると `pending`。ほかの種類の持ち主で `pending` |
| `_c_items` | 発行元が無い項目と GitHub Actions の項目を返す | 同じ名前で発行元の違う項目が並ぶ | ほかのアプリの項目は返さない |
| `_emits` | 固定した定義の `name` が `ndf-release-config` なら真 | ファイル名が `ndf-release-queue-check.yml` でもジョブが違えば偽 | 読めない定義、`name` が式、`name` が無く `strategy.matrix`、`uses` のジョブ、`flows` が None（`sha` で固定していない定義がある）で None |
| `_c_verdict` | どの組でも出さなければ `remove` | 組が 1 つだけ | 片方の組でだけ出すと `mixed`、どれかの組で None なら `unknown` |
| `_c_key` | 組織が先、名前の昇順、ID の昇順 | 名前の大文字と小文字の違い | — |
| `_b5_fix` | C があり探索を終えると、`fix` が C の手順と、その後の削除の PR を示す | C を 1 つ適用した後の読み取りでも `fix` が変わらない | 次のどれでも削除の PR へ進めと案内しない。判定できない候補がある。C と判定できない候補が両方ある（`fix` は C の適用と `pending` の解消だけを示す）。C が無く、既存のコピーを見つけた後に適用範囲を列挙できない（`reach`）か、アプリの ID を読めない（条件 2） |
| `_job_checks` | `name` の文字列とジョブ ID を返し、`exact` が真 | ジョブが 0 件 | 式・matrix・`uses` で `exact` が偽。YAML として読めなければ None |
| `_Reads` | 同じルールセット・組織・定義を 2 回求めても `GET` は 1 回 | 失敗した読み取りを 2 回求めても送り直さない | — |
| `default_branch_only` | `~DEFAULT_BRANCH` だけで真 | すべてのリポジトリの既定ブランチと同じ `refs/heads/<名前>` だけで真 | `~ALL`、ワイルドカード、既定ブランチの名前が揃わない、`exclude` が既定ブランチを外す、で偽 |
| `org_listing`・`_org_repos`・`ruleset_reach` | `listing` を渡すと組織の一覧と組織の情報を読まない | 属性の条件を持つルールセットが 2 つあっても属性の値は 1 巡 | 一覧を読めなければ `complete` が偽 |
| `_branches_of` | 既定ブランチと同じ字面の名前は有無を読まない | 既定ブランチと違う字面の名前は今どおり読む | — |
| `rule_workflow_text` | `full_names` にある ID は `GET /repositories/{id}` を送らない | 組織の外の同じ ID を 2 回求めても引くのは 1 回 | 引けなければ None（今と同じ） |

## C の対象の解決

満たす決定: 決定 3・決定 4、受け入れ条件 3・4、不変条件 I2

分け方の理由: 回答と適用は、提示の記録が C のときだけ、`resolve_target` と `survey_setup` を通らずに `c_wanted` を呼ぶ。C の記録は B の対象を持たず、全部を計算し直す経路に載せると対象の引数を利用者に足させることになるためである（決定 3）。計算し直し（`c_recompute`）と引数の突き合わせ（`c_wanted`）を分けるのは、計算し直しが読み取りの判定（`_c_items`・`_c_verdict`）だけを使い、引数を見ないためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `c_recompute` | `ci_setup.py` | 新設 | `(hub: GitHub, shown: rp.Record) -> Change` | 記録のルールセット 1 つと、その適用範囲・アプリの ID・自分の `workflows` の規則が固定した定義だけを読み直し、C を計算し直す |
| `c_wanted` | `ci_setup.py` | 新設 | `(hub: GitHub, args: argparse.Namespace, shown: rp.Record) -> Change` | `--ruleset`・`--org`・明示した `--base` を記録と突き合わせ、`c_recompute` の識別子が `--change` と同じときだけ C を返す |
| `_c_argv` | `ci_setup.py` | 新設 | `(scope: rp.Scope) -> list[str]` | C の次のコマンドの対象の引数（`--ruleset`、組織なら `--org`）を返す。`--repo`・`--base` を付けない |
| `queue_setup` | `ci_setup.py` | 変更 | 変えない | 回答で提示の記録の種類が C なら、`c_wanted` と `ensure_writer` を通してから `answer` を呼ぶ |
| `present` | `ci_setup.py` | 変更 | 変えない | C の `next`（回答）の対象の引数を `_c_argv` で作る。書き先の確かめは「C の書き先の確かめ」の節 |
| `_apply_command` | `ci_setup.py` | 変更 | 変えない | 記録が C なら `--apply --on --change` に `_c_argv` を付ける |
| `apply` | `ci_setup_apply.py` | 変更 | 変えない | 記録が C なら `resolve_target`・`_current_pin`・`survey_setup` を通らない。下の順で進め、`c_wanted` は適用済みと確かめられないときだけ呼ぶ。書き先の確かめは「C の書き先の確かめ」の節 |

記録が C のときの `apply` の順は次のとおりである。

1. 提示の記録から対象（`rp.record_scope`）と種類を取り出し、`Run` を組み立てる。`Run` は記録の値だけで作り、`c_wanted` を呼ばない
2. `_already_applied` で、信用できる意図と許可を確かめ、今のルールセットが意図の期待値と同じかを照合する。同じなら、その結果を返して終わる
3. 2 で適用済みと確かめられないときだけ、`_trusted_permission` で許可を確かめ、`c_wanted` で C を得る
4. `ensure_writer` の後に `_write` で書き込む

`c_wanted` を `_already_applied` より後に置くのは、`PUT` が成功した後のルールセットには外す項目が無く、`c_wanted` が `precondition` で止まるためである。先に呼ぶと、更新済みの利用者が同じ `--apply` を打ち直しても結果を回収できず、1 回目と違う結果になる（Value 3）。

事前条件・事後条件・副作用:

- `c_recompute`
  - 事前条件: `shown.raw(rp.KIND) == "C"`、`rp.record_scope(shown)` が None でない
  - 事後条件: 返す C の `scope` は記録の対象、`base` は読み直した本体、`added` は空、`removed` は `_c_items` の全部、`reach` は読み直した適用範囲。B の対象と既存のコピーの有無は読まない
  - 副作用: ネットワーク。本体 1 回、適用範囲の解決（組織なら P・1・Q、リポジトリなら持ち主の情報 1 回）、そのルールセット自身の `workflows` の規則が固定した定義の数（W'。W のうち、そのルールセットの分）の回数
- `c_wanted`
  - 事後条件: 管理者の照会（`_admin_check`）と計算し直しは記録の `scope.repo` で行い、`--repo` は見ない（決定 4）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `c_wanted` | 渡した対象が記録と違う | `--ruleset`・`--org`・明示した `--base` が記録の値と違う | 突き合わせ | 止める | `precondition`「渡した対象が提示の対象と違う。提示の next の引数で打ち直す」。`next` 無し | 何も書かない。正しい引数で打ち直せる |
| `c_recompute` | 本体・適用範囲・アプリの ID・定義を読めない | `GitHubError`・`complete` が偽・None | 各読み取り | 止める | 本体の権限不足は `_read_scope` と同じ `github`、それ以外は `precondition`「C を計算し直せない。読み取りから始め直す」。`next` 無し | 何も書かない |
| `c_recompute` | 外す項目が無い・判定が `keep`・`mixed`・`unknown` | 提示の後にルールセットか固定した定義が変わった | `_c_items`・`_c_verdict` | 止める | `precondition`、`next` 無し | 何も書かない。読み取りから始め直す |
| `c_wanted` | 識別子が違う | 提示の後に本体・適用範囲・外す項目が変わった | `--change` との比較 | 止める | `precondition`「変更の識別子が今のルールセットから計算し直した値と違う。読み取りから打ち直す」。`next` 無し | 何も書かない |
| `apply` | 記録が C で、許可の種類か対象が記録と違う | C の許可で A・B を、A・B の許可で C を適用しようとした | 今の `change.kind != shown.raw(rp.KIND)` の比較 | 止める | `precondition`（今と同じ文） | `PUT` を送らない |

C の失敗では `next` を返さない。C の回答と適用の引数だけでは、読み取りの対象（`--repo`・`--base`・`--workflow-*`）を組み直せないためである（設計書の「入出力のコントラクト」の失敗の形）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `c_recompute` | `_read_scope`・`_reach`・`_c_items`・`_c_verdict`・`rp.change_id` | 関数を読んだ | 使う。読み取りと同じ判定を通す |
| `c_wanted` | `_from_shown`・`_wanted` | 関数を読んだ | 使えない。`_from_shown` は `--repo` を記録の対象と突き合わせ、省いた `--base` を設定で補う経路（`resolve_target`）へつながる。`_wanted` は失敗の `next` に読み取りの打ち直しを返す。どちらも決定 4 と C の失敗の形に合わない |
| `_c_argv` | `target_argv` | 関数を読んだ | 使えない。`--repo`・`--base` をいつも付ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `c_wanted` | 提示の `next`・回答の `next` の引数だけで C が返る | `--base` を省くと、設定の本番ブランチが記録と違っても止まらない | `--ruleset`・`--org`・明示した `--base` の違い、識別子の違い、計算し直せない、で `precondition` |
| `c_recompute` | 記録のルールセットだけを読み、B の対象と既存のコピーを読まない | 提示の後に既存のコピーが消えても同じ識別子 | 外す項目が無くなると `precondition` |
| `_c_argv` | 組織のルールセットで `--ruleset`・`--org` | リポジトリのルールセットで `--ruleset` だけ | — |
| `_apply_command` | C の記録で `--repo`・`--base` を付けない | — | — |
| `apply` | C の許可で C を適用する | `PUT` が成功した後に、CLI で同じ `--apply` を打ち直すと、`c_wanted` を呼ばずに 1 回目と同じ `outputs.applied` を返し、`PUT` を送らない | C の許可で A・B を、A・B の許可で C を適用しようとすると `PUT` を送らない |

## C の書き先の確かめ

満たす決定: 決定 4・決定 7・決定 8、受け入れ条件 4・5、不変条件 I5

分け方の理由: 書き先の条件（`writer_reached`）は、真偽だけを返す純粋な関数にする。読み取りの `next` の選択では止まらずに候補から外し、提示・回答・適用では止め、結果の前では手元の記録へ切り替える、と呼び手ごとに扱いが違うためである。止める扱いは `ensure_writer` にまとめ、止まるときの文（その C が当たるリポジトリを `--repo` にして読み取りを打ち直す道）を 1 か所に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `writer_reached` | `ci_setup.py` | 新設 | `(scope: rp.Scope, reach: Any, writer: str) -> bool` | 解決した適用範囲で書き先のブランチが 1 件以上あり、リポジトリのルールセットなら書き先が持ち主と同じときだけ真を返す |
| `ensure_writer` | `ci_setup.py` | 新設 | `(scope: rp.Scope, reach: Any, writer: str, what: str) -> None` | `writer_reached` が偽なら、`what`（提示・許可・意図）を書かずに `precondition` で止める |
| `_presentable` | `ci_setup.py` | 新設 | `(target: Target, changes: Sequence[Change]) -> Optional[Change]` | 並びの中で、対象のリポジトリで提示できる最初の変更を返す。A・B はいつも、C は `writer_reached` が真のときだけ候補にする |
| `_present_elsewhere` | `ci_setup.py` | 新設 | `(reads: _Reads, target: Target, cs: Sequence[Change], retire: Retire) -> tuple[dict, ...]` | 対象のリポジトリに当たらない C を並び順にすべて調べ、C ごとに `outputs.elsewhere` の項目（`change`・`repo`・`command`、決められなければ `command` の代わりに `reason`）を返す。`command` は提示先での提示（`--permit --present --change <C の識別子>`）で、提示先のリポジトリを `--repo` にし、C の探索の基準（`--org` の組織のルールセット）は今のまま引き継ぐ |
| `Target` | `ci_setup.py` | 変更 | 欄 `repo_candidates: tuple[int, ...] = ()` を足す | `resolve_target` がリポジトリのルールセットを 1 つに決められなかったときの、候補の ID（昇順）を持つ |
| `resolve_target` | `ci_setup.py` | 変更 | 変えない | `--org` を付けたときは、リポジトリのルールセットの候補が 1 つに決まらなくても止めない。`rid` を None にし、候補の ID を `Target.repo_candidates` に入れて返す。組織のルールセットの選択は今のまま `_single` で行う。`--org` が無いときは今と同じく止める |
| `_survey_a` | `ci_setup.py` | 変更 | 変えない | `target.repo_candidates` があっても、まず読み済みの規則（`target.rules`）で条件 1 を今と同じく判定する。ブランチの merge queue がすでに ALLGREEN なら A は要らないので、何も載せない。ALLGREEN でなく A が必要なときだけ、A を作らず、`missing` に条件 1 の `blocked`「本番ブランチに当たるリポジトリのルールセットが 1 つに決まらない（ID を並べる）」を載せる。直し方は「`--org` を付けずに `--ruleset` でリポジトリのルールセットを指して読み直す」とする。B と C の調べは続ける |
| `Survey` | `ci_setup.py` | 変更 | 欄 `elsewhere: tuple[dict, ...] = ()` を足す | `survey_setup` が、当たらない C があるときだけ、`_present_elsewhere` の結果を入れる |
| `_survey_result` | `ci_setup.py` | 変更 | 変えない | `next` を `_presentable` で選ぶ。`found.elsewhere` を `outputs.elsewhere` に載せ、`next` には使わない。提示できる変更が無く、当たらない C だけがあれば `next` を付けず、要約に、`outputs.elsewhere` の提示は提示先と載る内容を示して人の承認を得てから打つこと（共通原則 C5）と、`command` の無い C の理由を書く |
| `present` | `ci_setup.py` | 変更 | 変えない | C のとき、本文を作る前に `ensure_writer(change.scope, change.reach, hub.repo, "提示")` を呼ぶ |
| `queue_setup` | `ci_setup.py` | 変更 | 変えない | C の回答で、`c_wanted` が読み直した適用範囲で `ensure_writer(..., "許可")` を呼ぶ |
| `apply` | `ci_setup_apply.py` | 変更 | 変えない | C の適用で、許可を確かめた後、`_write` の前に `ensure_writer(..., "意図")` を呼ぶ |
| `Run` | `ci_setup_apply.py` | 変更 | 欄 `kind: str` を足す | 適用する変更の種類を `_record_applied` と `_already_applied` へ渡す |
| `_write` | `ci_setup_apply.py` | 変更 | 変えない | 書き込みの後の読み直しの停止理由を「提示した変更のほかにも変更前と違う」にし、外した規則にも当てはまる文にする。結果の前の確かめのため、読み直した本体を `_record_applied` へ渡す |
| `_record_applied` | `ci_setup_apply.py` | 変更 | `(run: Run, perm: rp.Record, saved: Saved, source: str, intent_url: str, ruleset: Optional[dict] = None) -> dict` | C のとき、結果のコメントの前に `_result_writable` を呼び、偽なら `_keep_applied` で手元に記録して `ok` を返す |
| `_result_writable` | `ci_setup_apply.py` | 新設 | `(run: Run, ruleset: Optional[dict]) -> bool` | 組織のルールセットなら、今の本体の条件から適用範囲を解決し直して `writer_reached` を当てる。リポジトリのルールセットなら、書き先が持ち主と同じかだけを見る |
| `_already_applied` | `ci_setup_apply.py` | 変更 | 変えない | 今のルールセットが意図の期待値と同じと分かった後、次の順で結果を決める。信用できる結果のコメントがあればそれを返す。無ければ手元の記録（`_local_applied`）を見る。どちらも無ければ、結果のコメントの前に書き先を確かめる（`_result_writable`）。結果の前の確かめのため、読んだ本体を残す |
| `_applied_name` | `ci_setup_apply.py` | 新設 | `(change: str) -> str` | 手元の結果の記録の名前 `<識別子>-applied.json` を返す |
| `_keep_applied` | `ci_setup_apply.py` | 新設 | `(run: Run, perm: rp.Record, saved: Saved, source: str, at: str) -> str` | 結果のコメントと同じ項目を JSON で手元の保存先に書き、主 worktree のルートからの相対の名前を返す |
| `_local_applied` | `ci_setup_apply.py` | 新設 | `(run: Run, intent: rp.Record, saved: Saved) -> Optional[dict]` | 手元の結果の記録を意図と照合し、合えば `outputs.applied` の結果を、無ければ None を返す。合わなければ止める |

`_record_applied` に `intent_url` を足すのは、結果のコメントを書けなかったときの要約に許可と意図の URL を書くためである（決定 8）。`ruleset` を足すのは、結果の前の確かめで、通常の適用と打ち直しのどちらでも、その時点で読んだ本体の条件を使い、意図の前の適用範囲を使い回さないためである。

事前条件・事後条件・副作用:

- `writer_reached`
  - 事後条件: 適用範囲を解決できない（`rp.RulesetReach` でない・`complete` が偽）なら偽。公開範囲は見ない
- `_result_writable`
  - 副作用: 組織のルールセットでは、適用範囲の解決 1 回分（組織の一覧 P 回・組織の情報 1 回・条件があれば属性の値 Q 回）。リポジトリのルールセットでは呼び出し無し
- `_keep_applied`
  - 事後条件: `rp.ruleset_store_dir(scope)` の下に本人だけが読める（0600）`<識別子>-applied.json` がある。既にあれば書き換えない（`setup._private_file(..., keep=True)`）。書いた後に読み直し、中身が今回の項目と違えば止める
  - 副作用: ファイル
- `_local_applied`
  - 副作用: ファイルの読み取りだけ。書き換えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ensure_writer` | 書き先に C のルールセットが当たらない | 別のリポジトリのルールセット・適用範囲の外の書き先・除外の条件で一覧が空・適用範囲を解決できない | `writer_reached` | 止める | `precondition`。C が当たるリポジトリを `--repo` にして読み取りを打ち直し、そのリポジトリの PR か Issue に提示する道を書く。終了コードは今の `precondition` と同じ | コメントも `PUT` も送らない。読み取りから始め直せる |
| `_record_applied` | 結果の前に書き先が適用範囲から外れた | `PUT` の後にリポジトリの属性が変わった | `_result_writable` が偽 | 既定値で続ける（手元に記録する） | `ok`。`outputs.applied.record` に手元の記録の相対の名前、要約に結果のコメントを書かなかった理由と許可・意図の URL | 結果のコメントは書かない。打ち直しは `_local_applied` が同じ結果を返す |
| `_result_writable` | 適用範囲を解決し直せない | 組織の一覧を読めない・列挙が完全でない | `ruleset_reach` の `complete` が偽 | 偽を返す | 上の行と同じ | 同上 |
| `_keep_applied` | 手元に書けない | `OSError`・`places.PlaceError` | `_private_file` | 止める | `transient`「ルールセットは変えたが、結果の記録を手元に書けない。同じ --apply で結果だけを書く」と `next` に `run.again` | 打ち直しは `PUT` を送らず、結果だけを決め直す |
| `_keep_applied` | 同じ名前の記録の中身が違う | 前の別の適用の記録が残っている | 書いた後の読み直し | 止める | `precondition`。記録の相対の名前を示す | 記録を書き換えない |
| `_local_applied` | 記録が意図と合わない | 識別子・対象・許可の URL・変更前の JSON のハッシュのどれかが違う | 照合 | 止める | `precondition`。記録の相対の名前を示す（決定 8 の 4） | 記録を書き換えず、コメントも書かない |
| `_local_applied` | 記録を読めない・JSON でない | 壊れたファイル・権限 | 読み取り | 止める | 上の行と同じ `precondition` | 同上 |

記録を読めないときも、照合が合わないときと同じく止める。読めない記録を「無い」とみなすと、手元に残した結果を後から GitHub へ書くことになり、1 回目と違う結果になるためである（決定 8 の理由、Value 3）。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `writer_reached` | 組織のルールセット・`reach.branches[書き先]` が 1 件以上 | 真 |
| `writer_reached` | 組織のルールセット・書き先のキーが無いか一覧が空 | 偽 |
| `writer_reached` | リポジトリのルールセット・書き先が持ち主と同じ・一覧が 1 件以上 | 真 |
| `writer_reached` | リポジトリのルールセット・書き先が持ち主と違う | 偽（持ち主の公開範囲によらない） |
| `_already_applied`（C） | 信用できる結果のコメントがある | それを返す（今と同じ） |
| `_already_applied`（C） | 手元の記録があり照合が合う | その記録を返す。適用範囲を確かめず、コメントを書かない |
| `_already_applied`（C） | 手元の記録が無い | `_record_applied(..., OBSERVED, intent.url, 読んだ本体)` |
| `_already_applied`（C） | 手元の記録があり照合が合わない | `precondition` |
| `_survey_result` | 提示できる変更がある | 最初のその変更の提示を `next` にする |
| `_survey_result` | 当たらない C がある | `found.elsewhere` を `outputs.elsewhere` に載せる。提示できる変更の有無によらず、`next` には使わない |
| `_survey_result` | 提示できる変更が無く、当たらない C だけがある | `next` を付けず、要約に、人の承認を得てから `outputs.elsewhere` の提示を打つことと、`command` の無い C の理由を書く |

`_present_elsewhere` は、C の探索の基準と提示先を分けて扱う。探索の基準は、今の読み取りの `--org` の組織のルールセット（`target.org_scope`）である。提示先は、その C が当たるリポジトリである。コマンドは、今の読み取りが同じリポジトリでの提示に返す `next` と同じ形で、`("--permit", "--present", "--change", <C の識別子>, *target_argv(target._replace(repo=<提示先>, base=<下の --base>), ""))` に `ask=("on",)` を付けて作る。コマンドを `next` にしないのは、読み取りの対象と違うリポジトリへの提示が共通原則 C5（他のリポジトリへ公開する）に当たり、会話の AI が人の承認を得てから打つためである（設計書の決定 8）。当たらない C のすべてについて 1 回の読み取りでコマンドを返し、提示先で読み取りを打ち直させないのは、提示も同じ探索で C の成立と書き先を確かめるので、間に読み取りを挟んでも確かめられることが増えず、組織の探索と CLI の起動が C ごとに 1 回ずつ増えるだけだからである（設計書の決定 1 の `k+2` 回）。`--base` は C 自身の `reach.branches` ではなく、探索の基準の組織のルールセットが提示先に当たるブランチなので、出力の C の項目からは組み立てられない。そのため読み取りが C ごとに求めて返す。付く引数は次のとおりである。

| 引数 | 付ける値 |
| --- | --- |
| `--repo` | 提示先のリポジトリ |
| `--base` | 提示先のリポジトリで、`--org` の組織のルールセットが当たるブランチのうち、昇順で最初のもの。C が当たる既定ブランチとは限らない |
| `--org`・`--ruleset` | 今の組織と、今の組織のルールセットの ID（探索の基準）。C のルールセットの ID ではない。C が組織のルールセットでもリポジトリのルールセットでも同じ |
| `--workflow-repo`・`--workflow-path` | 今の値を引き継ぐ |
| `--change` | 提示先で提示する C の識別子。C の識別子は対象のルールセットの本体と適用範囲だけで決まるので、提示先での提示でも同じ値になる。提示は今と同じく `_wanted` でこの識別子の変更だけを選ぶので、提示先で A も作れても A は提示されない |

読み取りの `--change` は、これまでどおり受け付けるだけで使わない。

提示先と `--base` は次の順で決める。

1. 当たらない C を並び順に 1 つずつ取り、すべての C について 2〜5 を行う
2. その C の適用範囲のリポジトリを、名前を小文字にした昇順で 1 つずつ試す
3. そのリポジトリで組織のルールセットが当たるブランチを、`retire.org_branches` から取る。B の調べで解決していれば、新たに読まない
4. `retire.org_branches` に無ければ、組織のルールセットの本体（`reads.ruleset`。読み済み）の `ref_name` と、`retire.defaults` の既定ブランチの名前で、`_branches_of` を 1 回呼ぶ。`~DEFAULT_BRANCH` か既定ブランチの名前だけなら呼び出しは無い。ほかの字面の名前は 1 件ずつ、ワイルドカードはブランチの一覧を 1 回読む。同じリポジトリを 2 つ目の C で試すときは、1 回目の結果を使い、読み直さない
5. 当たるブランチが 1 件以上あれば、その C の提示先を、そのリポジトリと最初のブランチで決め、次の C へ進む。無いか読めなければ次のリポジトリを試す
6. その C のどのリポジトリでも決まらなければ、その C の項目は `command` を持たず、組織のルールセットが当たるブランチを適用範囲のどのリポジトリでも決められなかったという `reason` を持つ。次の C へ進む

この形で `resolve_target` を通る理由は次のとおりである。`resolve_target` は、リポジトリのルールセットと組織のルールセットの 2 つを `_single` で選ぶ。

- 組織のルールセット: C の適用範囲のリポジトリは、どれも廃止の範囲に入る。廃止の範囲は、`--org` の組織のルールセットが当たるリポジトリから作る。そのため提示先にも組織のルールセットが当たり、当たるブランチを `--base` にすれば、付けた `--ruleset` は組織のルールセットの選択に通る。ID を省くと、提示先で同じ組織のルールセットが複数当たったときに止まるので、ID は省かない
- リポジトリのルールセット: `--org` を付けると `--ruleset` は組織のルールセットを指すので、リポジトリのルールセットを名指しする手段が無い。そのため、`--base` のブランチにリポジトリのルールセットが 2 つ以上当たると、これまでは組織のルールセットを選ぶ前に止まっていた。この設計では、`--org` を付けたときに限り、リポジトリのルールセットが 1 つに決まらなくても止めず、A だけを作らない（上の `resolve_target`・`_survey_a` の行）。B と C は組織のルールセットと廃止の範囲だけで決まり、リポジトリのルールセットを使わないので、この場合も同じ C を作れる

探索の基準が同じなので、提示先での提示も同じ廃止の範囲から同じ C を作り、その C は書き先（提示先）に当たるので `ensure_writer` を通る。付けた `--change` により、その C が提示される。

呼び出しの回数: B の調べを省いた読み取りで、当たらない C があるときだけ、試したリポジトリごとに上の 4 の分だけ増える。同じリポジトリは C をまたいでも 1 回だけ読む。B の調べを行った読み取りでは増えない。当たらない C が k' 個あるとき、組織の探索は読み取り 1 回と提示先での提示 k' 回で、提示先で読み取りを打ち直す分は無い。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `present` | C の影響の欄は `_C_IMPACT` の固定の文 | 提示のコメント | 適用範囲のリポジトリとブランチの件数 |
| `present` | 適用範囲の一覧とハッシュ | 結果 JSON の `outputs.presentation.reach` | — |
| `_keep_applied` | 識別子・対象・許可の URL・経路・変更前の JSON のハッシュ・適用日時・観測かどうか | 手元の `<識別子>-applied.json`（0600） | 変更前の JSON の原文 |
| `_record_applied` | 手元の記録の相対の名前 | 結果 JSON の `outputs.applied.record` | 手元の記録の絶対パス（変更前の JSON の保存先 `before` は、今と同じく絶対パスで出す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `writer_reached` | `rp._resolved`・`Publisher.comment_unchanged` | 関数を読んだ | 使えない。`_resolved` は例外で返し、`comment_unchanged` は本文の参照だけを調べる（設計書の「文脈と制約」） |
| `ensure_writer` | `Stop` | — | 使う |
| `_presentable`・`_present_elsewhere` | `target_argv`・`github_rules._branches_of` | 関数を読んだ | `_present_elsewhere` は `target_argv(target._replace(repo=..., base=...), "")` を使う。空の種類では今の組織のルールセットの ID が付き、探索の基準を引き継ぐ。`--base` を組織のルールセットが当たるブランチにするので、`resolve_target` の選択に通る。当たるブランチは `_branches_of` で求める |
| `_result_writable` | `setup._reach` | 関数を読んだ | 使う |
| `_keep_applied` | `setup._private_file`・`_before_ref` | 関数を読んだ | 使う。相対の名前は `_before_ref(scope, name)` で作る |
| `_local_applied` | `rp.trusted_record` | 関数を読んだ | 使えない。GitHub のコメントの信用の判定で、手元のファイルを読まない |
| `_applied_name` | `_before_name` | 関数を読んだ | 形だけ倣う（原文のハッシュを名前に入れない。1 つの識別子に結果は 1 つのため） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `writer_reached` | 組織のルールセットの適用範囲に入る書き先で真 | `~DEFAULT_BRANCH` を含み書き先の既定ブランチを除外すると、キーがあっても偽 | 持ち主の違うリポジトリのルールセット（公開・社内・非公開のどれでも）、解決できない適用範囲で偽 |
| `present` | 書き先が適用範囲に入ればコメントを書き、影響の欄に件数が無い | A・B の影響の欄は今のまま件数 | 書き先が当たらなければコメントを送らず `precondition` |
| `_survey_result` | 先頭の C が当たらず 2 番目が当たると、2 番目の提示が `next` で、先頭の C は `outputs.elsewhere` に載る | `--org` の組織のルールセットが、C の当たるリポジトリの既定ブランチに当たらない（保守ブランチだけに当たる）とき、`outputs.elsewhere` のコマンドは `--base` にその保守ブランチと今の組織のルールセットの ID を付ける。そのコマンドは提示（`--permit --present --change <C の識別子>`）で、`--on` に提示先の PR を足して打つと `resolve_target` を通り、提示のコメントを書くまで通る。リポジトリのルールセットの C でも同じ。提示先の `--base` のブランチにリポジトリのルールセットが 2 つ当たる場合も、提示が止まらない。提示先の `--base` のブランチに ALLGREEN でない merge queue を持つリポジトリのルールセットが 1 つ当たり、提示先で A も作れる場合も、A でなく C の提示のコメントを書く。異なるリポジトリに当たる C が 2 つあり、組織のルールセットがそれぞれの保守ブランチだけに当たるとき、2 つのコマンドがそれぞれの保守ブランチを `--base` にして載る。先頭の C の提示先を決められず 2 番目の C では決められるとき、2 番目の項目にだけ `command` が載る | 当たらない C だけなら `next` を付けず、`outputs.elsewhere` に提示のコマンドが載る。読み取りの対象と違うリポジトリでの提示は、どの場合も `next` にならない。組織のルールセットがどの C のどのリポジトリでもブランチに当たらなければ、どの項目も `command` を持たず、要約に理由を書く |
| `survey_setup` | 当たらない C があると `_present_elsewhere` を呼ぶ | 当たらない C が 2 つあり同じリポジトリを試すとき、そのリポジトリのブランチの読み取りは 1 回 | 当たらない C が無ければ `_present_elsewhere` を呼ばず、ブランチの読み取りが増えない |
| `_survey_a` | `--org` 付きで `--base` にリポジトリのルールセットが 2 つ当たり、merge queue が ALLGREEN でないとき、A を作らず条件 1 の `blocked` に候補の ID を載せる | 同じく 2 つ当たるが、ブランチの merge queue がすでに ALLGREEN なら、条件 1 を載せない | `--org` が無ければ、今と同じく `resolve_target` が止まる |
| `queue_setup`・`apply` | 書き先が当たれば許可・意図を書く | — | 提示の後に書き先が外れると、許可・意図・`PUT` を送らず `precondition` |
| `_record_applied` | 書き先が当たれば結果のコメントを書く | — | `PUT` の後に書き先が外れるか適用範囲を解決できないと、コメントを送らず手元に記録して `ok` |
| `_already_applied` | 手元の記録が照合に合えば、適用範囲の解決もコメントもせず同じ結果を返す | 書き先が適用範囲に戻った後の打ち直しでも同じ結果 | 照合が合わない・読めないと書き換えずに `precondition` |
| `_keep_applied` | 0600 で書き、相対の名前を返す | 同じ中身の記録が既にあれば書き換えない | 書けなければ `transient`、中身が違えば `precondition` |

## 適用（規則の組み立て）

満たす決定: 決定 5、受け入れ条件 6・7・8、不変条件 I1

分け方の理由: 外す処理は今の `with_rules` の `removed` の扱いに足す。C の適用は `_write` をそのまま通り、書き込みの本体の組み立てを 1 か所に保つためである（Value 11）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `with_rules` | `adapters/github_rules.py` | 変更 | 変えない | `removed` を外した結果、必須のチェックの規則の項目が空になれば、その規則を規則ごと外す。ほかの項目が残る規則は残す |

- `with_rules`
  - 事後条件: 返す本体の `rules` は、変更前から次の 2 つを除いたものである。`removed` と同じ項目（`context` と `integration_id` がどちらも同じもの）と、空になった必須のチェックの規則である。ほかの規則の並びと中身、`rules` 以外のキーは変わらない。`ruleset` は書き換えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_write` | 書き込みの後の本体が組んだ本体と違う | 別の管理者の変更と重なった・GitHub が省いたキーを補った | `_writable(after) != _writable(body)` | 止める | `precondition`「書き換えた後のルールセットが、提示した変更のほかにも変更前と違う」と変更前の JSON の保存先 | 自動では戻さない（今と同じ） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `with_rules` | 提示した項目だけを外し、ほかの項目・規則・キーは同じ | 項目が空になる規則だけ規則ごと外れる | 名前が同じで発行元の違う項目は外さない |

## 結果の契約と手順書

満たす決定: 決定 6・決定 7・決定 8、受け入れ条件 1・15

分け方の理由: 契約と手順書は実行の中で呼ばれないので、関数を持たない（設計書の「構成要素」）。

- `result.schema.json` の `outputs.changes[].items` に、必須のキー `removed` を足す。`removed` は、`context`（文字列・必須）と `integration_id`（整数・任意）を持つオブジェクトの配列である。`changes` の説明の「（A・B）」を「（A・B・C）」に直す
- `result.schema.json` の `outputs` に `elsewhere` を足す。項目は `change`（文字列・必須）・`repo`（文字列・必須）と、`command`（`next` と同じ形のコマンド）か `reason`（文字列）のどちらか 1 つを持つオブジェクトの配列である。説明に、読み取りの対象と違うリポジトリでの C の提示で、人の承認を得てから打つこと（共通原則 C5）を書く
- `result.schema.json` の `outputs.applied.record` に説明を足す。値は、結果のコメントの URL か、結果のコメントを書けなかったときの手元の記録の、主 worktree のルートからの相対の名前であると書く
- `release-workflow.md` の「merge queue の検査を置く」の 2 を、次の順に直す
  1. `queue-setup` の読み取り（`--org` 付き）
  2. C の提示。読み取りの `outputs.elsewhere` にある、読み取りの対象と違うリポジトリでの提示は、提示先と、提示のコメントに載る内容（変更の識別子、対象の組織名かリポジトリ名、ルールセットの ID、本番ブランチ、外すチェック）を示して `AskUserQuestion` で承認を得てから打つ（共通原則 C5。提示先が複数なら 1 回の質問に並べてよい）。承認が得られなかった C は提示しない
  3. 承認の文の前に `outputs.presentation.reach.branches` と「外すチェック」の欄を示し、`reach.digest` を提示のコメントと突き合わせる
  4. 回答
  5. 適用
  6. すべての C の後に読み取りを 1 回打ち直し、B5 の `fix` に従う
  7. 既存のコピーを消す PR

  削除の PR へ進むかの判定の正本は、`_b5_fix` が作る B5 の `fix` の 1 か所である（この文書の「C の読み取り」の「分岐の条件と結果」の `_b5_fix` の表）。手順書の 6 には判定の条件を写さない。手順書には、打ち直した読み取りの B5 の `fix` に従うこと、`fix` が既存のコピーを消す PR を案内したときだけ 7 へ進むことの 2 つだけを書く。`fix` が C の適用を案内すれば 2 へ戻り、C の探索の `pending` の解消を案内すれば、その理由と直し方を利用者に示して 7 の前で止まる。これらも `fix` の文に従えば足り、手順書に条件を足さない。こうすると、削除の条件を変えるときは `_b5_fix` だけを直せばよく、手順書の更新漏れで会話の AI が古い条件で削除へ進むことが無い（Value 11）。

  承認の文を示すときに、適用の間は対象のルールセットをほかの管理者が変えない運用の条件を伝える。人の承認を `AskUserQuestion` で取る操作の表から「必須のチェック `ndf-release-config` を外す（手順 2）」の行を消し、「読み取りの対象と違うリポジトリへ C を提示する（手順 2、共通原則 C5）」の行を足す

### 単体テストの観点

| 対象 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `result.schema.json` | C の読み取りの出力が契約の検査を通る | A・B の `removed: []` が通る | `removed` の無い項目は契約の検査で落ちる |
