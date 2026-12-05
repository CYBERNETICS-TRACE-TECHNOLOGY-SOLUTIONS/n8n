#!/usr/bin/env bash
# Fetch the third-party sources listed in sources.lock.json into .vendor/,
# each at its pinned commit. Nothing fetched here is ever executed or installed.
#
#   bootstrap.sh              fetch every source at its pinned commit and verify it
#   bootstrap.sh --only NAME  the same, for one source
#   bootstrap.sh --verify     check what is on disk, fetch nothing
#   bootstrap.sh --update     move every pin to the remote's default branch head
#                             and rewrite the lock file (review the diff)
set -euo pipefail

kit_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
lock="${AGENT_OPS_LOCK:-$kit_dir/sources.lock.json}"
vendor="${AGENT_OPS_VENDOR:-$kit_dir/.vendor}"

mode=fetch
only=""
while [ $# -gt 0 ]; do
	case "$1" in
		--verify) mode=verify ;;
		--update) mode=update ;;
		--only)
			[ $# -ge 2 ] || { echo "bootstrap: --only needs a source name" >&2; exit 2; }
			only="$2"
			shift
			;;
		-h | --help)
			sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
			exit 0
			;;
		*) echo "bootstrap: unknown option: $1" >&2; exit 2 ;;
	esac
	shift
done

command -v jq >/dev/null || { echo "bootstrap: jq is required" >&2; exit 2; }
command -v git >/dev/null || { echo "bootstrap: git is required" >&2; exit 2; }
[ -f "$lock" ] || { echo "bootstrap: lock file not found: $lock" >&2; exit 2; }

# Fetched content is data. Never run its filters or hooks, never prompt.
export GIT_LFS_SKIP_SMUDGE=1
export GIT_TERMINAL_PROMPT=0
git_safe() { git -c core.hooksPath=/dev/null -c protocol.file.allow=never "$@"; }

names="$(jq -r '.sources[].name' "$lock")"
if [ -n "$only" ]; then
	if ! printf '%s\n' "$names" | grep -Fxq -- "$only"; then
		echo "bootstrap: no source named '$only' in $lock" >&2
		exit 2
	fi
	names="$only"
fi

field() { jq -r --arg n "$1" --arg f "$2" '.sources[] | select(.name == $n) | .[$f] // ""' "$lock"; }

failed=0
for name in $names; do
	case "$name" in
		*[!A-Za-z0-9._-]* | .* | "") echo "FAIL  $name: unsafe source name" >&2; failed=1; continue ;;
	esac
	url="$(field "$name" url)"
	pin="$(field "$name" commit)"
	dir="$vendor/$name"
	case "$url" in
		https://github.com/*) ;;
		*) echo "FAIL  $name: url must start with https://github.com/" >&2; failed=1; continue ;;
	esac

	have=""
	if [ -d "$dir/.git" ]; then
		have="$(git_safe -C "$dir" rev-parse HEAD 2>/dev/null || true)"
	fi

	if [ "$mode" = verify ]; then
		if [ -z "$pin" ]; then
			echo "FAIL  $name: no commit pinned"; failed=1
		elif [ "$have" = "$pin" ]; then
			echo "ok    $name ${pin:0:12}"
		else
			echo "FAIL  $name: pinned ${pin:0:12}, on disk ${have:-nothing}"; failed=1
		fi
		continue
	fi

	if [ "$mode" = fetch ] && [ -z "$pin" ]; then
		echo "FAIL  $name: no commit pinned (run --update once, then review the lock)"
		failed=1
		continue
	fi
	if [ "$mode" = fetch ] && [ "$have" = "$pin" ]; then
		echo "ok    $name ${pin:0:12} (already present)"
		continue
	fi

	mkdir -p "$dir"
	[ -d "$dir/.git" ] || git_safe -C "$dir" init --quiet
	# Git resolves an address as a local path first; a stray entry such as
	# "https:" in the working folder would be fetched in the remote's place.
	if [ -n "$(find "$dir" -maxdepth 1 -name '*:*' -print -quit)" ]; then
		echo "FAIL  $name: $dir holds an entry with ':' in its name; not fetching" >&2
		failed=1
		continue
	fi

	want="$pin"
	[ "$mode" = update ] && want=HEAD
	if ! git_safe -C "$dir" fetch --quiet --depth 1 --no-tags "$url" "$want"; then
		echo "FAIL  $name: fetch of ${want:0:12} from $url failed"
		failed=1
		continue
	fi
	got="$(git_safe -C "$dir" rev-parse FETCH_HEAD)"
	if [ "$mode" = fetch ] && [ "$got" != "$pin" ]; then
		echo "FAIL  $name: remote returned ${got:0:12}, lock pins ${pin:0:12}"
		failed=1
		continue
	fi
	git_safe -C "$dir" checkout --quiet --force --detach FETCH_HEAD
	git_safe -C "$dir" clean --quiet -fdx

	if [ "$mode" = update ] && [ "$got" != "$pin" ]; then
		tmp="$(mktemp "$lock.XXXXXX")"
		jq --tab --arg n "$name" --arg c "$got" \
			'(.sources[] | select(.name == $n) | .commit) = $c' "$lock" >"$tmp"
		mv "$tmp" "$lock"
		echo "pin   $name ${pin:0:12} -> ${got:0:12}"
	else
		echo "ok    $name ${got:0:12}"
	fi
done

exit "$failed"
