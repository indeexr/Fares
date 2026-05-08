import csv
import io
import os
import logging
from collections import deque
from datetime import datetime
from threading import Thread

import psycopg2
import psycopg2.extras
import telebot
from flask import Flask, jsonify
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from waitress import serve

# ─── Config ───────────────────────────────────────────────────────────────────

BOT_TOKEN    = os.environ.get("BOT_TOKEN", "")
PORT         = int(os.environ.get("PORT", 8000))
ADMIN_ID     = int(os.environ.get("ADMIN_ID", 0))
DIVIDER      = "━━━━━━━━━━━━━━━━━━━━"

# Render supplies DATABASE_URL as postgres://… — psycopg2 needs postgresql://
_raw_db_url  = os.environ.get("DATABASE_URL", "")
DATABASE_URL = _raw_db_url.replace("postgres://", "postgresql://", 1)

# ─── Category maps ────────────────────────────────────────────────────────────

CATEGORY_ICONS = {
    "PDF":        "📄",
    "Word":       "📝",
    "PowerPoint": "📊",
    "Excel":      "📈",
    "TXT":        "🗒️",
    "صوت":        "🎵",
    "مستند":      "📁",
}

CATEGORY_AR = {
    "PDF":        "PDF",
    "Word":       "Word",
    "PowerPoint": "PowerPoint",
    "Excel":      "Excel",
    "TXT":        "نص",
    "صوت":        "صوت",
    "مستند":      "مستند",
}

# ─── Database helpers ─────────────────────────────────────────────────────────

def get_conn():
    return psycopg2.connect(DATABASE_URL)


def init_db():
    conn = get_conn()
    cur  = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS lectures (
            id           SERIAL  PRIMARY KEY,
            doctor_name  TEXT    NOT NULL,
            lecture_name TEXT    NOT NULL,
            file_id      TEXT    NOT NULL,
            category     TEXT    NOT NULL DEFAULT  مستند ,
            added_by     BIGINT  NOT NULL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id    BIGINT PRIMARY KEY,
            first_seen TIMESTAMP DEFAULT NOW()
        )
    """)
    # Add columns if they were missing in an older schema
    for col_sql in [
        "ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT  مستند ",
        "ADD COLUMN IF NOT EXISTS added_by BIGINT NOT NULL DEFAULT 0",
    ]:
        try:
            cur.execute(f"ALTER TABLE lectures {col_sql}")
        except Exception:
            conn.rollback()
    conn.commit()
    cur.close()
    conn.close()
    print("Database initialised.")


# ─── Flask web server ─────────────────────────────────────────────────────────

flask_app = Flask(__name__)
MAX_LOGS  = 100
ping_log  = deque(maxlen=MAX_LOGS)

logging.basicConfig(
    filename="ping_log.txt",
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def _log_ping(source: str, note: str = ""):
    entry = {
        "time":   datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "note":   note,
    }
    ping_log.appendleft(entry)
    logging.info(f"PING  source={source}  note={note}")


@flask_app.route("/")
def home():
    _log_ping("browser", "page visit")
    rows = ""
    for e in ping_log:
        rows += f"<tr><td>{e[ time ]}</td><td>{e[ source ]}</td><td>{e[ note ]}</td></tr>"
    if not rows:
        rows = "<tr><td colspan= 3  style= text-align:center;opacity:.5 >لا توجد سجلات بعد</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0"/>
  <meta http-equiv="refresh" content="30"/>
  <title>بوت محاضراتي</title>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0}}
    body{{font-family: Segoe UI ,Tahoma,Arial,sans-serif;
      background:linear-gradient(135deg,#1a1a2e,#16213e,#0f3460);
      min-height:100vh;color:#fff;padding:30px 16px}}
    .container{{max-width:720px;margin:0 auto}}
    .card{{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.12);
      border-radius:16px;padding:28px;backdrop-filter:blur(12px);
      box-shadow:0 16px 48px rgba(0,0,0,.4);margin-bottom:20px}}
    .header{{text-align:center}}
    .icon{{font-size:52px}}
    h1{{font-size:22px;font-weight:700;margin:10px 0 4px}}
    .sub{{font-size:13px;color:rgba(255,255,255,.5)}}
    .badge{{display:inline-flex;align-items:center;gap:6px;background:#22c55e;
      color:#fff;font-size:12px;font-weight:600;padding:5px 14px;
      border-radius:999px;margin-top:14px}}
    .dot{{width:8px;height:8px;background:#fff;border-radius:50%;
      animation:pulse 1.4s infinite}}
    @keyframes pulse{{0%,100%{{opacity:1}}50%{{opacity:.25}}}}
    .endpoints{{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;justify-content:center}}
    .ep{{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.18);
      border-radius:8px;padding:5px 12px;font-size:12px;font-family:monospace;color:#93c5fd}}
    h2{{font-size:15px;font-weight:600;margin-bottom:14px;color:rgba(255,255,255,.8)}}
    table{{width:100%;border-collapse:collapse;font-size:13px}}
    th{{text-align:right;padding:8px 10px;background:rgba(255,255,255,.08);
      color:rgba(255,255,255,.6);font-weight:500}}
    td{{padding:9px 10px;border-bottom:1px solid rgba(255,255,255,.06);
      color:rgba(255,255,255,.85)}}
    tr:last-child td{{border-bottom:none}}
    tr:hover td{{background:rgba(255,255,255,.04)}}
    .refresh{{text-align:center;font-size:11px;color:rgba(255,255,255,.3);margin-top:10px}}
  </style>
</head>
<body>
  <div class="container">
    <div class="card header">
      <div class="icon">📚</div>
      <h1>بوت أرشيف المحاضرات</h1>
      <div class="sub">University Lecture Archive Bot</div>
      <div class="badge"><span class="dot"></span> يعمل الآن</div>
      <div class="endpoints">
        <span class="ep">GET /</span>
        <span class="ep">GET /ping</span>
        <span class="ep">GET /health</span>
        <span class="ep">GET /logs</span>
      </div>
    </div>
    <div class="card">
      <h2>📋 سجل الـ Pings الأخيرة</h2>
      <table>
        <thead><tr><th>الوقت</th><th>المصدر</th><th>الملاحظة</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
      <div class="refresh">يتحدث تلقائياً كل 30 ثانية</div>
    </div>
  </div>
</body>
</html>"""


