# 心迹回声 · 从零重建（华为云）

目标：照着敲，半小时内重建出一套同规格环境。
占位符：`<新公网IP>` 换成重建后的弹性公网 IP。

## 1. 实际规格（照这个买）

| 项 | 值 |
| --- | --- |
| 区域 | 华北-北京四（cn-north-4） |
| 计费模式 | 按需 |
| 实例规格 | `s6.large.2`（2 vCPU / 4 GiB） |
| 镜像 | Ubuntu 22.04 Server 64bit（x86_64） |
| 系统盘 | 高 IO，40 GB |
| 公网 | 弹性公网 IP，按需、按带宽计费，10 Mbit/s |
| 安全组入方向 | TCP 22，源地址=自己的公网 IP/32；TCP 8080，源地址 `0.0.0.0/0` |
| 安全组出方向 | 默认全部放行（pip、edge-tts 需要出网） |

## 2. 运行架构

```text
浏览器 → :8080 nginx → /static/ 直接返回（含视频，支持 Range）
                     → 其他请求反代 127.0.0.1:8000 → gunicorn（systemd 单元 xinji，3 worker + gthread）
```

| 路径 | 用途 |
| --- | --- |
| `/opt/xinji/main` | 代码（入口 `app.py` 的 `app`，gunicorn 用 `wsgi:app`） |
| `/opt/xinji/venv` | Python 虚拟环境 |
| `/var/lib/xinji/submissions.db` | SQLite 数据库 |
| `/etc/xinji/xinji.env` | 环境变量（systemd `EnvironmentFile`，权限 600） |
| `/etc/nginx/sites-available/xinji.conf` | nginx 站点配置 |
| `/etc/systemd/system/xinji.service` | gunicorn 的 systemd 单元 |

## 3. 重建顺序

### 3.1 买机器

按第 1 节规格购买。安全组先加两条入方向：`22` 限自己 IP、`8080` 对 `0.0.0.0/0`。买完记下公网 IP。

### 3.2 本地打包上传（Windows PowerShell）

```powershell
cd d:\Desktop\心迹回声-trae\20261116-main-Trae
tar -czf xinji-main.tgz --exclude=main/.env --exclude=*/__pycache__ --exclude=main/data/tts_cache --exclude=main/data/submissions.db main
scp xinji-main.tgz root@<新公网IP>:/tmp/
```

服务器上解压：

```bash
sudo mkdir -p /opt/xinji
sudo tar -xzf /tmp/xinji-main.tgz -C /opt/xinji
```

### 3.3 第一层：应用跑在 8080

```bash
sudo bash /opt/xinji/main/deploy/install.sh
```

看到 `http://<新公网IP>:8080` 能打开首页再往下。

### 3.4 第二层：nginx + systemd

```bash
sudo bash /opt/xinji/main/deploy/install2.sh
```

### 3.5 配置地图 Key / 朗读

本地 `.env` 上传成约定文件名：

```powershell
scp "d:\Desktop\心迹回声-trae\20261116-main-Trae\main\.env" root@<新公网IP>:/tmp/xinji.local.env
```

```bash
sudo bash /opt/xinji/main/deploy/sync-env.sh
```

如果恢复的是旧机的 `xinji.env` 备份（第 5 节），可以跳过这一步，直接：

```bash
sudo tar -xzf /tmp/xinji-env.tgz -C /tmp
sudo install -m 600 /tmp/xinji.env /etc/xinji/xinji.env
sudo sed -i "s#^SITE_BASE_URL=.*#SITE_BASE_URL=http://<新公网IP>:8080#" /etc/xinji/xinji.env
sudo systemctl restart xinji
```

注意：恢复旧 `xinji.env` 会沿用旧的后台密码，`ADMIN_PASSWORD` 不会再打印；忘了就 `sudo grep '^ADMIN_PASSWORD=' /etc/xinji/xinji.env` 看一眼（别外传）。

### 3.6 恢复数据库

```powershell
scp "xinji-db.tgz" root@<新公网IP>:/tmp/
```

```bash
sudo systemctl stop xinji
sudo tar -xzf /tmp/xinji-db.tgz -C /var/lib/xinji
sudo chown -R xinji:xinji /var/lib/xinji
sudo systemctl start xinji
```

### 3.7 校验

