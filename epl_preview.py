#!/usr/bin/env python3
"""
プレミアリーグのマッチプレビューを、キックオフ前に Discord へ通知するスクリプト。

データ元: Fantasy Premier League 公式 API（無料・APIキー不要）
  - https://fantasy.premierleague.com/api/fixtures/
  - https://fantasy.premierleague.com/api/bootstrap-static/

使い方:
  python3 epl_preview.py            # 通常実行（45分前を過ぎた未通知の試合を送る）
  python3 epl_preview.py --test     # 次の試合のプレビューを今すぐ Discord に送る（動作確認用）
  python3 epl_preview.py --dry-run  # Discord に送らず、送る内容を画面に表示するだけ

標準ライブラリだけで動きます（pip install 不要）。
"""

import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import card

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "notified.json"
LOG_PATH = BASE_DIR / "epl_preview.log"
CACHE_DIR = BASE_DIR / "cache"
DRY_RUN_DIR = BASE_DIR / "dry-run"

FPL_FIXTURES = "https://fantasy.premierleague.com/api/fixtures/"
FPL_BOOTSTRAP = "https://fantasy.premierleague.com/api/bootstrap-static/"
# PL 公式サイトが使っている API（非公開・キー不要）。試合 ID は FPL fixture の "code" と同じ
PL_LINEUPS = "https://sdp-prem-prod.premier-league-prod.pulselive.com/api/v3/matches/{code}/lineups"
PL_CONTENT = ("https://api.premierleague.com/content/premierleague/en"
              "?contentTypes=TEXT&references=SDP_FOOTBALL_MATCH:{code}&page=0&pageSize=40")
USER_AGENT = "Mozilla/5.0 (Macintosh) epl-preview-notifier/1.0"

# 累積警告: (このリーグ戦数までに, この枚数で) 出場停止。PL の規定
#   19試合目までに5枚 / 32試合目までに10枚 / シーズン終了までに15枚
YELLOW_THRESHOLDS = [(19, 5), (32, 10), (38, 15)]
POSITION_SHORT = {"Goalkeeper": "GK", "Defender": "DF", "Midfielder": "MF", "Forward": "FW"}

JST = ZoneInfo("Asia/Tokyo")
# GitHub の定期実行は約40分おき（最長153分の空きを確認）。4時間先まで見て、45分前まで待ってから送る
LOOKAHEAD = timedelta(hours=4)
WEEKDAYS_JA = ["月", "火", "水", "木", "金", "土", "日"]

STATUS_JA = {
    "i": "🚑 負傷",
    "d": "❓ 出場微妙",
    "s": "🟥 出場停止",
    "n": "🚫 出場不可",
}
POSITION_JA = {1: "GK", 2: "DF", 3: "MF", 4: "FW"}

# FPL のニュース文（例: "Knee injury - Expected back 12 Dec"）を日本語にするための辞書
BODY_PART_JA = {
    "achilles": "アキレス腱", "ankle": "足首", "back": "背中", "calf": "ふくらはぎ",
    "foot": "足", "groin": "鼠径部", "hamstring": "ハムストリング", "head": "頭部",
    "hip": "股関節", "knee": "膝", "leg": "脚", "muscular": "筋肉", "muscle": "筋肉",
    "shin": "すね", "thigh": "太もも", "shoulder": "肩", "toe": "つま先", "heel": "かかと",
    "wrist": "手首", "hand": "手", "finger": "指", "rib": "肋骨", "neck": "首",
    "elbow": "肘", "face": "顔", "adductor": "内転筋", "quad": "大腿四頭筋",
    "abdominal": "腹部", "arm": "腕", "collarbone": "鎖骨", "eye": "目",
    "unspecified": "部位不明の",
}
NEWS_PHRASE_JA = {
    "unknown return date": "復帰時期未定",
    "illness": "体調不良",
    "knock": "打撲",
    "concussion": "脳震盪",
    "lack of match fitness": "コンディション不足",
    "personal reasons": "個人的な事情",
    "ineligible to face parent club": "保有元クラブとの対戦のため出場不可",
    "international duty": "代表招集",
    "africa cup of nations": "アフリカネイションズカップ出場",
    "afcon": "アフリカネイションズカップ出場",
    "loan return": "ローン復帰",
    "injury": "負傷",
}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
FORM_ICON = {"W": "🟢", "D": "⚪", "L": "🔴"}


# ---------------------------------------------------------------- utilities

def log(msg: str) -> None:
    line = f"[{datetime.now(JST):%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def http_get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode("utf-8"))


