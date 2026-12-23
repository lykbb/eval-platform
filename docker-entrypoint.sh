#!/bin/sh
# 先把数据目录交给普通用户 app，再用这个用户运行程序，程序本身不用 root
set -e
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data
  [ "$(stat -c %u /data)" = "$(id -u app)" ] || chown -R app /data
  exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"
