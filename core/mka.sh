#!/bin/bash
# mka [target ...] [NAME=value ...], after lunch. Targets (default mapple: all of them, in this order):
#   headers kernel shim loader adt payload installer bootimage userland cellular manager audio gpu rootdmg rootimage rootsparse
#   zip
# NAME=value:
#   ROOT_IPSW=path     your own copy of the iPadOS IPSW the root comes from (else fetched into out/dl/)
#   ANDROID_BOOT=path  a backup of your phone's boot partition: bootimage chains the loader in front of it
#   KERNEL=path        a kernel already built (skips the kernel build)
#   CELLULAR=1         the modem's user space and the Phone and Messages apps in the root (off until the modem registers)
#   CAPD=0             mapple-captured for the torch, without the camera. The default, CAPD=1, is the camera in
#                      cameracaptured (boot with mp_capd=1): no mapple-captured, cameracaptured keeps its capture
#                      services and the torch goes through our camera
#   TOUCH_FW=path      the phone's FW_NF_ILI7807S_*.bin into the payload (item ilifw); the zip's products otherwise
#                      read it from the tail area, where the zip puts it; the development layout takes fw-touch/'s
#   XCODE15_DEVELOPER_DIR=path  Xcode 15.4's Developer directory, if Spotlight can't find it
#   XCODE16_DEVELOPER_DIR=path  Xcode 16.2's, which builds the kernel
#   KDKROOT=path       the kernel development kit (default /Library/Developer/KDKs/KDK_15.3_24D60.kdk)
# Steps that need sudo print the command and stop; run it, then mka again.
set -euo pipefail
: "${MAPPLE_TOP:?. build/envsetup.sh first}" "${TARGET_DEVICE:?lunch first}"
targets=
for a in "$@"; do
	case $a in
	*=*) export "$a" ;;
	*) targets="$targets $a" ;;
	esac
done
[ -n "$targets" ] || targets=mapple

TOP=$MAPPLE_TOP
BM=$TOP/build/mapple
DEV=$TARGET_DEVICE_DIR
OBJ=$OUT/obj
COMMON_CONF=$TOP/vendor/mapple/config/common.conf
INSTALL=${TARGET_INSTALL:-dev}
# What a device's products differ in (loader flags, boot-args: the loader, payload, boot image, zip) goes in $P:
# $OUT for the development layout, $OUT/single or $OUT/split for the others; the rest is shared.
P=$OUT
[ "$INSTALL" = dev ] || P=$OUT/$INSTALL
mkdir -p "$OBJ" "$P"

conf() {	# conf KEY FILE: the value of KEY (tab-indented in device.conf, at the start of a line in common.conf)
	sed -n "s/^	\{0,1\}$1	//p" "$2" | head -1
}
# merge LINE PAIRS: LINE's key=value words with PAIRS' values, PAIRS' new keys added
merge() {
	local out=" $1 " kv
	for kv in $2; do
		case $out in
		*" ${kv%%=*}="*) out=$(echo "$out" | sed "s| ${kv%%=*}=[^ ]*| $kv|") ;;
		*) out="$out$kv " ;;
		esac
	done
	echo $out
}
# a user build's loader and shim boot quietly ("Booting Open Mapple", then the logo); userdebug's print as before
release_flags() { [ "$TARGET_BUILD_VARIANT" != user ] || echo -DMAPPLE_RELEASE=1; }
need() { [ -f "$1" ] || { echo "mka: no $1 ($2)" >&2; exit 1; }; }
say() { echo "== $*"; }

# fetch NAME: the source tarball common.conf pins as NAME_url, NAME_size and NAME_sha256, in out/dl; prints its path
fetch() {
	local url f
	url=$(conf "$1_url" "$COMMON_CONF")
	f=$TOP/out/dl/$1-$(basename "$url")
	if [ ! -f "$f" ]; then
		mkdir -p "$(dirname "$f")"
		curl -fsSL -o "$f.part" "$url" && mv "$f.part" "$f"
	fi
	[ "$(stat -f %z "$f")" = "$(conf "$1_size" "$COMMON_CONF")" ] &&
		[ "$(shasum -a 256 "$f" | cut -d' ' -f1)" = "$(conf "$1_sha256" "$COMMON_CONF")" ] ||
		{ echo "mka: $f does not match its pin" >&2; exit 1; }
	echo "$f"
}

SOC=$(conf soc "$DEV/device.conf")
# Xcode 16.2 builds the kernel (its iig); Xcode 15.4 builds the phone's programs (its iOS 17.5 SDK) unless the line
# pins another (phone_xcode below); the loader, the shim and Mesa's host tools use the usual Xcode. xcode-select is
# left alone.
[ -n "${XCODE15_DEVELOPER_DIR:-}" ] || XCODE15_DEVELOPER_DIR=$(mdfind 'kMDItemCFBundleIdentifier == "com.apple.dt.Xcode" && kMDItemVersion == "15.4"' | head -1)/Contents/Developer
X15=$XCODE15_DEVELOPER_DIR
[ "$(DEVELOPER_DIR=$X15 xcrun --find iig 2>/dev/null)" = "$X15/Toolchains/XcodeDefault.xctoolchain/usr/bin/iig" ] ||
	{ echo "mka: needs Xcode 15.4 (beside your usual Xcode is fine): XCODE15_DEVELOPER_DIR=/path/to/Xcode-15.4.app/Contents/Developer" >&2; exit 1; }
