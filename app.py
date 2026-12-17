"""
QOROVUL - Telegram guruh boti: davomat + xavfsizlik (ma'lumotlar bazasiz).

Ishga tushirish:
    pip install "python-telegram-bot[job-queue]"
    Faylning pastidagi SOZLAMALAR qismida BOT_TOKEN = "" ga tokenni yozing
    (yoki muhit o'zgaruvchisi: export BOT_TOKEN="...")
    python bot.py

Botni guruhga qo'shing va ADMIN qiling. Adminlikda quyidagi huquqlar bo'lsin:
"A'zolarni cheklash/chiqarish (Ban users)" va "Xabarlarni o'qish".

=== DAVOMAT ===
 1. Guruhda (admin) yozing:  /guruh 1
 2. O'quvchilarni kiriting:  /qosh Familya Ism
 3. Davomat vaqti 14:30 - 16:00. Shu vaqt ichida admin guruhga yozadi:
        1, 4, 6, 7                         (kelmaganlar raqami)
        1, 4, 6, 7 shular bugun darsga kelmadi
        hamma keldi                        (yoki 0)
    Bot guruhga hisobot tashlaydi: kimlar keldi, kimlar kelmadi.
 4. Davomat kiritilgan bo'lsa, bot HECH QACHON qayta so'ramaydi.
 5. 15:50 gacha davomat kiritilmagan bo'lsa, bot eslatib so'raydi.

=== XAVFSIZLIK ===
 Admin bo'lmagan odam guruhga kimnidir qo'shsa yoki kimdir havola orqali
 kirsa: bot uni darhol cheklaydi (yozolmaydi), adminlarga xabar yuboradi va
 [✅ Ruxsat] / [🚫 Chiqarish] tugmalarini beradi. Admin qo'shgan odamlar
 tekshirilmaydi. Admin bo'lmagan odam qo'shgan BOT avtomatik chiqariladi.

Buyruqlar (admin):
    /guruh N          - shu Telegram guruhni N-guruhga biriktirish
    /qosh Familya Ism - o'quvchi qo'shish (har guruhda eng ko'pi 15 ta)
    /ochir 5          - 5-o'quvchini o'chirish
    /almashtir 3 5    - 3- va 5-o'quvchining o'rnini almashtirish
    /kochir 7 2       - 7-o'quvchini 2-o'ringa ko'chirish
    /kelmadi          - davomatni hozir so'rash
    /royxat           - o'quvchilar ro'yxati
    /hisobot          - bugungi davomat hisoboti

Eslatma: ma'lumotlar faqat xotirada. Bot qayta ishga tushsa, /qosh bilan
kiritilgan ismlar yo'qoladi. Doimiy qilish uchun ismlarni pastdagi GROUPS
ichidagi "students" ro'yxatiga yozib qo'ying (/royxat dan nusxa oling).
"""
import html
import os
import re
from datetime import datetime, time
from zoneinfo import ZoneInfo

