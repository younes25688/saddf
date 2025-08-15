import sqlite3
import json
import os

DB_FILE = os.path.join(os.path.dirname(__file__), 'moderation.db')

def get_db_connection():
    """إنشاء اتصال بقاعدة البيانات."""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def initialize_database():
    """إنشاء الجداول اللازمة في قاعدة البيانات إذا لم تكن موجودة."""
    conn = get_db_connection()
    cursor = conn.cursor()

    # جدول لتخزين إعدادات الإشراف التلقائي
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS automod_settings (
            guild_id TEXT PRIMARY KEY,
            banned_words TEXT,
            immune_roles TEXT
        )
    ''')

    # جدول موحد لتخزين جميع سجلات التدقيق
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            log_type TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    ''')
    
    # إنشاء فهرس لتحسين سرعة الاستعلامات
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_audit_logs_guild_id_log_type ON audit_logs (guild_id, log_type)')

    # جدول لتخزين تحذيرات الأعضاء
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS warnings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            moderator_id TEXT NOT NULL,
            reason TEXT,
            timestamp TEXT NOT NULL
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_warnings_guild_id_user_id ON warnings (guild_id, user_id)')

    # جدول لتخزين إعدادات رسائل الترحيب والمغادرة
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS welcome_settings (
            guild_id TEXT PRIMARY KEY,
            channel_id TEXT,
            welcome_message TEXT,
            goodbye_message TEXT,
            welcome_enabled INTEGER DEFAULT 1,
            goodbye_enabled INTEGER DEFAULT 1
        )
    ''')

    # جداول لنظام المستويات
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS leveling_system (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            voice_xp INTEGER DEFAULT 0,
            voice_level INTEGER DEFAULT 1,
            PRIMARY KEY (guild_id, user_id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS leveling_settings (
            guild_id TEXT PRIMARY KEY,
            enabled INTEGER DEFAULT 1,
            xp_per_message INTEGER DEFAULT 15,
            cooldown_seconds INTEGER DEFAULT 60,
            xp_per_minute_in_voice INTEGER DEFAULT 10
        )
    ''')
    # --- Migration: Add voice_xp and voice_level if they don't exist ---
    try:
        cursor.execute('SELECT voice_xp FROM leveling_system LIMIT 1')
    except sqlite3.OperationalError:
        cursor.execute('ALTER TABLE leveling_system ADD COLUMN voice_xp INTEGER DEFAULT 0')
    try:
        cursor.execute('SELECT voice_level FROM leveling_system LIMIT 1')
    except sqlite3.OperationalError:
        cursor.execute('ALTER TABLE leveling_system ADD COLUMN voice_level INTEGER DEFAULT 1')
    # --- Migration: Add xp_per_minute_in_voice to settings ---
    try:
        cursor.execute('SELECT xp_per_minute_in_voice FROM leveling_settings LIMIT 1')
    except sqlite3.OperationalError:
        cursor.execute('ALTER TABLE leveling_settings ADD COLUMN xp_per_minute_in_voice INTEGER DEFAULT 10')

    # جدول للردود التلقائية
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS auto_responder (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            trigger TEXT NOT NULL,
            response TEXT NOT NULL,
            UNIQUE(guild_id, trigger)
        )
    ''')

    # جداول للأدوار القابلة للتعيين الذاتي
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS reaction_roles_messages (
            message_id TEXT PRIMARY KEY,
            guild_id TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            title TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS reaction_roles_map (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT NOT NULL,
            emoji TEXT NOT NULL,
            role_id TEXT NOT NULL,
            FOREIGN KEY (message_id) REFERENCES reaction_roles_messages (message_id) ON DELETE CASCADE
        )
    ''')

    conn.commit()
    conn.close()

