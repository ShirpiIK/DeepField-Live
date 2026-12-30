#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $# -ne 1 ]]; then
  echo "Usage: bash engine/setup.sh /path/to/authorized-vendor-files" >&2
  exit 2
fi
source_dir="$(cd "$1" && pwd)"
root="$HOME/.local/share/deepfield-engine-test"
mkdir -p "$root/libs"
# The repository contains no vendor binaries, APKs or firmware. Provide authorized
# copies of these specific files in a local folder before running this script.
(cd "$source_dir" && sha256sum -c "$here/vendor-sha256.txt")
sudo apt-get update
sudo apt-get install -y --no-install-recommends qemu-user unzip e2fsprogs gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu python3
for f in libvafx_proc_hal.so libvtinyxml.so liblog.so libcutils.so libbase.so libc++.so; do
  install -m 644 "$source_dir/$f" "$root/libs/$f"
done
unzip -p "$source_dir/com.android.runtime.apex" apex_payload.img > "$root/runtime.img"
for f in libc.so libm.so libdl.so libdl_android.so; do
  debugfs -R "dump /lib64/bionic/$f $root/libs/$f" "$root/runtime.img"
  test -s "$root/libs/$f"
done
debugfs -R "dump /bin/linker64 $root/linker64" "$root/runtime.img"
test -s "$root/linker64"
chmod 755 "$root/linker64"
# Build only the independently written adapter, never the vendor's library.
aarch64-linux-gnu-gcc -O2 -fPIE -fno-stack-protector -nostdlib -c "$here/process_preset.c" -o "$root/process_preset.o"
aarch64-linux-gnu-ld -pie --allow-shlib-undefined --dynamic-linker /system/bin/linker64 \
  -L"$root/libs" -rpath-link "$root/libs" -o "$root/process_preset" \
  "$root/process_preset.o" -lvafx_proc_hal -lc -ldl -lm
rm "$root/process_preset.o" "$root/runtime.img"
echo "Engine setup complete. Next: generate and run the synthetic test."
