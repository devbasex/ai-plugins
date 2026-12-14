# DooD の開発コンテナでテスト環境を使う

開発コンテナがホストの Docker を使う形（DooD）では、バインド元のパスをホストが解く。NDF は `NDF_WORKTREE` を
ホストのパスへ直して compose へ渡すため、**定義のバインド元は `.` などの相対パスでなく `${NDF_WORKTREE}` で書く**
（相対パスは compose が開発コンテナの中のパスへ解くので直らない）。

```yaml
services:
  app:
    volumes:
      - "${NDF_WORKTREE}:/app"
```

ホストのパスは次の順に決める。

1. 明示したホストのパスの対応表。環境変数 `NDF_HOST_PATHS` があればそれだけを、無ければ設定の `testenv.host_paths` を読む
2. 開発コンテナ自身のマウント（`docker container inspect <ホスト名>`）のうち、worktree を含む最も深いもの
3. 自分のコンテナを引けなければ直さない（ホストで直接動く環境と DinD）

```bash
export NDF_HOST_PATHS='/work=/home/me/src;/data=/srv/data'   # <開発コンテナの中のパス>=<ホストのパス> を ; で区切る
```

**開発コンテナのホスト名を変えている（`hostname:`・`network_mode: host`）と 2 で引けず、3 へ進む。** この場合は
対応表を渡す。渡る値は `ndf worktree testenv compose-env "$WT"` の `items` の `NDF_WORKTREE` で確かめられる（`env` か `up` の後）。

worktree がどのマウントの下にも無い（開発コンテナの `/tmp` など）と、デーモンから見えず空のバインドになる。
`up` は compose を打つ前に止まり、理由と直し方を `summary` に出す。`stop`・`down`・`reclaim` は止めない。直し方は、マウントの
下へ worktree を作り直すか、対応表を渡すかである。cross-review と cross-refactoring の worktree は、既定では
`<メインディレクトリ>/.ndf/var/work/` の下に置く。環境変数 `NDF_WORKTREE_BASE` で移すときもマウントの下を指す。