def save_automod_settings_to_db(guild_id, settings):
    """حفظ أو تحديث إعدادات الإشراف التلقائي لسيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    banned_words_json = json.dumps(settings.get("banned_words", []))
    immune_roles_json = json.dumps(settings.get("immune_roles", []))
    
    cursor.execute('''
        INSERT INTO automod_settings (guild_id, banned_words, immune_roles)
        VALUES (?, ?, ?)
        ON CONFLICT(guild_id) DO UPDATE SET
            banned_words = excluded.banned_words,
            immune_roles = excluded.immune_roles
    ''', (str(guild_id), banned_words_json, immune_roles_json))
    
    conn.commit()
    conn.close()

def load_automod_settings_from_db(guild_id):
    """تحميل إعدادات الإشراف التلقائي لسيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('SELECT banned_words, immune_roles FROM automod_settings WHERE guild_id = ?', (str(guild_id),))
    row = cursor.fetchone()
    
    conn.close()
    
    if row:
        return {
            "banned_words": json.loads(row['banned_words']),
            "immune_roles": json.loads(row['immune_roles'])
        }
    return {"banned_words": [], "immune_roles": []}

def add_log_entry_to_db(guild_id, log_type, action, details, timestamp):
    """إضافة إدخال جديد إلى سجل التدقيق."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('''
        INSERT INTO audit_logs (guild_id, log_type, action, details, timestamp)
        VALUES (?, ?, ?, ?, ?)
    ''', (str(guild_id), log_type, action, details, timestamp))
    
    # الحفاظ على حجم السجل عند 200 إدخال لكل نوع في كل سيرفر
    cursor.execute('''
        DELETE FROM audit_logs
        WHERE id IN (
            SELECT id FROM audit_logs
            WHERE guild_id = ? AND log_type = ?
            ORDER BY timestamp DESC
            LIMIT -1 OFFSET 200
        )
    ''', (str(guild_id), log_type))

    conn.commit()
    conn.close()

def get_audit_logs_from_db(guild_id, log_type):
    """جلب سجلات التدقيق لسيرفر معين حسب النوع."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    if log_type == "all":
        cursor.execute('''
            SELECT timestamp, action, details FROM audit_logs
            WHERE guild_id = ?
            ORDER BY timestamp DESC
            LIMIT 200
        ''', (str(guild_id),))
    else:
        cursor.execute('''
            SELECT timestamp, action, details FROM audit_logs
            WHERE guild_id = ? AND log_type = ?
            ORDER BY timestamp DESC
            LIMIT 200
        ''', (str(guild_id), log_type))
        
    logs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return logs

def add_warning_to_db(guild_id, user_id, moderator_id, reason, timestamp):
    """إضافة تحذير جديد للمستخدم."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO warnings (guild_id, user_id, moderator_id, reason, timestamp)
        VALUES (?, ?, ?, ?, ?)
    ''', (str(guild_id), str(user_id), str(moderator_id), reason, timestamp))
    conn.commit()
    conn.close()

def get_warnings_from_db(guild_id, user_id):
    """جلب جميع التحذيرات لمستخدم معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT moderator_id, reason, timestamp FROM warnings
        WHERE guild_id = ? AND user_id = ?
        ORDER BY timestamp DESC
    ''', (str(guild_id), str(user_id)))
    warnings = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return warnings

def get_all_warnings_from_db(guild_id):
    """جلب جميع التحذيرات في سيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT user_id, moderator_id, reason, timestamp FROM warnings
        WHERE guild_id = ?
        ORDER BY timestamp DESC
    ''', (str(guild_id),))
    warnings = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return warnings

# --- دوال لإدارة إعدادات رسائل الترحيب والمغادرة ---