@flask_app.route("/ping")
def ping():
    _log_ping("cron-job", "automated ping")
    return jsonify({"status": "ok", "message": "pong"}), 200


@flask_app.route("/health")
def health():
    _log_ping("health-check", "health endpoint")
    return jsonify({
        "status":         "running",
        "pings_recorded": len(ping_log),
        "last_ping":      ping_log[0]["time"] if ping_log else None,
    }), 200


@flask_app.route("/logs")
def logs():
    return jsonify(list(ping_log)), 200


@flask_app.route("/backup")
def backup():
    from flask import request, Response
    secret = request.args.get("secret", "")
    if secret != BOT_TOKEN:
        return jsonify({"error": "Unauthorized"}), 401

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT id, doctor_name, lecture_name, category, added_by, file_id FROM lectures ORDER BY id"
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "doctor_name", "lecture_name", "category", "added_by", "file_id"])
    writer.writerows(rows)

    filename = f"lectures_backup_{datetime.now().strftime( %Y%m%d_%H%M%S )}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ─── Telegram bot ─────────────────────────────────────────────────────────────

bot         = telebot.TeleBot(BOT_TOKEN)
user_states = {}


def detect_category(message):
    if message.audio:
        return "صوت"
    if not message.document:
        return "مستند"
    mime = (message.document.mime_type or "").lower().strip()
    if "pdf" in mime:
        return "PDF"
    if "word" in mime or "msword" in mime or "wordprocessingml" in mime:
        return "Word"
    if "powerpoint" in mime or "presentationml" in mime or "ms-ppt" in mime:
        return "PowerPoint"
    if "excel" in mime or "spreadsheetml" in mime or "ms-excel" in mime:
        return "Excel"
    if mime == "text/plain":
        return "TXT"
    return "مستند"


def get_file_id(message):
    if message.document:
        return message.document.file_id
    if message.audio:
        return message.audio.file_id
    return None


def get_main_menu():
    markup = InlineKeyboardMarkup(row_width=1)
    markup.add(InlineKeyboardButton("➕  إضافة محاضرة",     callback_data="add_lecture"))
    markup.add(InlineKeyboardButton("🔍  بحث في محاضراتي",  callback_data="search_lectures"))
    markup.add(InlineKeyboardButton("🗑️  حذف من محاضراتي", callback_data="delete_lecture"))
    markup.add(InlineKeyboardButton("👨‍🏫  جميع الدكاترة",   callback_data="all_doctors"))
    markup.add(InlineKeyboardButton("📊  إحصائياتي",         callback_data="stats"))
    return markup


