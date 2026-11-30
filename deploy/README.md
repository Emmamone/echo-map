# 心迹回声 · 华为云临时部署清单（2 天）

目标：华为云大陆机房、域名未备案、用「公网 IP:8080」访问，跑两天左右就释放。
本目录只放部署配置，**不涉及任何业务代码改动**。

| 文件 | 放到服务器哪里 | 作用 |
| --- | --- | --- |
| `nginx.conf` | `/etc/nginx/sites-available/xinji.conf` | 监听 8080，反代到 127.0.0.1:8000，静态直出 |
| `xinji.service` | `/etc/systemd/system/xinji.service` | gunicorn 常驻、开机自启 |
| `backup.sh` | `/opt/xinji/main/deploy/backup.sh` | SQLite 热备，保留最近 6 份 |
| `README.md` | 本文件 | 从零到能访问的步骤 |

和项目实际对得上的几个事实（写配置前已核对过）：

- 项目根目录是 `main`，入口是 `app.py` 里的 `app`，另有一个 `wsgi.py` 只做 `from app import app`；本方案用 `wsgi:app`。
- 依赖见 `main/requirements.txt`：`flask`、`python-dotenv`、`edge-tts`，`gunicorn` 只在非 Windows 安装，Linux 上会装上。
- 静态目录 `main/static` 实测 **214.8 MB**，其中 `sushi-full.mp4` 52.3 MB、`zhenghe-full.mp4` 34.5 MB、`curie-full.mp4` 19.2 MB，其余人物短片 2–4.5 MB。
- 投稿存 SQLite（WAL 模式），默认在 `main/data/submissions.db`；本方案用 `DATA_DIR=/var/lib/xinji` 把它挪到独立目录，备份和清理都方便。
- 人物包 `main/persona_packs/` 共 179 个、约 0.8 MB，必须一起上传，否则「心声对话」名单是空的。
- `main/调研/` 目录里有 CSV 和截图，`/research` 页面要读，别漏。
- 云端朗读默认关闭（`TTS_PROVIDER=none`）；打开 `edge` 后需要服务器能访问外网。对话本身也是「服务器出网请求模型」，同样需要外网。

---

## 0. 端口与备案的前提

- 未备案只能用 IP 访问，且不要监听 80/443；本方案对外只开 **8080**。
- 华为云大陆节点对未备案站点的 80/443 有拦截，8080 一般可用；若个别地区仍被拦，只能换端口（改 Nginx 的 `listen`、安全组和 `SITE_BASE_URL`，其余不变）。
- 全程是 HTTP，所以 `SESSION_COOKIE_SECURE` 必须保持 `0`，否则管理员登录不上。

## 1. 买机器

- 计费方式：**按需计费**（用完直接删，不买包年）。
- 规格：2 核 4G，Ubuntu Server 22.04（自带 Python 3.10，满足 Flask 3）。
- 系统盘：40G 够用（代码 + 静态 215MB + 人物包 0.8MB + SQLite 很小）。
- 带宽：先看第 2 节的判断，2 天短期建议「按流量计费」并把带宽上限设高一些（如 20–50 Mbps），避免首屏视频把人卡走。

### 带宽与视频加载时长怎么判断

按理论速率算（1 Mbps ≈ 0.125 MB/s，实际打八折）：

| 带宽 | 实际速度 | 52.3MB 长视频 | 34.5MB 视频 | 19.2MB 视频 |
| --- | --- | --- | --- | --- |
| 5 Mbps | ~0.5 MB/s | ~105 秒 | ~69 秒 | ~38 秒 |
| 10 Mbps | ~1.0 MB/s | ~52 秒 | ~35 秒 | ~19 秒 |
| 20 Mbps | ~2.0 MB/s | ~26 秒 | ~17 秒 | ~10 秒 |
| 50 Mbps | ~5.0 MB/s | ~10 秒 | ~7 秒 | ~4 秒 |

首页/人物页如果会自动播放这些长视频，5 Mbps 基本不能看，20 Mbps 起比较稳。
上线后实测一条：

```bash
curl -o /dev/null -w '平均速度 %{speed_download} B/s，耗时 %{time_total}s\n' \
  http://<公网IP>:8080/static/video/sushi-full.mp4
```

若「速度」远低于带宽理论值，先看是不是手机信号/跨境链路问题；视频本身没做 faststart 的话，浏览器要等尾部 moov 才能播，这种是素材问题，两天临时部署建议直接接受，不要为它改代码。

## 2. 安全组

入方向只留两条：

