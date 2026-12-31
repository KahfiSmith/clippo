#!/usr/bin/env bash
set -euo pipefail

if (( $# > 1 )); then
  printf 'Usage: %s [bin-directory]\n' "$0" >&2
  exit 2
fi

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
bin_dir=${1:-"$HOME/.local/bin"}
launcher="$bin_dir/clippo"

mkdir -p -- "$bin_dir"
if [[ -e "$launcher" || -L "$launcher" ]]; then
  printf 'Existing launcher kept at %s\n' "$launcher" >&2
  exit 1
fi

(
  set -o noclobber
  printf '#!/usr/bin/env bash\nexec %q "$@"\n' "$repo_dir/scripts/dev.sh" > "$launcher"
)
chmod +x -- "$launcher"
printf 'Clippo command installed at %s\n' "$launcher"
