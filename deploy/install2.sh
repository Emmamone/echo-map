#!/usr/bin/env bash
# =============================================================================
# 心迹回声 · 第二层部署脚本（Nginx + systemd）
#
# 前提：这台 Ubuntu 22.04 已经跑过 install.sh，第一层能在 8080 打开首页。
# 做的事：
#   1. 装 nginx（幂等）
#   2. 停掉 install.sh 用 nohup 起的 gunicorn（按 pid 文件 / 命令行找，找不到不报错）
#   3. 生成 /etc/xinji/xinji.env（SECRET_KEY、ADMIN_PASSWORD 只在缺失时生成一次）
#   4. 装 systemd 单元，让 gunicorn 退到 127.0.0.1:8000
#   5. 装 nginx.conf，监听 8080，静态直出 + gzip；先 nginx -t 再 reload
#   6. 健康检查：8000/healthz、8080/、公网 / 都 200 才算过
#
# 不改任何业务代码。脚本可重复执行。
#
# 用法（粘这一行）：
#   sudo bash /opt/xinji/main/deploy/install2.sh
#
# 注意：deploy/nginx.conf、deploy/xinji.service 若在本地改过，要先把它们重新传到
# /opt/xinji/main/deploy/ 再跑本脚本，脚本只是把它们复制到系统目录。
# =============================================================================

set -euo pipefail

APP_DIR="${XINJI_APP_DIR:-/opt/xinji/main}"
VENV_DIR="${XINJI_VENV:-/opt/xinji/venv}"
ENV_FILE="${XINJI_ENV_FILE:-/etc/xinji/xinji.env}"
DATA_DIR="${XINJI_DATA_DIR:-/var/lib/xinji}"
WEB_PORT="${XINJI_WEB_PORT:-8080}"
APP_PORT="${XINJI_APP_PORT:-8000}"
APP_USER="xinji"
PID_FILE="/opt/xinji/gunicorn.pid"

CURRENT_STEP="初始化"
STEP_HINT=""
ADMIN_PASS=""
ADMIN_PASS_NEW=0
PUBLIC_IP=""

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

fail() {
    echo "" >&2
    echo "[失败] ${CURRENT_STEP}：$1" >&2
    if [ -n "${2:-}" ]; then
        echo "  $2" >&2
    fi
    exit 1
}

# root 或自动 sudo 重跑
if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1 && [ -f "$0" ]; then
        echo "==> 需要 root 权限，自动改用 sudo 重跑…"
        exec sudo -E bash "$0" "$@"
    fi
    echo "[失败] 需要 root 或 sudo 权限。" >&2
    exit 1
fi

PY="$VENV_DIR/bin/python"

# ---------- 小工具 ----------
detect_public_ip() {
    "$PY" -c '
import urllib.request
try:
    with urllib.request.urlopen("http://169.254.169.254/latest/meta-data/public-ipv4", timeout=2) as r:
        print(r.read().decode().strip())
except Exception:
    print("")
'
}

http_status() {
    "$PY" - "$1" <<'PY'
import sys
import urllib.error
import urllib.request

url = sys.argv[1]
try:
    with urllib.request.urlopen(url, timeout=5) as resp:
        print(resp.status)
except urllib.error.HTTPError as exc:
    print(exc.code)
except Exception as exc:  # noqa: BLE001
    print("ERR:%s" % type(exc).__name__)
PY
}

require_200() {
    local url="$1" tries="${2:-20}" label="$3" i code=""
    for i in $(seq 1 "$tries"); do
        code="$(http_status "$url")"
        if [ "$code" = "200" ]; then
            echo "    OK  $label -> $url"
            return 0
        fi
        sleep 1
    done
    fail "$label 没通过：$url 最后返回 $code" \
         "看 journalctl -u xinji 与 /var/log/nginx/xinji.error.log"
}

range_check() {
    "$PY" - "$1" <<'PY'
import sys
import urllib.error
import urllib.request

req = urllib.request.Request(sys.argv[1], headers={"Range": "bytes=0-1023"})
try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        print(resp.status, resp.headers.get("Content-Range", ""))
except urllib.error.HTTPError as exc:
    print(exc.code, exc.headers.get("Content-Range", ""))
except Exception as exc:  # noqa: BLE001
    print("ERR:%s" % type(exc).__name__, "")
PY
}