def get_confirm_delete_buttons(lecture_id):
    markup = InlineKeyboardMarkup()
    markup.row(
        InlineKeyboardButton("✅  نعم، احذف", callback_data=f"delete_confirm:{lecture_id}"),
        InlineKeyboardButton("❌  إلغاء",     callback_data=f"delete_cancel:{lecture_id}"),
    )
    return markup


# ── /start & /cancel ──────────────────────────────────────────────────────────

@bot.message_handler(commands=["start", "help"])
def start(message):
    name = message.from_user.first_name or "بك"
    bot.send_message(
        message.chat.id,
        f"📚 *أرشيف محاضراتي الخاص*\n"
        f"{DIVIDER}\n"
        f"أهلاً {name}! 🎓\n\n"
        f"هنا تجد محاضراتك الخاصة فقط.\n"
        f"كل مستخدم يرى ويدير ملفاته بشكل مستقل تماماً.\n\n"
        f"اختر من القائمة 👇",
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )
    try:
        conn = get_conn()
        cur  = conn.cursor()
        cur.execute(
            "INSERT INTO users (user_id) VALUES (%s) ON CONFLICT DO NOTHING",
            (message.from_user.id,),
        )
        conn.commit()
        cur.close()
        conn.close()
    except Exception:
        pass


@bot.message_handler(commands=["cancel"])
def cancel_command(message):
    user_states.pop(message.from_user.id, None)
    bot.send_message(message.chat.id, "❌ تم إلغاء العملية.", reply_markup=get_main_menu())


@bot.message_handler(commands=["backup"])
def backup_command(message):
    user_id = message.from_user.id
    bot.send_message(message.chat.id, "⏳ جاري تجهيز النسخة الاحتياطية...")

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT id, doctor_name, lecture_name, category, file_id FROM lectures "
        "WHERE added_by = %s ORDER BY doctor_name, lecture_name",
        (user_id,),
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()

    if not rows:
        bot.send_message(
            message.chat.id,
            f"📦 *نسخة احتياطية*\n{DIVIDER}\n\nلا توجد محاضرات لتصديرها بعد.",
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )
        return

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "doctor_name", "lecture_name", "category", "file_id"])
    writer.writerows(rows)

    csv_bytes = io.BytesIO(output.getvalue().encode("utf-8-sig"))
    filename  = f"lectures_backup_{datetime.now().strftime( %Y%m%d_%H%M%S )}.csv"
    csv_bytes.name = filename

    bot.send_document(
        message.chat.id,
        csv_bytes,
        caption=(
            f"📦 *نسخة احتياطية*\n"
            f"{DIVIDER}\n\n"
            f"✅ تم تصدير *{len(rows)}* محاضرة بنجاح.\n"
            f"📅 {datetime.now().strftime( %Y-%m-%d %H:%M )}"
        ),
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )


