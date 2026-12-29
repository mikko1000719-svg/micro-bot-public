# -*- coding: utf-8 -*-
"""微國機器人5 網站後端（Flask）。

[安全更新]
- 所有 /api/* 端點都必須通過驗證（已登入的 session，或請求標頭 X-API-Token 符合環境變數 WEBSITE_API_TOKEN）
- 登入失敗一律回傳籠統訊息，不會洩漏正確的驗證碼
- 登入嘗試限流：同一 IP 每分鐘最多 5 次
- 驗證碼檔案（admin_auth.json）從環境變數 ADMIN_AUTH_FILE 指定的本機路徑讀取，檔案不進入 Git；不存在時會自動建立空檔
"""
from flask import Flask, render_template, request, jsonify, session
import os
import json
import time
import secrets
from datetime import datetime
from collections import defaultdict, deque

app = Flask(__name__, static_folder='static', template_folder='templates')

# ---- 設定（全部由環境變數提供，機密不進入 Git） ----
app.secret_key = os.environ.get('SECRET_KEY', 'CHANGE-ME-請設定-SECRET_KEY')
API_TOKEN = (os.environ.get('WEBSITE_API_TOKEN') or '').strip()
AUTH_FILE = os.path.abspath(
    os.environ.get('ADMIN_AUTH_FILE')
    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'admin_auth.json')
)
WHITELIST_FILE = os.path.abspath(
    os.environ.get('WHITELIST_FILE')
    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'whitelist.json')
)
LOG_FILE = os.path.abspath(
    os.environ.get('MOD_LOG_FILE')
    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'moderation_log.json')
)

# ---- 登入限流：每 IP 每分鐘 5 次 ----
LOGIN_RATE_LIMIT = 5
LOGIN_WINDOW = 60
login_attempts = defaultdict(deque)


def _client_ip():
    return (request.headers.get('X-Forwarded-For') or request.remote_addr or 'unknown').split(',')[0].strip()


def _load_json(path, default):
    """讀取本機 JSON 檔；不存在時自動建立空檔（檔案只放伺服器上，不進入 Git）。"""
    if not os.path.exists(path):
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(default, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print(f"[website] 無法建立 {path}: {e}")
        return dict(default)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"[website] 讀取 {path} 失敗: {e}")
        return dict(default)


def _save_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def load_auth_data():
    return _load_json(AUTH_FILE, {"admin_codes": {}})


def save_auth_data(data):
    _save_json(AUTH_FILE, data)


def verify_auth_code(guild_id, code) -> bool:
    """只回傳對/錯，不對外洩漏任何細節（呼叫端統一回覆籠統訊息）。"""
    try:
        data = load_auth_data()
        entry = data.get("admin_codes", {}).get(str(guild_id))
        if not entry:
            return False
        correct = str(entry.get("code", ""))
        supplied = str(code or "")
        if not correct or not supplied:
            return False
        if not secrets.compare_digest(correct.upper(), supplied.upper()):
            return False
        if time.time() - float(entry.get("timestamp", 0)) > 300:  # 5 分鐘有效
            return False
        return True
    except Exception:
        return False


def consume_auth_code(guild_id):
    """登入成功後讓驗證碼失效（一次性使用）。"""
    try:
        data = load_auth_data()
        if str(guild_id) in data.get("admin_codes", {}):
            del data["admin_codes"][str(guild_id)]
            save_auth_data(data)
    except Exception as e:
        print(f"[website] 清除驗證碼失敗: {e}")


def load_whitelist():
    return _load_json(WHITELIST_FILE, {"whitelist": {}})


def save_whitelist(data):
    _save_json(WHITELIST_FILE, data)


def add_to_whitelist(user_id, note=""):
    data = load_whitelist()
    whitelist = data.get("whitelist", {})
    whitelist[str(user_id)] = {"added": datetime.now().isoformat(), "note": note}
    data["whitelist"] = whitelist
    save_whitelist(data)