| 协议/端口 | 源地址 | 用途 |
| --- | --- | --- |
| TCP 22 | 你的公网 IP/32 | SSH，别开 0.0.0.0/0 |
| TCP 8080 | 0.0.0.0/0 | 站点访问 |

出方向保持默认全通（对话、朗读都要出网）。不要开 80、443、8000。

## 3. 登录服务器，装系统依赖

```bash
ssh root@<公网IP>

apt update
apt install -y python3-venv python3-pip nginx sqlite3 rsync

# 确认 8080 没被占用
ss -lntp | grep 8080 || echo "8080 空闲"

# 如果开了 ufw，放行（没开就不用管）
ufw status
```

## 4. 本地打包并上传

在 Windows 的 PowerShell 里，从项目根目录打包（排除本地密钥、缓存和运行期数据）：

```powershell
cd d:\Desktop\心迹回声-trae\20261116-main-Trae

tar -czf xinji-main.tgz `
  --exclude=main/.env `
  --exclude=main/__pycache__ `
  --exclude=main/data/submissions.db `
  --exclude=main/data/submissions.db-wal `
  --exclude=main/data/submissions.db-shm `
  --exclude=main/data/tts_cache `
  --exclude=main/data/local `
  --exclude=main/tests `
  main

scp xinji-main.tgz root@<公网IP>:/tmp/
```

说明：

- `main/.env` 里有你本机的 Key，**不要上传**；服务器上的配置统一写到 `/etc/xinji/xinji.env`。
- 想把本地已发布的投稿一起带上去，就别排除 `main/data/submissions.db`（注意 WAL 文件也要一起，或者先在本地跑一次 `sqlite3 main/data/submissions.db ".backup sub.db"` 再上传 `sub.db`）。
- `main/调研/`、`main/persona_packs/` 要保留，页面依赖它们。

### 只想先做第一层验证（只看首页）

不装 Nginx、不配 systemd，用 `deploy/install.sh` 把应用直接跑在 8080 上。

Windows 上最短的打包上传（排除本地密钥、缓存、TTS 缓存）：

```powershell
cd d:\Desktop\心迹回声-trae\20261116-main-Trae
tar -czf xinji-main.tgz --exclude=main/.env --exclude=*/__pycache__ --exclude=main/data/tts_cache main
scp xinji-main.tgz root@<公网IP>:/tmp/
```

粘脚本前，先在服务器上解压（一条命令）：

```bash
sudo mkdir -p /opt/xinji && sudo tar -xzf /tmp/xinji-main.tgz -C /opt/xinji
```

然后粘这一行，剩下它自己做：

```bash
sudo bash /opt/xinji/main/deploy/install.sh
```

脚本会装 `python3-venv`/`python3-pip`、建 `/opt/xinji/venv`、装 `requirements.txt`、用 gunicorn 绑 `0.0.0.0:8080` 在后台运行，跑完打印访问地址、临时后台账号、日志路径和停止命令。`/tmp/xinji-main.tgz` 已上传但忘了解压也能跑：脚本发现找不到 `app.py` 会自动解压。

## 5. 服务器目录与解压

```bash
useradd --system --home /opt/xinji --shell /usr/sbin/nologin xinji

mkdir -p /opt/xinji /var/lib/xinji /etc/xinji /var/backups/xinji
tar -xzf /tmp/xinji-main.tgz -C /opt/xinji

# 中文目录名（调研、心声对话）确认没乱码
ls /opt/xinji/main
ls /opt/xinji/main/static/video

chown -R xinji:xinji /opt/xinji
mkdir -p /opt/xinji/main/data/tts_cache
chown -R xinji:xinji /opt/xinji/main/data/tts_cache /var/lib/xinji /var/backups/xinji
```

`static` 下文件要让 nginx 的 worker 能读（默认 644 目录 755 即可，`tar` 解出来一般没问题）。

## 6. 建虚拟环境装依赖

```bash
sudo -u xinji python3 -m venv /opt/xinji/venv
sudo -u xinji /opt/xinji/venv/bin/pip install -U pip
sudo -u xinji /opt/xinji/venv/bin/pip install -r /opt/xinji/main/requirements.txt \
  -i https://mirrors.huaweicloud.com/repository/pypi/simple

# 确认 gunicorn 装上了（requirements 里按平台判断，Linux 会装）
/opt/xinji/venv/bin/gunicorn --version
```

## 7. 写环境变量文件

先生成会话密钥和管理员密码哈希：

```bash
openssl rand -hex 32          # 记下来，填到 SECRET_KEY

sudo -u xinji /opt/xinji/venv/bin/python -c \
  "from werkzeug.security import generate_password_hash; print(generate_password_hash('你的管理员密码'))"
