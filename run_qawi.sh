#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/qawi_bot"
exec python signal_bot.py
