#!/bin/sh
# A solver for `missing.miner --solver`: gets an address, leaves answer.json in the current folder.
# Any agent that can run commands will do. This one uses Claude Code.
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
claude -p "Recover the source of the contract $1. Follow $here/missing/PROMPT.md. Leave the answer in ./answer.json." \
    --allowedTools "Bash($here/.venv/bin/missing:*)" Read Write Edit WebFetch