按第 7 节清单逐项点。命令行快速看一眼：

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/map
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/globe
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/dialogue
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/contribute
sudo systemctl is-active xinji nginx
```

如果提示 `curl: command not found`：`sudo apt-get install -y curl`。

## 4. `/etc/xinji/xinji.env` 必须存在的键（只列键名）

| 键 | 用途 |
| --- | --- |
| `SECRET_KEY` | 会话签名；缺失或更换会让所有人重新登录 |
| `ADMIN_USERNAME` | 后台用户名（默认 `admin`） |
| `ADMIN_PASSWORD` | 后台密码；只在首次生成时打印一次 |
| `DATA_DIR` | 数据目录，指向 `/var/lib/xinji` |
| `TRUST_PROXY` | 设 `1`，让应用信任 nginx 传来的真实 IP（限流要用） |
| `SESSION_COOKIE_SECURE` | HTTP 访问时设 `0`，否则登录 Cookie 不下发 |
| `FLASK_DEBUG` | 设 `0`，不要开调试 |
| `SITE_BASE_URL` | 站点对外地址，`http://<公网IP>:8080` |
| `AMAP_KEY` | 高德 Web 端 JS API Key，地图页模板变量 |
| `AMAP_SECURITY_CODE` | 高德 JS API 2.0 安全密钥，缺了会报 `INVALID_USER_SCODE` |
| `TTS_PROVIDER` | 设 `edge` 才启用云端朗读；不设等于 `none`，回落浏览器语音 |
| `TTS_MAX_CONCURRENCY` | 可选，同时合成的上限，默认值即可 |
| `TTS_TIMEOUT` | 可选，单次合成超时，默认值即可 |
| `TTS_CACHE_MAX_MB` | 可选，TTS 缓存上限，默认值即可 |

不要放 `LLM_API_KEY`（对话只认访客自己在浏览器里填的 Key）；edge-tts 不需要 `TTS_API_KEY`。

## 5. 释放前必须备份

| 备份对象 | 备份命令 | 恢复位置 |
| --- | --- | --- |
| 数据库 | `sudo bash -c 'cd /var/lib/xinji && tar -czf /tmp/xinji-db.tgz submissions.db*'` | 解压到 `/var/lib/xinji`，再 `chown -R xinji:xinji /var/lib/xinji` |
| 环境变量 | `sudo tar -czf /tmp/xinji-env.tgz -C /etc/xinji xinji.env` | 解压后把 `xinji.env` 放回 `/etc/xinji/`，`chmod 600` |

下载到本地（Windows PowerShell，先建好目录）：

```powershell
scp "root@1.92.74.23:/tmp/xinji-db.tgz" "d:\Desktop\"
scp "root@1.92.74.23:/tmp/xinji-env.tgz" "d:\Desktop\"
```

说明：

- `xinji.env` 里有密钥和后台密码，别进 Git、别发群里。
- 数据库按上面的方式先打包，避免直接拷贝 WAL 中的半成品；介意停机就先 `sudo systemctl stop xinji` 再打包。
- 可选：`/opt/xinji/main/data/tts_cache` 不用备份，重建后会自动重新合成；人物包、`voice_map.json` 都在代码包里。

## 6. 释放顺序

1. 按第 5 节备份，并把两个 tgz 下载到本地，确认文件大小正常。
2. 华为云控制台 → 弹性云服务器 → 找到实例 → 删除。
3. 删除弹窗里**勾选**：释放挂载的云硬盘、释放绑定的弹性公网 IP。
4. 到「弹性公网 IP」列表确认没有残留的未绑定 EIP。
5. 到「云硬盘」列表确认没有残留的按需磁盘 / 快照。
6. 到「费用中心 → 待还款 / 账单」确认没有新的按需资源在计费。

注意：

- **只关机不停计费**，实例、云硬盘、EIP 都会继续算钱，必须删除/释放。
- 不勾选释放 EIP，IP 会留着继续计费；不勾选释放云硬盘，磁盘会变成按需云硬盘继续计费。
- 释放后公网 IP 会变，重建后访问地址是新的 `<新公网IP>`，之前分享出去的链接要一起换。
- 有自定义镜像/快照的话，去「镜像服务」「云硬盘快照」里一并删掉，否则也会计费。

## 7. 验收清单

| # | 检查项 | 地址 | 通过标准 |
| --- | --- | --- | --- |
| 1 | 首页 | `/` | 能打开；首页视频有播放/暂停且循环；字体正常 |
| 2 | 人生地图 | `/map` | 地图有底图；人物节点、路线、流动箭头正常；搜索能出结果 |
| 3 | 3D 地图 | `/globe` | 能旋转缩放；节点和连线正常 |
| 4 | 心声对话 | `/dialogue` | 人物名单、筛选可用；发一句话能逐字回复 |
| 5 | 朗读音色 | `/dialogue` | 点朗读是人物预设音色，不是浏览器机械音；同一时刻只有一条在播 |
| 6 | 手机端 | `/dialogue` | 手机用流量打开；名单抽屉能拉出/收起；朗读正常 |
| 7 | 投稿多节点 | `/contribute` | 默认至少两组「时间/地点/故事」，能增删；提交成功；缺字段有贴字段提示 |
| 8 | 后台 | `/admin/login` | 用 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 登录；`/admin` 能看到投稿并审核 |
| 9 | 静态资源 | 任意页 | 图片、视频、CSS 都 200；视频能拖动进度（Range 正常） |
| 10 | 服务 | — | `systemctl is-active xinji nginx` 都是 active |
