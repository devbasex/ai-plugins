# #5456 マージ前の手動確認の記録（受け入れ条件 1・4）

[requirements.md](./requirements.md) の「検証手段」の「手動確認（マージ前）」を、本物の Docker で行った記録である。

| 項目 | 値 |
| --- | --- |
| 日時 | 2026-12-09 15:37〜15:40（JST） |
| 確かめたコミット | `10a4f8eedc08bac26f98edc5ecf27d88733a57d7`（ブランチ `sprint/5456-testenv-shared-db-u5456-ffeb3dc8`。単位 1〜4 の実装を含む） |
| NDF | この worktree の `plugins/ndf/bin/ndf`（版 11.3.8 の venv で、この worktree の `src` を読む） |
| Docker | Server 29.4.3。イメージ `mysql:8.0.42`・`valkey/valkey:8` |

## 結果

| 受け入れ条件 | 合否 | 根拠 |
| --- | --- | --- |
| 1: worktree 3 つでテストを走らせた後、DB とキャッシュのコンテナがそれぞれ 1 つ | 合格 | 3 つの worktree の `test` がどれも `ok` で終わり、違う接頭辞を受け取った。その後の `docker ps` では、見本の DB とキャッシュのコンテナは共用のストアのプロジェクト `ndf5456-store` の 2 つ（mysql 1・valkey 1）だけだった。worktree の環境名のプロジェクト（`ndf5456-sample-wt-*`）のコンテナは 0 |
| 4: worktree を 1 つ NDF で外すと、その接頭辞の DB だけが消え、残りの 2 つが残る | 合格 | `feat-b` を外すと、その接頭辞 `wta73e050ac462` の DB 2 つとキー 1 つだけが消え、`feat-a`・`feat-c` の接頭辞の DB とキーは残った。共用のストアのコンテナ・ボリューム・ネットワークも残った |

## 見本のリポジトリ

scratchpad の下に `git init` で作った（リポジトリ名 `ndf5456-sample`。コミットしていない一時のもの）。worktree は `git worktree add` で `.worktrees/feat-a`・`feat-b`・`feat-c` の 3 つを作った。

`.ndf/worktree.json`:

```json
{
  "version": 1,
  "testenv": {
    "port_band": [47000, 48279],
    "port_roles": {"http": 0},
    "shared_network": "ndf5456-test-net",
    "test_kinds": {
      "stateful": {"run": "sh scripts/test.sh"}
    },
    "shared_store": {
      "project": "ndf5456-store",
      "compose_files": ["docker/compose.store.yml"],
      "services": ["mysql", "valkey"],
      "prefix_env": "TEST_DB_PREFIX",
      "drop_command": "sh scripts/drop-test-data.sh"
    }
  }
}
```

- `docker/compose.store.yml`: `mysql`（`mysql:8.0.42`、名前付きのボリューム `mysql-data`、`mysqladmin ping` の healthcheck）と `valkey`（`valkey/valkey:8`、`valkey-cli ping` の healthcheck）。既定のネットワークの名前を `${NDF_SHARED_NETWORK}` にした。資格情報を持たない見本にするため、MySQL は空のパスワードを許した
- `scripts/test.sh`（テストのコマンド）: `TEST_DB_PREFIX` で受け取った接頭辞の DB `<接頭辞>` と `<接頭辞>_extra` を作り、キー `<接頭辞>:k1` を書く
- `scripts/drop-test-data.sh`（`drop_command`）: `NDF_STORE_PREFIX` と `NDF_STORE_PROJECT` を読み、`information_schema.schemata` から `schema_name = '<接頭辞>' OR schema_name LIKE '<接頭辞>\_%'` の DB を選んで `DROP DATABASE IF EXISTS` で消す。続けて `valkey-cli --scan --pattern '<接頭辞>:*'` のキーを `UNLINK` で消す（design-detail.md の「並行と排他」と plan.md の見本の形）

worktree 用の compose の定義（`localenv`）は置いていない。共用のモードの確認に要らないためで、`down` は定義が無いときの経路（コンテナが残っていないと確かめて解放する）を通る。

## 手順と出力の要点

### 0. 共用のストアを起動する前の `test`（受け入れ条件 7 の副次の確認）

```text
$ ndf worktree testenv test <見本>/.worktrees/feat-a --kind stateful
{"status": "stopped", "summary": "共用のストア ndf5456-store のサービスが止まっている: mysql, valkey（shared_network: ndf5456-test-net）。`ndf worktree testenv store-up` で起動してから実行し直す", "cause": {"kind": "precondition", ...}}
exit=3
```

この `test` でも割り当て（`assign`）は先に行われ、`feat-a` の行に `store_prefix` が書かれた（設計どおり、生死の確認は割り当ての後）。

### 1. 共用のストアを起動する

```text
$ ndf worktree testenv store-up        # 見本のメインディレクトリで打つ
{"status": "ok", "summary": "共用のストアを起動した: ndf5456-store（mysql, valkey）", "metrics": {"project": "ndf5456-store", "services": ["mysql", "valkey"]}}
```

### 2. 3 つの worktree でテストを走らせる

```text
$ ndf worktree testenv test <見本>/.worktrees/feat-a --kind stateful
test ok: prefix=wt16e7bd4d5482
{"status": "ok", "summary": "テスト（stateful）が通った", "metrics": {"exit": 0}}
$ ndf worktree testenv test <見本>/.worktrees/feat-b --kind stateful
test ok: prefix=wta73e050ac462
{"status": "ok", ...}
$ ndf worktree testenv test <見本>/.worktrees/feat-c --kind stateful
test ok: prefix=wtaf8ee5ed0de4
{"status": "ok", ...}
```

