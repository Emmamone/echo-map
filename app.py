# -*- coding: utf-8 -*-
"""心迹回声 · Flask 演示服务

运行：在 main/ 目录下执行  python app.py
访问：http://127.0.0.1:5000
"""
import csv
import datetime
import hashlib
import io
import os
import re
import sys
import threading
import time
from collections import Counter

# 保证无论从哪里启动都能正确 import 子模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix

import auth
import config
import notifications
import security
from data import avatars as avatar_map
from data import submissions as submission_store
from data.characters import all_characters, get_character
from data.groups import build_groups
from data.on_this_day import all_on_this_day, get_on_this_day
from config import AMAP_KEY, AMAP_SECURITY_CODE, llm_enabled
from persona import registry as dlg_registry
from persona import store as dlg_store
from persona import chat as dlg_chat
from persona import llm as dlg_llm
from persona import tts as dlg_tts

app = Flask(__name__)
app.config.update(
    SECRET_KEY=security.load_secret_key(),
    MAX_CONTENT_LENGTH=config.MAX_CONTENT_LENGTH,
    SESSION_COOKIE_NAME="xinji_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=config.SESSION_COOKIE_SECURE,
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=config.ADMIN_SESSION_HOURS),
)
if config.TRUST_PROXY:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

CHARACTERS = all_characters()
WORK_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '调研')


def _avatar_url(pid):
    """人物头像的静态地址；没有对应头像时返回空串，由前端回退到占位显示。"""
    path = avatar_map.static_path(pid)
    return url_for('static', filename=path) if path else ''


# CSS/JS 走 nginx 的 30 天长缓存，文件更新后必须换 URL 才能让老访客拿到新版本。
# 版本串按文件内容计算，内容一变 URL 就变；文件没变时复用缓存结果，避免每次请求都读盘。
_ASSET_VERSION_CACHE = {}