# 环境变量文件：只在缺失时追加，保留已有内容
env_has() {
    grep -qE "^[[:space:]]*$1=" "$ENV_FILE" 2>/dev/null
}

# 密钥类变量：存在但值为空也当作没配，避免沿用空值导致退回默认密码
env_has_value() {
    grep -qE "^[[:space:]]*$1=[^[:space:]]+" "$ENV_FILE" 2>/dev/null
}

env_add() {
    if [ -s "$ENV_FILE" ] && [ -n "$(tail -c 1 "$ENV_FILE")" ]; then
        printf '\n' >>"$ENV_FILE"
    fi
    printf '%s=%s\n' "$1" "$2" >>"$ENV_FILE"
}

stop_layer1_gunicorn() {
    local pid="" pids="" i

    if [ -f "$PID_FILE" ]; then
        pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    fi
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null \
        && ps -p "$pid" -o args= 2>/dev/null | grep -q "gunicorn"; then
        echo "    按 pid 文件结束第一层 gunicorn：$pid"
        kill "$pid" 2>/dev/null || true
        for i in $(seq 1 10); do
            kill -0 "$pid" 2>/dev/null || break
            sleep 1
        done
        kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"

    # 只找绑定 0.0.0.0:8080 的 gunicorn，避免误杀 nginx（它也可能占着 8080）
    pids="$(pgrep -f 'gunicorn.*--bind 0\.0\.0\.0:8080' || true)"
    if [ -n "$pids" ]; then
        echo "    按命令行结束第一层 gunicorn：$pids"
        kill $pids 2>/dev/null || true
        for i in $(seq 1 10); do
            pgrep -f 'gunicorn.*--bind 0\.0\.0\.0:8080' >/dev/null 2>&1 || break
            sleep 1
        done
        pkill -9 -f 'gunicorn.*--bind 0\.0\.0\.0:8080' 2>/dev/null || true
    fi

    if pgrep -f 'gunicorn.*--bind 0\.0\.0\.0:8080' >/dev/null 2>&1; then
        fail "第一层 gunicorn 没停干净，8080 上还有进程" \
             "手动确认：pgrep -af 'gunicorn.*8080'"
    fi
}

# ---------- 1. 检查第一层 ----------
begin "检查第一层是否已就绪" \
    "还没跑 install.sh，或代码/虚拟环境不在默认路径"

[ -f "$APP_DIR/app.py" ] || fail "找不到 $APP_DIR/app.py" "先在本地打包上传 main（见 README 第 4 节）"
[ -x "$PY" ] || fail "找不到 $VENV_DIR/bin/python" "先跑 install.sh 建虚拟环境"
[ -x "$VENV_DIR/bin/gunicorn" ] || fail "虚拟环境里没有 gunicorn" "先跑 install.sh 装依赖"
[ -f "$APP_DIR/deploy/nginx.conf" ] || fail "缺少 deploy/nginx.conf" "把最新的 deploy 目录一起传上来"
[ -f "$APP_DIR/deploy/xinji.service" ] || fail "缺少 deploy/xinji.service" "把最新的 deploy 目录一起传上来"
echo "    代码：$APP_DIR"
echo "    虚拟环境：$VENV_DIR"

# ---------- 2. 装 nginx ----------
begin "安装 nginx" \
    "apt 源不通或 apt 被自动更新占用（等 1-2 分钟重跑）"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y nginx
echo "    nginx：$(nginx -v 2>&1)"

# ---------- 3. 停第一层进程 ----------
begin "停掉 install.sh 起在 8080 的 gunicorn" \
    "进程可能已不存在；手动确认 pgrep -af gunicorn"

stop_layer1_gunicorn
echo "    8080 上的旧进程已处理"

# ---------- 4. 运行用户、目录、环境变量 ----------
begin "准备运行用户与数据目录" \
    "useradd 失败或目录不可写"

if id -u "$APP_USER" >/dev/null 2>&1; then
    echo "    用户 $APP_USER 已存在"
else
    useradd --system --home /opt/xinji --shell /usr/sbin/nologin "$APP_USER"
    echo "    已创建用户 $APP_USER"
fi