@bot.message_handler(commands=["restore"])
def restore_command(message):
    user_states[message.from_user.id] = {"step": "waiting_restore_file"}
    bot.send_message(
        message.chat.id,
        f"📥 *استعادة النسخة الاحتياطية*\n"
        f"{DIVIDER}\n\n"
        f"أرسل ملف CSV الذي حصلت عليه من أمر /backup.\n\n"
        f"⚠️ سيتم تخطي المحاضرات المكررة تلقائياً.\n"
        f"أرسل /cancel للإلغاء.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["import"])
def import_command(message):
    user_states[message.from_user.id] = {"step": "waiting_restore_file"}
    bot.send_message(
        message.chat.id,
        f"📤 *استيراد البيانات — ترحيل من البوت القديم*\n"
        f"{DIVIDER}\n\n"
        f"خطوات الترحيل:\n"
        f"1️⃣ اذهب إلى البوت القديم على Replit\n"
        f"2️⃣ أرسل /backup هناك للحصول على ملف CSV\n"
        f"3️⃣ أرسل ذلك الملف هنا الآن\n\n"
        f"⚠️ سيتم تخطي المحاضرات المكررة تلقائياً.\n"
        f"أرسل /cancel للإلغاء.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["broadcast"])
def broadcast_command(message):
    if message.from_user.id != ADMIN_ID:
        bot.send_message(message.chat.id, "🚫 هذا الأمر متاح للمشرف فقط.")
        return

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0]
    cur.close()
    conn.close()

    user_states[message.from_user.id] = {"step": "waiting_broadcast_message"}
    bot.send_message(
        message.chat.id,
        f"📢 *إرسال رسالة جماعية*\n"
        f"{DIVIDER}\n\n"
        f"سيتم إرسال الرسالة إلى *{total_users}* مستخدم.\n\n"
        f"أرسل نص الرسالة الآن.\n"
        f"أرسل /cancel للإلغاء.",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["admin"])
def admin_command(message):
    if message.from_user.id != ADMIN_ID:
        bot.send_message(message.chat.id, "🚫 هذا الأمر متاح للمشرف فقط.")
        return

    conn = get_conn()
    cur  = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM lectures")
    total_lectures = cur.fetchone()[0]

    cur.execute("SELECT COUNT(DISTINCT added_by) FROM lectures")
    total_users = cur.fetchone()[0]

    cur.execute("SELECT COUNT(DISTINCT doctor_name) FROM lectures")
    total_doctors = cur.fetchone()[0]

    cur.execute(
        "SELECT category, COUNT(*) AS n FROM lectures GROUP BY category ORDER BY n DESC"
    )
    by_category = cur.fetchall()

    cur.execute(
        "SELECT doctor_name, COUNT(*) AS n FROM lectures GROUP BY doctor_name ORDER BY n DESC LIMIT 5"
    )
    top_doctors = cur.fetchall()

    cur.execute(
        "SELECT added_by, COUNT(*) AS n FROM lectures GROUP BY added_by ORDER BY n DESC LIMIT 5"
    )
    top_users = cur.fetchall()

    cur.close()
    conn.close()

    category_lines = "\n".join(
        f"  {CATEGORY_ICONS.get(cat,  📁 )} {CATEGORY_AR.get(cat, cat)}: *{n}*"
        for cat, n in by_category
    ) or "  لا توجد بيانات."

    doctor_lines = "\n".join(
        f"  {i+1}. {doc}: *{n}* محاضرة"
        for i, (doc, n) in enumerate(top_doctors)
    ) or "  لا توجد بيانات."

    user_lines = "\n".join(
        f"  `{uid}`: *{n}* محاضرة"
        for uid, n in top_users
    ) or "  لا توجد بيانات."

    bot.send_message(
        message.chat.id,
        f"🛡️ *لوحة المشرف*\n"
        f"{DIVIDER}\n\n"
        f"📚 إجمالي المحاضرات: *{total_lectures}*\n"
        f"👥 إجمالي المستخدمين: *{total_users}*\n"
        f"👨‍🏫 إجمالي الدكاترة: *{total_doctors}*\n\n"
        f"{DIVIDER}\n"
        f"*التوزيع حسب النوع:*\n{category_lines}\n\n"
        f"{DIVIDER}\n"
        f"*أكثر 5 دكاترة محاضرات:*\n{doctor_lines}\n\n"
        f"{DIVIDER}\n"
        f"*أكثر 5 مستخدمين نشاطاً:*\n{user_lines}",
        parse_mode="Markdown",
    )


# ── Inline callbacks ──────────────────────────────────────────────────────────

@bot.callback_query_handler(func=lambda c: c.data == "add_lecture")
def add_lecture_start(call):
    user_states[call.from_user.id] = {"step": "waiting_doctor_name"}
    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        f"➕ *إضافة محاضرة جديدة*\n{DIVIDER}\n\n👨‍⚕️ أدخل *اسم الدكتور*:",
        parse_mode="Markdown",
    )


@bot.callback_query_handler(func=lambda c: c.data == "search_lectures")
def search_lectures_start(call):
    user_states[call.from_user.id] = {"step": "waiting_search_query"}
    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        f"🔍 *بحث في محاضراتي*\n{DIVIDER}\n\nأدخل *اسم الدكتور* أو *اسم المحاضرة* للبحث:",
        parse_mode="Markdown",
    )


@bot.callback_query_handler(func=lambda c: c.data == "delete_lecture")
def delete_lecture_start(call):
    user_states[call.from_user.id] = {"step": "waiting_delete_query"}
    bot.answer_callback_query(call.id)
    bot.send_message(
        call.message.chat.id,
        f"🗑️ *حذف من محاضراتي*\n{DIVIDER}\n\nأدخل *اسم الدكتور* أو *اسم المحاضرة* للبحث:",
        parse_mode="Markdown",
    )


@bot.callback_query_handler(func=lambda c: c.data == "all_doctors")
def all_doctors(call):
    user_id = call.from_user.id
    bot.answer_callback_query(call.id)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT DISTINCT doctor_name FROM lectures WHERE added_by = %s ORDER BY doctor_name",
        (user_id,),
    )
    doctors = [row[0] for row in cur.fetchall()]
    cur.close()
    conn.close()

    if not doctors:
        bot.send_message(
            call.message.chat.id,
            f"👨‍🏫 *جميع الدكاترة*\n{DIVIDER}\n\nلا توجد محاضرات مضافة بعد.",
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )
        return

    markup = InlineKeyboardMarkup(row_width=1)
    for doctor in doctors:
        markup.add(InlineKeyboardButton(f"👨‍🏫  {doctor}", callback_data=f"view_doctor:{doctor[:50]}"))

    bot.send_message(
        call.message.chat.id,
        f"👨‍🏫 *جميع الدكاترة*\n{DIVIDER}\n\nلديك محاضرات من *{len(doctors)}* دكتور:",
        parse_mode="Markdown",
        reply_markup=markup,
    )