def remove_from_whitelist(user_id):
    data = load_whitelist()
    whitelist = data.get("whitelist", {})
    if str(user_id) in whitelist:
        del whitelist[str(user_id)]
        data["whitelist"] = whitelist
        save_whitelist(data)
        return True
    return False


def load_moderation_log():
    return _load_json(LOG_FILE, {"logs": []})


# ---- API 驗證：所有 /api/*（登入除外）都要求 session 或 X-API-Token ----
PUBLIC_API_PATHS = {'/api/admin/login'}


@app.before_request
def require_api_auth():
    path = request.path
    if request.method == 'OPTIONS':
        return None
    if not path.startswith('/api/'):
        return None
    if path in PUBLIC_API_PATHS:
        return None
    if session.get('authenticated'):
        return None
    if API_TOKEN:
        supplied = request.headers.get('X-API-Token', '')
        if supplied and secrets.compare_digest(supplied, API_TOKEN):
            return None
    return jsonify({"success": False, "message": "未授權：請先登入，或在請求標頭提供有效的 X-API-Token"}), 401


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/guilds')
def list_guilds():
    settings = _load_json(
        os.path.join(os.path.dirname(AUTH_FILE), 'guild_settings.json'),
        {"guilds": {}}
    )
    guilds = []
    for guild_id, gs in settings.get("guilds", {}).items():
        guilds.append({
            "guild_id": guild_id,
            "name": gs.get("name", "Unknown Server"),
            "moderation_logs": True,
            "api_enabled": gs.get("api_enabled", False),
            "configured": gs.get("configured", False)
        })
    return jsonify({"guilds": guilds})


@app.route('/api/guild/<guild_id>', methods=['GET'])
def get_guild_settings(guild_id):
    settings = _load_json(
        os.path.join(os.path.dirname(AUTH_FILE), 'guild_settings.json'),
        {"guilds": {}}
    )
    gs = settings.get("guilds", {}).get(guild_id)
    if not gs:
        return jsonify({"error": "找不到該伺服器的設定"}), 404
    return jsonify({
        "guild_id": guild_id,
        "name": gs.get("name"),
        "moderation_logs": gs.get("moderation_logs", True),
        "api_enabled": gs.get("api_enabled", False)
    })


@app.route('/api/guild/<guild_id>', methods=['POST'])
def update_guild_settings(guild_id):
    data = request.get_json(silent=True) or {}
    settings_path = os.path.join(os.path.dirname(AUTH_FILE), 'guild_settings.json')
    settings = _load_json(settings_path, {"guilds": {}})
    guilds = settings.setdefault("guilds", {})
    if guild_id not in guilds:
        guilds[guild_id] = {}
    guilds[guild_id]["moderation_logs"] = bool(data.get("moderation_logs", True))
    guilds[guild_id]["api_enabled"] = bool(data.get("api_enabled", False))
    guilds[guild_id]["configured"] = True
    _save_json(settings_path, settings)
    return jsonify({"success": True, "message": "設定已更新"})


@app.route('/api/commands')
def list_commands():
    commands = [
        {"name": "/gomoku", "description": "五子棋（15x15，連成五子獲勝）"},
        {"name": "/baseball", "description": "棒球模擬預測遊戲（模擬數據，非真實比賽）"},
        {"name": "/earthquake", "description": "查詢最近的有感地震報告（氣象署）"},
        {"name": "/增加管理員", "description": "新增機器人管理員（僅管理員可用）"},
        {"name": "/移除管理員", "description": "移除機器人管理員（僅管理員可用）"},
        {"name": "/mod_nuke", "description": "重建頻道（需管理員＋二次確認）"},
        {"name": "/setpermanentnick", "description": "永久暱稱（需管理成員權限）"},
        {"name": "/mod_antibot", "description": "反機器人開關（僅管理員）"},
    ]
    return jsonify({"commands": commands})


