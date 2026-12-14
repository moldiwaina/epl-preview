"""
マッチプレビューの「比較カード」画像（PNG）を作る。

ホーム/アウェイを横並びにした HTML を組み立て、Google Chrome のヘッドレスモードで
スクリーンショットを撮って PNG にする。Discord のスマホアプリでも横並びのまま見える。
Chrome がない・失敗したときは None を返し、呼び出し側は文字だけの通知に切り替える。

標準ライブラリだけで動く（画像処理ライブラリは使わない）。
"""

import base64
import html
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    # クラウド（GitHub Actions の Ubuntu）
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]
BADGE_URL = "https://resources.premierleague.com/premierleague25/badges/{code}.svg"
WIDTH = 600  # CSS px。Discord は画像を幅400px前後に縮めるので狭めにして文字を大きく見せる。2倍で撮る
POSITION_SHORT = {"Goalkeeper": "GK", "Defender": "DF", "Midfielder": "MF", "Forward": "FW"}


def find_chrome(configured: str = ""):
    for path in ([configured] if configured else []) + CHROME_CANDIDATES:
        if path and Path(path).exists():
            return path
    return None


def badge_data_uri(code, cache_dir: Path, user_agent: str) -> str:
    """クラブエンブレム（SVG）を data URI で返す。ディスクにキャッシュする。失敗したら空文字"""
    if not code:
        return ""
    path = cache_dir / f"{code}.svg"
    try:
        if not path.exists():
            req = urllib.request.Request(BADGE_URL.format(code=code), headers={"User-Agent": user_agent})
            with urllib.request.urlopen(req, timeout=20) as res:
                data = res.read()
            cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return "data:image/svg+xml;base64," + base64.b64encode(path.read_bytes()).decode()
    except Exception:
        return ""


# ---------------------------------------------------------------- HTML

CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body { width: %dpx; background: #15161f; color: #e8e8f0;
       font-family: "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Helvetica Neue",
                    "Noto Sans CJK JP", "Noto Sans JP", sans-serif;
       font-size: 16px; line-height: 1.4; }