@bot.callback_query_handler(func=lambda c: c.data == "stats")
def stats_callback(call):
    bot.answer_callback_query(call.id)
    user_id = call.from_user.id

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM lectures WHERE added_by = %s", (user_id,))
    total = cur.fetchone()[0]
    cur.execute("SELECT COUNT(DISTINCT doctor_name) FROM lectures WHERE added_by = %s", (user_id,))
    doctors_count = cur.fetchone()[0]
    cur.execute(
        "SELECT category, COUNT(*) FROM lectures WHERE added_by = %s GROUP BY category ORDER BY COUNT(*) DESC",
        (user_id,),
    )
    by_category = cur.fetchall()
    cur.close()
    conn.close()

    breakdown = "\n".join(
        f"  {CATEGORY_ICONS.get(cat, 📁 )} {CATEGORY_AR.get(cat,cat)}: *{count}* ملف"
        for cat, count in by_category
    ) or "  لا توجد محاضرات بعد."

    bot.send_message(
        call.message.chat.id,
        f"📊 *إحصائياتي الشخصية*\n{DIVIDER}\n\n"
        f"📚 إجمالي محاضراتي: *{total}*\n"
        f"👨‍🏫 عدد الدكاترة: *{doctors_count}*\n\n"
        f"{DIVIDER}\n*التوزيع حسب النوع:*\n{breakdown}",
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("view_doctor:"))
def view_doctor_lectures(call):
    user_id     = call.from_user.id
    doctor_name = call.data[len("view_doctor:"):]
    bot.answer_callback_query(call.id)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT id, lecture_name, file_id, category FROM lectures WHERE added_by = %s AND doctor_name = %s",
        (user_id, doctor_name),
    )
    results = cur.fetchall()
    cur.close()
    conn.close()

    if not results:
        bot.send_message(
            call.message.chat.id,
            f"❌ لا توجد محاضرات لـ *{doctor_name}*.",
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )
        return

    bot.send_message(
        call.message.chat.id,
        f"👨‍🏫 *{doctor_name}*\n{DIVIDER}\n\n📋 *{len(results)}* محاضرة:",
        parse_mode="Markdown",
    )
    for lecture_id, lecture_name, file_id, category in results:
        icon    = CATEGORY_ICONS.get(category, "📁")
        cat_ar  = CATEGORY_AR.get(category, category)
        caption = f"{icon} *{cat_ar}*\n{DIVIDER}\n👨‍⚕️ *{doctor_name}*\n📖 {lecture_name}"
        markup  = InlineKeyboardMarkup()
        markup.add(InlineKeyboardButton("🗑️  حذف هذه المحاضرة", callback_data=f"delete_ask:{lecture_id}"))
        try:
            bot.send_document(call.message.chat.id, file_id, caption=caption, parse_mode="Markdown", reply_markup=markup)
        except Exception:
            bot.send_message(call.message.chat.id, f"{caption}\n\n_⚠️ تعذّر إرسال الملف_", parse_mode="Markdown", reply_markup=markup)

    bot.send_message(call.message.chat.id, "ماذا تريد أن تفعل بعد ذلك؟ 👇", reply_markup=get_main_menu())


