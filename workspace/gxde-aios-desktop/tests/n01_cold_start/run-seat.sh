#!/bin/sh
set -eu
root=${N01_ROOT:-/var/tmp/r126-n01}
out=${1:?output directory name required}
order=${2:-old,new,new,old,old,new,new,old,old,new,new,old}
exec bwrap --die-with-parent --new-session --unshare-net --unshare-ipc --unshare-pid --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
  --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run \
  --dir /etc --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/ssl /etc/ssl \
  --ro-bind /var/cache/fontconfig /var/cache/fontconfig \
  --ro-bind /etc/ld.so.cache /etc/ld.so.cache --ro-bind "$root/passwd" /etc/passwd \
  --ro-bind "$root/machine-id" /etc/machine-id --bind "$root" /data \
  --setenv PATH /usr/bin:/bin --setenv HOME /data --setenv LANG C.UTF-8 \
  --setenv N01_PROFILE "${N01_PROFILE:-0}" \
  --chdir /data -- /usr/bin/python3 -B /data/measure.py --out "/data/results/$out" --order "$order"
