"""本文が人の回答・承認を待って終えたかをルールだけで判定する（#4000）。

10 系の `scripts/lib/wait_notice.py` の「本文の判定」（`classify_reply_wait`）を移した。最後の 3 行の取り方・
操作の案内の外し方は 10 系と同じである。語の列には 11.0.22 の `classify_reply` が拾う本人の回答待ちの言い回し
（「返答を待ちます」「ご回答をお待ちしています」）を足し、文の分け方はインラインコード・リンク先・URL の中の記号で切らない。guard `stop-wait` が軽いモデルの前に当てるのは `reply_kind` で、
`classify_reply_wait` の待ちの文から、かぎ括弧の引用と、別の場所（ほかのセッション・レーン）の待ちの報告を外す。

hook の閉包に入るため、標準ライブラリと、コードのブロックの行を決める `ndf.adapters.markdown`（CommonMark の解析）だけを読む。
"""

from __future__ import annotations

import re
from typing import NamedTuple

ANSWER = "回答待ち"
APPROVAL = "承認待ち"
NONE = "待ちでない"

# 本文の判定の語。リポジトリごとに変える設定は持たない（10 系の #821 の決定 1）
WAIT_ENDINGS = ("?", "？", "ですか", "ますか", "でしょうか", "ませんか", "ましょうか")
WAIT_CONTAINS = ("ください", "お願いします", "いただければ", "もらえれば", "よろしければ", "てよければ", "でよければ", "問題なければ")
# 利用者の返事を待つと述べる文。末尾が「待っています」でも待ちの文にする
USER_WAIT_CONTAINS = (
    "承認を待",
    "返事を待",
    "答えを待",
    "判断を待",
    "指示を待",
    "承認の指示",
    "ご意向を伺",
    "入力を待",
    # 11.0.22 の `classify_reply` が拾う本人の回答待ち（「返答を待ちます」「ご回答をお待ちしています」）
    "返答を待",
    "回答を待",
    "回答をお待ち",
    "返事をお待ち",
    "返答をお待ち",
    "確認をお待ち",
    "承認をお待ち",
    "指示をお待ち",
    "判断をお待ち",
)
# 待つ相手を語で決めない「お待ちしています」（11.0.22 の `classify_reply` が拾う形）。条件の添え書き
# （「ご質問があれば、ご連絡をお待ちしています。」）のときだけ待ちから外す
GENERIC_USER_WAIT = ("お待ちしています", "お待ちしております")
# 条件つきのリクエスト（「…がある場合は…ください」）は、待たずに進む応答の添え書きとして待ちの文から外す
CONDITIONAL_MARKERS = ("場合は", "あれば", "場合には", "際は")
# 後の時点の条件（「ゲートに来たら、承認をお願いします」「止めたいときは…ください」）も添え書きとして外す。ただし結果を
# 返してもらうリクエスト（「ログインしたら伝えてください」）は、返事を待つので待ちに残す。2026-12-04〜12 の変更要求の
# 誤検知の型から足した（#5823）
# 「たら」は読点か空白が続く形だけ（「見当たらない」に当てない）
LATER_MARKERS = re.compile(r"[たど]ら[、，,\s]|ときは|ときや|ときに|時は")
REPORT_BACK_WORDS = ("伝え", "教え", "知らせ", "連絡", "返事", "返信")
# 待つ動詞（「回答を待」）の後の、同じ句の打ち消し（「今は人の回答を待っていません」「承認を待たずに進む」）。変更要求を受けて
# 書き直した「待っていない」の報告を、また待ちと読んで変更を要求していた。「待つまで進めません」は待ちに残す（#5823）
_NEGATION = re.compile(r"^たず|ません|ない")
_NOT_NEGATION = re.compile(r"まで|から")
_CLAUSE_BREAK = re.compile(r"[、，,。]")
BACKGROUND_WAIT_ENDINGS = ("待ちます", "待っています")
APPROVAL_WORDS = (
    "承認",
    "許可",
    "マージ",
    "てよいですか",
    "てよければ",
    "てよろしいですか",
    "でよいですか",
    "でよろしいですか",
    "でよろしいでしょうか",
    "てよいか",
    "よろしければ",
    "でよければ",
    "問題なければ",
    "進めて",
    "approve",
)
# 操作の案内（「アプリを再起動してください」）にだけ現れるリクエストの語。回答・承認を待つ質問とは分ける
INSTRUCTION_ONLY = ("ください", "お願いします")
# 操作の案内と見なす動詞（許可リスト）。リクエストの語だけの文は、これを含むときに限り待ちから外す
OPERATION_VERBS = (
    "再起動",
    "起動し直",
    "開き直",
    "読み込み直",
    "再読み込み",
    "リロード",
    "インストール",
    "導入",
    "実行して",
    "ログインし直",
    "再ログイン",
)
# 回答・判断を求める語。操作の動詞と並んでも待ちに残す
REPLY_WORDS = ("確認", "選", "教え", "回答", "答え", "判断", "レビュー", "返事", "指示", "意見", "知らせ", "決め")
# 見出しの種類（`_heading_kind` の返り）。ASKS は本文で終える質問の見出し、REQUESTS は後に本文が続くが見出しで
# 承認・選択を明示的に求める見出し、UNSURE は利用者への質問か章題かを語の形で決められない見出し
ASKS = "asks"
REQUESTS = "heading_requests"
UNSURE = "unsure"
# モデルへ判定を委ねる見出し（`ProseReading.delegated`）
_DELEGATED = (REQUESTS, UNSURE)
# 見出しで利用者に承認・許可を求める形（「このままマージしてよいですか？」）。承認の語（「承認」「マージ」）の出現だけでは
# 求めると読まない（「マージの承認は必要ですか？」は事実の質問）
_PERMISSION_ASKS = (
    "てよいですか",
    "てよろしいですか",
    "てもよいですか",
    "てもよろしいですか",
    "てもいいですか",
    "ていいですか",
    "でよいですか",
    "でよろしいですか",
    "でよろしいでしょうか",
    "でいいですか",
    "てよいか",
    "てもよいか",
    "でよいか",
    "てよければ",
    "でよければ",
    "よろしければ",
    "問題なければ",
)
# 見出しで選択肢から選ばせる語（「どちらの案で進めますか？」）。手段を問う「どのように」は数えない
_CHOICE_ASK = re.compile(r"どちら|どっち|どれ|いずれ|選|どの(?!よう|程度|くらい|ぐらい)")
# 見出しが項目から選ぶ行為を求める語（「どちらの案で進めますか？」「どれにしますか？」）。事実を尋ねる
# 「どのファイルが変更されましたか？」は当たらず、下の箇条書きは選択肢でなく報告の一覧
_PICK_ACT = re.compile(r"選|進め|にしますか|にしましょうか|決め|採用|採り")
# 箇条書きの項目が選択肢であることを示す頭（「案 A: …」「A. …」「a. …」「選択肢 1」「Option B」）。1 字の頭の
# 「:」「)」は大文字だけで、「.」は大文字・小文字とも後に空白か行末が続くときだけ数える（ファイル名の「a.py」を案と読まない）
_OPTION_ITEM = re.compile(
    r"^(?:案|選択肢|オプション|option|プラン|plan)\s*\S|^(?-i:[A-ZＡ-Ｚ])\s*(?:[:：)）]|\.(?=\s|$))"
    r"|^(?-i:[a-zａ-ｚ])\.(?=\s|$)",
    re.IGNORECASE,
)
# 見出しと直下の本文が同じ事柄を述べているかを見る語（漢字・カタカナ・英数字の 2 字以上の並び）
_TERM = re.compile(r"[一-龥々ァ-ヶー]{2,}|[A-Za-z0-9]{2,}")
# 見出しの質問への回答と読む、調べた結論を述べる末尾（「再起動は不要だと確認しました」）
_CONCLUSION_ENDINGS = (
    "と確認しました",
    "ことを確認しました",
    "と分かりました",
    "ことが分かりました",
    "とわかりました",
    "ことがわかりました",
    "と判明しました",
    "ことが判明しました",
)

