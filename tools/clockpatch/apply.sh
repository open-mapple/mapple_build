#!/bin/sh
# apply.sh check|install|rollback DEV DIR: the clock patch on a phone's root partition, block by block, from Android
# (root, the root partition unmounted) or on a file image on the Mac.
# DIR is made per phone and never committed: DIR/table has a line "devoff sha_orig sha_new" for every 4 KiB block the
# patch changes (device offset from the phone's file extents), DIR/orig/DEVOFF and DIR/new/DEVOFF the blocks.
# check counts original, patched and other blocks and writes nothing. Every block is checked first; one unexpected
# block and nothing is written. install: every block must hold the original. rollback writes the originals back,
# every block must be original or patched. Read back after.
# Fallback: rollback with the DIR kept from the install, then reboot; the subcaches hash as the IPSW's again
# (patch.py check, root-sync verify).
set -eu
mode=$1 dev=$2 dir=$3
bn() { echo "$1" | awk '{ printf "%d\n", $1 / 4096 }'; }	# Android's sh has 32-bit arithmetic; offsets pass 4 GiB
blk() { dd if="$dev" bs=4096 skip="$(bn "$1")" count=1 2>/dev/null | sha256sum | cut -d' ' -f1; }
if [ "$mode" = check ]; then
	o=0 p=0 x=0
	while read -r off so sn; do
		case $(blk "$off") in "$so") o=$((o + 1)) ;; "$sn") p=$((p + 1)) ;; *) x=$((x + 1)) ;; esac
	done < "$dir/table"
	echo "check: $o original, $p patched, $x other"
	exit 0
fi
n=0 todo=0
while read -r off so sn; do
	cur=$(blk "$off")
	case "$mode:$cur" in
	install:"$so") todo=$((todo + 1)) ;;
	rollback:"$sn") todo=$((todo + 1)) ;;
	rollback:"$so") ;;
	*) echo "block $off: unexpected contents, nothing written" >&2; exit 1 ;;
	esac
	n=$((n + 1))
done < "$dir/table"
[ "$mode" = install ] && src=new || src=orig
while read -r off so sn; do
	dd if="$dir/$src/$off" of="$dev" bs=4096 seek="$(bn "$off")" count=1 conv=notrunc 2>/dev/null
done < "$dir/table"
sync
bad=0
while read -r off so sn; do
	[ "$mode" = install ] && want=$sn || want=$so
	[ "$(blk "$off")" = "$want" ] || { echo "block $off: read back differs" >&2; bad=$((bad + 1)); }
done < "$dir/table"
echo "$mode: $n blocks checked, $todo changed, $bad bad"
[ "$bad" = 0 ]