```

创建 `/etc/xinji/xinji.env`：

```ini
TZ=Asia/Shanghai
SECRET_KEY=上一步生成的随机串
DATA_DIR=/var/lib/xinji
SITE_BASE_URL=http://<公网IP>:8080
FLASK_DEBUG=0

# 在 Nginx 后面，必须开，否则限流和 IP 指纹拿到的是 127.0.0.1
TRUST_PROXY=1
# 纯 HTTP 部署，这里必须是 0
SESSION_COOKIE_SECURE=0

ADMIN_USERNAME=admin
# 不填会退回默认初始密码 111111111111，公网绝对不能这样
ADMIN_PASSWORD_HASH=上一步生成的哈希
ADMIN_SESSION_HOURS=2

# 投稿上限：表单是纯文本，2MB 足够；Nginx 侧留了 8m 余量
MAX_CONTENT_LENGTH=2097152
SUBMISSIONS_PER_HOUR=5

# 高德地图：不填 /map 页面地图出不来
AMAP_KEY=你的高德Web端Key
AMAP_SECURITY_CODE=你的安全密钥

# 心声对话：Key 由访客自己在页面里填，这里只配接口地址
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat

# 云端朗读：要服务器能出网才开；不开也能用浏览器朗读
TTS_PROVIDER=edge
TTS_MAX_CONCURRENCY=3
```

```bash
chmod 600 /etc/xinji/xinji.env
chown root:root /etc/xinji/xinji.env
```

## 8. 装 Nginx 配置

```bash
cp /opt/xinji/main/deploy/nginx.conf /etc/nginx/sites-available/xinji.conf
ln -sf /etc/nginx/sites-available/xinji.conf /etc/nginx/sites-enabled/xinji.conf

# 默认站点只监听 80，留着也不影响，但删掉更干净
rm -f /etc/nginx/sites-enabled/default

nginx -t
systemctl reload nginx
```

`nginx.conf` 里 `/static/` 的 `alias` 是 `/opt/xinji/main/static/`；如果你没放在 `/opt/xinji`，三处路径要一起改：alias、`xinji.service` 的 `WorkingDirectory`、`EnvironmentFile` 不用改但要对应。

## 9. 装 systemd 单元

```bash
cp /opt/xinji/main/deploy/xinji.service /etc/systemd/system/xinji.service

# Windows 编辑过的文件可能是 CRLF，先转掉，否则 systemd 会报 "Invalid argument"
sed -i 's/\r$//' /etc/systemd/system/xinji.service
sed -i 's/\r$//' /opt/xinji/main/deploy/backup.sh
chmod +x /opt/xinji/main/deploy/backup.sh

systemctl daemon-reload
systemctl enable --now xinji
systemctl status xinji --no-pager
```

看到 `Active: active (running)` 后确认监听的是本地回环：

```bash
ss -lntp | grep 8000     # 应该是 127.0.0.1:8000，不是 0.0.0.0
journalctl -u xinji -n 50 --no-pager
```

## 10. 验证清单

服务器本机先过一遍：

```bash
curl -s http://127.0.0.1:8080/healthz
# {"ok":true}

for p in / /map /globe /dialogue /research /contribute /stories /admin/login; do
  printf '%-14s ' "$p"
  curl -s -o /dev/null -w '%{http_code} %{time_total}s\n' "http://127.0.0.1:8080$p"
done
# 全部应为 200
```

静态和视频：

```bash
curl -I http://127.0.0.1:8080/static/video/sushi-full.mp4
# 期望：200、Content-Type: video/mp4、Accept-Ranges: bytes
# 有 Range 才能拖进度；中文目录下的短片在浏览器里点开抽查一条
```

浏览器里逐项点（用 `http://<公网IP>:8080`）：

1. 首页：视频能自动播放，标题字体、统计数字显示正常。
2. 人生地图 `/map`：地图能加载、人物点能点开。地图空白先看浏览器控制台，多半是 `AMAP_KEY` / 安全密钥没填或域名白名单限制。
3. 3D 地图 `/globe`：能转动、人物可切换。
4. 心声对话 `/dialogue`：名单有 179 人；随便点一位，在「模型设置」填自己的 DeepSeek Key，发一句话能逐字回；点朗读有声音（没声音会回落浏览器朗读，属正常）。
5. 投稿 `/contribute`：填两组节点（概要 ≥10 字）、勾选同意、提交成功；再去 `/admin/login` 用刚设的密码登录，审核并发一条，然后 `/stories` 能看到。
6. 手机：关 Wi-Fi、用流量打开 `http://<公网IP>:8080`，重点看首页视频多久出画面、地图拖动是否卡。

服务器出网检查（对话和云端朗读都靠它）：