def _asset_version(filename):
    full = os.path.join(app.static_folder, filename)
    try:
        stat = os.stat(full)
    except OSError:
        return ''
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _ASSET_VERSION_CACHE.get(full)
    if cached and cached[0] == key:
        return cached[1]
    digest = hashlib.sha1()
    with open(full, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    version = digest.hexdigest()[:10]
    _ASSET_VERSION_CACHE[full] = (key, version)
    return version


@app.template_global()
def asset_url(filename):
    """带内容哈希的静态地址：用于需要随文件更新而自动失效的 CSS/JS。"""
    version = _asset_version(filename)
    if not version:
        return url_for('static', filename=filename)
    return url_for('static', filename=filename, v=version)


LOGIN_LIMITER = security.LoginLimiter()


def _read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8-sig') as fh:
        return list(csv.DictReader(fh))


# 「上线核对」用的离线脚本作答：只读人物卡里的转折 / 对话脚本，不发网络请求。
_TP_TRIGGER = ['转折', '最大', '命运', '改变', '低谷', '难忘', '最难受', '最难的']


def _soft(text, kw):
    if not kw:
        return False
    if kw in text:
        return True
    if len(kw) >= 2:
        return all(ch in text for ch in kw)
    return False


def _script_reply(char, message):
    """按人物卡脚本回一条话；找不到就用默认心声。"""
    msg = (message or '').strip()
    if not msg:
        return char.get('default_reply') or ''
    for tp in char.get('turning_points') or []:
        if _soft(msg, tp.get('title') or '') or any(k in msg for k in _TP_TRIGGER):
            return f"{tp.get('title', '')}，是我人生一道分水岭。{tp.get('desc', '')}"
    for item in char.get('dialogue') or []:
        if any(_soft(msg, kw) for kw in (item.get('keywords') or [])):
            return item.get('reply') or ''
    return char.get('default_reply') or ''


@app.route('/favicon.ico')
def favicon():
    # 旧浏览器会直接请求 /favicon.ico，统一指到已裁好的站点图标，避免 404
    return redirect(url_for('static', filename='img/logo/favicon.png'))


@app.route('/splash')
def splash_page():
    # 启动页是纯静态单文件；入口判断放在首页脚本里，后退/刷新不会重复触发
    response = send_from_directory(app.static_folder, 'splash.html')
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/')
def home():
    return render_template('home.html', active='home', characters=CHARACTERS,
                           avatar_url=_avatar_url)


@app.route('/map', strict_slashes=False)
def map_page():
    return render_template(
        'map.html', active='map',
        amap_key=AMAP_KEY, amap_security_code=AMAP_SECURITY_CODE,
    )


@app.route('/globe', strict_slashes=False)
def globe_page():
    return render_template('globe.html', active='globe')


@app.route('/dialogue')
def dialogue_page():
    return render_template('dialogue.html', active='dialogue')


@app.route('/research')
def research_page():
    return render_template('research.html', active='research')


@app.route('/research/shot/<path:filename>')
def research_shot(filename):
    return send_from_directory(os.path.join(WORK_DIR, 'screenshots'), filename)


@app.route('/api/research')
def api_research():
    log_rows = _read_csv(os.path.join(WORK_DIR, '采集日志.csv'))
    mention_rows = _read_csv(os.path.join(WORK_DIR, '人物提及统计.csv'))
    priority_path = os.path.join(WORK_DIR, '候选人优先级.csv')
    priority_rows = _read_csv(priority_path)

    rows = [{
        'name': row.get('人物'),
        'era': row.get('时代'),
        'region': row.get('地理'),
        'field': row.get('领域'),
        'gender': row.get('性别'),
        'political': row.get('政治身份') == '是',
        'status': row.get('状态'),
    } for row in priority_rows]

    char_index = {c['name']: c for c in CHARACTERS}
    row_index = {row.get('人物'): row for row in priority_rows}
    online_total = sum(row.get('状态') == '已上线' for row in priority_rows)
    excluded_total = sum(str(row.get('状态', '')).startswith('排除') for row in priority_rows)

    def group_traits(members):
        """每组「共性」：只用候选表里真实存在的时代 / 地域 / 领域重复值。"""
        out = []
        for key, label in (('era', '时代'), ('region', '地域'), ('field', '领域')):
            counts = Counter(member[key] for member in members)
            values = [{'value': value, 'count': count}
                      for value, count in counts.most_common() if count >= 2]
            out.append({'key': key, 'label': label, 'values': values})
        return out

    plan_groups = []
    for group in build_groups(priority_rows, char_index):
        members = []
        for name in group['members']:
            row = row_index.get(name) or {}
            char = char_index.get(name)
            members.append({
                'name': name,
                'era': row.get('时代') or '未标注',
                'region': row.get('地理') or '未标注',
                'field': row.get('领域') or '未标注',
                'gender': row.get('性别') or '未标注',
                'on_site': bool(char),
                'turnings': len(char.get('turning_points', [])) if char else 0,
                'locations': len(char.get('locations', [])) if char else 0,
                'dialogues': len(char.get('dialogue', [])) if char else 0,
            })

        on_site_n = sum(m['on_site'] for m in members)
        checks = [
            {'label': '人物库可访问', 'ok': all(m['on_site'] for m in members),
             'value': f"{on_site_n}/{len(members)} 在人物库"},
            {'label': '转折故事 ≥2 条', 'ok': all(m['turnings'] >= 2 for m in members),
             'value': f"最少 {min(m['turnings'] for m in members)} 条"},
            {'label': '轨迹地点 ≥4 个', 'ok': all(m['locations'] >= 4 for m in members),
             'value': f"最少 {min(m['locations'] for m in members)} 个"},
            {'label': '对话脚本 ≥2 组', 'ok': all(m['dialogues'] >= 2 for m in members),
             'value': f"最少 {min(m['dialogues'] for m in members)} 组"},
        ]
        if on_site_n == len(members):
            status = '已上线'
        elif on_site_n:
            status = '部分上线'
        else:
            status = '未上线'

        plan_groups.append({
            'id': group['id'],
            'name': group['name'],
            'status': status,
            'members_detail': members,
            'checks': checks,
            'completed': all(c['ok'] for c in checks),
            'traits': group_traits(members),
        })

    # 「已上线」可验证定义：页面能打开 + 转折故事 ≥2 条 + 对话能应答，逐人实跑一次。
    failures = []
    for char in CHARACTERS:
        problems = []
        if not char.get('id') or get_character(char['id']) is None:
            problems.append('按 id 取不到记录，页面打不开')
        turnings = len(char.get('turning_points') or [])
        if turnings < 2:
            problems.append(f'转折故事 {turnings} 条（要求 ≥2）')
        try:
            message = ''
            if not llm_enabled() and char.get('dialogue'):
                keywords = char['dialogue'][0].get('keywords') or []
                message = keywords[0] if keywords else ''
            result = _script_reply(char, message)
            if not result.strip():
                problems.append('对话引擎未返回有效回复')
        except Exception as exc:  # noqa: BLE001
            problems.append(f'对话引擎异常：{exc}')
        if problems:
            failures.append({'name': char.get('name'), 'id': char.get('id'), 'problems': problems})

    eligible = [member for group in plan_groups for member in group['members_detail']]

    return jsonify({
        'meta': {
            'candidates': len(priority_rows),
            'online': online_total,
            'excluded': excluded_total,
            'sources': len(log_rows),
            'shot_ok': sum(row.get('状态') == '成功' for row in log_rows),
            'mention_hit': len(mention_rows),
            'characters': len(CHARACTERS),
            'records': len(CHARACTERS),
            'batches': len(plan_groups),
            'grouped': len(eligible),
        },
        'verification': {
            'total': len(CHARACTERS),
            'passed': len(CHARACTERS) - len(failures),
            'failed': len(failures),
            'failures': failures,
            'criteria': [
                {'label': '页面能打开', 'detail': '每个人物页面都能正常打开，不是空页或报错页'},
                {'label': '转折故事 ≥2 条', 'detail': '每个人物至少有两条人生转折故事'},
                {'label': '对话能应答', 'detail': '对话引擎能返回有效回复'},
            ],
        },
        'plan': {
            'source': '候选表',
            'candidate_total': len(priority_rows),
            'online_total': online_total,
            'excluded_total': excluded_total,
            'grouped': sum(len(g['members_detail']) for g in plan_groups),
        },
        'evidence': [{
            'id': row.get('编号'),
            'source': row.get('来源平台'),
            'topic': row.get('主题'),
            'url': row.get('URL'),
            'status': row.get('状态'),
            'time': row.get('采集时间'),
            'chars': int(row.get('正文字数') or 0),
            'shot': f"/research/shot/{row.get('编号')}.png" if row.get('状态') == '成功' else None,
        } for row in log_rows],
        'mentions': [{
            'name': row.get('人物'),
            'count': int(row.get('合计提及') or 0),
            'sources': int(row.get('出现来源数') or 0),
        } for row in mention_rows[:30]],
        'candidates': rows,
        'groups': plan_groups,
    })


PUBLIC_FIELDS = (
    "person_name",
    "event_title",
    "event_time",
    "location",
    "summary",
    "source",
    "contributor_name",
    "contributor_contact",
)
ADMIN_FORM_FIELDS = (
    "person_name",
    "event_title",
    "event_time",
    "location",
    "summary",
    "source",
    "historical_sources",
    "latitude",
    "longitude",
    "admin_notes",
    "review_note",
)
FIELD_LIMITS = {
    "person_name": 80,
    "event_title": 160,
    "event_time": 100,
    "location": 160,
    "summary": 5000,
    "source": 3000,
    "contributor_name": 60,
    "contributor_contact": 120,
    "historical_sources": 5000,
    "admin_notes": 3000,
    "review_note": 1000,
}
FIELD_LABELS = {
    "person_name": "人物姓名",
    "event_title": "人生转折事件",
    "event_time": "发生时间",
    "location": "发生地点",
    "summary": "故事概要",
    "source": "参考资料",
    "contributor_name": "你的称呼",
    "contributor_contact": "联系方式",
    "historical_sources": "史料核对",
    "admin_notes": "内部备注",
    "review_note": "审核意见",
}
REQUIRED_FIELDS = {
    "person_name": "人物姓名",
    "event_title": "人生转折事件",
    "summary": "故事概要",
    "event_time": "发生时间",
    "location": "发生地点",
}
STATUS_LABELS = {
    "pending": "待审核",
    "approved": "已通过 · 待发布",
    "published": "已发布",
    "rejected": "已退回",
}
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
ADMIN_PAGE_SIZE = 10
STORY_PAGE_SIZE = 9
CSRF_EXEMPT_ENDPOINTS = {
    "api_dialogue_chat",
    "api_dialogue_tts",
}


# ---------- 通用工具 ----------
def _form_values(fields):
    return {field: request.form.get(field, "").strip() for field in fields}


NODE_FIELDS = ("time", "location", "summary")
NODE_FORM_KEYS = ("node_time", "node_location", "node_summary")
NODE_LABELS = {"time": "发生时间", "location": "发生地点", "summary": "故事概要"}
NODE_LIMITS = {"time": 100, "location": 160, "summary": 5000}
MIN_NODES = 2
MAX_NODES = 20


def _empty_nodes():
    return [{"time": "", "location": "", "summary": ""} for _ in range(MIN_NODES)]


def _form_nodes():
    """从表单读取多组「时间 / 地点 / 故事概要」节点，空节点会被丢弃。"""
    if not any(key in request.form for key in NODE_FORM_KEYS):
        return []
    columns = [request.form.getlist(key) for key in NODE_FORM_KEYS]
    nodes = []
    for index in range(max(len(column) for column in columns)):
        node = {
            field: (column[index].strip() if index < len(column) else "")
            for field, column in zip(NODE_FIELDS, columns)
        }
        if any(node.values()):
            nodes.append(node)
    return nodes


def _nodes_error(nodes):
    if len(nodes) < MIN_NODES:
        return "请至少填写两个节点（时间、地点、故事概要），地图上才能把两点连成一段足迹。"
    if len(nodes) > MAX_NODES:
        return f"节点数量过多，一次最多提交 {MAX_NODES} 个节点。"
    for index, node in enumerate(nodes, 1):
        for field in NODE_FIELDS:
            value = node[field]
            if not value:
                return f"第 {index} 个节点没有填写{NODE_LABELS[field]}。"
            if len(value) > NODE_LIMITS[field]:
                return f"第 {index} 个节点的{NODE_LABELS[field]}不能超过 {NODE_LIMITS[field]} 个字符。"
            if CONTROL_CHARS.search(value):
                return "内容包含无法识别的控制字符，请重新填写。"
        if len(node["summary"]) < 10:
            return f"第 {index} 个节点的故事概要太短了，请至少写 10 个字。"
    return ""


def _library_stats():
    """复用人物知识库做首屏社会证明，不新增接口。"""
    people = len(CHARACTERS)
    nodes = sum(len(character.get("locations") or []) for character in CHARACTERS)
    return {"people": people, "nodes": nodes, "is_enough": people >= 30}


def _int_arg(name, default=1):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    return max(1, value)


def _submission_error(data):
    for field, label in REQUIRED_FIELDS.items():
        if not data.get(field):
            return f"请填写{label}。"
    for field, limit in FIELD_LIMITS.items():
        value = data.get(field, "")
        if len(value) > limit:
            return f"{FIELD_LABELS.get(field, field)}不能超过 {limit} 个字符。"
    if len(data.get("summary", "")) < 10:
        return "故事概要太短了，请至少写 10 个字，方便我们理解这段经历。"
    for field, value in data.items():
        if value and CONTROL_CHARS.search(value):
            return "内容包含无法识别的控制字符，请重新填写。"
    return ""


def _coordinates_error(data):
    limits = {"latitude": ("纬度", -90, 90), "longitude": ("经度", -180, 180)}
    for field, (label, minimum, maximum) in limits.items():
        value = data.get(field, "")
        if value == "":
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            return f"{label}必须是数字。"
        if not minimum <= number <= maximum:
            return f"{label}必须在 {minimum} 到 {maximum} 之间。"
    return ""


def _render_admin(status, error="", keyword="", page=1, draft=None):
    if status != "all" and status not in STATUS_LABELS:
        status = "pending"
    page = max(1, page)
    keyword = (keyword or "").strip()[:100]
    records, total = submission_store.query_submissions(
        status=None if status == "all" else status,
        keyword=keyword,
        limit=ADMIN_PAGE_SIZE,
        offset=(page - 1) * ADMIN_PAGE_SIZE,
    )
    total_pages = max(1, (total + ADMIN_PAGE_SIZE - 1) // ADMIN_PAGE_SIZE)
    if page > total_pages:
        page = total_pages
        records, total = submission_store.query_submissions(
            status=None if status == "all" else status,
            keyword=keyword,
            limit=ADMIN_PAGE_SIZE,
            offset=(page - 1) * ADMIN_PAGE_SIZE,
        )
    if draft:
        records = [draft if item["id"] == draft["id"] else item for item in records]
    return render_template(
        "admin.html",
        active="contribute",
        records=records,
        counts=submission_store.counts(),
        current_status=status,
        status_labels=STATUS_LABELS,
        keyword=keyword,
        page=page,
        total=total,
        total_pages=total_pages,
        error=error,
    )


# ---------- 全局钩子 ----------
@app.context_processor
def inject_globals():
    return {
        "csrf_token": security.csrf_token,
        "current_admin": session.get("admin_user", ""),
        "is_admin": bool(session.get("admin_user")),
    }


@app.before_request
def protect_csrf():
    """所有会改变状态的 POST 都校验 CSRF；无状态的对话 API 除外。"""
    if request.method == "POST" and request.endpoint not in CSRF_EXEMPT_ENDPOINTS:
        if not security.validate_csrf():
            return (
                render_template(
                    "error.html",
                    code=400,
                    title="页面已过期",
                    message="表单校验失败，可能是页面停留太久。请返回上一页刷新后重新提交。",
                ),
                400,
            )
    return None


@app.after_request
def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.path.startswith(("/admin", "/contribute/", "/stories/")):
        response.headers["Cache-Control"] = "no-store"
    # 背景音乐与 logo 换页时要秒开，允许浏览器短时间缓存，不影响其他静态资源
    if request.path.startswith(("/static/music/", "/static/img/logo/")):
        response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.errorhandler(404)
def not_found(_error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "not found"}), 404
    return (
        render_template(
            "error.html",
            code=404,
            title="没有找到这个页面",
            message="链接可能已失效，或者这篇故事还没有公开。",
        ),
        404,
    )


@app.errorhandler(413)
def payload_too_large(_error):
    return (
        render_template(
            "error.html",
            code=413,
            title="提交内容过大",
            message="请精简内容后重试，单次提交不能超过 2MB。",
        ),
        413,
    )


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True})