### 3. 受け入れ条件 1: コンテナの数

```text
$ docker ps --filter name=ndf5456 --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Label "com.docker.compose.project"}}'
ndf5456-store-mysql-1   mysql:8.0.42      Up 21 seconds (healthy)   ndf5456-store
ndf5456-store-valkey-1  valkey/valkey:8   Up 21 seconds (healthy)   ndf5456-store

$ docker ps -a ... | grep -c "ndf5456-sample-wt-"     # worktree の環境名のプロジェクトのコンテナ（停止済みを含む）
0
$ docker ps --filter ancestor=mysql:8.0.42 ... | grep -c ndf5456
1
$ docker ps --filter ancestor=valkey/valkey:8 ... | grep -c ndf5456
1
```

同じ Docker の上では、ほかのリポジトリのコンテナ（`p20261209a-*`・`carul-*` など）も動いていた。それらは数えず、触っていない。

外す前の DB とキー:

```text
$ docker exec ndf5456-store-mysql-1 mysql -uroot -N -e "SHOW DATABASES"
information_schema
mysql
performance_schema
sys
wt16e7bd4d5482
wt16e7bd4d5482_extra
wta73e050ac462
wta73e050ac462_extra
wtaf8ee5ed0de4
wtaf8ee5ed0de4_extra

$ docker exec ndf5456-store-valkey-1 valkey-cli --scan --pattern 'wt*'
wt16e7bd4d5482:k1
wta73e050ac462:k1
wtaf8ee5ed0de4:k1
```

割り当て表（`.ndf/var/worktree-registry.json`）の行の `store_prefix` は、`feat-a`（スロット 0）が `wt16e7bd4d5482`、`feat-b`（スロット 1）が `wta73e050ac462`、`feat-c`（スロット 2）が `wtaf8ee5ed0de4` だった。

### 4. 受け入れ条件 4: worktree を 1 つ外す

外す経路には `ndf worktree cleanup` を使った。`cleanup` はブランチの PR を GitHub から読んで消すかを決めるが、見本のリポジトリには GitHub のリモートも PR も無い。そこで、`ndf worktree cleanup` の処理（`ndf.cli.main(["worktree", "cleanup"])`）を、PR の読み手（`domains/worktree/cli.py` の `_hub`）だけ差し替えて打った。差し替えた読み手は、`feat-b` にだけマージ済みの PR があると返す。それより後の処理（`cleanup.cleanup` → `removal.remove_evacuating` → `testenv_sweep.close_for_removal` → `testenv.down` → `_drop_data` → `testenv_store.drop_prefix`、続けて `git worktree remove` と `git branch -d`）は、そのまま実装のコードが打っている。

```text
$ python cleanup_with_fake_pr.py feat-b     # 見本のメインディレクトリで打つ。PYTHONPATH はこの worktree の plugins/ndf/src
{"status": "ok", "summary": "消した worktree: 1 件（見た 3 件）", "items": [
  {"branch": "feat-a", "verdict": "no_pr", "removed": false, ...},
  {"branch": "feat-b", "verdict": "remove", "removed": true, "branch_deleted": true, ...},
  {"branch": "feat-c", "verdict": "no_pr", "removed": false, ...}],
 "metrics": {"worktrees": 3, "removed": 1, "branches_deleted": 1}}
```

外した後:

```text
$ git worktree list
<見本>                     259585d [main]
<見本>/.worktrees/feat-a   259585d [feat-a]
<見本>/.worktrees/feat-c   259585d [feat-c]

$ docker exec ndf5456-store-mysql-1 mysql -uroot -N -e "SHOW DATABASES"
information_schema
mysql
performance_schema
sys
wt16e7bd4d5482
wt16e7bd4d5482_extra
wtaf8ee5ed0de4
wtaf8ee5ed0de4_extra

$ docker exec ndf5456-store-valkey-1 valkey-cli --scan --pattern 'wt*'
wt16e7bd4d5482:k1
wtaf8ee5ed0de4:k1

$ docker ps --filter name=ndf5456 ...
ndf5456-store-mysql-1   mysql:8.0.42      Up 46 seconds (healthy)
ndf5456-store-valkey-1  valkey/valkey:8   Up 46 seconds (healthy)

$ docker volume ls --filter label=com.docker.compose.project=ndf5456-store
ndf5456-store_mysql-data
$ docker network ls --filter name=ndf5456
ndf5456-test-net
```

割り当て表では、`feat-b` の行だけに `released_at`（`2026-12-09T06:38:56Z`、JST で 15:38:56）が入り、`feat-a`・`feat-c` の行は未解放のままだった。

## 片付け

- `docker compose -p ndf5456-store -f docker/compose.store.yml down --volumes` で、見本のコンテナ 2 つ・ボリューム `ndf5456-store_mysql-data`（とプロジェクトの無名のボリューム）・ネットワーク `ndf5456-test-net` を消した。消した後、名前に `ndf5456` を含むコンテナ・ボリューム・ネットワークと、プロジェクトのラベルが `ndf5456-store` のボリュームは 0 件
- 残りの worktree（`feat-a`・`feat-c`）は `git worktree remove` で外した
- ほかのリポジトリのコンテナには触っていない

## 確かめていないこと

- `ndf worktree cleanup` と `ndf worktree merged` が GitHub から PR を読む部分は通していない（見本に PR が無いため、読み手を差し替えた）。外す処理そのもの（テスト環境の破棄と接頭辞のデータの消去）は差し替えていない
- 回収（`ndf worktree testenv reclaim`）と `down --volumes` の直接の呼び出しは、この確認の範囲の外（単体テストが受け持つ）
