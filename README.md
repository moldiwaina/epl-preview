# EPL マッチプレビュー Discord 通知

プレミアリーグの各試合のキックオフ45分前に、Discord へプレビューを送ります。
送信は GitHub Actions（クラウド、無料）が行うので、Mac が閉じていても外出中でも届きます。
Mac は起きているときに、見どころ記事を前もって日本語に訳して GitHub に置いておく役です。Claude は使いません。

## 仕組み

| 担当 | やること |
|---|---|
| GitHub Actions（`.github/workflows/notify.yml`） | 定期的に起動（約40分おき）。4時間以内に試合があれば45分前まで待ち、データ取得・画像作成・Discord 送信まで全部行う |
| Mac（launchd、30分おき） | これから4日以内の試合の見どころ記事を端末内 AI で訳し、`translations/` に保存して GitHub に送る |

見どころ記事の日本語訳は、次の順で使います。
1. Mac が前もって訳したもの（`translations/{試合ID}.json`）
2. なければ Google Gemini API の無料枠で訳す
3. それも使えなければ英語だけで送る

設定は GitHub の Secrets に入っています（`DISCORD_WEBHOOK_URL`、`GEMINI_API_KEY`）。
リポジトリ: https://github.com/moldiwaina/epl-preview （公開。Webhook URL と API キーは Secrets なので見えません）

## 通知される内容

- キックオフ時刻（日本時間）と節
- 両チームの順位・勝点・勝敗・得失点
- 直近5試合の結果
- 今季すでに対戦していればその結果
- 確定スタメン・フォーメーション・控え・監督（発表済みの場合）
- チーム内の得点・アシスト上位（xG/xA 付き）
- 累積警告であと1枚で出場停止になる選手
- チームニュース（負傷・出場停止・出場微妙の選手と、出場確率。英語原文＋日本語訳）
- 見どころ（PL 公式サイトのライターによる試合ごとの分析記事。英語原文＋日本語訳。比較カードとは別の2枚目の画像。記事がある試合だけ）

データは Fantasy Premier League 公式 API と premierleague.com の API から取ります（無料・登録不要）。

成績・直近5試合・スタメン・得点上位・累積警告は、ホームとアウェイを横に並べた画像にして添付します
（スマホでも横並びで見られます）。画像作成に Google Chrome を使います（Chrome がなければ文字だけで送ります）。

## セットアップ（済み）

1. Discord で Webhook URL を作り、GitHub の Secrets に登録する
   ```
   gh secret set DISCORD_WEBHOOK_URL --repo moldiwaina/epl-preview
   ```
2. Google AI Studio で Gemini の API キーを作り、Secrets に登録する
   ```
   gh secret set GEMINI_API_KEY --repo moldiwaina/epl-preview
   ```
3. Mac の事前翻訳を自動実行に登録する（`bash install.sh`。止めるときは `bash uninstall.sh`）

## 動作確認

- クラウドからテスト送信: GitHub の Actions → notify → Run workflow（またはターミナルで下のコマンド）。
  「Gemini で訳す」にチェックすると Mac の訳を使わずに試せます。送った画像は実行結果の images に3日間残ります
  ```
  gh workflow run notify.yml --repo moldiwaina/epl-preview -f test=true
  ```
- Mac で確認（`config.json` に Webhook URL を入れておく。`config.example.json` が見本）
  ```
  python3 epl_preview.py --dry-run       # 送らずに内容だけ表示（画像は dry-run/ フォルダに保存）
  python3 epl_preview.py --test          # 次の試合を今すぐ Discord に送る
  python3 epl_preview.py --pretranslate  # 見どころ記事の事前翻訳を今すぐ実行
  ```
- 対象チームを絞る `teams` は Mac の `config.json` だけの設定です（クラウドは全試合）。

## チーム略称

ARS アーセナル / AVL アストン・ヴィラ / BOU ボーンマス / BRE ブレントフォード /
BHA ブライトン / CHE チェルシー / CRY クリスタル・パレス / EVE エヴァートン /
FUL フラム / LIV リヴァプール / MCI マンチェスター・C / MUN マンチェスター・U /
NEW ニューカッスル / NFO ノッティンガム・F / TOT トッテナム / WHU ウェストハム /
WOL ウルヴス など（昇格組は `--dry-run` の出力で確認できます）

## 注意

- 見どころの日本語訳は Mac の端末内 AI（Apple Intelligence）を使います（無料・オフライン）。
  Apple Intelligence がオフのときは macOS の翻訳機能で訳します。そちらで訳が出ないときは
  「システム設定 → 一般 → 言語と地域 → 翻訳言語」で英語と日本語をダウンロードしてください。
  どちらも機械による訳なので誤訳があります。人名や用語の訳を直したいときは `glossary.json` に書き足してください。

- GitHub の定期実行は5分おきの設定でも実際は約40分おきで、最長153分空いたことがあります。そのため、起動したときに
  4時間以内の試合があれば、終了せずに45分前まで待ってから送ります。GitHub が3時間以上まったく起動しないと、遅れたり漏れたりします。
  キックオフを過ぎたら送りません。
- 待機中は Actions の一覧に「実行中」が長く残り、後から起動した分が「キャンセル」と表示されますが、正常です。
- 見どころ記事は試合の1〜2日前に公開されます。出かける前に Mac を開いておけば、その時点で出ている記事は端末内 AI で訳されます。
  公開が後だった記事は Gemini で訳します。
- スタメンの発表が遅れたときは「まだ発表されていません」と表示されます（追加の通知はありません）。
- 送信の記録は GitHub の Actions の実行ログ、Mac の事前翻訳の記録は `epl_preview.log` に残ります。
- python.org からインストールした Python で SSL エラーが出る場合は、
  `/Applications/Python 3.x/Install Certificates.command` を一度実行してください。
