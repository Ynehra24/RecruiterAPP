#!/bin/bash
set -euo pipefail

cd /Users/yatharthnehva/RecruiterAPP
mkdir -p logs
source .venv/bin/activate
exec python -u main.py >> logs/poller.log 2>&1