.header { background: linear-gradient(90deg, #3d195b, #5a2a82 50%%, #3d195b);
          display: grid; grid-template-columns: 1fr 150px 1fr; align-items: center; padding: 14px 14px; }
.team { display: flex; align-items: center; gap: 8px; font-size: 20px; font-weight: 700; line-height: 1.15; }
.team.away { justify-content: flex-end; text-align: right; }
.team img { width: 48px; height: 48px; flex: none; }
.team .ha { font-size: 11px; font-weight: 400; opacity: .75; display: block; }
.center { text-align: center; }
.center .gw { font-size: 13px; opacity: .8; }
.center .ko { font-size: 28px; font-weight: 700; letter-spacing: 1px; }
.center .date { font-size: 13px; opacity: .9; }
.section { padding: 10px 14px 12px; border-top: 1px solid #2a2b3a; }
.section h2 { font-size: 14px; color: #b9a3d9; font-weight: 600; text-align: center; margin-bottom: 6px; }
.cmp { width: 100%%; border-collapse: collapse; }
.cmp td { padding: 2px 0; font-size: 19px; }
.cmp td.h { text-align: right; width: 36%%; }
.cmp td.a { text-align: left; width: 36%%; }
.cmp td.l { text-align: center; font-size: 14px; color: #9a9ab0; }
.cmp .better { color: #00ff85; font-weight: 700; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.form { display: flex; gap: 3px; justify-content: center; }
.fm { text-align: center; width: 52px; }
.fm .r { width: 28px; height: 28px; border-radius: 50%%; margin: 0 auto 3px; font-weight: 700;
         display: flex; align-items: center; justify-content: center; color: #fff; font-size: 14px; }
.fm .W { background: #13a35a; } .fm .D { background: #8a8a99; } .fm .L { background: #d3394a; }
.fm .t .d { font-size: 11px; color: #8a8aa0; margin-top: 1px; }
.fm .t { font-size: 12px; color: #c4c4d4; line-height: 1.25; }
.sub-note { text-align: center; font-size: 12px; color: #7d7d92; margin-top: 6px; }
.pitch { background: repeating-linear-gradient(180deg, #1f6b3a 0 30px, #23763f 30px 60px);
         border-radius: 8px; padding: 6px 2px; }
.pitch .formation { text-align: center; font-weight: 700; font-size: 16px; margin-bottom: 4px; }
.prow { display: flex; justify-content: space-evenly; margin: 5px 0; }
.chip { text-align: center; font-size: 12.5px; line-height: 1.15; flex: 1 1 0; min-width: 0; padding: 0 1px; }
.chip .no { display: inline-block; min-width: 26px; padding: 1px 4px; border-radius: 12px;
            background: rgba(255,255,255,.92); color: #222; font-weight: 700; font-size: 12px; }
.chip .nm { display: block; margin-top: 2px; text-shadow: 0 1px 2px rgba(0,0,0,.6);
            overflow-wrap: anywhere; }
.chip .nm.long { font-size: 10.5px; letter-spacing: -0.2px; }
.subs { font-size: 12px; color: #c4c4d4; margin-top: 8px; }
.mgr { font-size: 12px; color: #9a9ab0; margin-top: 3px; }
.empty { text-align: center; color: #9a9ab0; font-size: 16px; padding: 10px 0; }
.list div { font-size: 15px; margin: 1px 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.list .x { color: #9a9ab0; font-size: 12px; }
.h2h { text-align: center; font-size: 17px; }
.foot { text-align: right; font-size: 10px; color: #66667a; padding: 4px 14px 8px; }
""" % WIDTH


def _e(s) -> str:
    return html.escape(str(s))


def _cmp_row(label, hv, av, h_num=None, a_num=None, lower_better=False):
    hc = ac = ""
    if h_num is not None and a_num is not None and h_num != a_num:
        h_better = (h_num < a_num) if lower_better else (h_num > a_num)
        hc, ac = ("better", "") if h_better else ("", "better")
    return (f'<tr><td class="h {hc}">{_e(hv)}</td><td class="l">{_e(label)}</td>'
            f'<td class="a {ac}">{_e(av)}</td></tr>')


def _standings(h, a) -> str:
    rh, ra = h.get("standing"), a.get("standing")
    if not rh or not ra:
        return ""
    gdh, gda = rh["GF"] - rh["GA"], ra["GF"] - ra["GA"]
    rows = [
        _cmp_row("順位", f"{rh['pos']}位", f"{ra['pos']}位", rh["pos"], ra["pos"], lower_better=True),
        _cmp_row("勝点", rh["Pts"], ra["Pts"], rh["Pts"], ra["Pts"]),
        _cmp_row("勝 - 分 - 敗", f"{rh['W']} - {rh['D']} - {rh['L']}", f"{ra['W']} - {ra['D']} - {ra['L']}"),
        _cmp_row("得点", rh["GF"], ra["GF"], rh["GF"], ra["GF"]),
        _cmp_row("失点", rh["GA"], ra["GA"], rh["GA"], ra["GA"], lower_better=True),
        _cmp_row("得失点", f"{gdh:+d}", f"{gda:+d}", gdh, gda),
    ]
    return f'<div class="section"><h2>今季の成績</h2><table class="cmp">{"".join(rows)}</table></div>'


def _form(team, reverse=False) -> str:
    items = team.get("form") or []
    if reverse:  # アウェイは右から古い順に並べ、最新をカードの中央側に寄せる
        items = list(reversed(items))
    if not items:
        return '<div class="empty">データなし</div>'
    cells = "".join(
        f'<div class="fm"><div class="r {f["res"]}">{f["res"]}</div>'
        f'<div class="t">{_e(f["opp"])}<br>{"H" if f["home"] else "A"} {_e(f["score"])}'
        f'<div class="d">{_e(f.get("date", ""))}</div></div></div>'
        for f in items)
    return f'<div class="form">{cells}</div>'


def _lineup(team) -> str:
    lu = team.get("lineup")
    if not lu:
        return ""
    by_id = {p["id"]: p for p in lu.get("players", [])}
    form = lu.get("formation") or {}

    def chip(pid):
        p = by_id.get(pid, {})
        name = p.get("knownName") or p.get("lastName") or "?"
        cap = " ©" if p.get("isCaptain") else ""
        # 長い単語（Affengruber など）は途中で折れないよう小さくする
        long = " long" if max((len(w) for w in name.split()), default=0) >= 10 else ""
        return (f'<div class="chip"><span class="no">{_e(p.get("shirtNum", ""))}</span>'
                f'<span class="nm{long}">{_e(name)}{cap}</span></div>')

    rows = "".join(f'<div class="prow">{"".join(chip(pid) for pid in row)}</div>'
                   for row in form.get("lineup", []))
    subs = form.get("subs") or []
    subs_html = ""
    if subs:
        names = [(by_id.get(pid, {}).get("knownName") or by_id.get(pid, {}).get("lastName") or "?") for pid in subs]
        subs_html = f'<div class="subs">控え: {_e(", ".join(names))}</div>'
    mgr = next((m for m in lu.get("managers", []) if m.get("type") == "Manager"), None)
    mgr_html = f'<div class="mgr">監督: {_e(mgr.get("firstName", ""))} {_e(mgr.get("lastName", ""))}</div>' if mgr else ""
    return (f'<div><div class="pitch"><div class="formation">{_e(form.get("formation", ""))}</div>{rows}</div>'
            f'{subs_html}{mgr_html}</div>')


def _contrib(team) -> str:
    def block(icon, items, xlabel):
        if not items:
            return f'<div>{icon} <span class="x">なし</span></div>'
        return "".join(f'<div>{icon} {_e(n)} <b>{v}</b> <span class="x">{xlabel} {x:.1f}</span></div>'
                       for n, v, x in items)
    return (f'<div class="list">{block("⚽", team.get("scorers"), "xG")}'
            f'{block("🅰️", team.get("assisters"), "xA")}</div>')


def _yellow(team) -> str:
    names = team.get("yellow") or []
    if not names:
        return '<div class="list"><div><span class="x">なし</span></div></div>'
    return '<div class="list">' + "".join(f"<div>🟨×{c} {_e(n)}</div>" for n, c in names) + "</div>"


def build_html(d: dict, article: dict = None) -> str:
    """比較カード。article（build_article_html と同じ形）を渡すと、カードの下に見どころ記事も続けて載せる
    （1試合 = 画像1枚 = Discord の embed 1つにするため）"""
    h, a = d["home"], d["away"]

    def team_head(t, side):
        img = f'<img src="{t["badge"]}">' if t.get("badge") else ""
        label = "HOME" if side == "home" else "AWAY"
        name = f'<div><span class="ha">{label}</span>{_e(t["name"])}</div>'
        return f'<div class="team {side}">{img}{name}</div>' if side == "home" \
            else f'<div class="team {side}">{name}{img}</div>'

    parts = [
        '<div class="header">',
        team_head(h, "home"),
        f'<div class="center"><div class="gw">{_e(d.get("gw_label", ""))}</div>'
        f'<div class="ko">{_e(d["ko_time"])}</div><div class="date">{_e(d["ko_date"])}（日本時間）</div></div>',
        team_head(a, "away"),
        "</div>",
        _standings(h, a),
        f'<div class="section"><h2>直近5試合</h2><div class="two">{_form(h)}{_form(a, reverse=True)}</div>'
        '<div class="sub-note">外側が古い → 中央が最新</div></div>',
    ]
    if d.get("h2h"):
        parts.append(f'<div class="section"><h2>今季の対戦</h2>'
                     f'<div class="h2h">{"<br>".join(_e(x) for x in d["h2h"])}</div></div>')
    if h.get("lineup") and a.get("lineup"):
        parts.append(f'<div class="section"><h2>スタメン</h2><div class="two">{_lineup(h)}{_lineup(a)}</div></div>')
    else:
        parts.append('<div class="section"><h2>スタメン</h2><div class="empty">まだ発表されていません</div></div>')
    parts.append(f'<div class="section"><h2>得点・アシスト上位（今季）</h2>'
                 f'<div class="two">{_contrib(h)}{_contrib(a)}</div></div>')
    if h.get("yellow") or a.get("yellow"):
        parts.append('<div class="section"><h2>累積警告リーチ（あと1枚で出場停止）</h2>'
                     f'<div class="two">{_yellow(h)}{_yellow(a)}</div></div>')
    parts.append('<div class="foot">データ: Fantasy Premier League API / premierleague.com</div>')

    # 高さ計測用: 読み込み後にページの高さを属性に書き出す（--dump-dom で読む）
    script = ("<script>window.addEventListener('load',()=>{document.documentElement"
              ".setAttribute('data-h',Math.ceil(document.documentElement.scrollHeight));});</script>")
    if article:
        parts.append(_article_body(article))
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}{ARTICLE_CSS % ()}</style></head>'
            f'<body>{"".join(parts)}{script}</body></html>')


# ---------------------------------------------------------------- render

def render_png(page_html: str, chrome: str, timeout: int = 60):
    """HTML を Chrome ヘッドレスで PNG にする。失敗したら例外"""
    tmp = Path(tempfile.mkdtemp(prefix="epl-card-"))
    try:
        src = tmp / "card.html"
        src.write_text(page_html, encoding="utf-8")
        common = [
            chrome, "--headless", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", "--mute-audio",
            f"--user-data-dir={tmp / 'profile'}",  # 普段使っている Chrome とは別のプロファイル
        ]
        if sys.platform.startswith("linux"):
            common.append("--no-sandbox")  # GitHub Actions の Ubuntu ではサンドボックスが使えない
        # 1回目: ページの高さを測る
        out = subprocess.run(common + ["--dump-dom", src.as_uri()],
                             capture_output=True, text=True, timeout=timeout)
        m = re.search(r'data-h="(\d+)"', out.stdout)
        height = int(m.group(1)) if m else 1600
        # 2回目: その高さで撮る
        png = tmp / "card.png"
        subprocess.run(common + ["--force-device-scale-factor=2", f"--window-size={WIDTH},{height}",
                                 f"--screenshot={png}", src.as_uri()],
                       capture_output=True, timeout=timeout)
        if not png.exists() or png.stat().st_size == 0:
            raise RuntimeError("Chrome がスクリーンショットを作れませんでした")
        return png.read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 見どころ記事

ARTICLE_CSS = """
.ahead { background: linear-gradient(90deg, #3d195b, #5a2a82 50%%, #3d195b); padding: 12px 16px; }
.ahead .kicker { font-size: 12px; opacity: .8; }
.ahead .match { font-size: 15px; font-weight: 700; margin-top: 2px; }
.abody { padding: 12px 16px 6px; }
.q-en { font-size: 19px; font-weight: 700; line-height: 1.35; color: #fff; }
.q-ja { font-size: 15px; font-weight: 600; color: #d9c8f0; margin-top: 4px; }
.para { margin: 14px 0 0; }
.p-en { font-size: 15px; line-height: 1.55; color: #ececf4; }
.p-ja { font-size: 13.5px; line-height: 1.6; color: #b8b8cc; margin-top: 6px;
        border-left: 3px solid #5a2a82; padding-left: 9px; }
.mt { font-size: 11px; color: #7d7d92; padding: 10px 16px 0; }
"""


def build_article_html(d: dict) -> str:
    """見どころ記事だけの画像"""
    script = ("<script>window.addEventListener('load',()=>{document.documentElement"
              ".setAttribute('data-h',Math.ceil(document.documentElement.scrollHeight));});</script>")
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}{ARTICLE_CSS % ()}</style></head><body>'
            f'{_article_body(d)}{script}</body></html>')


def _article_body(d: dict) -> str:
    """見どころ記事（英語の段落の下に日本語訳）。
    d = {"match", "author", "heading", "heading_ja", "paras": [...], "paras_ja": [...] or None, "url",
         "engines": 使った翻訳 ["ai", "mt", "gemini"] の一部}"""
    ja = d.get("paras_ja") or [None] * len(d["paras"])
    paras = "".join(
        f'<div class="para"><div class="p-en">{_e(en)}</div>'
        + (f'<div class="p-ja">{_e(j)}</div>' if j else "") + "</div>"
        for en, j in zip(d["paras"], ja))
    heading_ja = f'<div class="q-ja">{_e(d["heading_ja"])}</div>' if d.get("heading_ja") else ""
    names = {"ai": "Mac の端末内 AI（Apple Intelligence）", "mt": "macOS の機械翻訳", "gemini": "Google の Gemini"}
    used = [names[e] for e in names if e in (d.get("engines") or [])]
    note = (f"日本語訳は {'・'.join(used)} による翻訳です（細部に誤りが出ることがあります）"
            if used and (d.get("paras_ja") or d.get("heading_ja")) else "")
    return (f'<div class="ahead"><div class="kicker">🔑 見どころ ・ {_e(d["author"])} / premierleague.com</div>'
            f'<div class="match">{_e(d["match"])}</div></div>'
            f'<div class="abody"><div class="q-en">{_e(d["heading"])}</div>{heading_ja}{paras}</div>'
            f'<div class="mt">{_e(note)}</div>'
            f'<div class="foot">{_e(d.get("url", ""))}</div>')