@bot.callback_query_handler(func=lambda c: c.data.startswith("delete_ask:"))
def delete_ask(call):
    lecture_id = call.data.split(":")[1]
    user_id    = call.from_user.id
    bot.answer_callback_query(call.id)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT doctor_name, lecture_name, category, added_by FROM lectures WHERE id = %s",
        (lecture_id,),
    )
    row = cur.fetchone()
    cur.close()
    conn.close()

    if not row:
        bot.send_message(call.message.chat.id, "⚠️ المحاضرة غير موجودة. ربما تم حذفها مسبقاً.")
        return
    doctor_name, lecture_name, category, added_by = row
    if added_by != user_id:
        bot.answer_callback_query(call.id, "🚫 لا يمكنك حذف محاضرات الآخرين.", show_alert=True)
        return

    icon   = CATEGORY_ICONS.get(category, "📁")
    cat_ar = CATEGORY_AR.get(category, category)
    bot.send_message(
        call.message.chat.id,
        f"⚠️ *تأكيد الحذف*\n{DIVIDER}\n\n"
        f"هل أنت متأكد من حذف هذه المحاضرة؟\n\n"
        f"{icon} *{cat_ar}*\n👨‍⚕️ *{doctor_name}*\n📖 {lecture_name}",
        parse_mode="Markdown",
        reply_markup=get_confirm_delete_buttons(lecture_id),
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("delete_confirm:"))
def delete_confirm(call):
    lecture_id = call.data.split(":")[1]
    user_id    = call.from_user.id
    bot.answer_callback_query(call.id)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT doctor_name, lecture_name, added_by FROM lectures WHERE id = %s",
        (lecture_id,),
    )
    row = cur.fetchone()
    if not row:
        cur.close()
        conn.close()
        bot.send_message(call.message.chat.id, "⚠️ المحاضرة غير موجودة. ربما تم حذفها مسبقاً.")
        return
    doctor_name, lecture_name, added_by = row
    if added_by != user_id:
        cur.close()
        conn.close()
        bot.answer_callback_query(call.id, "🚫 لا يمكنك حذف محاضرات الآخرين.", show_alert=True)
        return

    cur.execute("DELETE FROM lectures WHERE id = %s", (lecture_id,))
    conn.commit()
    cur.close()
    conn.close()

    bot.edit_message_text(
        f"🗑️ *تم الحذف بنجاح!*\n{DIVIDER}\n\n👨‍⚕️ *{doctor_name}*\n📖 {lecture_name}",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        parse_mode="Markdown",
    )
    bot.send_message(call.message.chat.id, "ماذا تريد أن تفعل بعد ذلك؟ 👇", reply_markup=get_main_menu())


@bot.callback_query_handler(func=lambda c: c.data.startswith("delete_cancel:"))
def delete_cancel(call):
    bot.answer_callback_query(call.id, "تم الإلغاء.")
    bot.edit_message_text(
        "❌ تم إلغاء الحذف.",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
    )


# ── Multi-step message handlers ───────────────────────────────────────────────

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_doctor_name")
def receive_doctor_name(message):
    user_states[message.from_user.id]["doctor_name"] = message.text.strip()
    user_states[message.from_user.id]["step"] = "waiting_lecture_name"
    bot.send_message(message.chat.id, "📖 أدخل *اسم المحاضرة*:", parse_mode="Markdown")


@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_lecture_name")
def receive_lecture_name(message):
    user_states[message.from_user.id]["lecture_name"] = message.text.strip()
    user_states[message.from_user.id]["step"] = "waiting_file"
    bot.send_message(message.chat.id, "📎 أرسل *ملف المحاضرة*:", parse_mode="Markdown")


@bot.message_handler(
    content_types=["document"],
    func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_restore_file",
)
def receive_restore_file(message):
    user_id = message.from_user.id
    user_states.pop(user_id, None)

    mime     = (message.document.mime_type or "").lower()
    filename = (message.document.file_name or "").lower()
    if "csv" not in mime and not filename.endswith(".csv"):
        bot.send_message(
            message.chat.id,
            "⚠️ يجب أن يكون الملف بصيغة CSV فقط.\nأرسل /restore للمحاولة مرة أخرى.",
            reply_markup=get_main_menu(),
        )
        return

    bot.send_message(message.chat.id, "⏳ جاري معالجة الملف...")

    try:
        file_info  = bot.get_file(message.document.file_id)
        downloaded = bot.download_file(file_info.file_path)
        text       = downloaded.decode("utf-8-sig")
        reader     = csv.DictReader(io.StringIO(text))

        required_cols = {"doctor_name", "lecture_name", "category", "file_id"}
        if not required_cols.issubset(set(reader.fieldnames or [])):
            bot.send_message(
                message.chat.id,
                f"⚠️ الملف لا يحتوي على الأعمدة المطلوبة:\n`{ ,  .join(sorted(required_cols))}`\n\nأرسل /restore للمحاولة مرة أخرى.",
                parse_mode="Markdown",
                reply_markup=get_main_menu(),
            )
            return

        csv_rows = list(reader)
        if not csv_rows:
            bot.send_message(
                message.chat.id,
                "⚠️ الملف فارغ. لا توجد محاضرات للاستعادة.",
                reply_markup=get_main_menu(),
            )
            return

        conn = get_conn()
        cur  = conn.cursor()

        cur.execute("SELECT file_id FROM lectures WHERE added_by = %s", (user_id,))
        existing_ids = {row[0] for row in cur.fetchall()}

        inserted = skipped = errors = 0
        for row in csv_rows:
            try:
                fid          = (row.get("file_id")      or "").strip()
                doctor_name  = (row.get("doctor_name")  or "").strip()
                lecture_name = (row.get("lecture_name") or "").strip()
                category     = (row.get("category")     or "مستند").strip()

                if not fid or not doctor_name or not lecture_name:
                    errors += 1
                    continue
                if fid in existing_ids:
                    skipped += 1
                    continue

                cur.execute(
                    "INSERT INTO lectures (doctor_name, lecture_name, file_id, category, added_by) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (doctor_name, lecture_name, fid, category, user_id),
                )
                existing_ids.add(fid)
                inserted += 1
            except Exception:
                errors += 1

        conn.commit()
        cur.close()
        conn.close()

        lines = [f"📥 *نتيجة الاستعادة*\n{DIVIDER}\n"]
        lines.append(f"✅ تم استعادة: *{inserted}* محاضرة")
        lines.append(f"⏭️ تم تخطيها (مكررة): *{skipped}*")
        if errors:
            lines.append(f"⚠️ صفوف بها خطأ: *{errors}*")

        bot.send_message(
            message.chat.id,
            "\n".join(lines),
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )

    except Exception:
        bot.send_message(
            message.chat.id,
            "❌ حدث خطأ أثناء معالجة الملف. تأكد أن الملف سليم وأرسل /restore للمحاولة مرة أخرى.",
            reply_markup=get_main_menu(),
        )


