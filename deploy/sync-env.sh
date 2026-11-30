#!/usr/bin/env bash
# =============================================================================
# 心迹回声 · 补齐线上配置并自检（地图 Key + 云端朗读）
#
# 做的事：
#   1. 从 /tmp/xinji.local.env（本地 .env 的副本）读 AMAP_KEY、AMAP_SECURITY_CODE
#   2. 备份 /etc/xinji/xinji.env
#   3. 删掉旧的 AMAP_KEY / AMAP_SECURITY_CODE / TTS_PROVIDER，写回取到的值，
#      并固定 TTS_PROVIDER=edge
#   4. chmod 600 → systemctl restart xinji → 等它 active
#   5. 自检：/map 是否注入 Key、/api/dialogue/tts 是否 200 audio/mpeg、
#      服务器能否真的用 edge-tts 合成出一段音频
#
# 不会打印任何密钥的值，只打印变量名和“取到 / 没取到”。
# 退出码：0 = 全部 PASS；2 = 有 FAIL（看最后的汇总和下一步提示）。
# 不改业务代码。
#
# 用法：
#   sudo bash /opt/xinji/main/deploy/sync-env.sh
# =============================================================================

set -euo pipefail

LOCAL_ENV="${XINJI_LOCAL_ENV:-/tmp/xinji.local.env}"
ENV_FILE="${XINJI_ENV_FILE:-/etc/xinji/xinji.env}"
APP_DIR="${XINJI_APP_DIR:-/opt/xinji/main}"
VENV_DIR="${XINJI_VENV:-/opt/xinji/venv}"
APP_USER="xinji"
BASE_URL="http://127.0.0.1:8080"
PY="$VENV_DIR/bin/python"

CURRENT_STEP="初始化"
STEP_HINT=""
AMAP_KEY=""
AMAP_SECRET=""
HAS_KEY=0
HAS_SECRET=0

FAILED=0
declare -a SUMMARY=()
declare -a NEXT_STEPS=()

