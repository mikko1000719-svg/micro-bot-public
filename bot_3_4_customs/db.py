import os
import sqlite3
from datetime import datetime, timedelta

from dotenv import load_dotenv

load_dotenv()

_DEFAULT_DIR = os.path.dirname(os.path.abspath(__file__))


def resolve_db_path() -> str:
    """解析資料庫路徑:優先使用 CUSTOMS_DB 環境變數;
    若未設定或為相對路徑,則以 db.py 所在目錄為基準(並確保目錄存在)"""
    path = os.getenv("CUSTOMS_DB")
    if not path:
        path = os.path.join(_DEFAULT_DIR, "customs.db")
    elif not os.path.isabs(path):
        path = os.path.join(_DEFAULT_DIR, path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    return path


DB_PATH = resolve_db_path()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    c = conn.cursor()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings (
            guild_id TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT,
            PRIMARY KEY (guild_id, key)
        );
        CREATE TABLE IF NOT EXISTS invites (
            user_id TEXT PRIMARY KEY,
            code TEXT,
            created_at TEXT,
            used INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS blacklist (
            user_id TEXT PRIMARY KEY,
            reason TEXT,
            added_at TEXT
        );
        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            name TEXT,
            from_server TEXT,
            reason TEXT,
            agree TEXT,
            score INTEGER,
            status TEXT,
            serial TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS certificates (
            serial TEXT PRIMARY KEY,
            user_id TEXT,
            name TEXT,
            issued_at TEXT,
            expires_at TEXT,
            revoked INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pending_role_assignment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            guild_id TEXT,
            action TEXT DEFAULT 'grant',
            status TEXT DEFAULT 'pending',
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS expiries (
            user_id TEXT PRIMARY KEY,
            expires_at TEXT,
            reminded INTEGER DEFAULT 0,
            done INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pending_main_invite (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS nations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT UNIQUE,
            name TEXT,
            created_at TEXT
        );
        """
    )
    for stmt in (
        "ALTER TABLE applications ADD COLUMN target_nation_guild_id TEXT",
        "ALTER TABLE certificates ADD COLUMN target_nation_guild_id TEXT",
        "ALTER TABLE pending_main_invite ADD COLUMN target_guild_id TEXT",
        "ALTER TABLE applications ADD COLUMN appeal_channel_id TEXT",
        "ALTER TABLE applications ADD COLUMN appeal_status TEXT",
    ):
        try:
            conn.execute(stmt)
            conn.commit()
        except sqlite3.OperationalError:
            pass
    conn.close()


def now_str() -> str:
    return datetime.now().isoformat(timespec="seconds")


def iso_in(days: int) -> str:
    return (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")


def set_setting(guild_id, key, value) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO settings (guild_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
        (str(guild_id), key, str(value)),
    )
    conn.commit()
    conn.close()


def get_setting(guild_id, key, default=None):
    conn = get_conn()
    row = conn.execute(
        "SELECT value FROM settings WHERE guild_id = ? AND key = ?",
        (str(guild_id), key),
    ).fetchone()
    conn.close()
    return row["value"] if row else default


def add_invite(user_id, code) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO invites (user_id, code, created_at, used) VALUES (?, ?, ?, 0) "
        "ON CONFLICT(user_id) DO UPDATE SET code = excluded.code, created_at = excluded.created_at, used = 0",
        (str(user_id), code, now_str()),
    )
    conn.commit()
    conn.close()


def consume_invite(user_id):
    """若該使用者有待使用的邀請,回傳邀請碼並標記已使用;否則回傳 None"""
    conn = get_conn()
    row = conn.execute(
        "SELECT code FROM invites WHERE user_id = ? AND used = 0", (str(user_id),)
    ).fetchone()
    if row:
        conn.execute("UPDATE invites SET used = 1 WHERE user_id = ?", (str(user_id),))
        conn.commit()
    conn.close()
    return row["code"] if row else None


def blacklist_add(user_id, reason) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO blacklist (user_id, reason, added_at) VALUES (?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET reason = excluded.reason",
        (str(user_id), reason, now_str()),
    )
    conn.commit()
    conn.close()


def blacklist_remove(user_id) -> bool:
    conn = get_conn()
    cur = conn.execute("DELETE FROM blacklist WHERE user_id = ?", (str(user_id),))
    conn.commit()
    removed = cur.rowcount > 0
    conn.close()
    return removed


def blacklist_has(user_id) -> bool:
    conn = get_conn()
    row = conn.execute(
        "SELECT user_id FROM blacklist WHERE user_id = ?", (str(user_id),)
    ).fetchone()
    conn.close()
    return row is not None


def blacklist_all():
    conn = get_conn()
    rows = conn.execute("SELECT user_id, reason, added_at FROM blacklist").fetchall()
    conn.close()
    return rows


def save_application(user_id, name, from_server, reason, agree, status, target_nation_guild_id=None) -> int:
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO applications (user_id, name, from_server, reason, agree, status, created_at, target_nation_guild_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (str(user_id), name, from_server, reason, agree, status, now_str(),
         str(target_nation_guild_id) if target_nation_guild_id else None),
    )
    conn.commit()
    app_id = cur.lastrowid
    conn.close()
    return app_id


def update_application(app_id, score=None, status=None, serial=None) -> None:
    conn = get_conn()
    if score is not None:
        conn.execute("UPDATE applications SET score = ? WHERE id = ?", (score, app_id))
    if status is not None:
        conn.execute("UPDATE applications SET status = ? WHERE id = ?", (status, app_id))
    if serial is not None:
        conn.execute("UPDATE applications SET serial = ? WHERE id = ?", (serial, app_id))
    conn.commit()
    conn.close()


def save_certificate(serial, user_id, name, issued_at, expires_at, target_nation_guild_id=None) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO certificates (serial, user_id, name, issued_at, expires_at, revoked, target_nation_guild_id) "
        "VALUES (?, ?, ?, ?, ?, 0, ?)",
        (serial, str(user_id), name, issued_at, expires_at,
         str(target_nation_guild_id) if target_nation_guild_id else None),
    )
    conn.commit()
    conn.close()


def get_certificate(serial):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM certificates WHERE serial = ? COLLATE NOCASE", (serial,)
    ).fetchone()
    conn.close()
    return row


def revoke_certificate(serial) -> bool:
    conn = get_conn()
    cur = conn.execute(
        "UPDATE certificates SET revoked = 1 WHERE serial = ? COLLATE NOCASE", (serial,)
    )
    conn.commit()
    ok = cur.rowcount > 0
    conn.close()
    return ok


def add_pending_role_assignment(user_id, guild_id, action="grant") -> None:
    """寫入一筆待處理的身分組指派(grant 或 revoke),由海關機器人的迴圈處理"""
    conn = get_conn()
    conn.execute(
        "INSERT INTO pending_role_assignment (user_id, guild_id, action, status, created_at) "
        "VALUES (?, ?, ?, 'pending', ?)",
        (str(user_id), str(guild_id), action, now_str()),
    )
    conn.commit()
    conn.close()


def fetch_pending_role_assignments(limit=5):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM pending_role_assignment WHERE status = 'pending' ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return rows


def finish_role_assignment(row_id, status="done") -> None:
    conn = get_conn()
    conn.execute(
        "UPDATE pending_role_assignment SET status = ? WHERE id = ?", (status, row_id)
    )
    conn.commit()
    conn.close()


def add_pending_main_invite(user_id, guild_id=None) -> None:
    """寫入一筆待發的一次性邀請(guild_id 指定目標國家伺服器;未指定則用主伺服器)"""
    conn = get_conn()
    conn.execute(
        "INSERT INTO pending_main_invite (user_id, status, created_at, target_guild_id) VALUES (?, 'pending', ?, ?)",
        (str(user_id), now_str(), str(guild_id) if guild_id else None),
    )
    conn.commit()
    conn.close()


def fetch_pending_main_invites(limit=5):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM pending_main_invite WHERE status = 'pending' ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return rows


def finish_main_invite(row_id, status="done") -> None:
    conn = get_conn()
    conn.execute(
        "UPDATE pending_main_invite SET status = ? WHERE id = ?", (status, row_id)
    )
    conn.commit()
    conn.close()


def add_nation(name, guild_id) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO nations (guild_id, name, created_at) VALUES (?, ?, ?) "
        "ON CONFLICT(guild_id) DO UPDATE SET name = excluded.name",
        (str(guild_id), name, now_str()),
    )
    conn.commit()
    conn.close()


def remove_nation(guild_id) -> bool:
    conn = get_conn()
    cur = conn.execute("DELETE FROM nations WHERE guild_id = ?", (str(guild_id),))
    conn.commit()
    removed = cur.rowcount > 0
    conn.close()
    return removed


def list_nations():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM nations ORDER BY id").fetchall()
    conn.close()
    return rows


def get_nation_by_guild(guild_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM nations WHERE guild_id = ?", (str(guild_id),)
    ).fetchone()
    conn.close()
    return row


def find_nation_by_name(name):
    """以不分大小寫、去空白的方式比對國家名稱"""
    if not name:
        return None
    key = str(name).strip().lower()
    for n in list_nations():
        if str(n["name"]).strip().lower() == key:
            return n
    return None


def set_appeal(app_id, channel_id, status) -> None:
    conn = get_conn()
    conn.execute(
        "UPDATE applications SET appeal_channel_id = ?, appeal_status = ? WHERE id = ?",
        (str(channel_id) if channel_id else None, status, app_id),
    )
    conn.commit()
    conn.close()


def get_open_appeals():
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, user_id, appeal_channel_id FROM applications WHERE appeal_status = 'open'"
    ).fetchall()
    conn.close()
    return rows


def count_finished_attempts(user_id) -> int:
    """該使用者已被拒絕或撤銷的申請次數"""
    conn = get_conn()
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM applications "
        "WHERE user_id = ? AND (status LIKE '%拒絕%' OR status LIKE '%撤銷%')",
        (str(user_id),),
    ).fetchone()
    conn.close()
    return row["c"] if row else 0


def latest_application_time(user_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT created_at FROM applications WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (str(user_id),),
    ).fetchone()
    conn.close()
    return row["created_at"] if row else None


def has_valid_certificate(user_id) -> bool:
    """該使用者是否持有未撤銷的入境許可證"""
    conn = get_conn()
    row = conn.execute(
        "SELECT serial FROM certificates WHERE user_id = ? AND revoked = 0",
        (str(user_id),),
    ).fetchone()
    conn.close()
    return row is not None


def get_pending_review_apps():
    """待人工審核的申請(供重啟後重新註冊審核按鈕)"""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, user_id FROM applications WHERE status LIKE '待人工審核%' ORDER BY id"
    ).fetchall()
    conn.close()
    return rows


def get_recent_ai_approved(limit=50):
    """AI 已核可且證書未撤銷的申請(供重啟後重新註冊撤銷按鈕)"""
    conn = get_conn()
    rows = conn.execute(
        "SELECT serial FROM applications WHERE status = 'AI已核可' AND serial IS NOT NULL "
        "AND serial NOT IN (SELECT serial FROM certificates WHERE revoked = 1) "
        "ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return rows


def set_expiry(user_id, days=30) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO expiries (user_id, expires_at, reminded, done) VALUES (?, ?, 0, 0) "
        "ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at, reminded = 0, done = 0",
        (str(user_id), iso_in(days)),
    )
    conn.commit()
    conn.close()


def get_expiry(user_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM expiries WHERE user_id = ? AND done = 0", (str(user_id),)
    ).fetchone()
    conn.close()
    return row


def all_active_expiries():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM expiries WHERE done = 0").fetchall()
    conn.close()
    return rows


def mark_expiry_reminded(user_id) -> None:
    conn = get_conn()
    conn.execute("UPDATE expiries SET reminded = 1 WHERE user_id = ?", (str(user_id),))
    conn.commit()
    conn.close()


def mark_expiry_done(user_id) -> None:
    conn = get_conn()
    conn.execute("UPDATE expiries SET done = 1 WHERE user_id = ?", (str(user_id),))
    conn.commit()
    conn.close()


def ensure_upgrade_schema():
    conn = get_conn()
    for sql in [
        "ALTER TABLE blacklist ADD COLUMN guild_id TEXT DEFAULT 'GLOBAL'",
        "ALTER TABLE nations ADD COLUMN require_passport INTEGER DEFAULT 0",
    ]:
        try:
            conn.execute(sql)
        except Exception:
            pass
    conn.commit()
    conn.close()

ensure_upgrade_schema()

def blacklist_add_scoped(user_id, reason, guild_id="GLOBAL") -> None:
    conn = get_conn()
    gid = str(guild_id) if guild_id else "GLOBAL"
    conn.execute(
        "INSERT INTO blacklist (user_id, reason, added_at, guild_id) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET reason = excluded.reason, guild_id = excluded.guild_id",
        (str(user_id), reason, now_str(), gid),
    )
    conn.commit()
    conn.close()

def blacklist_has_scoped(user_id, guild_id=None) -> bool:
    conn = get_conn()
    if guild_id:
        row = conn.execute(
            "SELECT user_id FROM blacklist WHERE user_id = ? AND (guild_id = 'GLOBAL' OR guild_id = ?)",
            (str(user_id), str(guild_id)),
        ).fetchone()
    else:
        row = conn.execute("SELECT user_id FROM blacklist WHERE user_id = ?", (str(user_id),)).fetchone()
    conn.close()
    return row is not None

def set_nation_passport(guild_id, required: bool) -> None:
    conn = get_conn()
    conn.execute("UPDATE nations SET require_passport = ? WHERE guild_id = ?", (1 if required else 0, str(guild_id)))
    conn.commit()
    conn.close()