@app.route('/api/admin/login', methods=['POST'])
def admin_login():
    # 限流：每 IP 每分鐘最多 5 次嘗試
    ip = _client_ip()
    q = login_attempts[ip]
    now = time.time()
    while q and now - q[0] > LOGIN_WINDOW:
        q.popleft()
    if len(q) >= LOGIN_RATE_LIMIT:
        return jsonify({
            "success": False,
            "message": "嘗試次數過多，請 1 分鐘後再試。"
        }), 429
    q.append(now)

    data = request.get_json(silent=True) or {}
    guild_id = str(data.get('guild_id') or '').strip()
    code = str(data.get('code') or '').strip()
    if not guild_id or not code:
        # 籠統訊息：不洩漏缺了什麼
        return jsonify({
            "success": False,
            "message": "驗證碼錯誤或已過期，請在 Discord 重新取得驗證碼後再試。"
        }), 401

    if not verify_auth_code(guild_id, code):
        # 一律回覆相同訊息：不洩漏正確的驗證碼或原因
        return jsonify({
            "success": False,
            "message": "驗證碼錯誤或已過期，請在 Discord 重新取得驗證碼後再試。"
        }), 401

    # 登入成功：session 標記 + 驗證碼一次性使用
    session['authenticated'] = True
    session['guild_id'] = guild_id
    session.permanent = False
    consume_auth_code(guild_id)
    return jsonify({"success": True, "message": "登入成功"})


@app.route('/api/admin/logout', methods=['POST'])
def admin_logout():
    session.clear()
    return jsonify({"success": True, "message": "已登出"})


# ---- 白名單管理 ----
@app.route('/api/guilds/<guild_id>/whitelist', methods=['GET'])
def get_whitelist(guild_id):
    data = load_whitelist()
    return jsonify({"whitelist": list(data.get("whitelist", {}).keys())})


@app.route('/api/guilds/<guild_id>/whitelist/add', methods=['POST'])
def add_whitelist(guild_id):
    data = request.get_json(silent=True) or {}
    user_id = str(data.get('user_id') or '').strip()
    if not user_id:
        return jsonify({"success": False, "message": "請提供 user_id"}), 400
    add_to_whitelist(user_id, data.get('note', ''))
    return jsonify({"success": True, "message": "已加入白名單"})


@app.route('/api/guilds/<guild_id>/whitelist/remove', methods=['POST'])
def remove_whitelist(guild_id):
    data = request.get_json(silent=True) or {}
    user_id = str(data.get('user_id') or '').strip()
    if remove_from_whitelist(user_id):
        return jsonify({"success": True, "message": "已從白名單移除"})
    return jsonify({"success": False, "message": "該使用者不在白名單中"}), 404


# ---- 管理紀錄 ----
@app.route('/api/logs')
def get_logs():
    data = load_moderation_log()
    return jsonify({"logs": data.get("logs", [])[-100:]})


# ---- 機器人邀請連結 ----
@app.route('/api/invites')
def bot_invites():
    bot5_id = os.environ.get('BOT5_CLIENT_ID', '1534901582057963560')
    customs4_id = os.environ.get('CUSTOMS4_CLIENT_ID', '1534583260837974117')
    permissions = '8'
    return jsonify({
        "bots": {
            "bot5": f"https://discord.com/oauth2/authorize?client_id={bot5_id}&permissions={permissions}&integration_type=0&scope=bot%20applications.commands",
            "customs4": f"https://discord.com/oauth2/authorize?client_id={customs4_id}&permissions={permissions}&integration_type=0&scope=bot%20applications.commands",
        }
    })


# ---- Discord 動作 stub（尚未整合 bot token 操作） ----
@app.route('/api/discord/<action>', methods=['POST'])
def discord_action(action):
    if action not in ('ban', 'kick', 'mute'):
        return jsonify({"success": False, "message": "不支援的操作"}), 400
    return jsonify({
        "success": False,
        "message": "此功能尚未整合，請直接在 Discord 伺服器操作。"
    }), 501


if __name__ == '__main__':
    if not os.environ.get('SECRET_KEY'):
        print("[WARNING] [website] 未設定 SECRET_KEY 環境變數，正在使用預設值（正式環境請務必設定）")
    if not API_TOKEN:
        print("[WARNING] [website] 未設定 WEBSITE_API_TOKEN 環境變數，API 將只能以登入 session 存取")
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