on_error() {
    local code=$?
    trap - ERR
    echo "" >&2
    echo "[失败] 卡在：${CURRENT_STEP}（退出码 ${code}）" >&2
    if [ -n "$STEP_HINT" ]; then
        echo "  下一步：${STEP_HINT}" >&2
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

mark_pass() {
    SUMMARY+=("PASS  $1")
}

mark_fail() {
    FAILED=1
    SUMMARY+=("FAIL  $1")
}

add_next() {
    NEXT_STEPS+=("$1")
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

# 从 .env 里取值：支持 export 前缀、等号两侧空格、单双引号、CRLF；只返回值，不打印
read_env_value() {
    local key="$1" line="" value=""
    line="$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=" "$LOCAL_ENV" 2>/dev/null | tail -n 1 || true)"
    [ -n "$line" ] || { printf ''; return 0; }
    value="${line#*=}"
    value="${value%$'\r'}"
    value="$(printf '%s' "$value" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/[[:space:]]#.*$//')"
    case "$value" in
        \"*\") value="${value#\"}"; value="${value%\"}" ;;
        \'*\') value="${value#\'}"; value="${value%\'}" ;;
    esac
    printf '%s' "$value"
}

# ---------- 0. 前置检查 ----------
begin "检查本地 .env 副本和线上环境" \
    "先按报告里的 scp 命令把本地 .env 传到 /tmp/xinji.local.env 再重跑"

if [ ! -f "$LOCAL_ENV" ]; then
    echo "[失败] 找不到 ${LOCAL_ENV}，无法取值，未改动线上配置。" >&2
    echo "下一步：在 Windows 上执行" >&2
    echo "    scp \"d:\\Desktop\\心迹回声-trae\\20261116-main-Trae\\main\\.env\" root@1.92.74.23:/tmp/xinji.local.env" >&2
    echo "然后重新执行本脚本。" >&2
    exit 1
fi

# 本地副本里是明文密钥，先收紧权限
chmod 600 "$LOCAL_ENV"

if [ ! -f "$ENV_FILE" ]; then
    echo "[失败] 找不到 ${ENV_FILE}" >&2
    echo "下一步：先跑 deploy/install2.sh 生成线上环境变量文件。" >&2
    exit 1
fi
[ -x "$PY" ] || { echo "[失败] 找不到 ${PY}，先跑 install.sh" >&2; exit 1; }

# ---------- 1. 取值 ----------
begin "读取本地 .env 里的两个变量（只报是否取到）" \
    "检查本地 .env 里变量名是否写对、值是否为空"

AMAP_KEY="$(read_env_value AMAP_KEY)"
AMAP_SECRET="$(read_env_value AMAP_SECURITY_CODE)"

if [ -n "$AMAP_KEY" ]; then
    HAS_KEY=1
    echo "    AMAP_KEY：已取到"
else
    echo "    AMAP_KEY：没取到（地图仍不可用）"
    mark_fail "AMAP_KEY：本地 .env 里没有（地图仍不可用）"
    add_next "在本地 .env 补上 AMAP_KEY，重新 scp 到 /tmp/xinji.local.env，再跑本脚本。"
fi

if [ -n "$AMAP_SECRET" ]; then
    HAS_SECRET=1
    echo "    AMAP_SECURITY_CODE：已取到"
else
    echo "    AMAP_SECURITY_CODE：没取到（新版高德 Key 缺它会报 INVALID_USER_SCODE）"
    mark_fail "AMAP_SECURITY_CODE：本地 .env 里没有（地图可能仍不可用）"
    add_next "在本地 .env 补上 AMAP_SECURITY_CODE（高德控制台与 Key 配套的安全密钥），重新上传后重跑。"
fi

# 两个都没有也继续：地图项会 FAIL，但 TTS 开关照常写入并自检
if [ "$HAS_KEY" -eq 0 ] && [ "$HAS_SECRET" -eq 0 ]; then
    echo "    两个地图变量都没取到：地图不会恢复，但下面仍会启用并检查云端朗读。"
fi

# ---------- 2. 备份 ----------
begin "备份现有线上配置" \
    "备份失败多半是 /etc/xinji 不可写或磁盘满"

BACKUP="${ENV_FILE}.bak.$(date +%Y%m%d-%H%M%S)"
cp -p "$ENV_FILE" "$BACKUP"
chmod 600 "$BACKUP"
echo "    已备份到：${BACKUP}（内容含旧值，不要外传）"

# ---------- 3. 重写三个键 ----------
begin "写入 AMAP_KEY / AMAP_SECURITY_CODE / TTS_PROVIDER=edge" \
    "写文件失败：检查 /etc/xinji 权限与磁盘空间"

TMP_FILE="$(mktemp)"
chmod 600 "$TMP_FILE"

# 删掉三个键的旧行（含 export 写法），其余内容原样保留
grep -vE '^[[:space:]]*(export[[:space:]]+)?(AMAP_KEY|AMAP_SECURITY_CODE|TTS_PROVIDER)[[:space:]]*=' \
    "$ENV_FILE" >"$TMP_FILE" || true

if [ -s "$TMP_FILE" ] && [ -n "$(tail -c 1 "$TMP_FILE")" ]; then
    printf '\n' >>"$TMP_FILE"
fi

if [ "$HAS_KEY" -eq 1 ]; then
    printf 'AMAP_KEY=%s\n' "$AMAP_KEY" >>"$TMP_FILE"
fi
if [ "$HAS_SECRET" -eq 1 ]; then
    printf 'AMAP_SECURITY_CODE=%s\n' "$AMAP_SECRET" >>"$TMP_FILE"
fi
printf 'TTS_PROVIDER=edge\n' >>"$TMP_FILE"

cat "$TMP_FILE" >"$ENV_FILE"
rm -f "$TMP_FILE"
chmod 600 "$ENV_FILE"
echo "    已写入（不显示值）：AMAP_KEY=$([ "$HAS_KEY" -eq 1 ] && echo 已设置 || echo 未设置)，" \
     "AMAP_SECURITY_CODE=$([ "$HAS_SECRET" -eq 1 ] && echo 已设置 || echo 未设置)，TTS_PROVIDER=edge"

# ---------- 4. 重启并等 active ----------
begin "重启 xinji 并确认保持运行" \
    "systemctl status xinji 与 journalctl -u xinji -n 50 看具体原因"

RESTART_OK=1
if ! systemctl restart xinji; then
    RESTART_OK=0
    systemctl status xinji --no-pager -l 2>&1 | head -n 30 >&2 || true
    add_next "gunicorn 没起来：看上面的 systemctl status / journalctl -u xinji -n 50。"
    mark_fail "xinji 重启失败"
    FAILED=1
fi

if [ "$RESTART_OK" -eq 1 ]; then
    ACTIVE=0
    for _ in $(seq 1 15); do
        if systemctl is-active --quiet xinji; then
            ACTIVE=1
            break
        fi
        sleep 1
    done
    if [ "$ACTIVE" -eq 1 ]; then
        echo "    xinji：active"
        mark_pass "xinji 服务重启后保持 active"
    else
        journalctl -u xinji -n 40 --no-pager >&2 || true
        mark_fail "xinji 重启后没有保持 active"
        add_next "看 journalctl -u xinji -n 50；常见是 env 文件格式错、8000 被占、data 目录不可写。"
        FAILED=1
    fi
fi

# 等 nginx 侧也能响应（最多 20 秒）
READY=0
for _ in $(seq 1 20); do
    if "$PY" -c "import sys,urllib.request;sys.exit(0 if urllib.request.urlopen('${BASE_URL}/healthz',timeout=2).status==200 else 1)" >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 1
done
if [ "$READY" -ne 1 ]; then
    mark_fail "站点 8080 没有恢复 200（本机 /healthz 不通）"
    add_next "先确认 nginx 正常：systemctl status nginx；再看 /var/log/nginx/xinji.error.log。"
    FAILED=1
fi

# ---------- 5a. 地图 Key 注入检查 ----------
begin "自检 1/3：/map 是否注入了高德脚本与安全密钥" \
    "Key 已写入但页面没出现，先确认 xinji 真的重启成功"

MAP_RESULT="$("$PY" - <<'PY'
import urllib.request

try:
    html = urllib.request.urlopen("http://127.0.0.1:8080/map", timeout=10).read().decode("utf-8", "replace")
    print("maps=%d" % html.count("webapi.amap.com/maps"))
    print("security=%d" % html.count("_AMapSecurityConfig"))
    print("empty=%d" % html.count('window.AMAP_KEY = ""'))
except Exception as exc:  # noqa: BLE001
    print("err=%s" % type(exc).__name__)
PY
)"

MAPS_COUNT="$(printf '%s\n' "$MAP_RESULT" | sed -n 's/^maps=//p')"
SEC_COUNT="$(printf '%s\n' "$MAP_RESULT" | sed -n 's/^security=//p')"
EMPTY_COUNT="$(printf '%s\n' "$MAP_RESULT" | sed -n 's/^empty=//p')"
MAP_ERR="$(printf '%s\n' "$MAP_RESULT" | sed -n 's/^err=//p')"

echo "    maps_script=${MAPS_COUNT:-?} security_config=${SEC_COUNT:-?} empty_key=${EMPTY_COUNT:-?}"

if [ -n "$MAP_ERR" ]; then
    mark_fail "/map 页面打不开（$MAP_ERR）"
    add_next "确认 nginx 与 xinji 都在运行：systemctl status nginx xinji。"
elif [ "${MAPS_COUNT:-0}" -ge 1 ] && [ "${SEC_COUNT:-0}" -ge 1 ] && [ "${EMPTY_COUNT:-1}" -eq 0 ]; then
    mark_pass "/map 已注入高德脚本与安全密钥"
else
    mark_fail "/map 没有同时出现地图脚本与安全密钥"
    if [ "$HAS_KEY" -eq 0 ]; then
        add_next "先补 AMAP_KEY 再重跑；当前线上文件里没有这个变量。"
    elif [ "$HAS_SECRET" -eq 0 ]; then
        add_next "补 AMAP_SECURITY_CODE 后重跑；只有 Key 没有安全密钥，地图会报 INVALID_USER_SCODE。"
    else
        add_next "变量已写但页面仍未注入：确认 systemctl restart xinji 成功，再刷新页面；若浏览器控制台报 INVALID_USER_SCODE，去高德控制台检查 Key 的域名白名单（纯 IP 访问可能不在白名单）。"
    fi
fi

# ---------- 5b. TTS 接口检查 ----------
begin "自检 2/3：POST /api/dialogue/tts 是否返回音频" \
    "看 detail：'云端语音未启用' 是开关问题，'还没配云端音色' 是 voice_map 问题"

TTS_RESULT="$("$PY" - <<'PY'
import json
import urllib.error
import urllib.request

body = json.dumps({"text": "测试", "persona_id": "sushi"}).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:8080/api/dialogue/tts",
    data=body,
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(req, timeout=40) as resp:
        print("status=%s" % resp.status)
        print("ctype=%s" % (resp.headers.get("Content-Type") or ""))
except urllib.error.HTTPError as exc:
    print("status=%s" % exc.code)
    print("ctype=%s" % (exc.headers.get("Content-Type") or ""))
    detail = exc.read()[:300].decode("utf-8", "replace").replace("\n", " ")
    print("detail=%s" % detail)
except Exception as exc:  # noqa: BLE001
    print("status=ERR")
    print("detail=%s" % type(exc).__name__)
PY
)"

