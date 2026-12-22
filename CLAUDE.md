# EPL マッチプレビュー Discord 通知

プレミアリーグの試合のキックオフ45分前に、Discord Webhook でマッチプレビューを送る個人用ツール。
送信は GitHub Actions（公開リポジトリ moldiwaina/epl-preview、`.github/workflows/notify.yml`。起動したら4時間以内の試合の45分前まで待って送る）。
Mac（Apple Silicon）は launchd で30分おきに `epl_preview.py --pretranslate` を実行し、見どころ記事を端末内 AI で前もって訳して
`translations/{fixture id}.json` に保存・git push するだけ（Mac は送信しない＝二重送信防止）。

## 構成
- `epl_preview.py` — 本体。Python 標準ライブラリのみ（pip 依存なし、Python 3.9+）
- `card.py` — ホーム/アウェイ横並びの比較カード画像（PNG）。HTML を組み、Google Chrome のヘッドレスで撮る
  （1回目 --dump-dom で高さを測り、2回目 --screenshot。プロファイルは一時ディレクトリで普段の Chrome と分離）
- `translate.swift` — 英→日翻訳。Apple Intelligence の端末内 AI（Foundation Models）に指示と対訳を渡して訳す。
  使えない・失敗した段落は Translation フレームワーク（機械翻訳）で訳す。どちらもオフライン・無料。
  ガードレールは翻訳向けの `.permissiveContentTransformations`（標準だと64段落中3段落が安全フィルターで止まった）。
  1段落ずつ別セッション。1段落は最大約300トークンで上限4,096に余裕あり。10試合64段落で約2分（launchd から実測）
  入力 {"items":[{"text","instructions"}]} → 出力 {"texts","engines"}。epl_preview.py が初回（ソース更新時）に `bin/translate` へビルド
- `glossary.json` — 翻訳の対訳表（人名・クラブ名・スタジアム名・サッカー用語）。段落に出てくる語だけを指示に入れる
  （端末内 AI の文脈は約4,000トークンと小さいため）。空白とハイフンは同一視して照合
- `cache/badges/` — クラブエンブレム SVG のキャッシュ（resources.premierleague.com、FPL team の `code`）
- `dry-run/` — --dry-run で作ったカード画像の保存先
- `config.json` — Mac 用。Webhook URL、通知タイミング（分）、対象チーム略称（空なら全試合）。.gitignore 済み（公開しない）。
  クラウドは環境変数 DISCORD_WEBHOOK_URL / GEMINI_API_KEY（GitHub Secrets）を使う。見本は `config.example.json`
- `translations/` — Mac が訳した見どころ記事。{"match","kickoff","items":{英文:{"ja","engine"}}}。終わった試合の分は消す
- `.github/workflows/notify.yml` — `--due` で4時間以内に未通知の試合があるか調べ、あれば日本語フォント（fonts-noto-cjk）を入れ、
  `--wait`（45分前まで待つ）→ 送信 → notified.json を commit、を試合がなくなるまで繰り返す。失敗は2分おきに5回までやり直す。手動実行（test / gemini）ではテスト送信し、画像を成果物 images に3日残す
- `install.sh` / `uninstall.sh` — launchd（~/Library/LaunchAgents/com.local.epl-preview.plist）の登録と解除。
  今は `--pretranslate` を30分おき。PATH に /opt/homebrew/bin を入れて gh の認証で git push できるようにしている
- `notified.json` — 通知済みの fixture id（二重送信防止）。GitHub Actions が更新して commit する
- `epl_preview.log` — Mac の実行ログ（クラウドの記録は Actions のログ）

## データ元
Fantasy Premier League 公式 API（無料、キー不要）
- `/api/fixtures/` — 日程、結果、キックオフ時刻（UTC）、team_h / team_a
- `/api/bootstrap-static/` — teams、elements（選手の status / news / chance_of_playing_next_round）
順位表・直近5試合・今季の対戦成績は fixtures から自前で計算している。
得点・アシスト上位（xG/xA 付き）と累積警告リーチは elements（goals_scored / assists / yellow_cards）から作る。

PL 公式サイトの内部 API（非公開・キー不要、仕様が変わる可能性あり）
- `sdp-prem-prod.premier-league-prod.pulselive.com/api/v3/matches/{code}/lineups` — 確定スタメン・控え・監督。
  `{code}` は FPL fixture の `code`。発表前は formation.lineup が空。取得に失敗してもスタメンなしで送る
- `api.premierleague.com/content/premierleague/en?contentTypes=TEXT&references=SDP_FOOTBALL_MATCH:{code}` — 試合に紐づく記事。
  tag `franchise:ten-key-questions`（Alex Keble の毎節記事）から、見出しの `<a id="{HOME}{AWAY}">`
  （FPL 略称）で試合ブロックを抜き出す。埋め込みカードの data-match-reference は ID 違い・欠落があるので予備扱い