def post_discord(webhook_url: str, payload: dict, files=None) -> None:
    """Webhook に送る。files=[(ファイル名, PNG バイト列)] があれば multipart で添付する"""
    if files:
        boundary = "----epl-preview-" + uuid.uuid4().hex
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
            f"Content-Type: application/json\r\n\r\n".encode() + json.dumps(payload).encode("utf-8") + b"\r\n"
        ]
        for i, (name, blob) in enumerate(files):
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[{i}]\"; filename=\"{name}\"\r\n"
                f"Content-Type: image/png\r\n\r\n".encode() + blob + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        data = b"".join(parts)
        ctype = f"multipart/form-data; boundary={boundary}"
    else:
        data = json.dumps(payload).encode("utf-8")
        ctype = "application/json"
    req = urllib.request.Request(
        webhook_url,
        data=data,
        headers={"Content-Type": ctype, "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        if res.status not in (200, 204):
            raise RuntimeError(f"Discord returned HTTP {res.status}")


def parse_kickoff(s: str) -> datetime:
    # 例: "2026-12-05T15:00:00Z"
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def truncate(text: str, limit: int = 1000) -> str:
    return text if len(text) <= limit else text[: limit - 2] + "…"


def _date_ja(s: str):
    """'12 Dec' → '12/12'。解釈できなければ None"""
    m = re.fullmatch(r"(\d{1,2}) ([A-Za-z]{3})[a-z]*", s.strip())
    if not m or m.group(2).lower() not in MONTHS:
        return None
    return f"{MONTHS[m.group(2).lower()]}/{int(m.group(1))}"


def _translate_part(part: str):
    p = part.strip()
    low = p.lower()
    if low in NEWS_PHRASE_JA:
        return NEWS_PHRASE_JA[low]
    m = re.fullmatch(r"(\d+)% chance of playing", low)
    if m:
        return f"出場確率{m.group(1)}%"
    m = re.fullmatch(r"expected back (.+)", low)
    if m and _date_ja(m.group(1)):
        return f"{_date_ja(m.group(1))}復帰見込み"
    m = re.fullmatch(r"suspended until (.+)", low)
    if m and _date_ja(m.group(1)):
        return f"{_date_ja(m.group(1))}まで出場停止"
    m = re.fullmatch(r"suspended for (\w+) (?:match|game)e?s?", low)
    if m:
        n = {"one": "1", "two": "2", "three": "3", "four": "4"}.get(m.group(1), m.group(1))
        return f"{n}試合の出場停止"
    m = re.fullmatch(r"(?:broken|fractured) (.+)", low) or re.fullmatch(r"(.+) fracture", low)
    if m and m.group(1) in BODY_PART_JA:
        return f"{BODY_PART_JA[m.group(1)]}の骨折"
    m = re.fullmatch(r"(.+) injury", low)
    if m:
        parts = [BODY_PART_JA.get(w.strip()) for w in re.split(r"/| and ", m.group(1))]
        if all(parts):
            ja = "・".join(parts)
            return f"{ja}負傷" if ja.endswith("の") else f"{ja}の負傷"
    return None


def translate_news(news: str):
    """FPL のニュース文を日本語にする。1か所も訳せなければ None。
    訳せない部分は英語のまま残す。"""
    parts = [s for s in news.split(" - ") if s.strip()]
    translated = [_translate_part(s) for s in parts]
    if not any(translated):
        return None
    return " / ".join(t or s.strip() for s, t in zip(parts, translated))


# ---------------------------------------------------------------- analysis

def build_table(fixtures: list) -> dict:
    """終了済みの試合から順位表を計算する。{team_id: {...}}"""
    table = {}

    def row(tid):
        return table.setdefault(
            tid, {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0}
        )

    for fx in fixtures:
        if not fx.get("finished") or fx.get("team_h_score") is None:
            continue
        h, a = fx["team_h"], fx["team_a"]
        hs, as_ = fx["team_h_score"], fx["team_a_score"]
        for tid, gf, ga in ((h, hs, as_), (a, as_, hs)):
            r = row(tid)
            r["P"] += 1
            r["GF"] += gf
            r["GA"] += ga
            if gf > ga:
                r["W"] += 1
                r["Pts"] += 3
            elif gf == ga:
                r["D"] += 1
                r["Pts"] += 1
            else:
                r["L"] += 1

    ranked = sorted(
        table.items(),
        key=lambda kv: (kv[1]["Pts"], kv[1]["GF"] - kv[1]["GA"], kv[1]["GF"]),
        reverse=True,
    )
    for pos, (tid, r) in enumerate(ranked, start=1):
        r["pos"] = pos
    return table


def recent_form(fixtures: list, team_id: int, teams: dict, n: int = 5) -> list:
    """直近 n 試合の結果（古い→新しい順）"""
    played = [
        fx for fx in fixtures
        if fx.get("finished") and team_id in (fx["team_h"], fx["team_a"])
        and fx.get("kickoff_time")
    ]
    played.sort(key=lambda fx: fx["kickoff_time"])
    out = []
    for fx in played[-n:]:
        home = fx["team_h"] == team_id
        gf = fx["team_h_score"] if home else fx["team_a_score"]
        ga = fx["team_a_score"] if home else fx["team_h_score"]
        opp = teams[fx["team_a"] if home else fx["team_h"]]["short_name"]
        res = "W" if gf > ga else "D" if gf == ga else "L"
        d = parse_kickoff(fx["kickoff_time"]).astimezone(JST)  # 日本時間の日付
        date = f"{d.month}/{d.day}"
        out.append({"res": res, "opp": opp, "home": home, "score": f"{gf}-{ga}", "date": date,
                    "text": f"{date} {opp}({'H' if home else 'A'}) {gf}-{ga}"})
    return out


def season_h2h(fixtures: list, fx_target: dict, teams: dict) -> list:
    """今季すでに行われた同カードの結果"""
    pair = {fx_target["team_h"], fx_target["team_a"]}
    lines = []
    for fx in fixtures:
        if fx["id"] == fx_target["id"] or not fx.get("finished"):
            continue
        if {fx["team_h"], fx["team_a"]} == pair:
            lines.append(
                f"{teams[fx['team_h']]['short_name']} {fx['team_h_score']}-"
                f"{fx['team_a_score']} {teams[fx['team_a']]['short_name']}"
            )
    return lines


# Discord は末尾の改行を消すので、見えない文字（ゼロ幅スペース）を置いて空行にする
BLANK_LINE = "\n\u200b"
TEAM_DIVIDER = "─" * 14


def with_suffix(value: str, suffix: str) -> str:
    """field の上限（1024字）を超えないように本文を詰めてから suffix を付ける"""
    return truncate(value, 1024 - len(suffix)) + suffix


def team_news(players: list, team_id: int) -> str:
    """負傷・出場停止などの選手リスト"""
    rows = []
    for p in players:
        # "u" は移籍・ローン放出などでクラブにいない選手なので載せない
        if p["team"] != team_id or p.get("status", "a") in ("a", "u"):
            continue
        label = STATUS_JA.get(p["status"], p["status"])
        chance = p.get("chance_of_playing_next_round")
        chance_txt = f"（出場確率{chance}%）" if chance not in (None, 0, 100) else ""
        pos = POSITION_JA.get(p.get("element_type"), "")
        news = (p.get("news") or "").strip()
        line = f"{label} **{p['web_name']}** {pos}{chance_txt}"
        if news:
            line += f"\n　└ {news}"
            ja = translate_news(news)
            if ja:
                line += f"\n　　 {ja}"
        rows.append((p["status"] != "d", line))  # 欠場確定を先に
    if not rows:
        return "特になし ✅"
    rows.sort(key=lambda r: not r[0])
    # Discord の field 上限(1024字)に収まるよう、選手単位で切る
    out, limit = [], 1000
    for i, (_, line) in enumerate(rows):
        rest = len(rows) - i
        candidate = "\n".join(out + [line])
        if len(candidate) + (len(f"\nほか{rest - 1}人") if rest > 1 else 0) > limit:
            out.append(f"ほか{rest}人")
            break
        out.append(line)
    return truncate("\n".join(out))


def fetch_lineups(fx: dict):
    """PL 公式 API から確定スタメンを取る。未発表・取得失敗なら None"""
    code = fx.get("code")
    if not code:
        return None
    try:
        data = http_get_json(PL_LINEUPS.format(code=code))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as e:
        log(f"スタメンの取得に失敗（スタメンなしで送ります）: {e}")
        return None
    home, away = data.get("home_team") or {}, data.get("away_team") or {}
    if not (home.get("formation") or {}).get("lineup") or not (away.get("formation") or {}).get("lineup"):
        return None  # まだ発表されていない
    return {"home": home, "away": away}


def _html_to_text(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"[ \t\xa0]+", " ", html.unescape(s)).strip()


def _find_section(body: str, anchor_id: str, code):
    """記事 HTML から試合ブロックの (見出しHTML, 本文HTML) を返す。
    見出しの <a id="CHELIV">（ホーム略称+アウェイ略称）を優先し、
    なければ埋め込みカードの data-match-reference="試合ID" で探す
    （カードの ID が間違っている・カードがない記事があったため）"""
    pos = body.find(f'<a id="{anchor_id}"')
    if pos >= 0:
        h_start = body.rfind("<h5", 0, pos)
        h_end = body.find("</h5>", pos)
    else:
        pos = body.find(f'data-match-reference="{code}"')
        if pos < 0:
            return None
        h_start = body.rfind("<h5", 0, pos)
        h_end = body.find("</h5>", h_start)
        if h_end > pos:
            return None
    if h_start < 0 or h_end < 0:
        return None
    next_h = body.find("<h5", h_end)
    return body[h_start:h_end], body[h_end: next_h if next_h > 0 else len(body)]


def fetch_key_question(fx: dict, teams: dict):
    """PL 公式サイトの「Ten KEY questions」記事から、この試合の部分を抜き出す。
    記事がない・見つからないときは None。返り値 {"author", "text"}"""
    anchor_id = (teams[fx["team_h"]]["short_name"] + teams[fx["team_a"]]["short_name"]).upper()
    code = fx.get("code")
    if not code:
        return None
    try:
        data = http_get_json(PL_CONTENT.format(code=code))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as e:
        log(f"見どころ記事の取得に失敗（記事なしで送ります）: {e}")
        return None
    for art in data.get("content", []):
        tags = [t.get("label", "") for t in art.get("tags", [])]
        if "franchise:ten-key-questions" not in tags:
            continue
        body = art.get("body") or ""
        found = _find_section(body, anchor_id, code)
        if not found:
            continue
        head_html, section = found
        heading = _html_to_text(head_html)
        paras = [_html_to_text(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", section, flags=re.S)]
        paras = [p for p in paras if p and p.strip().lower() != "back to top"]  # ページ内リンクは除く
        if not heading or not paras:
            continue
        anchor = re.search(r'<a id="([^"]+)"', head_html)
        url = f"https://www.premierleague.com/en/news/{art['id']}" + (f"#{anchor.group(1)}" if anchor else "")
        author = next((t.split(":", 1)[1].replace("-", " ") for t in tags
                       if t.startswith("content-creator:")), "Premier League")
        # field 上限 1024 字に収まるよう段落単位で詰め、続きはリンクにする
        link = f"\n[→ 記事の続きを読む]({url})"
        text = f"**{heading}**"
        for p in paras:
            if len(text) + 2 + len(p) + len(link) > 1020:
                break
            text += "\n\n" + p
        return {"author": author, "text": text + link, "heading": heading,
                "paras": paras, "url": url}
    return None


TRANSLATE_SRC = BASE_DIR / "translate.swift"
TRANSLATE_BIN = BASE_DIR / "bin" / "translate"
GLOSSARY_PATH = BASE_DIR / "glossary.json"
TRANSLATIONS_DIR = BASE_DIR / "translations"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# 上から順に試す。環境変数 GEMINI_MODELS（カンマ区切り）で変えられる
GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]

TRANSLATE_INSTRUCTIONS = """あなたはプレミアリーグ専門のサッカー記者です。{context}英語の文章を、日本のサッカーメディアの自然な日本語に翻訳してください。
- 訳文だけを出力する。説明・前置き・注釈は書かない
- 原文にない情報を足さない。原文の情報を省かない。1文ずつ順番に訳す
- 数字・スコア・勝点・勝敗の意味を変えない（draw は引き分け、defeat は敗戦）
- 人名・クラブ名は日本で一般的なカタカナ表記にする
{glossary}"""


def _glossary_for(text: str) -> str:
    """glossary.json から、この文章に出てくる言葉の対訳だけを選ぶ
    （端末内 AI は一度に扱える文章量が小さいので、全部は渡さない）"""
    data = load_json(GLOSSARY_PATH, {})
    pairs = []
    for group in ("people", "clubs", "stadiums", "terms"):
        for en, ja in (data.get(group) or {}).items():
            # "stoppage time" と "stoppage-time" のように、空白とハイフンは同じものとして探す
            pat = r"[\s-]".join(re.escape(w) for w in re.split(r"[\s-]+", en))
            if re.search(r"(?<![A-Za-z])" + pat + r"(?![A-Za-z])", text, flags=re.I):
                pairs.append(f"{en}→{ja}")
    return ("- 対訳（必ずこの訳語を使う）: " + "、".join(pairs)) if pairs else ""


def _translate_local(texts: list, context: str):
    """Mac の translate.swift（端末内 AI → だめなら機械翻訳）で訳す。返り値 (訳文, エンジン) のリスト。失敗したら例外"""
    if sys.platform != "darwin" or not Path("/usr/bin/swiftc").exists():
        raise RuntimeError("Mac 以外では使えません")
    if (not TRANSLATE_BIN.exists()
            or TRANSLATE_BIN.stat().st_mtime < TRANSLATE_SRC.stat().st_mtime):
        TRANSLATE_BIN.parent.mkdir(exist_ok=True)
        r = subprocess.run(["/usr/bin/swiftc", "-parse-as-library", "-O", str(TRANSLATE_SRC),
                            "-o", str(TRANSLATE_BIN)], capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise RuntimeError(f"translate.swift のビルドに失敗: {r.stderr.strip()[:300]}")
    ctx = f"これは {context} の試合のプレビュー記事です。" if context else ""
    items = [{"text": t,
              "instructions": TRANSLATE_INSTRUCTIONS.format(context=ctx, glossary=_glossary_for(t)).strip()}
             for t in texts]
    r = subprocess.run([str(TRANSLATE_BIN)], input=json.dumps({"items": items}), capture_output=True,
                       text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:300])
    if r.stderr.strip():
        log(r.stderr.strip()[:300])
    out = json.loads(r.stdout)
    if len(out["texts"]) != len(texts):
        raise RuntimeError("翻訳結果の数が合いません")
    return list(zip(out["texts"], out["engines"]))


def _translate_gemini(texts: list, context: str, api_key: str, models: list):
    """Google Gemini API（無料枠）で訳す。記事1本を1回のリクエストで訳す（無料枠の回数制限を節約）。
    返り値 (訳文, "gemini") のリスト。失敗したら例外"""
    ctx = f"これは {context} の試合のプレビュー記事です。" if context else ""
    instructions = TRANSLATE_INSTRUCTIONS.format(context=ctx, glossary=_glossary_for("\n".join(texts))).strip()
    instructions += ("\n- 入力は英語の文章の JSON 配列。各要素を訳し、同じ順番・同じ個数の"
                     "日本語の文字列の JSON 配列だけを返す")
    body = json.dumps({
        "system_instruction": {"parts": [{"text": instructions}]},
        "contents": [{"parts": [{"text": json.dumps(texts, ensure_ascii=False)}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    last = None
    for model in models:
        for attempt in range(2):
            req = urllib.request.Request(GEMINI_URL.format(model=model), data=body, method="POST", headers={
                "Content-Type": "application/json", "x-goog-api-key": api_key})
            try:
                with urllib.request.urlopen(req, timeout=180) as res:
                    data = json.load(res)
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                out = json.loads(text)
                if not isinstance(out, list) or len(out) != len(texts):
                    raise RuntimeError("翻訳結果の数が合いません")
                return [(str(t).strip(), "gemini") for t in out]
            except urllib.error.HTTPError as e:
                last = f"{model}: HTTP {e.code} {e.read()[:200]!r}"
                if e.code == 429 and attempt == 0:
                    time.sleep(30)  # 回数制限。少し待ってもう一度
                    continue
                break  # 次のモデルへ
            except Exception as e:
                last = f"{model}: {e}"
                break
    raise RuntimeError(last or "Gemini で訳せませんでした")


def _translation_path(fx: dict) -> Path:
    return TRANSLATIONS_DIR / f"{fx['id']}.json"


def translate_texts(texts: list, context: str = "", fx: dict = None, use_gemini: bool = True):
    """英文のリストを日本語にする。順番に試す:
      1. translations/{fixture id}.json（Mac が前もって端末内 AI で訳して GitHub に置いたもの）
      2. Mac の端末内 AI（Mac で動いているときだけ）
      3. Google Gemini API（環境変数 GEMINI_API_KEY があるときだけ）
    返り値 {"texts": [訳 or None, ...], "engines": [...使ったエンジン]}。1つも訳せなければ None"""
    stored = load_json(_translation_path(fx), {}).get("items", {}) if fx else {}
    if os.environ.get("IGNORE_STORED_TRANSLATIONS"):  # Gemini の動作確認用
        stored = {}
    out = [stored.get(t) for t in texts]  # {"ja", "engine"} or None
    missing = [t for t, o in zip(texts, out) if not o]
    if missing:
        result = None
        try:
            result = _translate_local(missing, context)
        except Exception as e:
            if sys.platform == "darwin":
                log(f"端末内 AI で訳せませんでした: {e}")
        key = os.environ.get("GEMINI_API_KEY", "")
        if result is None and use_gemini and key:
            models = [m.strip() for m in os.environ.get("GEMINI_MODELS", "").split(",") if m.strip()] \
                or GEMINI_MODELS
            try:
                result = _translate_gemini(missing, context, key, models)
            except Exception as e:
                log(f"Gemini で訳せませんでした: {e}")
        if result:
            got = dict(zip(missing, result))
            out = [o or ({"ja": got[t][0], "engine": got[t][1]} if t in got else None)
                   for t, o in zip(texts, out)]
    if not any(out):
        log("日本語訳を用意できませんでした（英語のみで送ります）")
        return None
    return {"texts": [o["ja"] if o else None for o in out],
            "engines": sorted({o["engine"] for o in out if o})}


def pretranslate(days: int = 4) -> int:
    """Mac 用: これから数日の試合の見どころ記事を端末内 AI で訳して translations/ に保存し、GitHub に送る。
    クラウド（GitHub Actions）はこの訳を使って通知する"""
    fixtures = http_get_json(FPL_FIXTURES)
    teams = {t["id"]: t for t in http_get_json(FPL_BOOTSTRAP)["teams"]}
    now = datetime.now(timezone.utc)
    TRANSLATIONS_DIR.mkdir(exist_ok=True)
    changed = []
    for fx in fixtures:
        if not fx.get("kickoff_time") or fx.get("started") or fx.get("finished"):
            continue
        ko = parse_kickoff(fx["kickoff_time"])
        if not (now < ko <= now + timedelta(days=days)):
            continue
        path = _translation_path(fx)
        saved = load_json(path, {}).get("items", {})
        preview = fetch_key_question(fx, teams)
        if not preview:
            continue
        texts = [preview["heading"]] + preview["paras"]
        missing = [t for t in texts if t not in saved]
        if not missing:
            continue
        match = f"{teams[fx['team_h']]['name']} vs {teams[fx['team_a']]['name']}"
        try:
            result = _translate_local(missing, match)
        except Exception as e:
            log(f"事前翻訳に失敗: {match}: {e}")
            continue
        for t, (ja, engine) in zip(missing, result):
            saved[t] = {"ja": ja, "engine": engine}
        save_json(path, {"match": match, "kickoff": fx["kickoff_time"], "items": saved})
        changed.append(match)
        log(f"事前翻訳しました: {match}（{len(missing)}段落）")
    # 終わった試合の訳は消す
    ids = {fx["id"] for fx in fixtures if not fx.get("finished")}
    for f in TRANSLATIONS_DIR.glob("*.json"):
        if f.stem.isdigit() and int(f.stem) not in ids:
            f.unlink()
            changed.append(f.name)
    if changed:
        return git_push(f"事前翻訳: {', '.join(changed)[:200]}", ["translations"])
    return 0


def git_push(message: str, paths: list) -> int:
    """変更を commit して GitHub に送る（他の側が先に送っていたら取り込んでから送る）"""
    def git(*a):
        return subprocess.run(["git", "-C", str(BASE_DIR), *a], capture_output=True, text=True, timeout=120)
    git("add", "-A", "--", *paths)
    if git("diff", "--cached", "--quiet").returncode == 0:
        return 0
    git("commit", "-m", message)
    for _ in range(3):
        git("pull", "--rebase", "--autostash")
        r = git("push")
        if r.returncode == 0:
            return 0
        time.sleep(5)
    log(f"GitHub への送信に失敗: {r.stderr.strip()[:300]}")
    return 1


def lineup_text(team: dict) -> str:
    """フォーメーション、GK→FW の順のスタメン、控え、監督"""
    by_id = {p["id"]: p for p in team.get("players", [])}
    form = team["formation"]

    def name(pid):
        p = by_id.get(pid)
        if not p:
            return "?"
        n = p.get("knownName") or p.get("lastName") or p.get("firstName", "?")
        return n + ("©" if p.get("isCaptain") else "")

    lines = [f"**{form.get('formation', '')}**"]
    for row in form.get("lineup", []):
        pos = POSITION_SHORT.get(by_id.get(row[0], {}).get("position"), "") if row else ""
        lines.append(f"`{pos or '  '}` " + ", ".join(name(pid) for pid in row))
    subs = form.get("subs") or []
    if subs:
        lines.append("控え: " + ", ".join(name(pid) for pid in subs))
    managers = [m for m in team.get("managers", []) if m.get("type") == "Manager"]
    if managers:
        lines.append(f"監督: {managers[0].get('lastName', '')}")
    return truncate("\n".join(lines))


def top_lists(players: list, team_id: int, n: int = 3):
    """チーム内の得点・アシスト上位（FPL の今季累計）。[(名前, 数, xG/xA)] を2つ返す"""
    squad = [p for p in players if p["team"] == team_id and p.get("status") != "u"]

    def ranking(key, xkey):
        top = sorted((p for p in squad if p.get(key, 0) > 0),
                     key=lambda p: (p[key], float(p.get(xkey) or 0)), reverse=True)[:n]
        return [(p["web_name"], p[key], float(p.get(xkey) or 0)) for p in top]

    return ranking("goals_scored", "expected_goals"), ranking("assists", "expected_assists")


def top_contributors(players: list, team_id: int, n: int = 3) -> str:
    """得点・アシスト上位の文字版（xG/xA 付き）"""
    scorers, assisters = top_lists(players, team_id, n)

    def line(icon, items, xl):
        if not items:
            return f"{icon} なし"
        return f"{icon} " + "、".join(f"{nm} {v}（{xl} {x:.1f}）" for nm, v, x in items)

    return line("⚽", scorers, "xG") + "\n" + line("🅰️", assisters, "xA")


def yellow_risk_list(players: list, team_id: int, played: int) -> list:
    """あと1枚で累積警告による出場停止になる選手。[(名前, 現在の枚数)]"""
    match_no = played + 1  # この試合が何試合目か
    limit = next((cards for upto, cards in YELLOW_THRESHOLDS if match_no <= upto), None)
    if limit is None:
        return []
    risk = [p for p in players
            if p["team"] == team_id and p.get("status") not in ("u", "s")
            and p.get("yellow_cards", 0) == limit - 1]
    return [(p["web_name"], limit - 1) for p in sorted(risk, key=lambda p: p["web_name"])]


def yellow_card_risk(players: list, team_id: int, played: int) -> str:
    risk = yellow_risk_list(players, team_id, played)
    if not risk:
        return ""
    return f"🟨×{risk[0][1]} " + "、".join(n for n, _ in risk)


# ---------------------------------------------------------------- message

def build_embed(fx: dict, fixtures: list, teams: dict, players: list,
                lineups=None, preview=None, image=None, article_url=None) -> dict:
    h, a = fx["team_h"], fx["team_a"]
    th, ta = teams[h], teams[a]
    ko_jst = parse_kickoff(fx["kickoff_time"]).astimezone(JST)
    table = build_table(fixtures)

    sides = ((h, th, "🏠"), (a, ta, "✈️"))
    # スマホの Discord は inline の field を横に並べず縦に積むので、
    # 項目ごとに1つの field にまとめ、ホーム/アウェイを行で並べる（PC でも同じ見た目になる）

    def standing(tid, t, icon):
        r = table.get(tid)
        if not r:
            return f"{icon} **{t['short_name']}** データなし"
        gd = r["GF"] - r["GA"]
        return (f"{icon} **{t['short_name']}** **{r['pos']}位** {r['Pts']}pt"
                f"（{r['W']}勝{r['D']}分{r['L']}敗 / 得失点{gd:+d}）")

    def form_text(tid, t, icon):
        form = recent_form(fixtures, tid, teams)
        if not form:
            return f"{icon} **{t['short_name']}** データなし"
        icons = "".join(FORM_ICON[f["res"]] for f in form)
        detail = " / ".join(f["text"] for f in form)
        return f"{icon} **{t['short_name']}** {icons}\n　{detail}"

    # 画像を添付するときは、数値の比較（順位・直近・スタメン等）は画像に入れ、
    # 文章で読むもの（チームニュース・見どころ）だけを文字で送る
    fields = []
    if not image:
        fields += [
            {"name": "📊 順位", "value": "\n".join(standing(*s) for s in sides), "inline": False},
            {"name": "📈 直近5試合（左が古い → 右が最新）",
             "value": "\n".join(form_text(*s) for s in sides), "inline": False},
        ]

        h2h = season_h2h(fixtures, fx, teams)
        if h2h:
            fields.append({"name": "⚔️ 今季の対戦", "value": "\n".join(h2h), "inline": False})

        if lineups:
            # スタメンは長いので PC では横並び、スマホでは縦に積まれる
            for (tid, t, icon), side in zip(sides, ("home", "away")):
                fields.append({"name": f"📋 スタメン {icon} {t['short_name']}",
                               "value": lineup_text(lineups[side]), "inline": True})
        else:
            fields.append({"name": "📋 スタメン", "value": "まだ発表されていません", "inline": False})

        fields.append({"name": "🎯 得点・アシスト上位（今季）",
                       "value": "\n".join(f"{icon} **{t['short_name']}**\n{top_contributors(players, tid)}"
                                          for tid, t, icon in sides),
                       "inline": False})

        risk_lines = []
        for tid, t, icon in sides:
            r = yellow_card_risk(players, tid, table.get(tid, {}).get("P", 0))
            if r:
                risk_lines.append(f"{icon} **{t['short_name']}** {r}")
        if risk_lines:
            fields.append({"name": "⚠️ 累積警告リーチ（あと1枚で出場停止）",
                           "value": truncate("\n".join(risk_lines)), "inline": False})

    # チームの変わり目が分かるように、前後に空行、チームの間に区切り線を入れる
    if fields:
        fields[-1]["value"] = with_suffix(fields[-1]["value"], BLANK_LINE)
    for i, (tid, t, icon) in enumerate(sides):
        end = BLANK_LINE + (f"\n{TEAM_DIVIDER}" if i == 0 else "")
        fields.append({"name": f"🩹 チームニュース {icon} {t['short_name']}",
                       "value": with_suffix(team_news(players, tid), end), "inline": False})

    if preview:
        fields.append({"name": f"🔑 見どころ（{preview['author']} / premierleague.com・英語）",
                       "value": preview["text"], "inline": False})

    title = f"⚽ {th['name']} vs {ta['name']}"
    gw = fx.get("event")
    desc = (
        f"{'第' + str(gw) + '節 ・ ' if gw else ''}"
        f"キックオフ **{ko_jst:%m/%d}({WEEKDAYS_JA[ko_jst.weekday()]}) {ko_jst:%H:%M}**（日本時間）"
    )
    if article_url:
        desc += f"\n🔑 見どころ記事は2枚目の画像（[元の記事を読む]({article_url})）"
    if image:  # 画像ありのときは説明文のすぐ下がチームニュースになる
        desc += BLANK_LINE
    emb = {
        "title": title,
        "description": desc,
        "color": 0x3D195B,  # プレミアリーグ風の紫
        "fields": fields,
        "footer": {"text": "データ: Fantasy Premier League API / premierleague.com"},
        "timestamp": fx["kickoff_time"],
    }
    if image:
        emb["image"] = {"url": f"attachment://{image}"}
    return emb


def build_card(fx: dict, fixtures: list, teams: dict, players: list, lineups, chrome: str,
               article: dict = None):
    """ホーム/アウェイ横並びの比較カード PNG を作る（article があれば下に見どころ記事も続ける）。失敗したら None"""
    table = build_table(fixtures)
    ko_jst = parse_kickoff(fx["kickoff_time"]).astimezone(JST)

    def side(tid, key):
        t = teams[tid]
        scorers, assisters = top_lists(players, tid)
        return {
            "name": t["name"], "short": t["short_name"],
            "badge": card.badge_data_uri(t.get("code"), CACHE_DIR / "badges", USER_AGENT),
            "standing": table.get(tid),
            "form": recent_form(fixtures, tid, teams),
            "lineup": lineups[key] if lineups else None,
            "scorers": scorers, "assisters": assisters,
            "yellow": yellow_risk_list(players, tid, table.get(tid, {}).get("P", 0)),
        }

    data = {
        "gw_label": f"第{fx['event']}節" if fx.get("event") else "",
        "ko_time": f"{ko_jst:%H:%M}",
        "ko_date": f"{ko_jst:%m/%d}({WEEKDAYS_JA[ko_jst.weekday()]})",
        "home": side(fx["team_h"], "home"),
        "away": side(fx["team_a"], "away"),
        "h2h": season_h2h(fixtures, fx, teams),
    }
    try:
        return card.render_png(card.build_html(data, article), chrome)
    except Exception as e:  # 画像が作れなくても通知は文字で送る
        log(f"比較カード画像の作成に失敗（文字だけで送ります）: {e}")
        return None


def article_data(fx: dict, teams: dict, preview: dict) -> dict:
    """見どころ記事（英語＋日本語訳）をカード画像に載せる形にする"""
    match = f"{teams[fx['team_h']]['name']} vs {teams[fx['team_a']]['name']}"
    tr = translate_texts([preview["heading"]] + preview["paras"], context=match, fx=fx)
    ja = tr["texts"] if tr else None
    return {
        "match": match,
        "author": preview["author"], "heading": preview["heading"], "paras": preview["paras"],
        "heading_ja": ja[0] if ja else None, "paras_ja": ja[1:] if ja else None,
        "engines": tr["engines"] if tr else [],
        "url": preview["url"],
    }


def build_article_image(fx: dict, teams: dict, preview: dict, chrome: str):
    """見どころ記事（英語＋日本語訳）の画像。失敗したら None"""
    try:
        return card.render_png(card.build_article_html(article_data(fx, teams, preview)), chrome)
    except Exception as e:
        log(f"見どころ画像の作成に失敗（文字で送ります）: {e}")
        return None


def embed_length(emb: dict) -> int:
    """Discord が数える embed の文字数"""
    n = len(emb.get("title", "")) + len(emb.get("description", ""))
    n += len(emb.get("footer", {}).get("text", ""))
    for f in emb.get("fields", []):
        n += len(f["name"]) + len(f["value"])
    return n


# ---------------------------------------------------------------- main

def fixture_matches_filter(fx: dict, teams: dict, team_filter: list) -> bool:
    if not team_filter:
        return True
    wanted = {t.upper() for t in team_filter}
    return (teams[fx["team_h"]]["short_name"].upper() in wanted
            or teams[fx["team_a"]]["short_name"].upper() in wanted)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true", help="次の試合を今すぐ送信")
    ap.add_argument("--dry-run", action="store_true", help="送信せず内容を表示")
    ap.add_argument("--due", action="store_true",
                    help="4時間以内に未通知の試合があるかだけ調べて yes / no を表示（GitHub Actions 用）")
    ap.add_argument("--wait", action="store_true",
                    help="次の未通知の試合の45分前まで待って yes を表示。待つ試合がなければ no（GitHub Actions 用）")
    ap.add_argument("--pretranslate", action="store_true",
                    help="Mac 用: これからの試合の見どころ記事を端末内 AI で訳して GitHub に送る")
    args = ap.parse_args()

    if args.pretranslate:
        try:
            return pretranslate()
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            log(f"事前翻訳: データの取得に失敗: {e}")
            return 1

    # config.json（Mac）か環境変数（GitHub Actions の Secrets）から設定を読む
    config = load_json(CONFIG_PATH, {}) or {}
    webhook = os.environ.get("DISCORD_WEBHOOK_URL") or config.get("discord_webhook_url", "")
    minutes_before = int(os.environ.get("NOTIFY_MINUTES_BEFORE") or config.get("notify_minutes_before", 45))
    team_filter = config.get("teams", [])

    if not args.dry_run and not args.due and not args.wait and not webhook.startswith("https://"):
        log("Discord の Webhook URL がありません（config.json か環境変数 DISCORD_WEBHOOK_URL）")
        return 1

    tries = 3 if (args.due or args.wait) else 1  # ここで失敗すると通知漏れになるので、少し粘る
    for i in range(tries):
        try:
            fixtures = http_get_json(FPL_FIXTURES)
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            log(f"試合日程の取得に失敗: {e}")
            if i == tries - 1:
                if args.due or args.wait:
                    print("error")
                return 1
            time.sleep(20)

    now = datetime.now(timezone.utc)
    state = load_json(STATE_PATH, {"notified": []})
    notified = set(state.get("notified", []))

    upcoming = sorted(
        (fx for fx in fixtures
         if fx.get("kickoff_time") and not fx.get("started") and not fx.get("finished")
         and parse_kickoff(fx["kickoff_time"]) > now),
        key=lambda fx: fx["kickoff_time"],
    )

    targets = []
    bootstrap = None
    teams = None

    def ensure_bootstrap():
        nonlocal bootstrap, teams
        if bootstrap is None:
            bootstrap = http_get_json(FPL_BOOTSTRAP)
            teams = {t["id"]: t for t in bootstrap["teams"]}

    if args.test or args.dry_run:
        ensure_bootstrap()
        for fx in upcoming:
            if fixture_matches_filter(fx, teams, team_filter):
                targets.append(fx)
                break
        if not targets:
            log("予定されている試合が見つかりません")
            return 0
    else:
        if args.due or args.wait:
            nxt = next((fx for fx in upcoming if fx["id"] not in notified
                        and parse_kickoff(fx["kickoff_time"]) <= now + LOOKAHEAD), None)
            if nxt and args.wait:
                send_at = parse_kickoff(nxt["kickoff_time"]) - timedelta(minutes=minutes_before)
                limit = float(os.environ.get("WAIT_LIMIT") or "inf")  # これより後まで待つなら次の起動に任せる
                if send_at.timestamp() > limit:
                    nxt = None
                elif send_at > now:
                    print(f"{send_at.astimezone(JST):%m/%d %H:%M} まで待ちます", file=sys.stderr, flush=True)
                    time.sleep((send_at - now).total_seconds() + 5)
            print("yes" if nxt else "no")
            return 0
        window_end = now + timedelta(minutes=minutes_before)
        for fx in upcoming:
            ko = parse_kickoff(fx["kickoff_time"])
            if ko <= window_end and fx["id"] not in notified:
                targets.append(fx)
        if not targets:
            return 0  # 通知対象なし（いつものケース）
        try:
            ensure_bootstrap()
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            log(f"選手データの取得に失敗: {e}")
            return 1
        skipped = [fx for fx in targets if not fixture_matches_filter(fx, teams, team_filter)]
        for fx in skipped:
            notified.add(fx["id"])  # 対象外チームの試合は以後チェックしない
        targets = [fx for fx in targets if fx not in skipped]
        if not targets:
            save_json(STATE_PATH, {"notified": sorted(notified)[-500:]})
            return 0

    players = bootstrap["elements"]
    chrome = card.find_chrome(config.get("chrome_path", "")) if config.get("card_image", True) else None
    if config.get("card_image", True) and not chrome:
        log("Google Chrome が見つからないので、比較カード画像なしで送ります")

    # 同時刻の試合は1通にまとめて送る
    # （Discordの上限: 1メッセージ10embed・10ファイルまで、embed の文字数は合計6000字まで）
    # 1試合 = 画像2枚（比較カード・見どころ記事）。2つ目の embed は url を1つ目と同じにして画像だけ入れる。
    # Discord は url が同じ embed を1つにまとめ、画像を並べて表示する
    groups = []
    for fx in targets:
        lineups = fetch_lineups(fx)
        preview = fetch_key_question(fx, teams)
        files = []
        png = build_card(fx, fixtures, teams, players, lineups, chrome) if chrome else None
        fname = f"preview_{fx['id']}.png" if png else None
        if png:
            files.append((fname, png))
        art_png = build_article_image(fx, teams, preview, chrome) if (chrome and preview) else None
        aname = f"article_{fx['id']}.png" if art_png else None
        if art_png:
            files.append((aname, art_png))
        url = preview["url"] if preview else f"https://www.premierleague.com/en/match/{fx.get('code')}"
        # 記事が画像にできなかったときだけ、文字（英語・1024字まで）で embed に入れる
        main = build_embed(fx, fixtures, teams, players, lineups,
                           None if art_png else preview, image=fname,
                           article_url=preview["url"] if art_png else None)
        main["url"] = url
        embeds = [main]
        if art_png:
            embeds.append({"url": url, "image": {"url": f"attachment://{aname}"}})
        groups.append((fx, embeds, files))

    chunks, cur, cur_len = [], [], 0
    for g in groups:
        n = sum(embed_length(e) for e in g[1])
        cnt = sum(len(x[1]) for x in cur) + len(g[1])
        if cur and (cnt > 10 or cur_len + n > 5800):
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append(g)
        cur_len += n
    if cur:
        chunks.append(cur)

    for items in chunks:
        payload = {"username": "EPL Match Preview", "embeds": [e for _, es, _ in items for e in es]}
        files = [f for _, _, fs in items for f in fs]
        if args.dry_run:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            if files:
                DRY_RUN_DIR.mkdir(exist_ok=True)
                for name, blob in files:
                    (DRY_RUN_DIR / name).write_bytes(blob)
                    print(f"画像: {DRY_RUN_DIR / name}")
            continue
        if args.test and files:  # テスト送信の画像は確認用に残す（GitHub Actions では成果物として保存）
            DRY_RUN_DIR.mkdir(exist_ok=True)
            for name, blob in files:
                (DRY_RUN_DIR / name).write_bytes(blob)
        try:
            post_discord(webhook, payload, files)
        except (urllib.error.URLError, RuntimeError, TimeoutError) as e:
            log(f"Discord への送信に失敗: {e}")
            if not args.test:  # 先に送れた分は記録する（やり直したときの二重送信防止）
                save_json(STATE_PATH, {"notified": sorted(notified)[-500:]})
            return 1
        for fx, _, fs in items:
            log(f"通知しました: {teams[fx['team_h']]['short_name']} vs {teams[fx['team_a']]['short_name']}"
                + (f"（画像{len(fs)}枚）" if fs else ""))
            if not args.test:
                notified.add(fx["id"])

    if not args.test and not args.dry_run:
        # 古い記録は残しすぎないように直近500件だけ保持
        save_json(STATE_PATH, {"notified": sorted(notified)[-500:]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
