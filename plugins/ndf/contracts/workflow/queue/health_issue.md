`ndf supervisor` の健全さの見張り（`{id}`）で、「{what}」がしきい値を超えた。

## 測った値

| 今の値 | 前の値 | 目標 | しきい値 |
| --- | --- | --- | --- |
| {now} | {last} | {target} | {threshold} |

根拠:

{evidence}

{guide}

## 見張りの続き

この Issue が開いている間に測った値は、新しい Issue を作らずにコメントで足す。閉じると、次の間隔で測り直し、良くなったかをこの Issue に残す。
目標・しきい値を変えるか、この見張りをやめるには、`.ndf/project.json` の `workflow.health.items.{id}` に書く。
