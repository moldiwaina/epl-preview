#!/bin/bash
# 自動実行の登録を解除します。
LABEL="com.local.epl-preview"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "自動実行を解除しました。"