_SENTENCE_END = re.compile(r"(?<=[。？?！])")
# 文の区切りに数えない範囲: インラインコード・リンク先・URL（クエリの `?` を文末と読まない）。リンク先は山括弧で
# 囲んだ形（空白を含められる）・入れ子 1 つの丸括弧を含む形・タイトルつきの形まで 1 つの範囲にする
_INLINE_CODE = r"`[^`\n]+`"
_LINK_DEST = r"\]\(\s*(?:<[^<>\n]*>|[^\s()<>]*(?:\([^\s()]*\)[^\s()]*)*)(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"
_URL = r"https?://[^\s`()（）「」『』。、？！]+"
_OPAQUE = re.compile(f"{_INLINE_CODE}|{_LINK_DEST}|{_URL}")
# インラインコードの中身の置き換え。示した値（`answer=回答を待つ`）を待ちの語として読まない
_CODE_PLACEHOLDER = "`_`"
# 文の区切りの記号の、範囲の中での置き換え（判定の語にも末尾の形にも当たらない字）
_OPAQUE_MARKS = str.maketrans({"。": "．", "？": "＿", "?": "_", "！": "＿", "!": "_"})
# 別の場所の待ちの報告の後の、句のつなぎ（「…待っていますが、」の「っていますが、」）
_CLAUSE_SEPARATORS = "、，, "
# 句の区切り（読点の後で切る）。主題の「は」「も」で終わる句は次の句の主体なので、次の句とつなぐ（「別のレーンは、承認を待っています。」）
_CLAUSE_END = re.compile(r"(?<=[、，,])")
_TOPIC_ENDINGS = ("は", "も")
# 句の主体（最初の「は」「が」「も」までの句頭。句の末尾の「…ますが、」のつなぎは主体に数えない）
_CLAUSE_TOPIC = re.compile(r"^[^。]*?[はがも](?!$)")
_PAREN_INNER = re.compile(r"[（(]([^（）()]*)[）)]")
_TRAILING_PAREN = re.compile(r"\s*(?:（[^（）]*）|\([^()]*\))\s*$")
_DECORATION = "*_`~ 　"
_HEADING = re.compile(r"^#{1,6}(?:\s|$)")
# ATX の見出しの開きの `#` と、閉じの `#` の並び（見出しの文だけを残す）
_HEADING_MARKS = re.compile(r"^#{1,6}\s*|\s+#+\s*$")
_BULLET = re.compile(r"^(?:[-*+・]|\d+[.)])\s+")
# かぎ括弧の引用（ほかの人の質問を引いて経緯を書いた文を、本人の質問と読まない）
_QUOTED = re.compile(r"「[^「」]*」|『[^『』]*』")
# 別の場所（ほかのセッション・レーン）の待ちを報告する文。11 系の `classify_reply` と同じ形
_ELSEWHERE_PLACES = r"(セッション|レーン|計画|オーガナイザー)"
ELSEWHERE_RE = re.compile(rf"(別の|ほかの|他の)?{_ELSEWHERE_PLACES}[^\n]{{0,40}}(承認|回答|判断)[^\n]{{0,10}}待")
# 句の中の別の場所の待ちの報告。USER_WAIT_CONTAINS で待ちにした語（確認・指示・返事など）も報告として外す
_ELSEWHERE_CLAUSE_RE = re.compile(
    rf"(別の|ほかの|他の)?{_ELSEWHERE_PLACES}[^\n]{{0,40}}(承認|回答|判断|確認|指示|返事|返答|答え|入力|意向)[^\n]{{0,10}}待"
)
_ELSEWHERE_PLACE = re.compile(_ELSEWHERE_PLACES)
# 主体を書かない句でも、こちらの操作への承認・回答を求める句と読む目じるしの語（前の句の別の場所を引き継がない）
_OWN_REQUEST_MARKERS = ("こちら", "私", "当方", "てよいか", "てよろしいか", "でよいか", "でよろしいか", "てもよいか")
# 人の返事でないものを待つ「お待ちしています」（「CI の結果をお待ちしています。」）。待ちの文に数えない
_NON_REPLY_WAIT = re.compile(r"(結果|完了|終了|終わり|処理|反映|実行|ビルド|デプロイ|ジョブ|テスト|CI)をお待ち")
# 回答・承認を求めない定型の結び（「引き続きよろしくお願いします。」）。文がこれだけなら待ちの文に数えない。
# 求めるものを書いたリクエスト（「ご確認をよろしくお願いします。」）は当たらず、待ちに残る
_CLOSING = re.compile(
    r"^(?:(?:引き続き|今後とも|今後も|どうぞ|何卒|なにとぞ|以上です|以上)[、，,\s]*)*"
    r"よろしくお願い(?:します|いたします|致します|申し上げます)$"
    r"|^以上(?:です|となります)?$"
)
# 定型の結びの前の文が完了の報告だけと確かめる末尾（丁寧の過去の言い切り）。これで終わらない文が 1 つでもあれば、
# ルールで通さずに軽いモデルへ渡す（「いかがでしょう。」「判断が必要です。」は当たらない）
_REPORT_ENDINGS = ("ました", "でした")


