#!/usr/bin/env bash
# 心迹回声 · SQLite 热备脚本
#
# 用 sqlite3 的 .backup 命令（走 SQLite Online Backup API）在线备份：
# 备份过程中站点可以继续读写，不会拷到写了一半的页；比直接 cp 安全得多，
# 尤其在数据库开了 WAL 的情况下（项目里 PRAGMA journal_mode = WAL）。
#
# 用法：
#   sudo -u xinji /opt/xinji/main/deploy/backup.sh
#
# 可用环境变量覆盖默认值：
#   XINJI_DB           数据库路径，默认 /var/lib/xinji/submissions.db
#   XINJI_BACKUP_DIR   备份目录，默认 /var/backups/xinji
#   XINJI_KEEP         保留最近几份，默认 6
#
# 定时任务（root 的 crontab：sudo crontab -e），每天 03:17 跑一次：
#   17 3 * * * /opt/xinji/main/deploy/backup.sh >> /var/log/xinji-backup.log 2>&1
#
# 注意：脚本从 Windows 复制到服务器后可能带 CRLF，先执行
#   sudo sed -i 's/\r$//' /opt/xinji/main/deploy/backup.sh

set -euo pipefail
umask 077

DB="${XINJI_DB:-/var/lib/xinji/submissions.db}"
BACKUP_DIR="${XINJI_BACKUP_DIR:-/var/backups/xinji}"
KEEP="${XINJI_KEEP:-6}"

if ! command -v sqlite3 >/dev/null 2>&1; then
    echo "[backup] 缺少 sqlite3，请先 apt install -y sqlite3" >&2
    exit 1
fi

if [ ! -f "$DB" ]; then
    echo "[backup] 数据库不存在：$DB" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"

stamp="$(date +%Y%m%d-%H%M%S)"
final="$BACKUP_DIR/submissions-$stamp.db"
tmp="$final.part"

# 先备份到 .part，校验通过再改名，避免中途失败留下半份“看起来正常”的备份
sqlite3 "$DB" ".backup '$tmp'"

check="$(sqlite3 "$tmp" 'PRAGMA integrity_check;' || true)"
if [ "$check" != "ok" ]; then
    echo "[backup] 备份文件完整性校验失败：$check" >&2
    rm -f "$tmp"
    exit 1
fi

mv "$tmp" "$final"
gzip -9 "$final"

# 按修改时间保留最近 KEEP 份，多出来的删掉
# shellcheck disable=SC2012
prune_list="$(ls -1t "$BACKUP_DIR"/submissions-*.db.gz 2>/dev/null | tail -n +"$((KEEP + 1))")"
if [ -n "$prune_list" ]; then
    printf '%s\n' "$prune_list" | xargs -r rm -f
fi

echo "[backup] $(date '+%F %T') 完成：$final.gz（保留最近 $KEEP 份）"