from telegram import (
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

TZ = ZoneInfo("Asia/Tashkent")  # vaqt zonasi (kerak bo'lsa o'zgartiring)
MAX_STUDENTS = 15  # har guruhda eng ko'pi bilan

# ---------------- SOZLAMALAR ----------------
# 👉 BOT TOKENINI SHU YERGA YOZING (@BotFather bergan token), qo'shtirnoq ichiga.
# Masalan: BOT_TOKEN = "123456789:AAExampleTokenFromBotFather"
BOT_TOKEN = "9278712243:AAFJzfTp397TpzvuwkTbssahqVPCxg46WBw"

# Agar Telegramga to'g'ridan-to'g'ri ulanib bo'lmasa (httpx.ConnectError),
# proksi manzilini yozing. Masalan: "socks5://127.0.0.1:1080" yoki "http://127.0.0.1:8080"
# Bo'sh qoldirsangiz, proksisiz ulanadi. (socks uchun:
# pip install "python-telegram-bot[socks]")
PROXY = ""

# True bo'lsa, davomat faqat "start"-"end" oralig'ida qabul qilinadi.
# False qilsangiz, istalgan vaqtda qabul qilinadi.
ENFORCE_WINDOW = True

# days: Dushanba=0 ... Yakshanba=6.  Juft kunlar = Seshanba, Payshanba, Shanba
# start-end : davomat qabul qilinadigan vaqt oralig'i
# remind    : shu vaqtgacha davomat kiritilmasa, bot so'raydi
GROUPS = {
    1: {
        "days": [1, 3, 5],
        "start": time(14, 30),
        "end": time(16, 0),
        "remind": time(15, 50),
        "students": [
            "Erkinboyeva Zeboxon",
            # 2-o'quvchidan boshlab: "Familya Ism",
        ],
    },
    2: {"days": [], "start": None, "end": None, "remind": None, "students": []},
    3: {"days": [], "start": None, "end": None, "remind": None, "students": []},
    4: {"days": [], "start": None, "end": None, "remind": None, "students": []},
}

# Ixtiyoriy: Telegram guruh ID -> guruh raqami. Masalan: CHATS = {-1001234567890: 1}
CHATS = {}
# --------------------------------------------

for _cfg in GROUPS.values():
    del _cfg["students"][MAX_STUDENTS:]  # 15 tadan ortig'i kesib tashlanadi

# (guruh, "YYYY-MM-DD") -> kelmagan o'quvchilar ISMLARI.
# Ism bilan saqlanadi, shuning uchun o'rin almashsa ham to'g'ri qoladi.
ABSENT = {}

NUMBERS_ONLY = re.compile(r"^[\d\s,.;]+$")
TIME_RE = re.compile(r"\b\d{1,2}\s*[:.]\s*\d{2}\b")
KEYWORDS = re.compile(r"kelmadi|kelmagan|kelmaydi|davomat|yo['‘’`]?q\b|yoq\b", re.I)
ALL_CAME = re.compile(r"(hamma\w*|barcha\w*)\s+(keldi|kelgan)", re.I)
SUSPICIOUS_NAME = re.compile(r"https?://|t\.me|www\.|@\w+|\.(com|ru|uz|org|net)\b", re.I)


# ---------------- UMUMIY YORDAMCHILAR ----------------
def now_tz():
    return datetime.now(TZ)


def today():
    return now_tz().strftime("%Y-%m-%d")


async def is_admin_id(context, chat_id, user_id) -> bool:
    member = await context.bot.get_chat_member(chat_id, user_id)
    return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    msg = update.effective_message
    chat = update.effective_chat
    # "Anonim admin" nomidan yozilgan xabar
    if msg and msg.sender_chat and msg.sender_chat.id == chat.id:
        return True
    if not update.effective_user:
        return False
    return await is_admin_id(context, chat.id, update.effective_user.id)


def student_list_text(g):
    students = GROUPS[g]["students"]
    if not students:
        return "(o'quvchilar ro'yxati bo'sh. /qosh Familya Ism bilan qo'shing)"
    body = "\n".join(f"{i}. {n}" for i, n in enumerate(students, 1))
    return f"{body}\n\n({len(students)}/{MAX_STUDENTS})"


def report_text(g, day):
    """Guruhga tashlanadigan to'liq hisobot: kimlar keldi, kimlar kelmadi."""
    if (g, day) not in ABSENT:
        return None
    students = GROUPS[g]["students"]
    absent = ABSENT[(g, day)]
    came = [f"{i}. {n}" for i, n in enumerate(students, 1) if n not in absent]
    gone = [f"{i}. {n}" for i, n in enumerate(students, 1) if n in absent]
    d = datetime.strptime(day, "%Y-%m-%d").strftime("%d.%m.%Y")
    return (
        f"📅 {g}-guruh davomati, {d}\n\n"
        f"✅ Kelganlar ({len(came)}):\n" + ("\n".join(came) or "-") + "\n\n"
        f"❌ Kelmaganlar ({len(gone)}):\n" + ("\n".join(gone) or "-")
    )


def in_window(cfg, now) -> bool:
    if not ENFORCE_WINDOW or not cfg.get("start") or not cfg.get("end"):
        return True
    return cfg["start"] <= now.time() <= cfg["end"]


def parse_attendance(text, total):
    """
    Davomat xabarini tahlil qiladi.
    None  -> bu davomat xabari emas
    list  -> kelmaganlar raqamlari (bo'sh ro'yxat = hamma keldi)
    """
    t = text.strip()
    if ALL_CAME.search(t):
        return []
    if NUMBERS_ONLY.match(t):
        body = t
    elif KEYWORDS.search(t):
        body = TIME_RE.sub(" ", t)  # "14:30" kabi vaqtlar raqam hisoblanmasin
    else:
        return None
    nums = sorted({int(x) for x in re.findall(r"\d+", body)} - {0})
    if not nums and not NUMBERS_ONLY.match(t):
        return None  # "davomat qilinsin" kabi raqamsiz gap
    return nums


async def need_group(update):
    g = CHATS.get(update.effective_chat.id)
    if not g:
        await update.effective_message.reply_text("Avval /guruh 1 deb guruhni biriktiring.")
    return g


# ---------------- DAVOMAT BUYRUQLARI ----------------
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🛡 QOROVUL\nMen guruh davomatini yuritaman va yangi a'zolarni tekshiraman.\n"
        "Meni guruhga qo'shib, admin qiling."
    )