## 決めたこと
- 外出中も通知を見たいので、送信はクラウド（GitHub Actions、公開リポジトリで無料枠の時間制限なし）にした（2026-12-14）。
  見どころの訳は 1) Mac の事前翻訳 → 2) Gemini API 無料枠（generateContent、モデルは GEMINI_MODELS の順に試す。
  記事1本を JSON 配列で1リクエスト）→ 3) 英語のみ。画像の注記は使ったエンジン名を出す。
  Gemini は外部 API だが、Mac の訳がないときの予備としてユーザーが選んだ
- 無料・登録不要を優先した（football-data.org の無料枠にはラインナップがなく、API-Football の無料枠は今季データが取れない可能性がある）。
  スタメンは PL 公式サイトの内部 API から取る
- 通知は45分前の1回だけ。スタメン発表（約60分前）の後に送るためで、発表が遅れたら「まだ発表されていません」のまま送る。スタメン発表時の追加通知は不要と決めた
- 累積警告は PL の規定（19試合目までに5枚、32試合目までに10枚、最終節までに15枚で出場停止）であと1枚の選手を出す
- 通知の文言は日本語、時刻は日本時間（Asia/Tokyo）で表示する
- キックオフ後には送らない
- GitHub の定期実行は cron が5分おきでも実際は約40分おき（2026-12-14〜22 の249回で中央値41分、最長153分）。
  これで 12/20 23:00 の3試合が未通知になったため、ジョブが45分前まで待つ方式にした（2026-12-22。公開リポジトリなので無料）。
  1ジョブは最長350分（GitHub の上限は6時間）。順番待ちのジョブが古い notified.json で二重送信しないよう、checkout は ref: main。
  テスト送信は concurrency の group を分け、待機中でもすぐ動く
- チームニュースは英語原文の下に日本語訳を付ける（英語学習用に原文は残す）。
  訳は FPL の定型文をパターン変換（translate_news、外部翻訳 API なし）。訳せない部分は英語のまま
- 移籍・ローン放出の選手（status "u"）はチームニュースに載せない
- チームニュースは前後に空行、チームの間に区切り線を入れる（チームの変わり目を見やすくするため。2026-12-22）。
  Discord は末尾の改行を消すので、ゼロ幅スペースの行（BLANK_LINE）で空行を作る
- 見どころ記事は全文を「英語の段落 → 日本語訳」の順で、別の画像にする（Discord の文字数上限を避けるため）。1試合 = 1つの embed に画像2枚（比較カード・記事）。2つ目の embed を1つ目と同じ url にして画像だけ入れると、Discord が1つにまとめて画像を並べて表示する。
  訳は Mac の端末内 AI ＋対訳表（外部 API は使わない方針のまま。Claude API は年 数ドル〜十数ドルかかり登録も要るので見送った）。
  細部の誤訳がある前提で、英語原文と並べる。
  訳せないときは英語だけの画像、画像も作れないときは英語の文字（1024字まで＋リンク）。記事がなければ出さない
- ホーム/アウェイは横並びで見たい（スマホの Discord は inline field を縦に積むため、文字では不可）。
  そこで順位・直近5試合・今季の対戦・スタメン・得点上位・累積警告は比較カード画像にして embed の image に添付する。
  チームニュースと見どころ（英語の勉強用に読む文章）は文字のまま embed の field に残す
- カードの直近5試合は、ホームは左→右、アウェイは右→左に古い順で並べ、両チームの最新試合が中央に来るようにする
- カード幅は 600 CSS px（2倍で撮影）。Discord は画像を幅400px前後に縮めるので、広くすると文字が小さくなりすぎる
- Chrome がない・失敗したときは画像なしで、全項目を文字（ホーム/アウェイを行で並べる形）で送る。
  config.json の `card_image: false` で画像を止められる。`chrome_path` で Chrome の場所を指定できる

## 動作確認
- `python3 epl_preview.py --dry-run` で送信せずに内容を表示する
- `python3 epl_preview.py --test` で次の試合を今すぐ送信する（notified.json は更新しない）
- `python3 epl_preview.py --pretranslate` で事前翻訳を今すぐ実行（変更があれば git push）
- `gh workflow run notify.yml --repo moldiwaina/epl-preview -f test=true [-f gemini=true]` でクラウドからテスト送信
- 2026-12-05 に実際の FPL API で --dry-run / --test / 通常実行を確認済み（Discord 送信成功）
- 2026-12-14 にクラウドから Mac の訳・Gemini の訳それぞれでテスト送信成功、Mac の事前翻訳と git push も確認