def save_welcome_settings_to_db(guild_id, settings):
    """حفظ أو تحديث إعدادات رسائل الترحيب والمغادرة."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO welcome_settings (guild_id, channel_id, welcome_message, goodbye_message, welcome_enabled, goodbye_enabled)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(guild_id) DO UPDATE SET
            channel_id = excluded.channel_id,
            welcome_message = excluded.welcome_message,
            goodbye_message = excluded.goodbye_message,
            welcome_enabled = excluded.welcome_enabled,
            goodbye_enabled = excluded.goodbye_enabled
    ''', (
        str(guild_id),
        str(settings.get("channel_id")),
        settings.get("welcome_message"),
        settings.get("goodbye_message"),
        1 if settings.get("welcome_enabled") else 0,
        1 if settings.get("goodbye_enabled") else 0
    ))
    conn.commit()
    conn.close()

def load_welcome_settings_from_db(guild_id):
    """تحميل إعدادات رسائل الترحيب والمغادرة لسيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM welcome_settings WHERE guild_id = ?', (str(guild_id),))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "channel_id": row["channel_id"],
            "welcome_message": row["welcome_message"],
            "goodbye_message": row["goodbye_message"],
            "welcome_enabled": bool(row["welcome_enabled"]),
            "goodbye_enabled": bool(row["goodbye_enabled"])
        }
    return None

# --- دوال لإدارة نظام المستويات ---

def get_leveling_settings(guild_id):
    """جلب إعدادات نظام المستويات لسيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT enabled, xp_per_message, cooldown_seconds, xp_per_minute_in_voice FROM leveling_settings WHERE guild_id = ?', (str(guild_id),))
    row = cursor.fetchone()
    conn.close()
    
    defaults = {
        "enabled": True, 
        "xp_per_message": 15, 
        "cooldown_seconds": 60,
        "xp_per_minute_in_voice": 10
    }

    if row:
        try:
            settings = dict(row)
            return {
                "enabled": bool(settings.get("enabled", defaults["enabled"])),
                "xp_per_message": int(settings.get("xp_per_message", defaults["xp_per_message"])),
                "cooldown_seconds": int(settings.get("cooldown_seconds", defaults["cooldown_seconds"])),
                "xp_per_minute_in_voice": int(settings.get("xp_per_minute_in_voice", defaults["xp_per_minute_in_voice"]))
            }
        except (ValueError, TypeError):
            return defaults
    return defaults

def save_leveling_settings(guild_id, settings):
    """حفظ إعدادات نظام المستويات."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    defaults = get_leveling_settings(guild_id) # Get current or default settings
    
    try:
        xp_per_message = int(settings.get("xp_per_message", defaults["xp_per_message"]))
    except (ValueError, TypeError):
        xp_per_message = defaults["xp_per_message"]
        
    try:
        cooldown_seconds = int(settings.get("cooldown_seconds", defaults["cooldown_seconds"]))
    except (ValueError, TypeError):
        cooldown_seconds = defaults["cooldown_seconds"]
        
    try:
        xp_per_minute_in_voice = int(settings.get("xp_per_minute_in_voice", defaults["xp_per_minute_in_voice"]))
    except (ValueError, TypeError):
        xp_per_minute_in_voice = defaults["xp_per_minute_in_voice"]

    enabled = 1 if settings.get("enabled", defaults["enabled"]) else 0
    
    cursor.execute('''
        INSERT INTO leveling_settings (guild_id, enabled, xp_per_message, cooldown_seconds, xp_per_minute_in_voice)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(guild_id) DO UPDATE SET
            enabled = excluded.enabled,
            xp_per_message = excluded.xp_per_message,
            cooldown_seconds = excluded.cooldown_seconds,
            xp_per_minute_in_voice = excluded.xp_per_minute_in_voice
    ''', (
        str(guild_id),
        enabled,
        xp_per_message,
        cooldown_seconds,
        xp_per_minute_in_voice
    ))
    conn.commit()
    conn.close()