mkdir -p "$DATA_DIR" /etc/xinji
mkdir -p "$APP_DIR/data/tts_cache"
chown -R "$APP_USER:$APP_USER" "$APP_DIR" "$DATA_DIR"
chmod -R a+rX "$APP_DIR/static"

begin "生成环境变量文件 $ENV_FILE" \
    "目录不可写，或旧文件格式异常"

touch "$ENV_FILE"
chmod 600 "$ENV_FILE"

PUBLIC_IP="$(detect_public_ip)"

if ! env_has_value SECRET_KEY; then
    env_add SECRET_KEY "$("$PY" -c 'import secrets; print(secrets.token_hex(32))')"
    echo "    已生成 SECRET_KEY（只生成这一次）"
fi
if ! env_has DATA_DIR; then
    env_add DATA_DIR "$DATA_DIR"
fi
if ! env_has TRUST_PROXY; then
    env_add TRUST_PROXY 1
fi
if ! env_has SESSION_COOKIE_SECURE; then
    env_add SESSION_COOKIE_SECURE 0
fi
if ! env_has FLASK_DEBUG; then
    env_add FLASK_DEBUG 0
fi
if ! env_has ADMIN_USERNAME; then
    env_add ADMIN_USERNAME admin
fi
if ! env_has_value ADMIN_PASSWORD; then
    ADMIN_PASS="$("$PY" -c 'import secrets; print(secrets.token_hex(8))')"
    env_add ADMIN_PASSWORD "$ADMIN_PASS"
    ADMIN_PASS_NEW=1
    echo "    已生成 ADMIN_PASSWORD（只生成这一次）"
fi
if [ -n "$PUBLIC_IP" ] && ! env_has SITE_BASE_URL; then
    env_add SITE_BASE_URL "http://${PUBLIC_IP}:${WEB_PORT}"
fi

# 首次生成时留几个可选配置的位置，不填也能跑
if [ "$ADMIN_PASS_NEW" = "1" ]; then
    {
        echo ""
        echo "# 可选：高德地图（不填 /map 页面地图出不来）"
        echo "# AMAP_KEY="
        echo "# AMAP_SECURITY_CODE="
        echo "# 可选：云端朗读（服务器需能出网；不填用浏览器朗读）"
        echo "# TTS_PROVIDER=edge"
    } >>"$ENV_FILE"
fi
chmod 600 "$ENV_FILE"
echo "    环境变量文件就绪：$ENV_FILE"

# ---------- 5. 迁移第一层投稿数据 ----------
begin "迁移第一层投稿数据（只在目标不存在时）" \
    "文件复制失败或磁盘满"

LEGACY_DB="$APP_DIR/data/submissions.db"
if [ -f "$LEGACY_DB" ] && [ ! -f "$DATA_DIR/submissions.db" ]; then
    cp -a "$LEGACY_DB" "$DATA_DIR/submissions.db"
    for suffix in -wal -shm; do
        if [ -f "$LEGACY_DB$suffix" ]; then
            cp -a "$LEGACY_DB$suffix" "$DATA_DIR/submissions.db$suffix"
        fi
    done
    chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
    echo "    已把第一层的 submissions.db 复制到 $DATA_DIR"
else
    echo "    没有需要迁移的数据库（或目标已存在）"
fi

# ---------- 6. systemd ----------
begin "安装 systemd 单元并启动 gunicorn（127.0.0.1:${APP_PORT}）" \
    "8000 被占、env 文件权限不对、依赖缺失；看 journalctl -u xinji"

cp "$APP_DIR/deploy/xinji.service" /etc/systemd/system/xinji.service
sed -i 's/\r$//' /etc/systemd/system/xinji.service
systemctl daemon-reload
systemctl enable xinji >/dev/null

if ! systemctl restart xinji; then
    systemctl status xinji --no-pager -l 2>&1 | head -n 30 >&2 || true
    fail "gunicorn 启动失败" "看上面的 systemctl status 与 journalctl -u xinji -n 50"
fi
sleep 1
if ! systemctl is-active --quiet xinji; then
    systemctl status xinji --no-pager -l 2>&1 | head -n 30 >&2 || true
    journalctl -u xinji -n 40 --no-pager >&2 || true
    fail "xinji 服务没有保持运行" "看上面的日志；常见是 8000 被占或 data 目录不可写"
