#!/bin/bash
set -euo pipefail

cd /Users/yatharthnehva/RecruiterAPP
mkdir -p logs "$HOME/Library/LaunchAgents"
cp scripts/com.yatharth.noticeboard.plist "$HOME/Library/LaunchAgents/com.yatharth.noticeboard.plist"

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/com.yatharth.noticeboard" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$HOME/Library/LaunchAgents/com.yatharth.noticeboard.plist"
launchctl print "gui/$UID_NUM/com.yatharth.noticeboard"
