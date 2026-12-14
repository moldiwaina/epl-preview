#!/bin/bash
# Mac で見どころ記事を前もって訳す処理（epl_preview.py --pretranslate）を30分おきに実行するよう launchd に登録します。
# 通知の送信は GitHub Actions（クラウド）が行います。Mac は訳を作って GitHub に置くだけです。
# 使い方: このフォルダで  bash install.sh
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="com.local.epl-preview"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PYTHON="$(command -v python3)"

if [ -z "$PYTHON" ]; then
  echo "python3 が見つかりません。ターミナルで xcode-select --install を実行してください。"
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$DIR/epl_preview.py</string>
    <string>--pretranslate</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StartInterval</key><integer>1800</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DIR/launchd.out.log</string>
  <key>StandardErrorPath</key><string>$DIR/launchd.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "登録しました。30分おきに見どころ記事の事前翻訳をします（送信は GitHub Actions）。"
echo "止めるとき: bash uninstall.sh"