fi
echo "    xinji 已 active"

require_200 "http://127.0.0.1:${APP_PORT}/healthz" 20 "gunicorn /healthz"

# ---------- 7. nginx ----------
begin "安装 nginx 站点配置（监听 ${WEB_PORT}）" \
    "nginx -t 报错时看它给出的文件与行号；8080 可能被别的进程占用"

cp "$APP_DIR/deploy/nginx.conf" /etc/nginx/sites-available/xinji.conf
sed -i 's/\r$//' /etc/nginx/sites-available/xinji.conf
ln -sf /etc/nginx/sites-available/xinji.conf /etc/nginx/sites-enabled/xinji.conf
rm -f /etc/nginx/sites-enabled/default

if ! nginx -t; then
    fail "nginx -t 不通过，已停止，没有 reload" \
         "配置文件仍在 /etc/nginx/sites-available/xinji.conf；修好后执行 nginx -t && systemctl reload nginx"
fi
echo "    nginx -t 通过"

systemctl enable nginx >/dev/null
if systemctl is-active --quiet nginx; then
    if ! systemctl reload nginx; then
        fail "nginx reload 失败" "多数是 8080 已被占用：ss -lntp | grep :${WEB_PORT}"
    fi
else
    if ! systemctl start nginx; then
        fail "nginx 启动失败" "看 systemctl status nginx 与 /var/log/nginx/error.log"
    fi
fi
sleep 1
systemctl is-active --quiet nginx || fail "nginx 没保持运行" "systemctl status nginx"

# ---------- 8. 健康检查 ----------
begin "健康检查" \
    "本机 200 但公网失败，多半是 EIP 回环限制或安全组没放行"

require_200 "http://127.0.0.1:${WEB_PORT}/" 10 "nginx 首页"

VIDEO_REL="static/video/sushi-full.mp4"
if [ -f "$APP_DIR/$VIDEO_REL" ]; then
    RANGE_RESULT="$(range_check "http://127.0.0.1:${WEB_PORT}/${VIDEO_REL}")"
    echo "    Range 请求结果：$RANGE_RESULT"
    case "$RANGE_RESULT" in
        206*) : ;;
        *) fail "视频 Range 请求没有返回 206：$RANGE_RESULT" \
                  "检查 nginx.conf 的 /static/ 是否被 gzip 或 add_header 改坏" ;;
    esac
else
    echo "    跳过 Range 检查（没找到 $VIDEO_REL）"
fi

if [ -z "$PUBLIC_IP" ]; then
    echo "    没取到公网 IP，跳过公网自测；请用手机流量打开 http://<公网IP>:${WEB_PORT}"
else
    require_200 "http://${PUBLIC_IP}:${WEB_PORT}/" 8 "公网首页"
fi

# ---------- 9. 结果 ----------
echo ""
echo "================ 第二层部署完成 ================"
if [ -n "$PUBLIC_IP" ]; then
    echo "访问地址：http://${PUBLIC_IP}:${WEB_PORT}"
else
    echo "访问地址：http://<公网IP>:${WEB_PORT}"
fi
echo ""
if [ "$ADMIN_PASS_NEW" = "1" ]; then
    echo "后台账号：admin / ${ADMIN_PASS}"
    echo "（密码只在这次生成时打印一次，也写在 ${ENV_FILE}）"
else
    echo "后台账号：admin，密码未改动，查看方式："
    echo "    sudo grep '^ADMIN_PASSWORD=' ${ENV_FILE}"
fi
echo ""
echo "看日志："
echo "    sudo journalctl -u xinji -f"
echo "    sudo tail -f /var/log/nginx/xinji.access.log"
echo "    sudo tail -f /var/log/nginx/xinji.error.log"
echo ""
echo "重启 / 改配置："
echo "    sudo systemctl restart xinji"
echo "    sudo systemctl reload nginx"
echo ""
echo "现在：nginx 占 ${WEB_PORT}（静态直出 + gzip），gunicorn 只在 127.0.0.1:${APP_PORT}，"
echo "systemd 看住进程，开机自启。地图/朗读等可选配置在 ${ENV_FILE} 里补。"
echo "================================================"