async def cmd_guruh(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    arg = context.args[0] if context.args else ""
    if not arg.isdigit() or int(arg) not in GROUPS:
        await update.message.reply_text("Ishlatish: /guruh 1  (1 dan 4 gacha)")
        return
    CHATS[update.effective_chat.id] = int(arg)
    await update.message.reply_text(f"✅ Bu guruh {arg}-guruhga biriktirildi.")


async def cmd_qosh(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if not g or not await is_admin(update, context):
        return
    parts = update.message.text.split(None, 1)
    if len(parts) < 2:
        await update.message.reply_text(
            "Ishlatish: /qosh Familya Ism\n"
            "Bir nechtasini har birini yangi qatordan yozing:\n"
            "/qosh Aliyev Vali\nKarimova Gulnora"
        )
        return
    students = GROUPS[g]["students"]
    added, skipped, full = [], [], False
    for line in re.split(r"[\n,;]+", parts[1]):
        name = re.sub(r"^\s*\d+[.)]\s*", "", line).strip()
        name = " ".join(name.split())
        if not name:
            continue
        if name in students:
            skipped.append(name)
            continue
        if len(students) >= MAX_STUDENTS:
            full = True
            skipped.append(name)
            continue
        students.append(name)
        added.append(name)
    text = ""
    if added:
        text += "✅ Qo'shildi: " + ", ".join(added) + "\n"
    if full:
        text += f"⚠️ Guruhda {MAX_STUDENTS} tadan ortiq o'quvchi bo'lmaydi.\n"
    if skipped and not full:
        text += "Allaqachon bor: " + ", ".join(skipped) + "\n"
    if full and skipped:
        text += "Qo'shilmadi: " + ", ".join(skipped) + "\n"
    await update.message.reply_text(f"{text}\n{student_list_text(g)}")


async def cmd_ochir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if not g or not await is_admin(update, context):
        return
    students = GROUPS[g]["students"]
    arg = context.args[0] if context.args else ""
    if not arg.isdigit() or not (1 <= int(arg) <= len(students)):
        await update.message.reply_text("Ishlatish: /ochir 5  (o'quvchi raqami)")
        return
    name = students.pop(int(arg) - 1)
    await update.message.reply_text(f"🗑 O'chirildi: {name}\n\n{student_list_text(g)}")


async def ask_absent(chat_id, g, context, reminder=False):
    head = (
        "⏰ Eslatma: bugun davomat hali kiritilmadi!\n"
        if reminder
        else f"📋 {g}-guruh davomati.\n"
    )
    await context.bot.send_message(
        chat_id,
        f"{head}Qaysi o'quvchilar kelmadi? "
        f"Raqamlarini yozing (masalan: 1, 4, 6, 7; hamma kelgan bo'lsa: 0)\n\n"
        f"{student_list_text(g)}",
    )


async def cmd_kelmadi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if g:
        await ask_absent(update.effective_chat.id, g, context)


async def cmd_royxat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if g:
        await update.message.reply_text(f"{g}-guruh:\n{student_list_text(g)}")


async def cmd_hisobot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if not g:
        return
    await update.message.reply_text(
        report_text(g, today()) or "Bugun davomat hali kiritilmagan. /kelmadi bilan so'rang."
    )


def parse_two(context, total):
    """/buyruq A B -> (A, B) yoki None."""
    a = context.args
    if len(a) != 2 or not all(x.isdigit() for x in a):
        return None
    x, y = int(a[0]), int(a[1])
    if not (1 <= x <= total and 1 <= y <= total):
        return None
    return x, y


async def cmd_almashtir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if not g or not await is_admin(update, context):
        return
    students = GROUPS[g]["students"]
    p = parse_two(context, len(students))
    if not p:
        await update.message.reply_text(
            f"Ishlatish: /almashtir 3 5  (1 dan {len(students)} gacha raqamlar)"
        )
        return
    x, y = p
    students[x - 1], students[y - 1] = students[y - 1], students[x - 1]
    await update.message.reply_text(
        f"🔁 {x}- va {y}-o'quvchi almashtirildi.\n\n{student_list_text(g)}"
    )


async def cmd_kochir(update: Update, context: ContextTypes.DEFAULT_TYPE):
    g = await need_group(update)
    if not g or not await is_admin(update, context):
        return
    students = GROUPS[g]["students"]
    p = parse_two(context, len(students))
    if not p:
        await update.message.reply_text("Ishlatish: /kochir 7 2  (7-o'quvchini 2-o'ringa)")
        return
    x, y = p
    students.insert(y - 1, students.pop(x - 1))
    await update.message.reply_text(
        f"➡️ {x}-o'quvchi {y}-o'ringa ko'chirildi.\n\n{student_list_text(g)}"
    )


# ---------------- DAVOMATNI GURUHDAN QABUL QILISH ----------------
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.text:
        return
    g = CHATS.get(update.effective_chat.id)
    if not g:
        return
    students = GROUPS[g]["students"]
    nums = parse_attendance(msg.text, len(students))
    if nums is None:
        return
    if not await is_admin(update, context):
        return

    now = now_tz()
    cfg = GROUPS[g]
    if not in_window(cfg, now):
        await msg.reply_text(
            f"⏰ Davomat faqat {cfg['start']:%H:%M}-{cfg['end']:%H:%M} oralig'ida "
            f"qabul qilinadi (hozir {now:%H:%M})."
        )
        return

    bad = [n for n in nums if n > len(students)]
    if bad:
        await msg.reply_text(f"Bunday raqamli o'quvchi yo'q: {', '.join(map(str, bad))}")
        return

    ABSENT[(g, today())] = {students[n - 1] for n in nums}
    await msg.reply_text(report_text(g, today()))


async def tick(context: ContextTypes.DEFAULT_TYPE):
    """
    Har daqiqada tekshiradi. Davomat kiritilgan bo'lsa - hech narsa so'ramaydi.
    "remind" vaqtigacha (15:50) davomat kiritilmagan bo'lsa - bir marta so'raydi.
    """
    now = now_tz()
    day = now.strftime("%Y-%m-%d")
    asked = context.bot_data.setdefault("asked", set())
    for chat_id, g in list(CHATS.items()):
        cfg = GROUPS.get(g)
        if not cfg or not cfg.get("remind") or now.weekday() not in cfg["days"]:
            continue
        if (g, day) in ABSENT or (chat_id, day) in asked:
            continue  # davomat bor yoki allaqachon so'ralgan
        if cfg["remind"] <= now.time() < cfg["end"]:
            asked.add((chat_id, day))
            await ask_absent(chat_id, g, context, reminder=True)


# ---------------- XAVFSIZLIK (QOROVUL) ----------------
def extract_status_change(cmu):
    """(avval a'zo edimi, hozir a'zomi) yoki None."""
    diff = cmu.difference()
    status_change = diff.get("status")
    if status_change is None:
        return None
    old_status, new_status = status_change
    old_is_member, new_is_member = diff.get("is_member", (None, None))
    member_states = (
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.OWNER,
        ChatMemberStatus.ADMINISTRATOR,
    )
    was_member = old_status in member_states or (
        old_status == ChatMemberStatus.RESTRICTED and old_is_member is True
    )
    is_member = new_status in member_states or (
        new_status == ChatMemberStatus.RESTRICTED and new_is_member is True
    )
    return was_member, is_member


def mention(user):
    return f'<a href="tg://user?id={user.id}">{html.escape(user.full_name)}</a>'


async def kick(context, chat_id, user_id):
    """Guruhdan chiqaradi (qora ro'yxatga solmaydi - qayta kirishi mumkin)."""
    await context.bot.ban_chat_member(chat_id, user_id)
    await context.bot.unban_chat_member(chat_id, user_id, only_if_banned=True)


async def on_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cmu = update.chat_member
    if cmu is None:
        return
    change = extract_status_change(cmu)
    if change is None:
        return
    was_member, is_member = change
    if was_member or not is_member:
        return  # bu yangi qo'shilish emas

    chat = cmu.chat
    user = cmu.new_chat_member.user
    actor = cmu.from_user
    if user.id == context.bot.id:
        return

    via_link = cmu.invite_link is not None or actor.id == user.id
    if not via_link:
        try:
            if await is_admin_id(context, chat.id, actor.id):
                return  # admin o'zi qo'shgan - ishonchli
        except Exception:
            pass

    # Admin bo'lmagan odam BOT qo'shsa - darhol chiqaramiz
    if user.is_bot and not via_link:
        try:
            await kick(context, chat.id, user.id)
            await context.bot.send_message(
                chat.id,
                f"🚫 QOROVUL: {mention(user)} (bot) guruhdan chiqarildi.\n"
                f"Uni admin bo'lmagan {mention(actor)} qo'shgan edi.",
                parse_mode=ParseMode.HTML,
            )
        except Exception as e:
            await context.bot.send_message(
                chat.id, f"⚠️ Botni chiqara olmadim: {e}\nMen admin ekanligimni tekshiring."
            )
        return

    # Tekshiruv belgilari
    flags = []
    if via_link:
        flags.append("havola orqali o'zi qo'shildi")
    else:
        flags.append(f"admin bo'lmagan {html.escape(actor.full_name)} qo'shdi")
    if user.is_bot:
        flags.append("🤖 bu BOT")
    if not user.username:
        flags.append("username yo'q")
    if SUSPICIOUS_NAME.search(user.full_name or ""):
        flags.append("⚠️ ismida havola/reklama bor")

    # Tasdiqlanguncha yozolmasin
    try:
        await context.bot.restrict_chat_member(
            chat.id, user.id, permissions=ChatPermissions(can_send_messages=False)
        )
        restricted = True
    except Exception:
        restricted = False

    context.bot_data.setdefault("pending", {})[(chat.id, user.id)] = user.full_name
    text = (
        "🛡 <b>QOROVUL: xavfsizlik tekshiruvi</b>\n\n"
        f"Yangi a'zo: {mention(user)}\n"
        f"ID: <code>{user.id}</code>"
        + (f"\nUsername: @{html.escape(user.username)}" if user.username else "")
        + "\nBelgilar:\n• "
        + "\n• ".join(flags)
        + (
            "\n\nU tasdiqlanguncha yoza olmaydi. Admin, qaror qiling:"
            if restricted
            else "\n\n⚠️ Men uni cheklay olmadim (menga admin huquqi bering)."
        )
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Ruxsat", callback_data=f"ok:{chat.id}:{user.id}"),
                InlineKeyboardButton("🚫 Chiqarish", callback_data=f"no:{chat.id}:{user.id}"),
            ]
        ]
    )
    await context.bot.send_message(
        chat.id, text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def on_decision(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action, chat_id, user_id = q.data.split(":")
    chat_id, user_id = int(chat_id), int(user_id)

    if not await is_admin_id(context, chat_id, q.from_user.id):
        await q.answer("Faqat adminlar qaror qila oladi.", show_alert=True)
        return
    await q.answer()

    name = html.escape(
        context.bot_data.get("pending", {}).pop((chat_id, user_id), "foydalanuvchi")
    )
    admin = html.escape(q.from_user.full_name)
    try:
        if action == "ok":
            chat = await context.bot.get_chat(chat_id)
            perms = chat.permissions or ChatPermissions.all_permissions()
            await context.bot.restrict_chat_member(chat_id, user_id, permissions=perms)
            result = f"✅ {name} ga ruxsat berildi (admin: {admin})."
        else:
            await kick(context, chat_id, user_id)
            result = f"🚫 {name} guruhdan chiqarildi (admin: {admin})."
    except Exception as e:
        result = f"⚠️ Bajara olmadim: {html.escape(str(e))}"
    await q.edit_message_text(result, parse_mode=ParseMode.HTML)


def main():
    token = BOT_TOKEN.strip() or os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Bot tokeni topilmadi. bot.py ichidagi BOT_TOKEN = \"\" qatoriga "
            "tokenni yozing (@BotFather dan oling)."
        )
    builder = (
        Application.builder()
        .token(token)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .get_updates_connect_timeout(30)
        .get_updates_read_timeout(30)
    )
    if PROXY.strip():
        builder = builder.proxy(PROXY.strip()).get_updates_proxy(PROXY.strip())
    app = builder.build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("guruh", cmd_guruh))
    app.add_handler(CommandHandler("qosh", cmd_qosh))
    app.add_handler(CommandHandler("ochir", cmd_ochir))
    app.add_handler(CommandHandler("kelmadi", cmd_kelmadi))
    app.add_handler(CommandHandler("royxat", cmd_royxat))
    app.add_handler(CommandHandler("hisobot", cmd_hisobot))
    app.add_handler(CommandHandler("almashtir", cmd_almashtir))
    app.add_handler(CommandHandler("kochir", cmd_kochir))
    app.add_handler(ChatMemberHandler(on_member, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(on_decision, pattern=r"^(ok|no):-?\d+:\d+$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_repeating(tick, interval=60, first=5)
    # chat_member yangilanishlari uchun hamma turdagi yangilanishlarni olamiz
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()