[ -n "${XCODE16_DEVELOPER_DIR:-}" ] || XCODE16_DEVELOPER_DIR=$(mdfind 'kMDItemCFBundleIdentifier == "com.apple.dt.Xcode" && kMDItemVersion == "16.2"' | head -1)/Contents/Developer
X16=$XCODE16_DEVELOPER_DIR
[ "$(DEVELOPER_DIR=$X16 xcrun --find iig 2>/dev/null)" = "$X16/Toolchains/XcodeDefault.xctoolchain/usr/bin/iig" ] ||
	{ echo "mka: needs Xcode 16.2 (beside your usual Xcode is fine): XCODE16_DEVELOPER_DIR=/path/to/Xcode-16.2.app/Contents/Developer" >&2; exit 1; }
# A line whose common.conf pins phone_xcode (VERSION BUILD) builds the phone's programs with that Xcode instead of 15.4
px=$(conf phone_xcode "$COMMON_CONF")
if [ -n "$px" ]; then
	[ -n "${PHONE_XCODE_DEVELOPER_DIR:-}" ] || PHONE_XCODE_DEVELOPER_DIR=$(mdfind "kMDItemCFBundleIdentifier == \"com.apple.dt.Xcode\" && kMDItemVersion == \"${px% *}\"" | head -1)/Contents/Developer
	X15=$PHONE_XCODE_DEVELOPER_DIR
	[ "$(DEVELOPER_DIR=$X15 xcodebuild -version 2>/dev/null | tr '\n' ' ')" = "Xcode ${px% *} Build version ${px#* } " ] ||
		{ echo "mka: needs Xcode $px for the phone's programs (common.conf phone_xcode): PHONE_XCODE_DEVELOPER_DIR=/path/to/Xcode.app/Contents/Developer" >&2; exit 1; }
fi

# The iPhone XS's device tree, range-fetched from its IPSW (never kept in a repository), and the loader's font.
step_headers() {
	local H=$OBJ/headers m f
	m=$(conf dt_member "$COMMON_CONF")
	f=$TOP/out/dl/dt/$m
	if [ ! -f "$f" ]; then
		echo "Fetching the iPhone XS's device tree from Apple's servers; running mka is your consent to that download."
		python3 "$BM/tools/remotezip.py" "$(conf dt_ipsw_url "$COMMON_CONF")" "$m" "$TOP/out/dl/dt" >/dev/null
	fi
	[ "$(shasum -a 256 "$f" | cut -d' ' -f1)" = "$(conf dt_sha256 "$COMMON_CONF")" ] ||
		{ echo "mka: $f does not match its pin" >&2; exit 1; }
	mkdir -p "$H"
	python3 "$BM/tools/extract-dt.py" "$f" "$H/product.adt" >/dev/null
	python3 "$BM/tools/mkfont8x16.py" "$BM/fonts/terminus/ter-u16b.bdf" > "$H/font8x16.h"
}