TTS_STATUS="$(printf '%s\n' "$TTS_RESULT" | sed -n 's/^status=//p')"
TTS_CTYPE="$(printf '%s\n' "$TTS_RESULT" | sed -n 's/^ctype=//p')"
TTS_DETAIL="$(printf '%s\n' "$TTS_RESULT" | sed -n 's/^detail=//p')"

echo "    HTTP ${TTS_STATUS:-?}，Content-Type：${TTS_CTYPE:-无}"
if [ -n "$TTS_DETAIL" ]; then
    echo "    返回说明：${TTS_DETAIL}"
fi

if [ "${TTS_STATUS:-}" = "200" ] && printf '%s' "${TTS_CTYPE:-}" | grep -q '^audio/mpeg'; then
    mark_pass "/api/dialogue/tts 返回 200 audio/mpeg"
else
    mark_fail "/api/dialogue/tts 没有返回 200 audio/mpeg（实际 ${TTS_STATUS:-ERR}，${TTS_CTYPE:-无}）"
    case "${TTS_DETAIL:-}" in
        *"云端语音未启用"*)
            add_next "TTS_PROVIDER 没生效：grep '^TTS_PROVIDER=' /etc/xinji/xinji.env 应为 edge，然后 systemctl restart xinji。"
            ;;
        *"还没配云端音色"*)
            add_next "sushi 在 /opt/xinji/main/data/voice_map.json 里没有 voice；确认文件随代码上传且未被改动。"
            ;;
        *"缺 TTS_API_KEY"*)
            add_next "当前 provider 不是 edge；把 TTS_PROVIDER 改回 edge（脚本已写，检查是否被其他行覆盖）。"
            ;;
        *"语音合成失败"*|*"超时"*)
            add_next "多半是服务器出网到微软语音服务不通，看自检 3/3 的结果。"
            ;;
        *)
            add_next "看 journalctl -u xinji -n 50 与 /var/log/nginx/xinji.error.log。"
            ;;
    esac
