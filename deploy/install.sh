#!/usr/bin/env bash
# =============================================================================
# 心迹回声 · 第一层验证脚本（不是正式部署脚本，不要拿去当生产用）
#
# 它只做一件事：把应用在 8080 上跑起来，能打开首页就算通过。
#   - 不装 Nginx
#   - 不配 systemd / 不开机自启
#   - 不做 HTTPS、不建独立运行用户、不做备份
#   - 不改任何业务代码
# 正式部署请按同目录 README.md 走（Nginx + systemd + backup.sh）。
#
# 用法（先按 README 把 main 传到 /opt/xinji/main，然后粘这一行）：
#   sudo bash /opt/xinji/main/deploy/install.sh
#
# 目标：Ubuntu 22.04，root 或 sudo 均可（非 root 会自动 sudo 重跑）。
# 可提前用环境变量覆盖：XINJI_PORT / XINJI_APP_DIR / XINJI_VENV / XINJI_LOG_DIR
# =============================================================================

set -euo pipefail

PORT="${XINJI_PORT:-8080}"
APP_DIR="${XINJI_APP_DIR:-/opt/xinji/main}"
VENV_DIR="${XINJI_VENV:-/opt/xinji/venv}"
LOG_DIR="${XINJI_LOG_DIR:-/var/log/xinji}"
PID_FILE="/opt/xinji/gunicorn.pid"
ACCESS_LOG="$LOG_DIR/access.log"
ERROR_LOG="$LOG_DIR/error.log"
PIP_MIRROR="https://mirrors.huaweicloud.com/repository/pypi/simple"

CURRENT_STEP="初始化"
STEP_HINT=""

on_error() {
    local code=$?
    trap - ERR
    echo "" >&2
    echo "[失败] 卡在：${CURRENT_STEP}（退出码 ${code}）" >&2
    if [ -n "$STEP_HINT" ]; then
        echo "  常见原因：${STEP_HINT}" >&2
    fi
    echo "  具体报错在上一行输出里。" >&2
    exit "$code"
}
trap on_error ERR

begin() {
    CURRENT_STEP="$1"
    STEP_HINT="$2"
    echo ""
    echo "==> $CURRENT_STEP"
}

# 以 root 运行；普通用户执行时自动 sudo 重跑（保留 XINJI_* 覆盖）
if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1 && [ -f "$0" ]; then
        echo "==> 需要 root 权限，自动改用 sudo 重跑…"
        exec sudo -E bash "$0" "$@"
    fi
    echo "[失败] 需要 root 或 sudo 权限。" >&2
    exit 1
fi

begin "检查系统与代码位置" \
    "不是 Ubuntu、缺少 apt，或代码还没上传到 ${APP_DIR}"

if [ ! -f /etc/os-release ]; then
    echo "无法识别系统（/etc/os-release 不存在）。" >&2
    exit 1
fi
# shellcheck disable=SC1091
. /etc/os-release
if [ "${ID:-}" != "ubuntu" ]; then
    echo "提示：当前系统是 ${PRETTY_NAME:-未知}，脚本按 Ubuntu 22.04 写的，继续尝试。"
fi

begin "准备目录" \
    "没有写权限或磁盘满：检查 /opt 和 /var/log 所在分区"

mkdir -p /opt/xinji "$LOG_DIR"

# 代码不在、但 tarball 已上传时自动解压，方便「粘一行就跑」
if [ ! -f "$APP_DIR/app.py" ] && [ -f /tmp/xinji-main.tgz ]; then
    echo "==> 没找到 $APP_DIR/app.py，发现 /tmp/xinji-main.tgz，自动解压…"
    tar -xzf /tmp/xinji-main.tgz -C /opt/xinji
fi

if [ ! -f "$APP_DIR/app.py" ] || [ ! -f "$APP_DIR/requirements.txt" ]; then
    STEP_HINT="先在 Windows 上打包 main 并上传到 /opt/xinji/main（命令见 README 第 4 节）"
    echo "缺少 $APP_DIR/app.py 或 requirements.txt。" >&2
    exit 1
fi
echo "代码目录：$APP_DIR"

begin "安装 python3-venv / python3-pip" \
    "apt 源不通，或 apt 被自动更新占用（等 1-2 分钟重跑）；检查安全组出方向与 DNS"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3-venv python3-pip

begin "创建虚拟环境" \
    "python3 -m venv 失败：多半是 python3-venv 没装好，或 /opt/xinji 没有写权限"

if [ -x "$VENV_DIR/bin/python" ]; then
    echo "虚拟环境已存在，跳过创建：$VENV_DIR"
else
    python3 -m venv "$VENV_DIR"
fi

begin "安装 requirements.txt" \
    "pip 装不上：检查服务器能否出网、镜像是否可用；Python 需 3.8+"

"$VENV_DIR/bin/python" -m pip install -U pip -i "$PIP_MIRROR" --timeout 60 \
    || echo "pip 升级失败，继续用当前版本装依赖。"
if "$VENV_DIR/bin/python" -m pip install -r "$APP_DIR/requirements.txt" \
        -i "$PIP_MIRROR" --timeout 60; then
    :