# xnu-11215.81.4 by darwin-xnu-build at its pinned commit, KDK 15.3: kernel/mapple with kernel/mediatek/common and then
# the SoC's tree laid over it, each overlay's *.board files appended to the files they are named after. Built again
# only when the sources change.
step_kernel() {
	local K=$OBJ/kernel D kc stamp k
	mkdir -p "$K"
	if [ -n "${KERNEL:-}" ]; then
		need "$KERNEL" "KERNEL="
		cp "$KERNEL" "$OUT/kernel"
		rm -f "$K/stamp"
		return
	fi
	kc=DEVELOPMENT; [ "$TARGET_BUILD_VARIANT" = user ] && kc=RELEASE
	stamp=$( { echo "$kc builder=openmapple prefix=/openmapple"; for t in mapple mediatek/common "mediatek/$SOC"; do (cd "$TOP/kernel/$t" &&
		git ls-files -z -c | xargs -0 shasum); done; } | shasum | cut -d' ' -f1)
	[ -f "$OUT/kernel" ] && [ "$(cat "$K/stamp" 2>/dev/null)" = "$stamp" ] && { say "kernel: sources unchanged"; return; }
	(
	export DEVELOPER_DIR=$X16
	export KDKROOT=${KDKROOT:-/Library/Developer/KDKs/KDK_15.3_24D60.kdk}
	[ -d "$KDKROOT" ] || { echo "mka: no $KDKROOT (KDK 15.3, build 24D60, from developer.apple.com)" >&2; exit 1; }
	D=$K/dxb
	if [ ! -d "$D" ]; then
		git init -q "$D"
		git -C "$D" fetch -q --depth 1 https://github.com/blacktop/darwin-xnu-build 663906528d1cd5ea8fde7de6f16de73db9511549
		git -C "$D" checkout -q FETCH_HEAD
		# the arm64 (non-PAC) kernel needs libfirehose for arm64 too
		sed -i '' 's/ARCHS="x86_64 arm64e" VALID_ARCHS="x86_64 arm64e"/ARCHS="x86_64 arm64e arm64" VALID_ARCHS="x86_64 arm64e arm64"/' "$D/build.sh"
		grep -q 'VALID_ARCHS="x86_64 arm64e arm64"' "$D/build.sh"
	fi
	# gum is only asked when no macOS version is given, xcodes only to install an Xcode: neither happens here
	mkdir -p "$K/bin"
	for t in gum xcodes; do printf '#!/bin/sh\nexit 0\n' > "$K/bin/$t"; chmod +x "$K/bin/$t"; done
	export PATH="$K/bin:$PATH"
	rm -rf "$D/xnu"; mkdir -p "$D/xnu"
	(cd "$TOP/kernel/mapple" && git ls-files -z -c | rsync -a -0 --files-from=- ./ "$D/xnu/")
	for o in mediatek/common "mediatek/$SOC"; do
		(cd "$TOP/kernel/$o" && git ls-files -z -c | rsync -a -0 --files-from=- ./ "$D/xnu/")
		# board fragments: appended to the file they are named after
		(cd "$TOP/kernel/$o" && git ls-files '*.board') | while read -r f; do
			cat "$D/xnu/$f" >> "$D/xnu/${f%.board}"; rm "$D/xnu/$f"
		done
	done
	# Nothing of this Mac in the kernel: a neutral builder in the version string iOS shows (newvers.pl asks whoami),
	# and the build directory mapped away from the __FILE__ strings of asserts and panics. Objects built with other
	# flags are thrown away first.
	sed -i '' 's/^my \$BUILDER=`whoami`;/my $BUILDER="openmapple";/' "$D/xnu/config/newvers.pl"
	grep -q '^my \$BUILDER="openmapple";' "$D/xnu/config/newvers.pl"
	export RC_NONARCH_CFLAGS="-ffile-prefix-map=$D=/openmapple"
	[ "$(cat "$K/flags" 2>/dev/null)" = "$RC_NONARCH_CFLAGS" ] || { rm -rf "$D/build"; echo "$RC_NONARCH_CFLAGS" > "$K/flags"; }
	# the SDK's target macros beside the staged libpthread and HFS (kernel builds use -nostdinc)
	for d in bsd/pthread/libpthread_staged bsd/hfs_staged; do
		cp "$(xcrun --sdk macosx --show-sdk-path)/usr/include/TargetConditionals.h" "$D/xnu/$d/"
	done
	kl=$(echo "$kc" | tr A-Z a-z)
	rm -f "$D"/build/xnu.obj/kernel.$kl.*     # build.sh skips the kernel when one is there
	say "kernel ($kc), log in $K/build.log"
	(cd "$D" && MACOS_VERSION=15.3 KERNEL_CONFIG=$kc MACHINE_CONFIG=$(echo "$SOC" | tr a-z A-Z) ARCH_CONFIG=ARM64 \
		bash build.sh > "$K/build.log" 2>&1) || { grep -E 'error:' "$K/build.log" | head; exit 1; }
	k=$(ls "$D"/build/xnu.obj/kernel.$kl.* 2>/dev/null | grep -v -E '\.(dSYM|unstripped)$' | head -1)
	[ -n "$k" ] || { echo "mka: no kernel built: see $K/build.log" >&2; exit 1; }
	cp "$k" "$OUT/kernel"
	)
	echo "$stamp" > "$K/stamp"
}

# The shim, built from a copy (nothing is written into mapple/loader), its objects checked for absolute addresses.
step_shim() {
	local S=$OBJ/shim
	rm -rf "$S"; mkdir -p "$S"
	(cd "$TOP/mapple/loader/shim" && git ls-files -z -c -o --exclude-standard | rsync -a -0 --files-from=- ./ "$S/")
	# shellcheck disable=SC2046
	(cd "$S" && CHECK_ABS=$BM/tools/check-abs.py ./build-"$TARGET_DEVICE".sh $(release_flags) >/dev/null)
	cp "$S/out/$TARGET_DEVICE/Image" "$OUT/shim.Image"
}

step_loader() {
	local L=$OBJ/loader touch=none
	rm -rf "$L"; mkdir -p "$L/mtk/loader" "$L/shim"
	(cd "$TOP/mapple/loader/mtk/loader" && git ls-files -z -c -o --exclude-standard | rsync -a -0 --files-from=- ./ "$L/mtk/loader/")
	# the boot menu reads the boot-args record; boot_args and the line's arguments are laid out as the shim does
	cp "$TOP/mapple/loader/shim/bootrec.h" "$TOP/mapple/loader/shim/bootargs.h" "$TOP/mapple/loader/shim/cmdarg.h" "$L/shim/"
	cp "$OBJ/headers/font8x16.h" "$L/mtk/loader/"
	[ ! -f "$DEV/fw-touch/hdl_firmware.img" ] || touch=$DEV/fw-touch/hdl_firmware.img
	printf 'CONFIG_SOC="%s"\n' "$SOC" > "$L/.config"
	# shellcheck disable=SC2046
	(cd "$L/mtk/loader" && TOUCH_IMG=$touch LLD=${LLD:-ld.lld} ./build.sh $(conf loader "$DEV/device.conf") $(conf "${INSTALL}_loader" "$DEV/device.conf") $(release_flags) >/dev/null)
	cp "$L/mtk/loader/mtkloader.bin" "$P/"
}

step_adt() {
	local resize=
	# device.conf's resize 1: the display resize on by default (the kernel reads /chosen; mp_fb_rsz overrides it)
	[ "$(conf resize "$DEV/device.conf")" != 1 ] || resize=--resize
	# shellcheck disable=SC2046
	PRODUCT_ADT=$OBJ/headers/product.adt python3 "$BM/tools/mkadt.py" "$OUT/$TARGET_DEVICE.adt" $(conf adt "$DEV/device.conf") $resize
}

