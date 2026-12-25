#!/bin/sh
# For `missing.miner --after`: publish the files in PUBLIC into the git checkout CHECKOUT and push it. Can be repeated.
#   script/upload.sh data/live-miner/public ../answers
# With CHECKOUT a clone of a public GitHub repository, --url is https://raw.githubusercontent.com/OWNER/REPO/main
# Files are named by their digest, so nothing is ever overwritten with other content.
set -eu
public=$1 checkout=$2
cp -n "$public"/*.json "$checkout"/ 2>/dev/null || true
cd "$checkout"
branch=$(git symbolic-ref --short HEAD)
git add -- *.json
git diff --cached --quiet || git commit -qm "Answers"
# somebody else may have pushed to the same branch meanwhile; a new repository has none yet
if git ls-remote --exit-code --heads origin "$branch" > /dev/null; then git pull -q --rebase origin "$branch"; fi
git push -q origin "$branch"
