#!/usr/bin/env bash
# frontend/dist must be the build of the code being checked: Docker and create_site serve the
# committed files. Run after `npm run build`; fails on a changed, deleted or new file under dist.
# Used by CI, the pre-push hook and `make check` (step 31b).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
changes="$(git status --porcelain -- frontend/dist)"
if [ -n "$changes" ]; then
  echo "$changes"
  echo "frontend/dist is not the build of this code: run npm run build in frontend/ and commit dist/" >&2
  exit 1
fi
echo "frontend/dist matches the build"