step_payload() {
	local cmdline size max kver c fw=${TOUCH_FW:-} ili=
	cmdline=$(merge "$(conf cmdline "$COMMON_CONF") $(conf cmdline "$DEV/device.conf")" "$(conf "${INSTALL}_cmdline" "$DEV/device.conf")")
	python3 "$BM/tools/mkpayload.py" "$OUT/kernel" "$OUT/$TARGET_DEVICE.adt" "$P/xnu.bin" --cmdline "$cmdline" >/dev/null
	echo "$cmdline" > "$P/cmdline"
	size=$(stat -f %z "$P/xnu.bin") max=$(conf payload_max "$DEV/device.conf")
	[ "$size" -lt $((max)) ] || { echo "mka: xnu.bin: $size bytes, over $max" >&2; exit 1; }
	c=$TOP/kernel/mediatek/common
	kver=mapple-$SOC-g$(git -C "$c" rev-parse --short=8 HEAD)
	[ -z "$(git -C "$c" status --porcelain --untracked-files=no)" ] || kver=$kver-dirty
	# the touch firmware (your phone's): TOUCH_FW=, or fw-touch/ for the development layout, which has no tail area;
	# packed before xnu, as the loader unpacks the shim's ramdisk over what follows it
	if [ -z "$fw" ] && [ "$INSTALL" = dev ]; then
		case " $(conf loader "$DEV/device.conf") " in *" -DXNU_TOUCH_ILI=1 "*)
			fw=$(ls "$DEV"/fw-touch/FW_NF_ILI7807S_*.bin 2>/dev/null | head -1)
			[ -n "$fw" ] || { echo "mka: no touch firmware: MAPPLE_SERIAL=<adb serial> $DEV/pull-firmware.sh (phone in Android, rooted)" >&2; exit 1; } ;;
		esac
	fi
	rm -f "$P/ilifw.bin"
	if [ -n "$fw" ]; then
		python3 "$TOP/mapple/loader/mtk/tools/mkilifw.py" "$fw" "$P/ilifw.bin" >/dev/null
		ili=ilifw=$P/ilifw.bin
	fi
	python3 "$BM/tools/mkxnup.py" -o "$P/xnup.bin" --kernel-version "$kver" \
		shim="$OUT/shim.Image" ${ili:+"$ili"} xnu="$P/xnu.bin" >/dev/null
}