@bot.message_handler(
    content_types=["document", "photo", "video", "audio"],
    func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_file",
)
def receive_file(message):
    if message.photo or message.video:
        bot.send_message(
            message.chat.id,
            "⚠️ لا يمكن قبول الصور أو مقاطع الفيديو.\n\nأرسل الملف كمستند من جهازك.",
        )
        return

    state   = user_states.get(message.from_user.id, {})
    file_id = get_file_id(message)
    if not file_id:
        bot.send_message(message.chat.id, "⚠️ تعذّر استقبال الملف. حاول مرة أخرى.")
        return

    category     = detect_category(message)
    doctor_name  = state.get("doctor_name", "")
    lecture_name = state.get("lecture_name", "")
    icon         = CATEGORY_ICONS.get(category, "📁")
    cat_ar       = CATEGORY_AR.get(category, category)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "INSERT INTO lectures (doctor_name, lecture_name, file_id, category, added_by) VALUES (%s, %s, %s, %s, %s)",
        (doctor_name, lecture_name, file_id, category, message.from_user.id),
    )
    conn.commit()
    cur.close()
    conn.close()

    user_states.pop(message.from_user.id, None)
    bot.send_message(
        message.chat.id,
        f"✅ *تم حفظ المحاضرة بنجاح!*\n{DIVIDER}\n\n"
        f"👨‍⚕️ الدكتور: *{doctor_name}*\n"
        f"📖 المحاضرة: *{lecture_name}*\n"
        f"{icon} النوع: *{cat_ar}*",
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )


@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_search_query")
def search_lectures(message):
    query   = message.text.strip()
    user_id = message.from_user.id
    user_states.pop(user_id, None)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT id, doctor_name, lecture_name, file_id, category FROM lectures "
        "WHERE added_by = %s AND (doctor_name ILIKE %s OR lecture_name ILIKE %s)",
        (user_id, f"%{query}%", f"%{query}%"),
    )
    results = cur.fetchall()
    cur.close()
    conn.close()

    if not results:
        bot.send_message(
            message.chat.id,
            f"🔍 *نتائج البحث*\n{DIVIDER}\n\n❌ لم يتم العثور على محاضرات مطابقة لـ: *{query}*",
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )
        return

    bot.send_message(
        message.chat.id,
        f"🔍 *نتائج البحث*\n{DIVIDER}\n\n📋 تم العثور على *{len(results)}* محاضرة:",
        parse_mode="Markdown",
    )
    for _, doctor_name, lecture_name, file_id, category in results:
        icon    = CATEGORY_ICONS.get(category, "📁")
        cat_ar  = CATEGORY_AR.get(category, category)
        caption = f"{icon} *{cat_ar}*\n{DIVIDER}\n👨‍⚕️ *{doctor_name}*\n📖 {lecture_name}"
        try:
            bot.send_document(message.chat.id, file_id, caption=caption, parse_mode="Markdown")
        except Exception:
            bot.send_message(message.chat.id, f"{caption}\n\n_⚠️ تعذّر إرسال الملف_", parse_mode="Markdown")

    bot.send_message(message.chat.id, "ماذا تريد أن تفعل بعد ذلك؟ 👇", reply_markup=get_main_menu())


