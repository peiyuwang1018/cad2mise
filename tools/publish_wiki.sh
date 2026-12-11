#!/usr/bin/env bash
# Build the handbook and commit it to the gh-pages branch, without checking that branch out.
#
#   tools/publish_wiki.sh            # then: git push origin gh-pages
#
# The site is built into site/ (ignored on main). Its files become one new commit on top of
# gh-pages (or of origin/gh-pages, or a first commit if neither exists). Your working tree and
# the branch you are on are not touched. GitHub Pages serves the branch root.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 tools/build_wiki.py
src=$(git rev-parse --short HEAD)
index=$(mktemp "${TMPDIR:-/tmp}/cad2mise-pages-index.XXXXXX")
trap 'rm -f "$index"' EXIT
rm -f "$index"
GIT_INDEX_FILE="$index" git --work-tree=site add -A .
tree=$(GIT_INDEX_FILE="$index" git write-tree)
parent=$(git rev-parse -q --verify refs/heads/gh-pages || git rev-parse -q --verify refs/remotes/origin/gh-pages || true)
if [ -n "$parent" ] && [ "$(git rev-parse "$parent^{tree}")" = "$tree" ]; then
  echo "gh-pages already has this build; nothing to commit."
  exit 0
fi
commit=$(git commit-tree "$tree" ${parent:+-p "$parent"} -m "Publish handbook from $src")
git update-ref refs/heads/gh-pages "$commit"
echo "gh-pages -> $(git rev-parse --short "$commit") (built from $src). Publish with: git push origin gh-pages"
