#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec python -m qawi_bot.signal_bot