@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_delete_query")
def delete_search(message):
    query   = message.text.strip()
    user_id = message.from_user.id
    user_states.pop(user_id, None)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute(
        "SELECT id, doctor_name, lecture_name, file_id, category FROM lectures "
        "WHERE added_by = %s AND (doctor_name ILIKE %s OR lecture_name ILIKE %s)",
        (user_id, f"%{query}%", f"%{query}%"),
    )
    results = cur.fetchall()
    cur.close()
    conn.close()

    if not results:
        bot.send_message(
            message.chat.id,
            f"🗑️ *حذف محاضرة*\n{DIVIDER}\n\n❌ لم يتم العثور على محاضرات مطابقة لـ: *{query}*",
            parse_mode="Markdown",
            reply_markup=get_main_menu(),
        )
        return

    bot.send_message(
        message.chat.id,
        f"🗑️ *نتائج البحث للحذف*\n{DIVIDER}\n\n📋 تم العثور على *{len(results)}* محاضرة:",
        parse_mode="Markdown",
    )
    for lecture_id, doctor_name, lecture_name, file_id, category in results:
        icon    = CATEGORY_ICONS.get(category, "📁")
        cat_ar  = CATEGORY_AR.get(category, category)
        caption = f"{icon} *{cat_ar}*\n{DIVIDER}\n👨‍⚕️ *{doctor_name}*\n📖 {lecture_name}"
        markup  = InlineKeyboardMarkup()
        markup.add(InlineKeyboardButton("🗑️  حذف هذه المحاضرة", callback_data=f"delete_ask:{lecture_id}"))
        try:
            bot.send_document(message.chat.id, file_id, caption=caption, parse_mode="Markdown", reply_markup=markup)
        except Exception:
            bot.send_message(message.chat.id, f"{caption}\n\n_⚠️ تعذّر إرسال الملف_", parse_mode="Markdown", reply_markup=markup)

    bot.send_message(message.chat.id, "اختر المحاضرة التي تريد حذفها 👆", reply_markup=get_main_menu())


@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get("step") == "waiting_broadcast_message")
def receive_broadcast_message(message):
    if message.from_user.id != ADMIN_ID:
        user_states.pop(message.from_user.id, None)
        return

    text = (message.text or "").strip()
    if not text:
        bot.send_message(
            message.chat.id,
            "⚠️ الرسالة فارغة. أرسل نص الرسالة أو /cancel للإلغاء.",
        )
        return

    user_states.pop(message.from_user.id, None)

    conn = get_conn()
    cur  = conn.cursor()
    cur.execute("SELECT user_id FROM users")
    user_ids = [row[0] for row in cur.fetchall()]
    cur.close()
    conn.close()

    bot.send_message(message.chat.id, f"⏳ جاري الإرسال إلى {len(user_ids)} مستخدم...")

    sent = failed = 0
    for uid in user_ids:
        try:
            bot.send_message(
                uid,
                f"📢 *رسالة من إدارة البوت*\n{DIVIDER}\n\n{text}",
                parse_mode="Markdown",
            )
            sent += 1
        except Exception:
            failed += 1

    bot.send_message(
        message.chat.id,
        f"📢 *نتيجة الإرسال الجماعي*\n"
        f"{DIVIDER}\n\n"
        f"✅ تم الإرسال: *{sent}*\n"
        f"❌ فشل الإرسال: *{failed}*",
        parse_mode="Markdown",
        reply_markup=get_main_menu(),
    )


@bot.message_handler(func=lambda m: True)
def fallback(message):
    bot.send_message(message.chat.id, "الرجاء استخدام القائمة أدناه 👇", reply_markup=get_main_menu())


# ─── Entry point ──────────────────────────────────────────────────────────────

def run_bot():
    print("Bot polling started...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)


if __name__ == "__main__":
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN is not set.")
        exit(1)
    if not DATABASE_URL:
        print("ERROR: DATABASE_URL is not set.")
        exit(1)

    init_db()

    # Telegram bot runs in a background thread
    bot_thread = Thread(target=run_bot, daemon=True)
    bot_thread.start()

    # Flask/Waitress web server runs on the main thread
    # Render requires an HTTP server binding to $PORT
    print(f"Web server starting on port {PORT}...")
    serve(flask_app, host="0.0.0.0", port=PORT, threads=4)