def _markdown_lines(text: str) -> list[str]:
    """markdown-it と同じ数え方の行（改行は `\\r\\n`・`\\r`・`\\n` だけ。末尾の改行の後は行にしない）。

    `str.splitlines` は U+2028 なども改行に数えるので使わない（行がずれるとコードの行を本文と取り違える）。
    `reply_judge.judge_text` も `markdown.code_lines` の返りと行を合わせるためにこれを使う。
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized:
        return []
    lines = normalized.split("\n")
    return lines[:-1] if normalized.endswith("\n") else lines


class ProseLine(NamedTuple):
    """本文の 1 行。`bullet` は箇条書きの項目か。`heading` は ATX の見出しか（`text` は `#` を外した文）。"""

    text: str
    bullet: bool
    heading: bool = False


def prose_lines(text: str) -> list[ProseLine]:
    """コードのブロック・引用・表を除いた、空でない行。見出しは `heading` を真にして残す。

    見出しは最後の 3 行にも完了の報告の文にも数えず、利用者への質問の見出し（`_heading_kind`）だけを待ちの
    候補にする（`_waits`）。
    コードのブロック（囲みの種類と長さ・インデントのコード）は CommonMark の解析（`markdown.code_lines`）で決める。
    本文の全行の抜き出しはこの 1 つだけで行う。呼び手は返りを持ち、`read_prose` へ渡す（1 回の Stop で 2 回しない）。
    """
    from ndf.adapters import markdown

    lines = _markdown_lines(text)
    code = markdown.code_lines(text)
    out: list[ProseLine] = []
    for raw, in_code in zip(lines, code):
        line = raw.strip()
        if in_code or not line or line.startswith((">", "|")):
            continue
        if _HEADING.match(line):
            heading = _HEADING_MARKS.sub("", line)
            if heading:
                out.append(ProseLine(heading, False, True))
            continue
        stripped = _BULLET.sub("", line)
        out.append(ProseLine(stripped, stripped != line))
    return out


def _last_lines(lines: list[ProseLine]) -> list[str]:
    """見出しを除いた最後の 3 行。箇条書きで終わるなら、その箇条書きの前置きの行まで含める（「どうしますか。」＋選択肢）。"""
    body = [line for line in lines if not line.heading]
    start = max(0, len(body) - 3)
    while 0 < start and body[start].bullet:
        start -= 1
    return [line.text for line in body[start:]]


def _heading_kind(lines: list[ProseLine], at: int) -> str | None:
    """`at` の見出しの種類。ASKS・REQUESTS・UNSURE か、章題なら None。

    見出しが回答・承認を待つ文を持つときだけ質問の候補にする。後に本文の行が無い（「## このまま進めてよいですか？」で
    終える）ときは ASKS。後に本文が続く質問の見出しは、利用者への質問か章題かを語の形で決めきれないので、ルールで
    待ちにはしない。そのうち、待ちの文がどれも別の場所の待ちの報告だけ（「## 別のレーンは承認を待っています」）の
    見出しは章題（None）。残りのうち、見出しで承認・選択を明示的に求める（`_requests`）ものは、直下の本文に
    関わらず REQUESTS（モデルを使えない Stop ではルールの待ちとして扱う）。直下の本文が回答か判断の材料かを語の形で
    分けると場合分けが尽きないためである。ほかは、直下の本文が質問への回答を言い切っている（`_answered`）なら章題、
    残りは UNSURE。REQUESTS と UNSURE はモデルの判定へ回す（`read_prose`）。
    """
    asks = [s for s in _sentences([lines[at].text]) if _asks_reply(s)]
    if not asks:
        return None
    if not any(not line.heading for line in lines[at + 1 :]):
        return ASKS
    asks = [s for s in asks if not _only_elsewhere(s)]
    if not asks:
        return None
    below: list[ProseLine] = []
    for line in lines[at + 1 :]:
        if line.heading:
            break
        below.append(line)
    if _requests(asks, below):
        # 明示的なリクエストは、直下の本文が回答に見えても章題にしない（回答か判断の材料かはルールで決めず、モデルへ回す）
        return REQUESTS
    return None if _answered(lines[at].text, below) else UNSURE


def _requests(asks: list[str], below: list[ProseLine]) -> bool:
    """見出しの質問が、利用者に承認・選択を明示的に求めているか。

    許可を求める形（`_PERMISSION_ASKS`）・返事を待つと述べる文・回答や承認の語を持つリクエスト（「確認してください」）・
    申し出（「…ましょうか？」「このまま…ますか？」）・箇条書きを従え、選ぶ行為（`_PICK_ACT`）を求めるか項目が案の形
    （`_OPTION_ITEM`）の選ばせる質問（「どちらの案で進めますか？」の下に、前置きの文があってもよい案の箇条書き）を
    求めると読む。直下の本文は見ない（「はい、」で始まる FAQ の回答か判断の材料かは、語の形で決めずモデルへ回す）。
    """
    bullets = [line for line in below if line.bullet]
    for sentence in asks:
        core = _core(sentence).rstrip("?？")
        if any(w in core for w in _PERMISSION_ASKS) or _user_wait(core):
            return True
        if core.endswith("ましょうか") or (core.startswith("このまま") and core.endswith("ますか")):
            return True
        if any(w in core for w in REPLY_WORDS + APPROVAL_WORDS) and any(w in core for w in WAIT_CONTAINS):
            return True
        options = any(_OPTION_ITEM.match(line.text) for line in bullets)
        if bullets and _CHOICE_ASK.search(core) and (_PICK_ACT.search(core) or options):
            return True
    return sum(1 for line in bullets if _OPTION_ITEM.match(line.text)) >= 2


def _answered(heading: str, below: list[ProseLine]) -> bool:
    """見出しの質問に直下の本文が回答を言い切っているか（「## 再起動は必要ですか？」の下の「再起動は不要だと確認しました。」）。

    直下（次の見出しまで）が箇条書きを含まず、末尾の定型の結びを外した文がどれも待ちの形でない丁寧の過去の言い切り
    （`_REPORT_ENDINGS`）で、最初の文が見出しの語（`_TERM`）を含み、調べた結論を述べる形（`_CONCLUSION_ENDINGS`。
    「…と確認しました」「…ことを確認しました」）で終わるときだけ真。見出しと共通の語を持つだけの報告（「## 既存の設定を
    使いますか？」の下の「既存の設定でテストはすべて通りました。」）は判断の材料かもしれないので回答と読まない。
    """
    if not below or any(line.bullet for line in below):
        return False
    body = _sentences([line.text for line in below])
    while body and _CLOSING.match(_core(body[-1])) and not _paren_wait(body[-1]):
        body.pop()
    if not body or not _plain_reports(body):
        return False
    first = _core(body[0])
    return first.endswith(_CONCLUSION_ENDINGS) and any(term in first for term in _TERM.findall(_core(heading)))


def _opaque(match: re.Match[str]) -> str:
    """区切りに数えない範囲の置き換え。インラインコードは中身ごと伏せ、リンク先と URL は区切りの記号だけを替える。"""
    text = match.group(0)
    if text.startswith("`"):
        return _CODE_PLACEHOLDER
    return text.translate(_OPAQUE_MARKS)


def _sentences(lines: list[str]) -> list[str]:
    """行の並びを、句点・疑問符・感嘆符で切った文の並びにする。"""
    out: list[str] = []
    for line in lines:
        line = _OPAQUE.sub(_opaque, line)
        for part in _SENTENCE_END.split(line):
            s = part.strip()
            if s:
                out.append(s)
    return out


def _core(sentence: str) -> str:
    """文の末尾の句点・飾り・括弧書きを除いた形。"""
    s = sentence.strip()
    prev = None
    while prev != s:
        prev = s
        s = s.rstrip(_DECORATION)
        s = _TRAILING_PAREN.sub("", s)
        if s.endswith(("。", "！", "!")):
            s = s[:-1]
    return s


def _user_wait(core: str) -> bool:
    """利用者の返事を待つと述べる文か。
    「お待ちしています」の形の連絡の案内は、条件の添え書き（「問題があれば、ご指示をお待ちしています。」）なら
    具体的な待ちの語でも汎用の形でも外す（「…場合は、…ご意向を伺ってからにします。」は待ちに残す）。汎用の形は、
    人の返事でないもの（結果・完了など）を待つときも外す。
    """
    conditional = any(m in core for m in CONDITIONAL_MARKERS)
    if any(_waits_for(core, w) for w in USER_WAIT_CONTAINS if not (conditional and "お待ち" in w)):
        return True
    if conditional:
        return False
    return any(w in core for w in GENERIC_USER_WAIT) and _NON_REPLY_WAIT.search(core) is None


def _waits_for(core: str, word: str) -> bool:
    """`core` に返事を待つ語 `word` があり、打ち消されていないか。

    打ち消しを見るのは待つ動詞で終わる語（「回答を待」）だけで、語の後の同じ句に打ち消し（`_NEGATION`）があり、
    「まで」「から」が無ければ打ち消しと読む。語が何度か出れば、1 つでも打ち消されていなければ待ち。
    """
    start = core.find(word)
    while start >= 0:
        rest = _CLAUSE_BREAK.split(core[start + len(word) :], maxsplit=1)[0]
        if not word.endswith("待") or not _NEGATION.search(rest) or _NOT_NEGATION.search(rest):
            return True
        start = core.find(word, start + 1)
    return False


def _side_note(core: str) -> bool:
    """リクエストの語だけの文を、条件つきの添え書きと読むか（`CONDITIONAL_MARKERS`・`LATER_MARKERS`）。"""
    if any(m in core for m in CONDITIONAL_MARKERS):
        return True
    return LATER_MARKERS.search(core) is not None and not any(w in core for w in REPORT_BACK_WORDS)


def _ends_as_question(sentence: str, core: str) -> bool:
    """文が疑問符か質問の語尾（WAIT_ENDINGS）で終わるか。`core` は `_core(sentence)`。"""
    return sentence.rstrip(_DECORATION).endswith(("?", "？")) or core.endswith(WAIT_ENDINGS)


def _wait_hits(core: str) -> list[str]:
    """`core` に含まれるリクエストの語（WAIT_CONTAINS）を、列の順に返す。"""
    return [w for w in WAIT_CONTAINS if w in core]


def _is_wait(sentence: str) -> bool:
    """文が人の返事を待つ形か。"""
    core = _core(sentence)
    if _CLOSING.match(core):
        return False
    if _user_wait(core):
        return True
    if _ends_as_question(sentence, core):
        return True
    if core.endswith(BACKGROUND_WAIT_ENDINGS):
        return False
    hits = _wait_hits(core)
    if not hits:
        return False
    # 「…場合は…ください」「…たら…お願いします」だけの文は添え書き。許可を条件にする形（「進めてよければ」）は待ちに数える
    if set(hits) <= set(INSTRUCTION_ONLY) and _side_note(core):
        return False
    return True


def _asks_reply(sentence: str) -> bool:
    """回答・承認を待つ質問か。

    リクエストの語だけで待ちになった文は、操作の案内（OPERATION_VERBS を含み、回答・判断・承認の語を含まない）の
    ときだけ外す。
    """
    if not _is_wait(sentence):
        return False
    core = _core(sentence)
    if _user_wait(core) or _ends_as_question(sentence, core):
        return True
    hits = _wait_hits(core)
    if not set(hits) <= set(INSTRUCTION_ONLY):
        return True
    if not any(w in core for w in OPERATION_VERBS):
        return True
    return any(w in core for w in REPLY_WORDS + APPROVAL_WORDS)


def _heading_kinds(lines: list[ProseLine]) -> dict[int, str | None]:
    """見出しの行の位置ごとの種類（`_heading_kind`）。1 回の判定で 1 回だけ求め、`_waits` と `_closing_report` へ渡す。"""
    return {i: _heading_kind(lines, i) for i, line in enumerate(lines) if line.heading}


def _waits(lines: list[ProseLine], kinds: dict[int, str | None] | None = None) -> list[str]:
    """本文の行（`prose_lines` の返り）の、利用者への質問の見出しと、見出しを除いた最後の行から、回答・承認を待つ文を取り出す。

    `kinds` は `_heading_kinds` の返り（無ければここで求める）。
    """
    kinds = _heading_kinds(lines) if kinds is None else kinds
    headings = [lines[i].text for i, kind in kinds.items() if kind == ASKS]
    return [s for s in _sentences(headings + _last_lines(lines)) if _asks_reply(s)]


def _unquoted(text: str) -> str:
    """かぎ括弧の引用の中身を除いた文（入れ子は内側から外す）。"""
    prev = None
    while prev != text:
        prev = text
        text = _QUOTED.sub("", text)
    return text


def _clauses(sentence: str) -> list[str]:
    """文を読点で句に分ける。主題（「…は、」「…も、」）だけの句は、その主題で述べる次の句とつなぐ。"""
    out: list[str] = []
    for part in _CLAUSE_END.split(sentence):
        if not part:
            continue
        if out and out[-1].rstrip(_CLAUSE_SEPARATORS).endswith(_TOPIC_ENDINGS):
            out[-1] += part
        else:
            out.append(part)
    return out


def _elsewhere_clause(clause: str) -> bool:
    """句が別の場所の待ちの報告か。報告の前後（同じ句の中）に回答・承認を待つ質問が残れば偽。"""
    found = _ELSEWHERE_CLAUSE_RE.search(clause)
    if found is None:
        return False
    before = clause[: found.start()].rstrip(_CLAUSE_SEPARATORS)
    after = clause[found.end() :]
    return not any(part and _asks_reply(part) for part in (before, after))


def _only_elsewhere(sentence: str) -> bool:
    """文が別の場所の待ちの報告だけか。

    句ごとに待っている主体を見る。別の場所の待ちと確かめられた句だけを外し、ほかの句に回答・承認を待つ質問が
    残れば偽（「別のレーンを止めて、こちらの変更は回答を待ちます。」は、こちらの回答待ち）。主体を書かない句は
    前の句の主体を引き継ぐ（「別のレーンはレビューを終え、承認を待っています。」は、別のレーンの承認待ち）。
    ただし、こちらの操作への承認・回答を求める句（「こちらの変更をマージしてよいかご承認をお待ちしています。」）は
    引き継ぐ前に判定し、待ちに残す。
    """
    found = False
    subject = ""
    for clause in _clauses(sentence):
        topic = _CLAUSE_TOPIC.match(clause.rstrip(_CLAUSE_SEPARATORS))
        if topic is not None:
            subject = topic.group(0) if _ELSEWHERE_PLACE.search(topic.group(0)) else ""
        elif subject and any(m in clause for m in _OWN_REQUEST_MARKERS) and _asks_reply(clause):
            return False
        text = clause if topic is not None else subject + clause
        if _elsewhere_clause(text):
            found = True
        elif _asks_reply(text):
            return False
    return found


def classify_reply_wait(text: str) -> str:
    """本文が回答・承認を待って終えたかの種類（ANSWER / APPROVAL / NONE）。10 系と同じ。

    操作の案内のリクエストの形（「更新を終えました。アプリを再起動してください。」）は待ちに数えない。
    """
    waits = _waits(prose_lines(text))
    if not waits:
        return NONE
    return APPROVAL if any(any(w in s for w in APPROVAL_WORDS) for s in waits) else ANSWER


def _blank_quote(match: re.Match[str]) -> str:
    """かぎ括弧の引用 1 つの置き換え。中の改行だけを残し、行の数と行の並びを変えない。"""
    return "\n" * match.group(0).count("\n")


def _unquoted_lines(lines: list[ProseLine]) -> list[ProseLine]:
    """かぎ括弧の引用の中身を除き、空になった行を落とす（行を抜き出し直さない）。

    引用の開閉は行をまたいで追う（「ログの抜粋です。」の後の、2 行にわたる『…続けてもよいですか？』を本人の質問と
    読まない）。行を改行でつないだ 1 つの文字に `_QUOTED` を当て、引用の中の改行だけを残して行の位置を保つ。
    閉じない開きかっこは、これまでどおり引用に数えない。インラインコード・リンク先・URL は引用の開閉を追う前に
    伏せる（`「` を説明する行どうしで、かぎ括弧が対応して間の質問を消さない）。
    """
    joined = "\n".join(_OPAQUE.sub(_opaque, line.text) for line in lines)
    prev = None
    while prev != joined:
        prev = joined
        joined = _QUOTED.sub(_blank_quote, joined)
    out: list[ProseLine] = []
    for line, text in zip(lines, joined.split("\n")):
        rest = text.strip()
        if rest:
            out.append(line._replace(text=rest))
    return out


def _paren_wait(sentence: str) -> bool:
    """文の中の括弧書きに、待ちの形の文があるか（`_core` が落とす文末の括弧書きの中の質問・承認のリクエストを見る）。"""
    return any(_is_wait(inner) for inner in _PAREN_INNER.findall(sentence))


def _closing_report(lines: list[ProseLine], kinds: dict[int, str | None]) -> bool:
    """定型の結び（「引き続きよろしくお願いします。」）で終え、結びの前が完了の報告だけの本文か。

    本文の全部の文（引用を除いた行）を見る。末尾から定型の結びの文を外し、残りの文がどれも待ちの形でなく
    丁寧の過去の言い切り（`_REPORT_ENDINGS`）で終わるときだけ真。結びの前に質問・承認のリクエスト・言い切らない文が
    あれば偽（ルールの待ちか、軽いモデルの判定へ回す）。判定をモデルへ委ねた見出し（`kinds` の REQUESTS・UNSURE）が
    あっても偽。括弧書きの中に待ちの形の文（「（このままマージしてよいですか）」）
    があっても偽。最後の行の最後の文が定型の結びでなければ、本文全体を文に分けずに偽を返す。
    """
    # 判定をモデルへ委ねた見出し（REQUESTS・UNSURE）があれば、軽いモデルの判定へ回す
    if any(kind in _DELEGATED for kind in kinds.values()):
        return False
    # ほかの見出しは章題で、完了の報告の文に数えない（質問の見出しは `_waits` が先に待ちにする）
    lines = [line for line in lines if not line.heading]
    if not lines:
        return False
    tail = _sentences([lines[-1].text])
    if not tail or not _CLOSING.match(_core(tail[-1])):
        return False
    sentences = _sentences([line.text for line in lines])
    body = list(sentences)
    while body and _CLOSING.match(_core(body[-1])):
        # 結びの文の括弧書きの待ち（「引き続きよろしくお願いします（このままマージしてよいですか）。」）は外さない
        if _paren_wait(body[-1]):
            return False
        body.pop()
    if not body or len(body) == len(sentences):
        return False
    return _plain_reports(body)


def _plain_reports(sentences: list[str]) -> bool:
    """文がどれも待ちの形でなく（括弧書きの中も）、丁寧の過去の言い切り（`_REPORT_ENDINGS`）で終わるか。"""
    return all(not _is_wait(s) and not _paren_wait(s) and _core(s).endswith(_REPORT_ENDINGS) for s in sentences)


class ProseReading(NamedTuple):
    """本文の判定（`read_prose` の返り）。`kind` は応答の種類、`delegated` はモデルへ判定を委ねた見出しの文（REQUESTS・UNSURE）。

    guard は判定へ渡す本文を字数の上限で切るときだけ `delegated` を使う（`reply_judge.judge_text` の `keep`）。
    """

    kind: str
    delegated: tuple[str, ...] = ()
    # ルールが待ちと読んだ文（`prose_wait` は本人への待ちの文、`heading_wait` は承認・選択を求める見出し）。変更要求の文に添える
    matched: tuple[str, ...] = ()


def read_prose(lines: list[ProseLine]) -> ProseReading:
    """本文の行（`prose_lines` の空でない返り）を持つ応答の判定。種類は `report` / `closing_report` / `elsewhere_wait` /
    `heading_wait` / `prose_wait`。

    行を抜き出し直さない。guard は `prose_lines` の返りを持ったまま、本文の行がある Stop でだけこれを 1 回呼ぶ
    （本文の全行の抜き出し・引用の除去・見出しの判定を 1 回の Stop で 2 回しない）。待ちの文は `classify_reply_wait` と
    同じ形で探し、かぎ括弧の引用の中身は見ない（行をまたぐ引用も外す）。本人への待ちの文があれば `prose_wait`。
    見出しで承認・選択を明示的に求め、後に本文が続く（REQUESTS）なら `heading_wait`（guard はモデルの判定に従い、
    モデルを使えない Stop では変更要求にする）。待ちの文がどれも別の場所の待ちの報告だけで、判定を委ねた見出しが
    無ければ `elsewhere_wait`。待ちの文が無く、定型の結びの前が完了の報告だけなら `closing_report`（guard は
    軽いモデルを呼ばずに通す）。
    """
    unquoted = _unquoted_lines(lines)
    kinds = _heading_kinds(unquoted)
    delegated = tuple(unquoted[i].text for i, kind in kinds.items() if kind in _DELEGATED)
    waits = _waits(unquoted, kinds)
    if waits and not all(_only_elsewhere(s) for s in waits):
        return ProseReading("prose_wait", delegated, tuple(s for s in waits if not _only_elsewhere(s)))
    found = set(kinds.values())
    if REQUESTS in found:
        return ProseReading("heading_wait", delegated, tuple(unquoted[i].text for i, kind in kinds.items() if kind == REQUESTS))
    if waits:
        # 判断できない見出し（UNSURE）を残したまま、別の場所の待ちだけとして通さない
        return ProseReading("report" if UNSURE in found else "elsewhere_wait", delegated)
    return ProseReading("closing_report" if _closing_report(unquoted, kinds) else "report", delegated)


def _own_sentences(unquoted: list[ProseLine]) -> list[str]:
    """引用を外し済みの行（`_unquoted_lines` の返り）の、見出しでない本文の文（`asks_user`・`lane_report_only` が読む）。"""
    return _sentences([line.text for line in unquoted if not line.heading])


def asks_user(lines: list[ProseLine]) -> bool:
    """本文（`prose_lines` の返り）のどこかで利用者へ判断を求めているか（#5350 の決定 3）。

    `_waits` と違い最後の 3 行に絞らず全体を見る。質問・承認・選択を求める見出しか判断できない見出し（ASKS・REQUESTS・
    UNSURE）か、別の場所の待ちの報告だけでない回答・承認を待つ文があれば真。
    """
    unquoted = _unquoted_lines(lines)
    kinds = _heading_kinds(unquoted)
    if any(kind in (ASKS, *_DELEGATED) for kind in kinds.values()):
        return True
    return any(_asks_reply(s) and not _only_elsewhere(s) for s in _own_sentences(unquoted))


def lane_report_only(lines: list[ProseLine]) -> bool:
    """見出しでない本文の文がすべて、待ちの形でない「〜ました」「〜でした」の報告か、別の場所の待ちの報告だけか
    （文が無ければ真。#5350 の決定 3）。"""
    return all(_plain_reports([s]) or _only_elsewhere(s) for s in _own_sentences(_unquoted_lines(lines)))


def prose_kind(lines: list[ProseLine]) -> str:
    """`read_prose` の種類だけ（テストと `reply_kind` が使う）。"""
    return read_prose(lines).kind


def reply_kind(text: str) -> str:
    """guard `stop-wait` が使う最後の応答の種類（11 系の `classify_reply` と同じ語）。

    `none`（コードのブロック・引用・表のほかに本文が無い）・`elsewhere_wait`（待ちの文がどれも別の場所の
    待ちの報告だけで、ほかの句に本人への質問が無い）・`prose_wait`（本文で人の回答・承認を待つ）・`heading_wait`
    （見出しで承認・選択を明示的に求め、後に本文が続く。モデルの判定へ回す）・`closing_report`
    （定型の結びの前が完了の報告だけ）・`report`。
    `prose_lines` の返りを既に持つ呼び手は、これでなく `read_prose` を呼ぶ。
    """
    lines = prose_lines(text)
    return prose_kind(lines) if lines else "none"