# mapple-install (installer/), static for the phone's recovery and for this Mac (bootimage, dry runs), with zig from
# the pinned zlib.
step_installer() {
	local I=$OBJ/installer z
	rm -rf "$I"; mkdir -p "$I/src"
	tar -xzf "$(fetch zlib)" -C "$I/src"
	z=$(echo "$I"/src/zlib-*)
	set -- "$z/adler32.c" "$z/crc32.c" "$z/deflate.c" "$z/inflate.c" "$z/inffast.c" "$z/inftrees.c" "$z/trees.c" \
		"$z/zutil.c" "$BM/installer/mapple-install.c"
	# splitboot's verbs (split-*), when its repository is in the tree
	[ ! -d "$TOP/mapple/splitboot/installer" ] || set -- "$@" -DMAPPLE_SPLIT -I"$BM/installer" "$TOP"/mapple/splitboot/installer/*.c
	command -v zig >/dev/null || { echo "mka: needs zig (brew install zig)" >&2; exit 1; }
	# the phone's copy ships in the zip: stripped, and no path of this Mac in it
	zig cc -target aarch64-linux-musl -static -O2 -s -ffile-prefix-map="$TOP"=/openmapple -I"$z" "$@" -o "$OUT/mapple-install"
	zig cc -O2 -I"$z" "$@" -o "$I/mapple-install"
}

step_bootimage() {
	if [ -z "${ANDROID_BOOT:-}" ]; then
		say "bootimage skipped: ANDROID_BOOT=<a backup of your phone's boot partition> makes $P/boot.img"
		return
	fi
	need "$ANDROID_BOOT" "ANDROID_BOOT="
	"$OBJ/installer/mapple-install" chain "$ANDROID_BOOT" "$P/mtkloader.bin" "$P/xnup.bin" --out "$P/boot.img" >/dev/null
}

# What the root gets on top of the IPSW's files and root-tweaks.py, staged in $OUT/root (installed by rootimage):
# mappled and its tools in a userdebug build only (mapple/userland's README), the audio server's plug-in when
# device.conf has audio 1, the Metal driver.
step_userland() {
	local R=$OUT/root
	rm -rf "$R/usr/libexec/mappled" "$R/usr/libexec/mapple-captured" "$R/usr/libexec/mapple-nanoregistry" \
		"$R/usr/libexec/logcap" "$R/private/var/root/mapple-dev"
	DEVELOPER_DIR=$X15 bash "$TOP/mapple/userland/tools/mappled/build.sh" "$OBJ/userland/mappled" >/dev/null
	mkdir -p "$R/usr/libexec"
	[ "${CAPD:-1}" = 1 ] || install -m 755 "$OBJ/userland/mapple-captured" "$R/usr/libexec/"	# the torch and camera, both variants
	install -m 755 "$OBJ/userland/mapple-nanoregistry" "$R/usr/libexec/"	# the empty paired-watch registry, both
	install -m 755 "$OBJ/userland/logcap" "$R/usr/libexec/"	# the log store kept small, both
	# OpenH264 (pinned in common.conf) for the camera's H.264 encoder, built once
	if [ ! -f "$OBJ/openh264/lib/libopenh264.a" ] || [ "$(cat "$OBJ/openh264/xcode" 2>/dev/null)" != "$X15" ]; then
		rm -rf "$OBJ/openh264"; mkdir -p "$OBJ/openh264"
		tar -xzf "$(fetch openh264)" -C "$OBJ/openh264"
		mv "$OBJ"/openh264/openh264-* "$OBJ/openh264/lib"
		(cd "$OBJ/openh264/lib" && DEVELOPER_DIR=$X15 make -j8 OS=ios ARCH=arm64 SDK_MIN=16.0 \
			SDKROOT="$(DEVELOPER_DIR=$X15 xcrun --sdk iphoneos --show-sdk-path)" libopenh264.a >/dev/null)
		echo "$X15" > "$OBJ/openh264/xcode"
	fi
	# Kvazaar (common.conf's commit) for videoencoder.dylib's HEVC tiles, built once
	local kv=$OBJ/kvazaar kd=$TOP/out/dl/kvazaar kc
	kc=$(conf kvazaar_commit "$COMMON_CONF")
	if [ ! -f "$kv/build/libkvazaar.a" ] || [ "$(cat "$kv/built" 2>/dev/null)" != "$kc $X15" ]; then
		[ -d "$kd" ] || git init -q --bare "$kd"
		git -C "$kd" cat-file -e "$kc^{commit}" 2>/dev/null ||
			git -C "$kd" fetch -q --depth 1 "$(conf kvazaar_url "$COMMON_CONF")" "$kc"
		rm -rf "$kv"; mkdir -p "$kv/src"
		git -C "$kd" archive "$kc" | tar -x -C "$kv/src"
		DEVELOPER_DIR=$X15 cmake -S "$kv/src" -B "$kv/build" -DCMAKE_SYSTEM_NAME=iOS -DCMAKE_SYSTEM_PROCESSOR=arm64 \
			-DCMAKE_OSX_SYSROOT=iphoneos -DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=16.0 \
			-DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTS=OFF -DBUILD_KVAZAAR_BINARY=OFF > "$kv/build.log" 2>&1 &&
			DEVELOPER_DIR=$X15 cmake --build "$kv/build" -j8 >> "$kv/build.log" 2>&1 ||
			{ echo "mka: Kvazaar did not build: $kv/build.log" >&2; exit 1; }
		echo "$kc $X15" > "$kv/built"
	fi
	DEVELOPER_DIR=$X15 KVZ_SRC=$kv/src KVZ_LIB=$kv/build/libkvazaar.a \
		bash "$TOP/mapple/userland/camera/build.sh" "$OBJ/camera" "$OBJ/openh264/lib" >/dev/null
	mkdir -p "$R/usr/lib/mapple"
	install -m 755 "$OBJ/camera/capture.dylib" "$R/usr/lib/mapple/"	# the camera in cameracaptured, with mp_capd=1
	install -m 755 "$OBJ/camera/videoencoder.dylib" "$R/usr/lib/mapple/"	# the H.264 encoder in videocodecd, with mp_vcd=1
	DEVELOPER_DIR=$X15 bash "$TOP/mapple/userland/bluetool/build.sh" "$R/usr/lib/mapple" >/dev/null	# BlueTool's, mp_bluetool=1
	DEVELOPER_DIR=$X15 bash "$TOP/mapple/userland/tools/power-smc/build.sh" "$R/usr/lib/mapple" >/dev/null	# PowerLog's, mp_plsmc=1
	# PosterBoard's gallery cells as still images, through the tweak loader (mp_inject=1)
	rm -rf "$R/private/var/jb/usr/lib/TweakInject"
	DEVELOPER_DIR=$X15 bash "$TOP/mapple/userland/staticgallery/build.sh" "$R/private/var/jb/usr/lib/TweakInject" >/dev/null
	[ "$TARGET_BUILD_VARIANT" = userdebug ] || return 0
	mkdir -p "$R/private/var/root/mapple-dev"
	cp "$OBJ/userland/mappled" "$R/usr/libexec/"
	for f in vln bootrec mstat mapple-usbd; do cp "$OBJ/userland/$f" "$R/private/var/root/mapple-dev/"; done
}

# CELLULAR=1: the modem's user space in the root (mdinit, the radio plug-in, telephonyd, callprovider, the commcenter
# stand-in, and their launchd jobs staged in LaunchDaemons for root-tweaks.py to add), from hardware/mediatek/telephony
# and mapple/telephony (the manifest's cellular group), with imcbd (the modem's IMS control channel) and the env
# device.conf gives telephonyd's and commcenter's jobs. Apple's Phone and Messages apps are the apps; an older build's
# Phone.app and SMS.app are removed. Off by
# default: until the modem registers, the root has none of it. The modem itself starts only with the kernel's
# mp_md_steps.
step_cellular() {
	local R=$OUT/root C=$OBJ/cellular H=$TOP/hardware/mediatek/telephony T=$TOP/mapple/telephony a x
	rm -rf "$R/usr/libexec/mdinit" "$R/usr/libexec/imcbd" "$R/usr/libexec/telephonyd" "$R/usr/libexec/callprovider" \
		"$R/usr/libexec/commcenter" \
		"$R/usr/lib/telephony" \
		"$R/Applications/Phone.app" "$R/Applications/SMS.app" \
		"$R"/System/Library/LaunchDaemons/org.openmapple.{mdinit,imcbd,telephonyd,callprovider,commcenter}.plist
	[ "${CELLULAR:-0}" = 1 ] || return 0
	[ -d "$H" ] && [ -d "$T" ] || { echo "mka: CELLULAR=1 needs hardware/mediatek/telephony and mapple/telephony (repo init ... -g default,cellular)" >&2; exit 1; }
	rm -rf "$C"; mkdir -p "$C"
	DEVELOPER_DIR=$X15 bash "$H/build.sh" "$C" >/dev/null
	DEVELOPER_DIR=$X15 bash "$T/build.sh" "$C" >/dev/null
	DEVELOPER_DIR=$X15 bash "$T/callprovider/build.sh" "$C" >/dev/null
	mkdir -p "$R/usr/libexec" "$R/usr/lib/telephony" "$R/System/Library/LaunchDaemons"
	DEVELOPER_DIR=$X15 bash "$T/commcenter/build.sh" "$C" >/dev/null
	install -m 755 "$C/mdinit" "$C/imcbd" "$C/telephonyd" "$C/callprovider" "$C/commcenter" "$R/usr/libexec/"
	install -m 644 "$C/libril-mediatek.dylib" "$H/carriers/carriers.txt" "$R/usr/lib/telephony/"
	install -m 644 "$H/carriers/LICENSE.txt" "$R/usr/lib/telephony/carriers-LICENSE.txt"
	install -m 644 "$H/mdinit/org.openmapple.mdinit.plist" "$H/imcb/org.openmapple.imcbd.plist" \
		"$T/telephonyd/org.openmapple.telephonyd.plist" "$T/callprovider/org.openmapple.callprovider.plist" \
		"$T/commcenter/org.openmapple.commcenter.plist" "$R/System/Library/LaunchDaemons/"
	for x in telephonyd commcenter; do	# device.conf's <job>_env KEY=VALUE.. into the job's environment
		a=$(conf "${x}_env" "$DEV/device.conf")
		[ -z "$a" ] || python3 - "$R/System/Library/LaunchDaemons/org.openmapple.$x.plist" $a <<'PY'
import plistlib, sys
job = plistlib.load(open(sys.argv[1], 'rb'))
job.setdefault('EnvironmentVariables', {}).update(w.split('=', 1) for w in sys.argv[2:])
# CommCenter's C-level service (SMS among others) is claimed only with the listener COMMCENTER_LEGACY starts:
# claimed without it, callers wait forever; listened on without it, launchd never hands the port over
if job['EnvironmentVariables'].get('COMMCENTER_LEGACY') == '1':
    job.setdefault('MachServices', {})['com.apple.commcenter.xpc'] = True
plistlib.dump(job, open(sys.argv[1], 'wb'))
PY
	done
	say "cellular: mdinit, imcbd, libril and its carrier list, telephonyd, callprovider, commcenter and their jobs"
}

# The Mapple app (mapple/manager) in /Applications, both variants; rootimage copies it as root, so its helper is
# set-user-ID root there. Its tweak loader in /usr/lib/mapple, which the kernel uses only with mp_inject=1.
step_manager() {
	local R=$OUT/root
	rm -rf "$R/Applications/Mapple.app" "$R/usr/lib/mapple/tweakloader.dylib" "$R/usr/lib/mapple/fpdvolume.dylib"
	if [ ! -d "$TOP/mapple/manager" ]; then	# mapple_manager is private: the released app, pinned in common.conf
		[ -n "$(conf mapple_app_url "$COMMON_CONF")" ] || { echo "mka: no mapple/manager and no mapple_app pin" >&2; exit 1; }
		tar -C "$R" -xf "$(fetch mapple_app)" ./Applications/Mapple.app ./usr/lib/mapple
		chmod 4755 "$R/Applications/Mapple.app/mapplehelper"
		say "manager: Mapple.app from the release ($(basename "$(dirname "$(conf mapple_app_url "$COMMON_CONF")")"), mapple_manager is private)"
		return
	fi
	DEVELOPER_DIR=$X15 bash "$TOP/mapple/manager/build.sh" "$OBJ/manager" >/dev/null
	mkdir -p "$R/Applications"
	cp -R "$OBJ/manager/Mapple.app" "$R/Applications/"
	chmod 4755 "$R/Applications/Mapple.app/mapplehelper"
	mkdir -p "$R/usr/lib/mapple"
	cp "$OBJ/manager/tweakloader.dylib" "$R/usr/lib/mapple/"
	cp "$OBJ/manager/fpdvolume.dylib" "$R/usr/lib/mapple/"	# fileproviderd's volume fix, the one library injected
	chmod 755 "$R/usr/lib/mapple/fpdvolume.dylib"
}

step_audio() {
	local H=$OUT/root/System/Library/Audio/Plug-Ins/HAL
	rm -rf "$H/MappleAudio.driver"
	[ "$(conf audio "$DEV/device.conf")" = 1 ] || return 0
	DEVELOPER_DIR=$X15 bash "$TOP/mapple/userland/audio/build.sh" "$OBJ/audio" >/dev/null
	mkdir -p "$H"
	cp -R "$OBJ/audio/MappleAudio.driver" "$H/"
}

# Mesa from its release tarball (pinned), mapple_gpu_mali's patches on it, then its own build scripts in a copy
# of the repository (they build in place); the source is unpacked again, and everything rebuilt, when the patches or
# the Xcode change.
step_gpu() {
	local G=$OBJ/gpu tar p stamp
	tar=$(fetch mesa)
	mkdir -p "$G"
	(cd "$TOP/mapple/gpu/mali" && git ls-files -z -c -o --exclude-standard | rsync -a -0 --files-from=- ./ "$G/")
	stamp=$( { echo "$(conf mesa_sha256 "$COMMON_CONF") $X15"; cat "$G"/mesa/patches/*.patch; } | shasum | cut -d' ' -f1)
	if [ "$(cat "$G/mesa/src.stamp" 2>/dev/null)" != "$stamp" ]; then
		rm -rf "$G/mesa/src" "$G/mesa/build-macos" "$G/mesa/build-ios" "$G/ios/out"	# the driver's objects too: they go by mtime
		mkdir -p "$G/mesa/src"
		tar -xJf "$tar" -C "$G/mesa/src" --strip-components 1
		for p in "$G"/mesa/patches/*.patch; do git -C "$G/mesa/src" apply "$p"; done
		echo "$stamp" > "$G/mesa/src.stamp"
	fi
	say "gpu: Mesa for the Mac (its compilers), then for iOS, then the driver; log in $G/build.log"
	(cd "$G" && bash mesa/build.sh fn build_libdrm_xnu configure_macos build_macos package_macos &&
		DEVELOPER_DIR=$X15 bash ios/build.sh mesa && DEVELOPER_DIR=$X15 bash ios/build.sh driver) > "$G/build.log" 2>&1 || { tail -20 "$G/build.log"; exit 1; }
	rm -rf "$OUT/root/System/Library/Extensions/MappleMTLDriver.bundle"
	mkdir -p "$OUT/root/System/Library/Extensions"
	cp -R "$G/ios/out/MappleMTLDriver.bundle" "$OUT/root/System/Library/Extensions/"
	# its debug map names this Mac's object files: stripped of debug symbols, then signed again as ios/build.sh signs it
	xcrun strip -S "$OUT/root/System/Library/Extensions/MappleMTLDriver.bundle/MappleMTLDriver" 2>/dev/null
	codesign -s - -f "$OUT/root/System/Library/Extensions/MappleMTLDriver.bundle" 2>/dev/null
}

# The iPhone keyboard layouts, which an iPadOS root lacks: TextInputUI's KBLayouts_iPhone.dat from the iPhone XS
# IPSW's OS image (that one member fetched by range, decrypted, the file kept in out/dl and both images deleted at
# once), staged for the root.
kblayouts() {
	local d=$TOP/out/dl/kblayouts f=KBLayouts_iPhone.dat m t key= ok=1
	local sum; sum=$(conf kblayouts_sha256 "$COMMON_CONF")
	if [ "$(shasum -a 256 "$d/$f" 2>/dev/null | cut -d' ' -f1)" != "$sum" ]; then
		m=$(conf kblayouts_os_member "$COMMON_CONF")
		command -v ipsw >/dev/null || { echo "mka: needs blacktop's ipsw to decrypt $m: brew install blacktop/tap/ipsw" >&2; exit 1; }
		echo "Fetching the iPhone XS's OS image (6.7 GB, for its keyboard layouts) from Apple's servers; running mka is" \
			"your consent to that download."
		rm -rf "$d"; mkdir -p "$d"
		python3 "$BM/tools/remotezip.py" "$(conf dt_ipsw_url "$COMMON_CONF")" "$m" "$d" >/dev/null
		rm -rf "$d/Firmware"	# the member's .mtree, .root_hash and .trustcache match the name too
		say "decrypting $m (ipsw fetches the key from Apple)"
		ipsw fw aea "$d/$m" -o "$d"
		rm -f "$d/$m"
		[ "$(dd if="$d/${m%.aea}" bs=1 skip=32 count=4 2>/dev/null)" != NXSB ] || key="-imagekey diskimage-class=CRawDiskImage"
		t=$(mktemp -d)
		hdiutil attach -readonly -nobrowse -noverify -mountpoint "$t" $key "$d/${m%.aea}" >/dev/null
		cp "$t/System/Library/PrivateFrameworks/TextInputUI.framework/$f" "$d/$f" || ok=
		hdiutil detach -quiet "$t"
		rm -f "$d/${m%.aea}"
		rmdir "$t"
		[ -n "$ok" ] && [ "$(shasum -a 256 "$d/$f" | cut -d' ' -f1)" = "$sum" ] ||
			{ echo "mka: $d/$f missing or not its pin" >&2; exit 1; }
	fi
	install -d "$OUT/root/System/Library/PrivateFrameworks/TextInputUI.framework"
	install -m 644 "$d/$f" "$OUT/root/System/Library/PrivateFrameworks/TextInputUI.framework/"
}

# The iPadOS root's OS and cryptex images from the root IPSW (common.conf's root_ipsw_*). iPadOS 18 keeps the OS and
# SystemOS images AEA-encrypted: blacktop's ipsw decrypts them (the key comes from Apple).
step_rootdmg() {
	local R=$OBJ/rootdmg ipsw f todo= names
	kblayouts
	ipsw=${ROOT_IPSW:-$(fetch root_ipsw)}
	need "$ipsw" "ROOT_IPSW="
	mkdir -p "$R"
	names=$(python3 - "$ipsw" <<'EOF'
import plistlib, sys, zipfile
m = plistlib.loads(zipfile.ZipFile(sys.argv[1]).read('BuildManifest.plist'))
ident = m['BuildIdentities'][0]['Manifest']
print(ident['OS']['Info']['Path'], ident['Cryptex1,SystemOS']['Info']['Path'], ident['Cryptex1,AppOS']['Info']['Path'])
EOF
	)
	echo "${names//.aea/}" > "$R/images"	# OS, SystemOS, AppOS
	for f in $names; do
		[ -f "$R/${f%.aea}" ] || todo="$todo $f"
	done
	[ -n "$todo" ] || return 0
	for f in $todo; do
		[ -f "$R/$f" ] || unzip -q -o "$ipsw" "$f" -d "$R"
		case $f in *.aea)
			command -v ipsw >/dev/null || { echo "mka: needs blacktop's ipsw to decrypt $f: brew install blacktop/tap/ipsw" >&2; exit 1; }
			say "decrypting $f (ipsw fetches the key from Apple)"
			ipsw fw aea "$R/$f" -o "$R"
			rm -f "$R/$f" ;;
		esac
	done
}

# The root image needs sudo (owners kept, the image mounted): printed when system.img is missing or older than
# anything staged, and the build stops there.
step_rootimage() {
	local img=$OUT/system.img o sy a
	read -r o sy a < "$OBJ/rootdmg/images" 2>/dev/null || { echo "mka: no root images: mka rootdmg" >&2; exit 1; }
	if [ ! -f "$img" ] || [ -n "$(find "$OUT/root" -newer "$img" -print -quit)" ]; then
		echo "mka: the root image needs sudo. Run, then mka again:"
		echo "  rm -f $img; sudo OS_DMG=$OBJ/rootdmg/$o SYS_DMG=$OBJ/rootdmg/$sy APP_DMG=$OBJ/rootdmg/$a $BM/tools/mkiosroot-macos.sh ${ROOT_IPSW:-$(fetch root_ipsw)} $img $(conf root_size "$DEV/device.conf") $TARGET_DEVICE $OUT/root"
		exit 2
	fi
}

# The root for fastboot: system.img's allocated blocks as a sparse image, and their ranges for the zip's check.
step_rootsparse() {
	need "$OUT/system.img" "mka rootimage"
	[ "$OUT/root.img" -nt "$OUT/system.img" ] && [ -f "$OUT/root.ranges" ] && return
	python3 "$BM/tools/rootranges.py" "$OUT/system.img" "$OUT/root.img" "$OUT/root.ranges"
}

# The recovery zip (installer/update-binary), for the single and split products: personal, as the payload carries
# your IPSW's device tree. A split product also gets its uninstall zip.
step_zip() {
	local Z=$OBJ/zip f
	[ "$INSTALL" != dev ] || { echo "mka: the development layout has no zip: lunch mapple_${TARGET_DEVICE}_single (or _split)" >&2; exit 1; }
	for f in "$OUT/mapple-install" "$P/mtkloader.bin" "$P/xnup.bin" "$OUT/root.ranges"; do need "$f" "mka mapple"; done
	# root.ranges must describe system.img (the zip checks the phone's root against it)
	python3 -c 'import struct, sys; f = open(sys.argv[1], "rb"); f.seek(1024); h = f.read(512)
sys.exit(open(sys.argv[2]).read().split("\n")[2] != "blocks %d" % struct.unpack(">I", h[44:48]))' "$OUT/system.img" "$OUT/root.ranges" ||
		{ echo "mka: root.ranges is not system.img's: mka rootsparse" >&2; exit 1; }
	rm -rf "$Z"; mkdir -p "$Z/META-INF/com/google/android"
	cp "$BM/installer/update-binary" "$Z/META-INF/com/google/android/"
	echo "#dummy" > "$Z/META-INF/com/google/android/updater-script"
	cp "$OUT/mapple-install" "$P/mtkloader.bin" "$P/xnup.bin" "$OUT/root.ranges" "$Z/"
	set -- mapple-install mtkloader.bin xnup.bin root.ranges
	if [ "$INSTALL" = split ]; then
		grep -q split-carve "$OUT/mapple-install" ||
			{ echo "mka: mapple-install has no split- verbs: mapple/splitboot/installer/ in the tree, then mka installer" >&2; exit 1; }
		conf split_size "$DEV/device.conf" > "$Z/split_size"
		set -- "$@" split_size
	fi
	(cd "$Z" && shasum -a 256 "$@" > SHA256SUMS)
	f=$P/mapple-$(conf root_build "$COMMON_CONF")-$(date +%Y%m%d)-${TARGET_PRODUCT#mapple_}
	rm -f "$P"/mapple-*-"${TARGET_PRODUCT#mapple_}"-*.zip
	(cd "$Z" && zip -q -X -r "$f-PERSONAL.zip" META-INF "$@" SHA256SUMS)
	say "$f-PERSONAL.zip"
	if [ "$INSTALL" = split ]; then
		echo split-uninstall > "$Z/uninstall"
		(cd "$Z" && shasum -a 256 mapple-install uninstall > SHA256SUMS &&
			zip -q -X -r "$f-uninstall.zip" META-INF mapple-install uninstall SHA256SUMS)
		say "$f-uninstall.zip"
	fi
}

for t in $targets; do
	case $t in
	mapple) set -- headers kernel shim loader adt payload installer bootimage userland cellular manager audio gpu rootdmg rootimage rootsparse zip ;;
	headers|kernel|shim|loader|adt|payload|installer|bootimage|userland|cellular|manager|audio|gpu|rootdmg|rootimage|rootsparse|zip) set -- "$t" ;;
	*) echo "mka: no target $t" >&2; exit 1 ;;
	esac
	for s in "$@"; do say "$s"; "step_$s"; done
done
r=${P#"$OUT"}; r=${r#/}${r:+/}
(cd "$OUT" && for f in kernel shim.Image "$TARGET_DEVICE.adt" root.ranges "${r}mtkloader.bin" "${r}xnu.bin" \
	"${r}xnup.bin" "${r}boot.img"; do [ ! -f "$f" ] || shasum -a 256 "$f"; done > "${r}SHA256SUMS"; cat "${r}SHA256SUMS")