```bash
curl -s -o /dev/null -w 'deepseek %{http_code}\n' https://api.deepseek.com
curl -s -o /dev/null -w 'edge-tts %{http_code}\n' https://speech.platform.bing.com
# 能返回任意 HTTP 状态码（含 404/403）就说明 DNS/TCP/TLS 通
```

## 11. 备份与定时任务

手动跑一次，确认能生成文件：

```bash
sudo -u xinji /opt/xinji/main/deploy/backup.sh
ls -lh /var/backups/xinji/
```

加定时任务（root 的 crontab）：

```bash
sudo crontab -e
# 追加一行：
17 3 * * * /opt/xinji/main/deploy/backup.sh >> /var/log/xinji-backup.log 2>&1
```

脚本用 `sqlite3 .backup` 在线备份，备份完做 `PRAGMA integrity_check`，校验通过才落盘；默认保留最近 6 份（`XINJI_KEEP` 可改）。改了 `DATA_DIR` 的话用 `XINJI_DB` 指到实际数据库路径。

## 12. 常见问题

| 现象 | 先查什么 |
| --- | --- |
| 浏览器 502 | `systemctl status xinji`；`journalctl -u xinji -n 100`；`ss -lntp \| grep 8000` |
| 对话几分钟后 502 | Nginx `proxy_read_timeout` 与 gunicorn `--timeout` 都是 200s，项目里模型请求客户端超时是 180s（`persona/llm.py`），前一层比它多留 20s 余量，不会先掐断 |
| 上传投稿 413 | Flask 的 `MAX_CONTENT_LENGTH`（默认 2MB）先拦；页面文案写死「不能超过 2MB」 |
| 静态 404 | `alias` 路径末尾斜杠、`/opt/xinji/main/static` 权限、文件是否真的传上来 |
| 视频不播 / 无画面 | `curl -I` 看 Content-Type 是否 `video/mp4`；Nginx 是否漏了 `include mime.types;`；手机端解码能力 |
| 管理员登录不上 | `SESSION_COOKIE_SECURE` 是否为 1（HTTP 下必须 0）；`ADMIN_PASSWORD_HASH` 有没有填错 |
| 对话报「连不上」 | 服务器出网；`LLM_BASE_URL` 是否可达；访客 Key 是否填了 |
| 朗读一直回落浏览器 | `TTS_PROVIDER=edge` 是否设置、`edge-tts` 是否装上、服务器能否出网 |
| 中文视频名 404 | 确认是浏览器访问而不是手拼 URL；`ls` 看文件名是否为 UTF-8 正常显示 |
| 日志里出现 Key | 不应该。Nginx 用了自定义 `log_format`，只记方法/URI/状态码，不记请求头 |

## 13. 释放顺序（两天后）

**先导数据，再删机器**，顺序反了数据就没了。

1. 导出数据：
   ```bash
   sudo -u xinji /opt/xinji/main/deploy/backup.sh
   scp root@<公网IP>:/var/backups/xinji/submissions-*.db.gz .
   ```
   另外在后台 `/admin/export.csv` 导一份 CSV（带 BOM，Excel 可直接打开）。
   需要留配置的话：`scp root@<公网IP>:/etc/xinji/xinji.env ./`（含密钥，保管好，用完删）。
2. 停服务（可选，纯粹为了干净）：
   ```bash
   systemctl disable --now xinji
   systemctl stop nginx
   ```
3. 华为云控制台删除**实例**（ECS）。注意：关机 ≠ 停止计费，按需实例关机仍收云硬盘和公网 IP 的钱，必须「删除」。
4. 云硬盘：删除实例时勾选一并删除系统盘；单独挂的数据盘要在「云硬盘」里手动删。
5. 公网 IP（EIP）：在「弹性公网 IP」里先**解绑**再**释放**，只解绑不释放会继续按小时计费。
6. 清掉为这次临时开的**安全组**规则/安全组、以及可能产生的**快照/备份存储库**。
7. 去「费用中心 → 按需资源」确认没有残留计费项。

## 14. 已知限制（不改代码就接受）

- HTTP + IP 访问，没有 TLS，浏览器会提示「不安全」；会话 Cookie 只能明文传。
- 未备案只适合临时演示，不适合长期对外。
- 站点内限流（对话 40 条/5 分钟、TTS 12 次/分钟、登录失败 5 次）存在各 worker 内存里，3 个 worker 各自计数，实际额度约为显示值的 3 倍——临时部署够用。
- 管理员登录限流、对话限流都依赖 `TRUST_PROXY=1` 拿到真实 IP，没开会把所有访问算成 127.0.0.1。
