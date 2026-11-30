# -*- coding: utf-8 -*-
"""用户投稿的持久化存储（SQLite）。

为什么不用原来的 JSON 文件？
  - 部署到服务器后通常会有多个请求并发写入，JSON 的「读-改-写」会丢稿；
  - SQLite 由标准库自带，无需额外服务，同时支持事务、查询、分页与导出；
  - 数据文件默认位于 data/submissions.db，只保存投稿，与正式人物库完全分离。

部署提示：请把 DATA_DIR 指向持久化磁盘，否则多数云平台的重新部署会清空容器文件。
"""

import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import config

_TZ = timezone(timedelta(hours=8))
DB_PATH = os.path.join(config.DATA_DIR, "submissions.db")
LEGACY_JSON = os.path.join(config.DATA_DIR, "submissions.json")

STATUSES = ("pending", "approved", "published", "rejected")

# 允许后台更新的列（白名单，防止表单伪造字段）
UPDATABLE_COLUMNS = {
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
    "status",
    "reviewed_at",
    "published_at",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    id                 TEXT PRIMARY KEY,
    person_name        TEXT NOT NULL,
    event_title        TEXT NOT NULL,
    event_time         TEXT NOT NULL,
    location           TEXT NOT NULL,
    summary            TEXT NOT NULL,
    nodes              TEXT NOT NULL DEFAULT '[]',
    source             TEXT NOT NULL DEFAULT '',
    contributor_name   TEXT NOT NULL DEFAULT '',
    contributor_contact TEXT NOT NULL DEFAULT '',
    consent            INTEGER NOT NULL DEFAULT 0,
    status             TEXT NOT NULL DEFAULT 'pending',
    review_note        TEXT NOT NULL DEFAULT '',
    historical_sources TEXT NOT NULL DEFAULT '',
    latitude           REAL,
    longitude          REAL,
    admin_notes        TEXT NOT NULL DEFAULT '',
    ip_hash            TEXT NOT NULL DEFAULT '',
    user_agent         TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    reviewed_at        TEXT,
    published_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_submissions_status_created
    ON submissions (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_submissions_created
    ON submissions (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_submissions_ip_created
    ON submissions (ip_hash, created_at DESC);
"""

_init_lock = threading.Lock()
_initialized = False


def now_display():
    return datetime.now(_TZ).strftime("%Y-%m-%d %H:%M")


def _now_seconds():
    return datetime.now(_TZ).strftime("%Y-%m-%d %H:%M:%S")


def new_submission_id():
    # 12 位随机十六进制（48 bit），配合日期，既好读又不易被枚举
    return f"{datetime.now(_TZ):%Y%m%d}-{secrets.token_hex(6)}"


def _connect():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db():
    global _initialized
    with _init_lock:
        if _initialized:
            return
        os.makedirs(config.DATA_DIR, exist_ok=True)
        conn = _connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            _ensure_columns(conn)
            _migrate_legacy_json(conn)
            conn.commit()
        finally:
            conn.close()
        _initialized = True


def _ensure_columns(conn):
    """老库升级：为已存在的 submissions 表补上新增列。"""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)")}
    if "nodes" not in columns:
        conn.execute("ALTER TABLE submissions ADD COLUMN nodes TEXT NOT NULL DEFAULT '[]'")


def _migrate_legacy_json(conn):
    """把旧版 data/submissions.json 中的数据一次性迁入 SQLite。"""
    candidates = [LEGACY_JSON]
    local_copy = os.path.join(os.path.dirname(os.path.abspath(__file__)), "submissions.json")
    if local_copy not in candidates:
        candidates.append(local_copy)
    legacy_path = next((path for path in candidates if os.path.exists(path)), None)
    if not legacy_path:
        return
    try:
        with open(legacy_path, "r", encoding="utf-8") as file:
            records = json.load(file)
    except (OSError, ValueError) as exc:
        print(f"[submissions] 旧版 JSON 读取失败，跳过迁移：{exc}")
        return
    if not isinstance(records, list) or not records:
        return
    count = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
    if count:
        return

    columns = {
        "id", "person_name", "event_title", "event_time", "location", "summary", "source",
        "contributor_name", "contributor_contact", "consent", "status", "review_note",
        "historical_sources", "latitude", "longitude", "admin_notes", "ip_hash",
        "user_agent", "created_at", "updated_at", "reviewed_at", "published_at",
    }
    migrated = 0
    for item in records:
        if not isinstance(item, dict):
            continue
        row = {key: value for key, value in item.items() if key in columns}
        row.setdefault("id", new_submission_id())
        row.setdefault("status", "pending")
        row.setdefault("created_at", now_display())
        row.setdefault("updated_at", row["created_at"])
        # 旧字段 approved_at -> reviewed_at
        if not row.get("reviewed_at") and item.get("approved_at"):
            row["reviewed_at"] = item["approved_at"]
        for key, default in (
            ("person_name", ""), ("event_title", ""), ("event_time", ""),
            ("location", ""), ("summary", ""),
        ):
            row.setdefault(key, default)
        try:
            placeholders = ", ".join("?" for _ in row)
            conn.execute(
                f"INSERT OR IGNORE INTO submissions ({', '.join(row)}) VALUES ({placeholders})",
                list(row.values()),
            )
            migrated += 1
        except sqlite3.Error as exc:
            print(f"[submissions] 旧投稿迁移失败（{row.get('id')}）：{exc}")
    if migrated:
        print(f"[submissions] 已从 JSON 迁移 {migrated} 条投稿到 SQLite。")
    try:
        os.replace(legacy_path, legacy_path + ".migrated")
    except OSError:
        pass


def _row_to_dict(row):
    item = dict(row)
    for key in ("latitude", "longitude", "reviewed_at", "published_at"):
        if item.get(key) is None:
            item[key] = ""
    item["consent"] = bool(item.get("consent"))
    nodes = _normalize_nodes(_load_nodes(item.get("nodes")))
    if not nodes:
        primary = {
            "time": item.get("event_time", ""),
            "location": item.get("location", ""),
            "summary": item.get("summary", ""),
        }
        if any(primary.values()):
            nodes = [primary]
    item["nodes"] = nodes
    return item


def _load_nodes(raw):
    if not raw:
        return []
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _clean_node(node):
    return {
        "time": str(node.get("time", "")).strip(),
        "location": str(node.get("location", "")).strip(),
        "summary": str(node.get("summary", "")).strip(),
    }


def _normalize_nodes(raw):
    """过滤掉空节点，只保留真正填写了内容的节点。"""
    nodes = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        node = _clean_node(item)
        if any(node.values()):
            nodes.append(node)
    return nodes


def add_submission(data):
    """新增一条投稿，返回完整记录。"""
    init_db()
    record_id = new_submission_id()
    now = _now_seconds()
    latitude = _coerce_coord(data.get("latitude"))
    longitude = _coerce_coord(data.get("longitude"))
    nodes = _normalize_nodes(data.get("nodes"))
    if not nodes:
        primary = {
            "time": str(data.get("event_time", "")).strip(),
            "location": str(data.get("location", "")).strip(),
            "summary": str(data.get("summary", "")).strip(),
        }
        if any(primary.values()):
            nodes = [primary]
    # 首节点同时写入旧字段，保持管理员列表、故事库等既有页面正常展示
    primary = nodes[0] if nodes else {"time": "", "location": "", "summary": ""}
    values = {
        "id": record_id,
        "person_name": str(data.get("person_name", "")).strip(),
        "event_title": str(data.get("event_title", "")).strip(),
        "event_time": primary["time"],
        "location": primary["location"],
        "summary": primary["summary"],
        "nodes": json.dumps(nodes, ensure_ascii=False),
        "source": str(data.get("source", "")).strip(),
        "contributor_name": str(data.get("contributor_name", "")).strip(),
        "contributor_contact": str(data.get("contributor_contact", "")).strip(),
        "consent": 1 if data.get("consent") else 0,
        "status": "pending",
        "review_note": "",
        "historical_sources": "",
        "latitude": latitude,
        "longitude": longitude,
        "admin_notes": "",
        "ip_hash": str(data.get("ip_hash", ""))[:64],
        "user_agent": str(data.get("user_agent", ""))[:300],
        "created_at": now,
        "updated_at": now,
        "reviewed_at": None,
        "published_at": None,
    }
    columns = list(values)
    placeholders = ", ".join("?" for _ in columns)
    conn = _connect()
    try:
        with conn:
            conn.execute(
                f"INSERT INTO submissions ({', '.join(columns)}) VALUES ({placeholders})",
                [values[column] for column in columns],
            )
    finally:
        conn.close()
    return get_submission(record_id)


def get_submission(submission_id):
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
    finally:
        conn.close()
    return _row_to_dict(row) if row else None


def _like_pattern(keyword):
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def query_submissions(status=None, keyword="", limit=20, offset=0):
    """按状态/关键词查询，返回 (记录列表, 总数)。"""
    init_db()
    where = []
    params = []
    if status in STATUSES:
        where.append("status = ?")
        params.append(status)
    keyword = (keyword or "").strip()[:100]
    if keyword:
        pattern = _like_pattern(keyword)
        like_columns = [
            "person_name", "event_title", "summary", "location",
            "contributor_name", "contributor_contact", "id",
        ]
        where.append("(" + " OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in like_columns) + ")")
        params.extend([pattern] * len(like_columns))
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    conn = _connect()
    try:
        total = conn.execute(f"SELECT COUNT(*) FROM submissions {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM submissions {where_sql} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_dict(row) for row in rows], total


def list_submissions(status=None):
    """兼容旧代码：返回指定状态的全部投稿列表（不返回总数）。"""
    records, _ = query_submissions(status=status, limit=100000, offset=0)
    return records


def counts():
    init_db()
    conn = _connect()
    try:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM submissions GROUP BY status").fetchall()
    finally:
        conn.close()
    result = {status: 0 for status in STATUSES}
    for row in rows:
        if row["status"] in result:
            result[row["status"]] = row["n"]
    result["all"] = sum(result.values())
    return result


def count_recent_by_ip(ip_hash, hours=1):
    """统计同一 IP 指纹在最近 N 小时内的投稿数，用于跨进程限流。"""
    if not ip_hash:
        return 0
    init_db()
    cutoff = (datetime.now(_TZ) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE ip_hash = ? AND created_at >= ?",
            (ip_hash, cutoff),
        ).fetchone()
    finally:
        conn.close()
    return row[0]


def update_submission(submission_id, data):
    """按白名单更新字段，返回更新后的记录；不存在时返回 None。"""
    init_db()
    updates = {key: value for key, value in data.items() if key in UPDATABLE_COLUMNS}
    if "status" in updates and updates["status"] not in STATUSES:
        raise ValueError("非法投稿状态")
    if "latitude" in updates:
        updates["latitude"] = _coerce_coord(updates["latitude"])
    if "longitude" in updates:
        updates["longitude"] = _coerce_coord(updates["longitude"])
    if not updates:
        return get_submission(submission_id)
    # 管理员修改首节点时，同步写回 nodes，避免两处数据不一致
    if {"event_time", "location", "summary"} & set(updates):
        current = get_submission(submission_id)
        if current and current["nodes"]:
            nodes = current["nodes"]
            nodes[0]["time"] = updates.get("event_time", nodes[0]["time"])
            nodes[0]["location"] = updates.get("location", nodes[0]["location"])
            nodes[0]["summary"] = updates.get("summary", nodes[0]["summary"])
            updates["nodes"] = json.dumps(nodes, ensure_ascii=False)
    updates["updated_at"] = _now_seconds()
    assignments = ", ".join(f"{column} = ?" for column in updates)
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute(
                f"UPDATE submissions SET {assignments} WHERE id = ?",
                list(updates.values()) + [submission_id],
            )
            if cursor.rowcount == 0:
                return None
    finally:
        conn.close()
    return get_submission(submission_id)


def delete_submission(submission_id):
    init_db()
    conn = _connect()
    try:
        with conn:
            cursor = conn.execute("DELETE FROM submissions WHERE id = ?", (submission_id,))
            return cursor.rowcount > 0
    finally:
        conn.close()


def export_all():
    init_db()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM submissions ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_dict(row) for row in rows]


def _coerce_coord(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return float(text)


def _clear_all_for_tests():
    """仅供自动化测试重置数据。"""
    init_db()
    conn = _connect()
    try:
        with conn:
            conn.execute("DELETE FROM submissions")
    finally:
        conn.close()


# 导入本模块时完成建表，避免第一次请求时才暴露路径/权限问题
init_db()
