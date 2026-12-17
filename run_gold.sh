#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/gold_bot"
exec python gold_bot.py