def get_user_level(guild_id, user_id):
    """جلب مستوى ونقاط خبرة المستخدم (النصية والصوتية)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT xp, level, voice_xp, voice_level FROM leveling_system WHERE guild_id = ? AND user_id = ?', (str(guild_id), str(user_id)))
    row = cursor.fetchone()
    conn.close()
    
    defaults = {"xp": 0, "level": 1, "voice_xp": 0, "voice_level": 1}
    
    if row:
        try:
            data = dict(row)
            return {
                "xp": int(data.get("xp", 0)),
                "level": int(data.get("level", 1)),
                "voice_xp": int(data.get("voice_xp", 0)),
                "voice_level": int(data.get("voice_level", 1))
            }
        except (ValueError, TypeError):
            return defaults
    return defaults

def update_user_level(guild_id, user_id, text_xp, text_level, voice_xp, voice_level):
    """تحديث جميع بيانات المستوى للمستخدم."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO leveling_system (guild_id, user_id, xp, level, voice_xp, voice_level)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(guild_id, user_id) DO UPDATE SET
            xp = excluded.xp,
            level = excluded.level,
            voice_xp = excluded.voice_xp,
            voice_level = excluded.voice_level
    ''', (str(guild_id), str(user_id), text_xp, text_level, voice_xp, voice_level))
    conn.commit()
    conn.close()

def get_leaderboard(guild_id, limit=10):
    """جلب قائمة الصدارة لسيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT user_id, xp, level FROM leveling_system
        WHERE guild_id = ?
        ORDER BY xp DESC
        LIMIT ?
    ''', (str(guild_id), limit))
    leaderboard = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return leaderboard

# --- دوال لإدارة الردود التلقائية ---

def get_auto_responses(guild_id):
    """جلب جميع الردود التلقائية لسيرفر معين."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT id, trigger, response FROM auto_responder WHERE guild_id = ?', (str(guild_id),))
    responses = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return responses

def add_auto_response(guild_id, trigger, response):
    """إضافة رد تلقائي جديد."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute('INSERT INTO auto_responder (guild_id, trigger, response) VALUES (?, ?, ?)', (str(guild_id), trigger, response))
        conn.commit()
    except sqlite3.IntegrityError:
        # Trigger already exists for this guild
        conn.close()
        return False
    conn.close()
    return True

def delete_auto_response(response_id):
    """حذف رد تلقائي."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM auto_responder WHERE id = ?', (response_id,))
    conn.commit()
    conn.close()

# --- دوال لإدارة الأدوار القابلة للتعيين الذاتي ---

def add_reaction_role_message(message_id, guild_id, channel_id, title):
    """إضافة رسالة أدوار تفاعلية جديدة."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO reaction_roles_messages (message_id, guild_id, channel_id, title) VALUES (?, ?, ?, ?)',
                   (str(message_id), str(guild_id), str(channel_id), title))
    conn.commit()
    conn.close()

def add_reaction_role_mapping(message_id, emoji, role_id):
    """إضافة ربط بين رمز تعبيري ودور."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO reaction_roles_map (message_id, emoji, role_id) VALUES (?, ?, ?)',
                   (str(message_id), emoji, str(role_id)))
    conn.commit()
    conn.close()

def get_all_reaction_role_messages():
    """جلب جميع رسائل الأدوار التفاعلية."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT message_id, guild_id FROM reaction_roles_messages')
    messages = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return messages

def get_reaction_role_map(message_id):
    """جلب خريطة الأدوار لرسالة معينة."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT emoji, role_id FROM reaction_roles_map WHERE message_id = ?', (str(message_id),))
    role_map = {row['emoji']: str(row['role_id']) for row in cursor.fetchall()}
    conn.close()
    return role_map

def delete_reaction_role_message(message_id):
    """حذف رسالة أدوار تفاعلية وجميع ارتباطاتها."""
    conn = get_db_connection()
    cursor = conn.cursor()
    # The foreign key with ON DELETE CASCADE should handle deleting the mappings
    cursor.execute('DELETE FROM reaction_roles_messages WHERE message_id = ?', (str(message_id),))
    conn.commit()
    conn.close()

# يمكنك إضافة دالة هنا لنقل البيانات من ملفات JSON إلى قاعدة البيانات إذا لزم الأمر
