#!/bin/sh
# For `missing.miner --after`: publish the files in PUBLIC into the git checkout CHECKOUT and push it. Can be repeated.
#   script/upload.sh data/live-miner/public ../answers
# With CHECKOUT a clone of a public GitHub repository, --url is https://raw.githubusercontent.com/OWNER/REPO/main
# Only the files of PUBLIC are committed, whatever else lies in CHECKOUT. Files are named by their digest,
# so one that is there with other content is a fault: then nothing is pushed.
set -eu
public=$(cd "$1" && pwd)
cd "$2"
if ! git diff --cached --quiet; then echo "$2 holds staged changes that are not answers. Nothing uploaded. Commit or unstage them first." >&2; exit 1; fi
set --
for file in "$public"/*.json; do
  [ -e "$file" ] || continue
  name=${file##*/}
  if [ -e "$name" ]; then
    cmp -s "$file" "$name" || { echo "$name is there with other content. Nothing uploaded." >&2; exit 1; }
  else
    cp "$file" "$name"
  fi
  set -- "$@" "$name"
done
[ $# -gt 0 ] || exit 0
branch=$(git symbolic-ref --short HEAD)
git add -- "$@"
git diff --cached --quiet || git commit -qm "Answers"
# somebody else may have pushed to the same branch meanwhile; a new repository has none yet
if git ls-remote --exit-code --heads origin "$branch" > /dev/null; then git pull -q --rebase origin "$branch"; fi
git push -q origin "$branch"