fi

# ---------- 5c. edge-tts 出网检查 ----------
begin "自检 3/3：服务器能否用 edge-tts 合成一小段音频" \
    "出网失败：检查安全组出方向、DNS；大陆机房一般可通 speech.platform.bing.com"

EDGE_RESULT="$(sudo -u "$APP_USER" "$PY" - <<'PY'
import asyncio
import edge_tts


async def main() -> int:
    comm = edge_tts.Communicate("这是一次语音合成测试。", "zh-CN-YunyangNeural")
    total = 0
    with open("/tmp/xinji-edge-tts-test.mp3", "wb") as fh:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
                total += len(chunk["data"])
    return total


try:
    print("bytes=%d" % asyncio.run(asyncio.wait_for(main(), timeout=20)))
except asyncio.TimeoutError:
    print("bytes=0")
    print("detail=timeout")
except Exception as exc:  # noqa: BLE001
    print("bytes=0")
    print("detail=%s: %s" % (type(exc).__name__, str(exc)[:200]))
PY
)"

EDGE_BYTES="$(printf '%s\n' "$EDGE_RESULT" | sed -n 's/^bytes=//p')"
EDGE_DETAIL="$(printf '%s\n' "$EDGE_RESULT" | sed -n 's/^detail=//p')"

echo "    合成字节数：${EDGE_BYTES:-0}"
if [ -n "$EDGE_DETAIL" ]; then
    echo "    失败原因：${EDGE_DETAIL}"
fi
rm -f /tmp/xinji-edge-tts-test.mp3

if [ "${EDGE_BYTES:-0}" -gt 0 ]; then
    mark_pass "edge-tts 出网合成成功（${EDGE_BYTES} 字节）"
else
    mark_fail "edge-tts 出网合成失败"
    add_next "服务器到 speech.platform.bing.com 不通：先检查安全组出方向是否全通，再试 curl -I https://speech.platform.bing.com；实在不通就只能用浏览器朗读。"
fi

# ---------- 6. 汇总 ----------
echo ""
echo "================ 自检结果 ================"
for line in "${SUMMARY[@]}"; do
    echo "$line"
done
echo "=========================================="

if [ "$FAILED" -eq 0 ]; then
    echo ""
    echo "结论：全部通过。"
    echo "访问：http://1.92.74.23:8080/map 与 /dialogue"
    if [ "$HAS_KEY" -eq 1 ] && [ "$HAS_SECRET" -eq 1 ]; then
        # 两个 Key 都已落到 /etc 下，删掉 /tmp 的明文副本
        rm -f "$LOCAL_ENV"
        echo "已删除 /tmp/xinji.local.env 这个明文副本。"
    fi
    exit 0
fi

echo ""
echo "结论：有未通过项，按下面的顺序处理后再跑一次本脚本。"
i=1
for step in "${NEXT_STEPS[@]}"; do
    echo "  ${i}. ${step}"
    i=$((i + 1))
done
echo ""
echo "备份文件（含旧配置，别外传）：ls -1t ${ENV_FILE}.bak.* | head -n 3"
echo "相关日志：sudo journalctl -u xinji -n 80 --no-pager"
echo "          sudo tail -n 50 /var/log/nginx/xinji.error.log"
if [ -f "$LOCAL_ENV" ]; then
    echo "处理完后建议删除明文副本：sudo rm -f ${LOCAL_ENV}"
fi
exit 2