# ---------- 用户投稿 ----------
@app.route("/contribute", methods=["GET", "POST"])
def contribute_page():
    form = {field: "" for field in PUBLIC_FIELDS}
    nodes = _empty_nodes()
    stats = _library_stats()
    error = ""
    if request.method == "POST":
        form = _form_values(PUBLIC_FIELDS)
        nodes = _form_nodes()
        has_node_fields = any(key in request.form for key in NODE_FORM_KEYS)
        if nodes:
            # 首节点同时作为故事库与后台列表展示的主事件
            form["event_time"] = nodes[0]["time"]
            form["location"] = nodes[0]["location"]
            form["summary"] = nodes[0]["summary"]
        if has_node_fields:
            error = _nodes_error(nodes) or _submission_error(form)
        else:
            # 兼容旧版单节点表单提交
            error = _submission_error(form)
        if not error and not request.form.get("consent"):
            error = "请勾选同意投稿与审核说明。"
        # 蜜罐字段：正常用户看不到，机器人往往会填写
        if not error and request.form.get("website"):
            error = "提交失败，请稍后重试。"
        ip_hash = security.hash_ip(security.client_ip())
        if not error and submission_store.count_recent_by_ip(ip_hash) >= config.SUBMISSIONS_PER_HOUR:
            error = "提交过于频繁，请稍后再试。"
        if not error:
            record = submission_store.add_submission(
                {
                    **form,
                    "nodes": nodes,
                    "consent": True,
                    "ip_hash": ip_hash,
                    "user_agent": request.headers.get("User-Agent", "")[:300],
                }
            )
            notifications.notify_new_submission(record)
            return redirect(url_for("contribute_success", submission_id=record["id"], new=1))
        return (
            render_template(
                "contribute.html",
                active="contribute",
                form=form,
                nodes=nodes or _empty_nodes(),
                stats=stats,
                error=error,
                consent=bool(request.form.get("consent")),
            ),
            400,
        )
    return render_template(
        "contribute.html",
        active="contribute",
        form=form,
        nodes=nodes,
        stats=stats,
        error="",
        consent=False,
    )


