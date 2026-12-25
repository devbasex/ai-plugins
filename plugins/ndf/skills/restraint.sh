#!/bin/sh
# Skill の本文の行いの縛り 1 つを出す（#7163）: sh restraint.sh <Skill 名> <縛りの名前>
# SKILL.md の !`...` が、Skill を開いたときに呼ぶ。文は同じ Skill の restraints.md にあり、
# ミッションのセッション（NDF_MISSION_SESSION）では、縛りの代わりに <!-- mission --> の後ろの文か、既定の 1 文を出す。
awk -v name="$2" -v mission="${NDF_MISSION_SESSION:+1}" '
  /^<!-- restraint: / { on = ($3 == name); alt = 0; next }
  on && /^<!-- mission -->$/ { alt = 1; next }
  on && alt == (mission != "") { print; if (NF) said = 1 }
  END { if (mission != "" && !said) print "（ミッションのセッションには、ここの決まりは無い。参照の文書にある同じ決まりも当たらない）" }
' "$(dirname "$0")/$1/restraints.md"
