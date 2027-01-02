# 見直し（`--depth review`）

**具体例**: 業務システムの Web サービスで、3 スプリントぶりに見直しが起動した。枝刈りで重複 4 件を 1 件にまとめ、費用に見合わない 2 件を
「やらない」で閉じる。残った課題の順位を付け直し、次のリリースに入らない課題を後ろのマイルストーンへ移す。

対象は後回しのマイルストーン（`materials.deferred_milestones`）を除く open の全件である。後回しの課題の再評価は大整理で行う
（[overhaul.md](overhaul.md)）。起動の条件と、担うセッションの決め方は [depths.md](depths.md) にある。

## 3 つの手順

この順で通し、通した順を報告の `order` に残す。先に減らすのは、残らない課題の順位付けに費用を使わないためである。
新しい課題は探さない。システムの中の問題は課題発見（`ndf discover`）が、利用・市場・環境の変化から作るものは
Vision への提案（`ndf discover --aspect vision`）が受け持つ。

| # | `order` の値 | 手順 | 使う道具 |
| --- | --- | --- | --- |
| 1 | `prune` | 枝刈り: 重複・やらない・ルートコーズへの統合 | `ndf issues candidates --depth review` と SKILL.md の手順 2A / 2B |
| 2 | `rank` | 優先順位の再評価と順位付け | SKILL.md の手順 2C（`ndf issues rank`） |
| 3 | `milestones` | マイルストーンの再編 | [milestones.md](milestones.md) |

## 報告

最後に結果 JSON（[結果のコントラクト](../../../contracts/schemas/result.schema.json) の形）の報告を、この回の `candidates`・`rank`・`apply` の
結果から組んで作業ディレクトリに書き、深さの記録を残す（取れない値は `null`）。

```bash
ndf issues depth-record --depth review --event ran   # 秒の上限で打ち切ったら --event timed_out --left <残りの番号>
```

| `metrics` のキー | 中身 |
| --- | --- |
| `trigger` | 起動した条件（`ndf issues due review` の値） |
| `order` | 通した手順（上の表の値の並び） |
| `closed` | 閉じた課題の番号 |
| `open_before` / `open_after` | 見直しの前と後の open の件数 |
| `rank_changes` | 順位の変わった課題（番号・前・後） |
| `waiting` | `needs-decision` を付けた課題と、承認の要る反映 |