else
    echo "华为云镜像安装失败，改用官方 PyPI 再试一次…"
    "$VENV_DIR/bin/python" -m pip install -r "$APP_DIR/requirements.txt" --timeout 60
fi

begin "停掉上一次由本脚本启动的 gunicorn" \
    "pid 文件指向的进程可能已不存在，或没有权限结束它"

if [ -f "$PID_FILE" ]; then
    old_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
        echo "结束旧进程 $old_pid …"
        kill "$old_pid" 2>/dev/null || true
        for _ in $(seq 1 10); do
            kill -0 "$old_pid" 2>/dev/null || break
            sleep 1
        done
        kill -9 "$old_pid" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
fi

if ss -lntH "sport = :$PORT" 2>/dev/null | grep -q .; then
    STEP_HINT="端口 $PORT 被别的程序占用：ss -lntp | grep :$PORT 看是谁，停掉它或改 XINJI_PORT"
    echo "端口 $PORT 已被占用。" >&2
    exit 1
fi

begin "用 gunicorn 启动（0.0.0.0:${PORT}）" \
    "启动即退出：看 $ERROR_LOG 尾部，常见是依赖缺失、端口冲突、data 目录不可写"

mkdir -p "$APP_DIR/data"
touch "$ACCESS_LOG" "$ERROR_LOG"

# 公网临时验证也要有个像样的管理员密码，别用项目默认的 111111111111
ADMIN_PASS="$("$VENV_DIR/bin/python" -c 'import secrets; print(secrets.token_hex(8))')"

env TZ=Asia/Shanghai LANG=C.UTF-8 PYTHONUNBUFFERED=1 \
    ADMIN_USERNAME=admin ADMIN_PASSWORD="$ADMIN_PASS" \
    nohup "$VENV_DIR/bin/gunicorn" \
        --chdir "$APP_DIR" \
        --bind "0.0.0.0:${PORT}" \
        --workers 3 \
        --worker-class gthread \
        --threads 4 \
        --timeout 200 \
        --graceful-timeout 30 \
        --keep-alive 5 \
        --pid "$PID_FILE" \
        --access-logfile "$ACCESS_LOG" \
        --error-logfile "$ERROR_LOG" \
        wsgi:app \
        >>"$LOG_DIR/nohup.out" 2>&1 &

begin "等待应用就绪" \
    "25 秒内没起来：看 $ERROR_LOG；也可能是首次装依赖后 Python 缓存慢"

ready=0
for _ in $(seq 1 25); do
    if "$VENV_DIR/bin/python" -c \
        "import sys,urllib.request;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:${PORT}/healthz',timeout=2).status==200 else 1)" \
        >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done

if [ "$ready" -ne 1 ]; then
    echo "" >&2
    echo "服务没有在 25 秒内响应 /healthz。$ERROR_LOG 最后 40 行：" >&2
    tail -n 40 "$ERROR_LOG" >&2 || true
    exit 1
fi

if ! "$VENV_DIR/bin/python" -c \
    "import sys,urllib.request;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:${PORT}/',timeout=3).status==200 else 1)" \
    >/dev/null 2>&1; then
    echo "首页返回的不是 200，看 $ERROR_LOG。" >&2
    exit 1
fi

# 公网 IP：华为云元数据服务；取不到就让使用者去控制台看
PUBLIC_IP="$("$VENV_DIR/bin/python" -c '
import urllib.request
try:
    with urllib.request.urlopen("http://169.254.169.254/latest/meta-data/public-ipv4", timeout=2) as r:
        print(r.read().decode().strip())
except Exception:
    print("")
' 2>/dev/null || true)"

if [ -z "$PUBLIC_IP" ]; then
    PUBLIC_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
    IP_NOTE="没取到公网 IP，上面这个可能是内网地址；请到华为云控制台「弹性公网 IP」看实际地址"
    if [ -z "$PUBLIC_IP" ]; then
        PUBLIC_IP="<公网IP>"
    fi
else
    IP_NOTE=""
fi

echo ""
echo "================ 第一层验证通过 ================"
echo "首页已在 ${PORT} 端口起来，打开这个地址试试："
echo ""
echo "    http://${PUBLIC_IP}:${PORT}"
echo ""
if [ -n "$IP_NOTE" ]; then
    echo "注意：${IP_NOTE}"
    echo ""
fi
echo "如果打不开：安全组入方向要放行 TCP ${PORT}（源地址 0.0.0.0/0）。"
echo "这一层只管首页；地图要 AMAP_KEY、对话要访客自己的 Key，没配是正常的。"
echo ""
echo "后台临时账号：admin / ${ADMIN_PASS}（正式部署请按 README 配 ADMIN_PASSWORD_HASH）"
echo ""
echo "看日志（复制这一行）："
echo "    sudo tail -f ${ERROR_LOG}"
echo ""
echo "停掉服务（复制这一行）："
echo "    sudo kill \"\$(cat ${PID_FILE})\""
echo "结束不了就用："
echo "    sudo pkill -f 'gunicorn.*wsgi:app'"
echo ""
echo "提醒：这是临时验证，公网直接暴露 8080、进程以 root 运行。"
echo "验证完请按 README 第 13 节导出数据、释放实例和公网 IP。"
echo "================================================"