@app.route("/contribute/<submission_id>")
def contribute_success(submission_id):
    record = submission_store.get_submission(submission_id)
    if not record:
        abort(404)
    return render_template(
        "contribute_success.html",
        active="contribute",
        record=record,
        is_new=request.args.get("new") == "1",
        status_labels=STATUS_LABELS,
    )


# ---------- 管理员登录 ----------
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("admin_user"):
        return redirect(url_for("admin_page"))
    next_url = security.safe_next_url(request.values.get("next", ""))
    error = ""
    if request.method == "POST":
        ip = security.client_ip()
        allowed, retry_after = LOGIN_LIMITER.allow(ip)
        if not allowed:
            minutes = max(1, retry_after // 60)
            return (
                render_template(
                    "admin_login.html",
                    error=f"登录尝试过于频繁，请约 {minutes} 分钟后再试。",
                    next_url=next_url,
                    username=request.form.get("username", ""),
                ),
                429,
            )
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if auth.verify_password(username, password):
            auth.login_user(username)
            LOGIN_LIMITER.reset(ip)
            flash("登录成功，欢迎回来。", "success")
            return redirect(next_url or url_for("admin_page"))
        LOGIN_LIMITER.fail(ip)
        error = "账号或密码不正确。"
    return render_template(
        "admin_login.html",
        error=error,
        next_url=next_url,
        username=request.form.get("username", "") if request.method == "POST" else "",
    )


@app.post("/admin/logout")
@auth.login_required
def admin_logout():
    auth.logout_user()
    flash("已安全退出登录。", "success")
    return redirect(url_for("admin_login"))


@app.route("/admin/password", methods=["GET", "POST"])
@auth.login_required
def admin_password():
    managed = auth.password_managed_by_env()
    error = ""
    if request.method == "POST":
        if managed:
            error = "当前密码由环境变量管理，请修改 ADMIN_PASSWORD 或 ADMIN_PASSWORD_HASH 后重启服务。"
        else:
            current = request.form.get("current_password", "")
            new_password = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            if not auth.verify_password(session.get("admin_user", ""), current):
                error = "当前密码不正确。"
            elif len(new_password) < 10:
                error = "新密码至少需要 10 个字符。"
            elif new_password != confirm:
                error = "两次输入的新密码不一致。"
            else:
                auth.set_password(new_password)
                flash("密码已更新，请妥善保管。", "success")
                return redirect(url_for("admin_page"))
    return render_template(
        "admin_password.html",
        active="contribute",
        error=error,
        managed=managed,
    )


# ---------- 管理员审稿 ----------
@app.route("/admin")
@auth.login_required
def admin_page():
    status = request.args.get("status", "pending")
    keyword = request.args.get("q", "")
    page = _int_arg("page", 1)
    return _render_admin(status=status, keyword=keyword, page=page)


@app.post("/admin/submissions/<submission_id>")
@auth.login_required
def admin_submission(submission_id):
    record = submission_store.get_submission(submission_id)
    if not record:
        abort(404)

    action = request.form.get("action", "save")
    data = _form_values(ADMIN_FORM_FIELDS)
    error = _submission_error(data) or _coordinates_error(data)

    updates = {field: data[field] for field in ADMIN_FORM_FIELDS}
    now = submission_store.now_display()
    message = "投稿已保存。"
    if not error:
        if action == "save":
            pass
        elif action == "approve":
            if record["status"] in ("pending", "rejected"):
                updates.update(status="approved", reviewed_at=now)
                message = "已通过审核，投稿进入「待发布」列表。"
            else:
                error = "当前状态不能再次通过审核。"
        elif action == "reject":
            if record["status"] in ("pending", "approved"):
                if not updates.get("review_note"):
                    updates["review_note"] = "投稿暂未通过审核，欢迎补充资料后再次提交。"
                updates.update(status="rejected", reviewed_at=now)
                message = "已退回投稿。"
            else:
                error = "当前状态不能退回。"
        elif action == "publish":
            if record["status"] == "approved":
                updates.update(status="published", published_at=now)
                message = "投稿已发布到公开故事库。"
            else:
                error = "只有「已通过 · 待发布」的投稿才能发布。"
        elif action == "unpublish":
            if record["status"] == "published":
                updates.update(status="approved", published_at=None)
                message = "已撤回发布，投稿回到「待发布」列表。"
            else:
                error = "当前状态不能撤回发布。"
        else:
            error = "未知操作，请刷新页面后重试。"

    if error:
        draft = dict(record)
        draft.update(data)
        return (
            _render_admin(
                status=request.form.get("return_status", record["status"]),
                error=error,
                keyword=request.form.get("return_q", ""),
                page=_form_int(request.form.get("return_page", "1")),
                draft=draft,
            ),
            400,
        )

    updated = submission_store.update_submission(submission_id, updates)
    if not updated:
        abort(404)
    flash(message, "success")
    return redirect(url_for("admin_page", status=updated["status"]))


@app.post("/admin/submissions/<submission_id>/delete")
@auth.login_required
def admin_delete_submission(submission_id):
    if submission_store.delete_submission(submission_id):
        flash("投稿已永久删除。", "success")
    else:
        flash("投稿不存在或已被删除。", "error")
    return redirect(url_for("admin_page", status="all"))


def _form_int(value, default=1):
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return default


def _csv_safe(value):
    """防止 Excel 把投稿内容当成公式执行（CSV 注入）。"""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _nodes_text(nodes):
    """把节点列表压成一行文本，便于 CSV 备份查看。"""
    return "\n".join(
        f"{index}. {node['time']}｜{node['location']}｜{node['summary']}"
        for index, node in enumerate(nodes or [], 1)
    )


@app.get("/admin/export.csv")
@auth.login_required
def admin_export():
    rows = submission_store.export_all()
    buffer = io.StringIO()
    buffer.write("\ufeff")  # 让 Excel 正确识别 UTF-8
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "投稿编号", "状态", "人物姓名", "人生转折事件", "发生时间", "发生地点",
            "故事概要", "节点信息", "投稿人", "联系方式", "参考资料", "史料核对",
            "纬度", "经度", "内部备注", "审核意见", "提交时间", "更新时间",
            "审核时间", "发布时间",
        ]
    )
    for item in rows:
        writer.writerow(
            [
                _csv_safe(cell)
                for cell in (
                    item["id"], STATUS_LABELS.get(item["status"], item["status"]),
                    item["person_name"], item["event_title"], item["event_time"], item["location"],
                    item["summary"], _nodes_text(item["nodes"]), item["contributor_name"],
                    item["contributor_contact"],
                    item["source"], item["historical_sources"], item["latitude"], item["longitude"],
                    item["admin_notes"], item["review_note"], item["created_at"], item["updated_at"],
                    item["reviewed_at"], item["published_at"],
                )
            ]
        )
    filename = f"submissions-{datetime.date.today():%Y%m%d}.csv"
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- 公开故事库 ----------
@app.route("/stories")
def stories_page():
    page = _int_arg("page", 1)
    records, total = submission_store.query_submissions(
        status="published", limit=STORY_PAGE_SIZE, offset=(page - 1) * STORY_PAGE_SIZE
    )
    total_pages = max(1, (total + STORY_PAGE_SIZE - 1) // STORY_PAGE_SIZE)
    if page > total_pages:
        page = total_pages
        records, total = submission_store.query_submissions(
            status="published", limit=STORY_PAGE_SIZE, offset=(page - 1) * STORY_PAGE_SIZE
        )
    return render_template(
        "stories.html",
        active="stories",
        records=records,
        page=page,
        total=total,
        total_pages=total_pages,
    )


@app.route("/stories/<submission_id>")
def story_detail(submission_id):
    record = submission_store.get_submission(submission_id)
    if not record or record["status"] != "published":
        abort(404)
    return render_template("story.html", active="stories", record=record)


# ---------- API ----------
@app.route('/api/characters')
def api_characters():
    # avatar 字段是全站共用的人像地址，人生地图 / 3D 地图后续可直接取用
    return jsonify([{**c, 'avatar': _avatar_url(c['id'])} for c in CHARACTERS])


@app.route('/api/character/<char_id>')
def api_character(char_id):
    c = get_character(char_id)
    return jsonify(c) if c else (jsonify({'error': 'not found'}), 404)


# ---------- 心声对话：现读人物包作答（生成只在命令行 build.py 里做） ----------
@app.route('/api/dialogue/people')
def api_dialogue_people():
    # 只下发已经有包的：没包的人由维护者在本地生成后再部署，访客看不到入口
    people = [{**p, 'avatar': _avatar_url(p['id']),
               'dialect': dlg_tts.dialect_of(p['id'])}
              for p in dlg_registry.people() if p.get('ready')]
    return jsonify({
        'people': people,
        'total': len(people),
        'ready': len(people),
        'available': sum(1 for p in people if p.get('available')),
    })


@app.route('/api/dialogue/card/<pid>')
def api_dialogue_card(pid):
    card = dlg_store.load(pid)
    if not card:
        return jsonify({'error': '还没下载这个人物包'}), 404
    card = {**card, 'avatar': _avatar_url(pid)}
    return jsonify(card)


# 每条对话都计一次：防止有人狂发请求消耗服务器资源
CHAT_RATE_LIMIT = 40
CHAT_RATE_WINDOW = 300.0
CHAT_HITS: dict[str, list[float]] = {}
CHAT_LOCK = threading.Lock()

# 访客自己填的 DeepSeek Key：只收字母数字和 . _ -，拒掉空格换行等
CHAT_KEY_RE = re.compile(r"^[A-Za-z0-9._\-]{8,200}$")


def _chat_rate_ok(addr: str) -> bool:
    now = time.time()
    with CHAT_LOCK:
        hits = [t for t in CHAT_HITS.get(addr or '?', []) if now - t < CHAT_RATE_WINDOW]
        if len(hits) >= CHAT_RATE_LIMIT:
            CHAT_HITS[addr or '?'] = hits
            return False
        hits.append(now)
        CHAT_HITS[addr or '?'] = hits
    return True


@app.route('/api/dialogue/chat', methods=['POST'])
def api_dialogue_chat():
    data = request.get_json(force=True, silent=True) or {}
    pid = data.get('id', '')
    message = data.get('message', '')
    history = data.get('history') or []
    style = str(data.get('style') or '')[:16]   # 消息操作：again，空表示原样
    # 对话只用访客自己的 Key：走请求头，只在本次请求里用，不落盘、不进日志、不进 URL。
    # 服务器配置与 .env 里的 Key 一律不参与对话。
    vkey = (request.headers.get('X-LLM-Key') or '').strip()
    if not vkey:
        return jsonify({'error': '还没填 API Key：在「模型设置」里填自己的 DeepSeek Key 再聊。'}), 400
    if not CHAT_KEY_RE.match(vkey):
        return jsonify({'error': '这个 Key 格式不对：只允许字母、数字、. _ -，长度 8-200。'}), 400
    if not _chat_rate_ok(request.remote_addr or '?'):
        return jsonify({'error': '请求太频繁了，每 5 分钟最多 40 条，稍后再试。'}), 429
    try:
        result = dlg_chat.reply(pid, message, history, style=style, key=vkey)
    except Exception as e:  # noqa: BLE001
        reason = dlg_llm.scrub(str(e), vkey) or e.__class__.__name__
        app.logger.warning('心声对话失败 id=%s：%s', pid, reason[:300])
        return jsonify({'error': reason}), 500
    return jsonify(result)


# ---------- 语音朗读（云端转发，可选；默认关，前端回落浏览器） ----------
TTS_MAX_CHARS = dlg_tts.MAX_CHARS
TTS_RATE_LIMIT = 12          # 每个 IP 每分钟最多几次（只计真正触发生成的请求）
TTS_RATE_WINDOW = 60.0
TTS_HITS: dict[str, list[float]] = {}


def _tts_rate_ok(addr: str) -> bool:
    """内存里的简易限流：别让转发接口变成可以随便刷额度的公开口子。"""
    now = time.time()
    hits = [t for t in TTS_HITS.get(addr or '?', []) if now - t < TTS_RATE_WINDOW]
    if len(hits) >= TTS_RATE_LIMIT:
        TTS_HITS[addr or '?'] = hits
        return False
    hits.append(now)
    TTS_HITS[addr or '?'] = hits
    return True


@app.route('/api/dialogue/tts', methods=['POST'])
def api_dialogue_tts():
    """把一段回复转成音频。没配云端时返回 503 + 原因，前端改用浏览器朗读。"""
    data = request.get_json(force=True, silent=True) or {}
    text = str(data.get('text') or '').strip()
    pid = str(data.get('persona_id') or '').strip()[:64]
    if not text:
        return jsonify({'error': '没有要朗读的文字。', 'fallback': 'browser'}), 400
    if len(text) > TTS_MAX_CHARS:
        return jsonify({'error': f'这段太长（上限 {TTS_MAX_CHARS} 字），已用浏览器朗读。',
                        'fallback': 'browser'}), 413
    # 命中缓存的请求不占限流额度：自动朗读反复读同一句时不该撞 429
    hit = dlg_tts.cached(text, pid)
    if hit:
        return send_file(hit, mimetype='audio/mpeg', max_age=86400)
    if not _tts_rate_ok(request.remote_addr):
        return jsonify({'error': '朗读请求太频繁，请稍后再试。', 'fallback': 'browser'}), 429
    try:
        path = dlg_tts.synthesize(text, pid)
    except dlg_tts.TtsError as e:
        app.logger.info('心声对话朗读回落浏览器：%s', str(e)[:120])
        return jsonify({'error': str(e), 'fallback': 'browser'}), 503
    except Exception as e:  # noqa: BLE001 - 兜底也只看类型，不打印正文
        app.logger.warning('心声对话朗读异常回落：%s', type(e).__name__)
        return jsonify({'error': '语音合成暂时不可用，已用浏览器朗读。',
                        'fallback': 'browser'}), 503
    return send_file(path, mimetype='audio/mpeg', max_age=86400)


@app.route('/api/onthisday')
def api_onthis_day():
    """历史上的今天：按服务器当天日期取一条；无命中则回退随机样本并标注。"""
    today = datetime.date.today()
    md = f"{today.month:02d}-{today.day:02d}"
    entry = get_on_this_day(md)
    is_today = entry is not None
    if not entry:
        pool = all_on_this_day()
        import random
        entry = random.choice(pool) if pool else None
    return jsonify({
        'date_label': f"{today.month}月{today.day}日",
        'md': md,
        'is_today': is_today,
        'total': len(all_on_this_day()),
        'entry': entry,
    })


# 应用启动时确保管理员账号已初始化，尽早输出初始密码
try:
    auth.ensure_account()
except Exception as exc:  # noqa: BLE001 - 数据目录不可写时仍允许浏览公开页面
    print(f"[auth] 管理员账号初始化失败：{exc}")

# 朗读预热：首个请求不用再等 DNS/TLS 冷启动（可用 TTS_WARMUP=0 关闭）
if (os.getenv('TTS_WARMUP') or '1') != '0':
    dlg_tts.warm_up()


if __name__ == '__main__':
    app.run(
        host=os.getenv('HOST', '127.0.0.1'),
        port=int(os.getenv('PORT', '5000')),
        debug=config.DEBUG,
    )
