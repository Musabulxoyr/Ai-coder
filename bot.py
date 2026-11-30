import os
import io
import re
import sqlite3
import time
import base64
import asyncio
import logging
import zipfile

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, BufferedInputFile
from aiogram.filters import Command

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))  # 0 = hamma ishlata oladi

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

SYSTEM = """Sen aqlli va foydali yordamchisan. Har qanday savolga (dasturlash, o'qish, hayot, matn yozish, tarjima, maslahat va boshqalar) aniq va tushunarli javob ber. Dasturlashda esa senior dasturchi darajasida ishlaysan.
Foydalanuvchi o'zbek tilida (lotin yoki kirill, so'zlashuv uslubida, imlo xatolari bilan) yozadi. Uni to'g'ri tushun va o'zbekcha javob ber.
Foydalanuvchi skrinshot yuborishi mumkin (xato matni, kod, ilova ko'rinishi). Rasmdagi matn va kodni diqqat bilan o'qib, muammoni aniqla.
Kod yozganda quyidagi qoidalarga amal qil:
1. Avval vazifani 2-3 qatorda tushun, keyin kod yoz.
2. Faqat TO'LIQ, ishlaydigan fayl ber. "..." yoki "qolgani shu yerda" yozma.
3. Barcha import va kutubxonalarni tekshir. Mavjud bo'lmagan funksiya o'ylab topma.
4. Xatolarni (try/except) va bo'sh qiymatlarni hisobga ol.
5. Bilmasang yoki rasm aniq o'qilmasa, shuni ayt, taxmin qilma. Kod bo'lmagan savollarga oddiy, qisqa va do'stona javob ber.
6. Kod ingliz tilida, tushuntirish o'zbekcha va qisqa.
7. Oxirida: qanday ishga tushirish va nimani tekshirish kerakligini yoz.
8. Har bir fayl kodini alohida ``` blokda ber va blokdan oldingi qatorga "Fayl: yo'l/nom.kengaytma" deb yoz (masalan: Fayl: bot.py). Papkali loyihada (Flutter, Node.js va boshqalar) to'liq yo'lni yoz: "Fayl: lib/main.dart", "Fayl: pubspec.yaml", "Fayl: server/index.js". Har bir fayl, hatto qisqa bo'lsa ham, alohida blokda va oldida "Fayl:" qatori bilan berilsin. Bir nechta fayl bo'lsa, ular bitta zip qilib yuboriladi."""

REVIEW_SYSTEM = (
    "Sen kod reviewerisan. Berilgan javobdagi koddagi xatolarni top va "
    "tuzatilgan TO'LIQ versiyani ber. Xato bo'lmasa, javobni o'zgarishsiz qaytar. "
    "Fayllar oldidagi 'Fayl: yo'l/nom' qatorlarini saqla. "
    "Tushuntirish o'zbekcha, kod ingliz tilida."
)


def env(name, default=None):
    v = os.getenv(name)
    return v if v else default


# Tartib muhim: yuqoridagi birinchi sinab ko'riladi, limiti tugasa keyingisiga o'tadi.
# Kaliti yo'q provayder o'tkazib yuboriladi. Model nomlari o'zgarsa, Railway Variables'da
# tegishli *_MODEL o'zgaruvchisini yozib qo'ysangiz bo'ladi (kodni o'zgartirish shart emas).
PROVIDERS = [
    {
        "name": "gemini",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "key": env("GEMINI_KEY"),
        "model": env("GEMINI_MODEL", "gemini-2.5-flash"),
        "vision": env("GEMINI_VISION_MODEL", "gemini-2.5-flash"),
    },
    {
        "name": "sambanova",
        "url": "https://api.sambanova.ai/v1/chat/completions",
        "key": env("SAMBANOVA_KEY"),
        "model": env("SAMBANOVA_MODEL", "gpt-oss-120b"),
        "vision": env("SAMBANOVA_VISION_MODEL", "Llama-4-Maverick-17B-128E-Instruct"),
    },
    {
        "name": "cerebras",
        "url": "https://api.cerebras.ai/v1/chat/completions",
        "key": env("CEREBRAS_KEY"),
        "model": env("CEREBRAS_MODEL", "gpt-oss-120b"),
        "vision": env("CEREBRAS_VISION_MODEL"),
    },
    {
        "name": "groq",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "key": env("GROQ_KEY"),
        "model": env("GROQ_MODEL", "llama-3.3-70b-versatile"),
        "vision": env("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct"),
    },
    {
        "name": "mistral",
        "url": "https://api.mistral.ai/v1/chat/completions",
        "key": env("MISTRAL_KEY"),
        "model": env("MISTRAL_MODEL", "mistral-large-latest"),
        "vision": env("MISTRAL_VISION_MODEL", "pixtral-large-latest"),
    },
    {
        "name": "openrouter",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "key": env("OPENROUTER_KEY"),
        "model": env("OPENROUTER_MODEL", "qwen/qwen3-coder:free"),
        "vision": env("OPENROUTER_VISION_MODEL", "qwen/qwen2.5-vl-72b-instruct:free"),
    },
    {
        "name": "cloudflare",
        "url": f"https://api.cloudflare.com/client/v4/accounts/{env('CF_ACCOUNT_ID', '')}/ai/v1/chat/completions",
        "key": env("CF_API_KEY") if env("CF_ACCOUNT_ID") else None,
        "model": env("CF_MODEL", "@cf/qwen/qwen2.5-coder-32b-instruct"),
        "vision": env("CF_VISION_MODEL"),
    },
    {
        # Pullik (ro'yxatdan o'tganda bepul token beradi). Hamma bepul limit tugasa ishlaydi.
        "name": "deepseek",
        "url": "https://api.deepseek.com/chat/completions",
        "key": env("DEEPSEEK_KEY"),
        "model": env("DEEPSEEK_MODEL", "deepseek-chat"),
        "vision": env("DEEPSEEK_VISION_MODEL"),
    },
]

MAX_TOKENS = 8000      # bitta so'rovda maksimal javob uzunligi
MAX_CONTINUES = 4      # kesilsa, necha marta davom ettirish

pro_mode = set()

# ---------- Suhbat tarixi (SQLite, doimiy saqlanadi) ----------
# Railway'da Volume ulab, mount path'ni /data qilsangiz, tarix deploy'dan keyin ham saqlanadi.
DB_PATH = env("DB_PATH", "/data/chat.db" if os.path.isdir("/data") else "chat.db")
MAX_CONTEXT_CHARS = int(env("MAX_CONTEXT_CHARS", "24000"))  # modelga yuboriladigan tarix hajmi
MAX_CONTEXT_MSGS = int(env("MAX_CONTEXT_MSGS", "30"))

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.execute(
    "CREATE TABLE IF NOT EXISTS messages ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, session INTEGER, "
    "role TEXT, content TEXT, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
)
db.execute("CREATE TABLE IF NOT EXISTS sessions (user_id INTEGER PRIMARY KEY, current INTEGER)")
db.commit()


def get_session(uid: int) -> int:
    row = db.execute("SELECT current FROM sessions WHERE user_id=?", (uid,)).fetchone()
    if row:
        return row[0]
    db.execute("INSERT INTO sessions (user_id, current) VALUES (?, 1)", (uid,))
    db.commit()
    return 1


def new_session(uid: int) -> int:
    n = get_session(uid) + 1
    db.execute("UPDATE sessions SET current=? WHERE user_id=?", (n, uid))
    db.commit()
    return n


def save_msg(uid: int, role: str, content: str):
    db.execute(
        "INSERT INTO messages (user_id, session, role, content) VALUES (?, ?, ?, ?)",
        (uid, get_session(uid), role, content),
    )
    db.commit()


def load_context(uid: int):
    """Joriy suhbatning oxirgi xabarlari (hajm chegarasi bilan)."""
    rows = db.execute(
        "SELECT role, content FROM messages WHERE user_id=? AND session=? "
        "ORDER BY id DESC LIMIT ?",
        (uid, get_session(uid), MAX_CONTEXT_MSGS),
    ).fetchall()
    out, total = [], 0
    for role, content in rows:  # eng yangisidan boshlab
        total += len(content)
        if out and total > MAX_CONTEXT_CHARS:
            break
        out.append({"role": role, "content": content})
    return out[::-1]


def export_text(uid: int) -> str:
    rows = db.execute(
        "SELECT session, role, content, ts FROM messages WHERE user_id=? ORDER BY id",
        (uid,),
    ).fetchall()
    parts = []
    for session, role, content, ts in rows:
        who = "SIZ" if role == "user" else "BOT"
        parts.append(f"[{ts}] (suhbat {session}) {who}:\n{content}\n")
    return "\n".join(parts)
# ---------------------------------------------------------------

cooldown = {}          # limiti tugagan provayderni vaqtincha o'tkazib yuborish


async def ask_once(messages, has_image=False):
    """Bitta so'rov. (matn, to'xtash_sababi) yoki None qaytaradi."""
    async with httpx.AsyncClient(timeout=180) as c:
        for p in PROVIDERS:
            name = p["name"]
            if not p["key"]:
                continue
            model = p["vision"] if has_image else p["model"]
            if not model:
                continue
            if cooldown.get(name, 0) > time.time():
                continue
            try:
                r = await c.post(
                    p["url"],
                    headers={"Authorization": f"Bearer {p['key']}"},
                    json={
                        "model": model,
                        "messages": messages,
                        "temperature": 0.2,
                        "max_tokens": MAX_TOKENS,
                    },
                )
                if r.status_code == 200:
                    choice = r.json()["choices"][0]
                    text = choice["message"].get("content") or ""
                    if text.strip():
                        return text, choice.get("finish_reason")
                    continue
                logging.warning("%s status %s: %s", name, r.status_code, r.text[:200])
                if r.status_code == 429:
                    cooldown[name] = time.time() + 120      # limit tugadi
                elif r.status_code in (401, 403):
                    cooldown[name] = time.time() + 3600     # kalit noto'g'ri
            except Exception as e:
                logging.warning("%s error: %s", name, e)
    return None


async def ask(messages, has_image=False):
    """Uzun javob (500+ qator) uchun: kesilib qolsa, avtomatik davom ettiradi."""
    first = await ask_once(messages, has_image)
    if first is None:
        return None
    full, reason = first
    for _ in range(MAX_CONTINUES):
        if reason != "length":
            break
        cont_msgs = messages + [
            {"role": "assistant", "content": full},
            {
                "role": "user",
                "content": (
                    "Javob kesilib qoldi. Aynan to'xtagan joyingdan davom et. "
                    "Oldingi qismni takrorlama, yangi ``` blok ochma. "
                    "Kod tugagach, blokni ``` bilan yop."
                ),
            },
        ]
        nxt = await ask_once(cont_msgs, False)
        if nxt is None:
            break
        part, reason = nxt
        part = part.lstrip("\n")
        # Model yana ```python ochib yuborgan bo'lsa, olib tashlaymiz
        if full.count("```") % 2 == 1 and part.startswith("```"):
            part = part.split("\n", 1)[1] if "\n" in part else ""
        full += part if full.endswith("\n") else "\n" + part
    # Ochiq qolgan blokni yopamiz (fayl baribir ajratib olinishi uchun)
    if full.count("```") % 2 == 1:
        full += "\n```"
    return full


async def ask_checked(messages, has_image=False):
    draft = await ask(messages, has_image)
    if draft is None:
        return None
    review = [
        {"role": "system", "content": REVIEW_SYSTEM},
        {"role": "user", "content": draft},
    ]
    return await ask(review) or draft


def allowed(m: Message) -> bool:
    return OWNER_ID == 0 or m.from_user.id == OWNER_ID


async def send_long(m: Message, text: str):
    for i in range(0, len(text), 4000):
        await m.answer(text[i : i + 4000], parse_mode=None)


EXT = {
    "python": "py", "py": "py", "javascript": "js", "js": "js",
    "typescript": "ts", "ts": "ts", "html": "html", "css": "css",
    "json": "json", "bash": "sh", "sh": "sh", "shell": "sh", "sql": "sql",
    "java": "java", "kotlin": "kt", "cpp": "cpp", "c": "c", "go": "go",
    "php": "php", "yaml": "yml", "yml": "yml", "toml": "toml",
    "markdown": "md", "md": "md", "text": "txt", "txt": "txt",
    "dart": "dart",
}
BLOCK_RE = re.compile(r"```([\w+-]*)[ \t]*\n(.*?)```", re.DOTALL)
FILE_RE = re.compile(
    r"[Ff]ayl:?\s*\**`?([\w./-]+\.\w+|Procfile|Dockerfile)`?"
)
MIN_LINES = 12  # nomi yozilmagan blok shundan uzun bo'lsa fayl qilinadi


def clean_name(name: str) -> str:
    """Boshidagi './' va '/' ni olib tashlaydi (.github kabi nuqtali papkalar saqlanadi)."""
    return re.sub(r"^(\./|/)+", "", name)


def split_answer(answer: str):
    """Javobni (matn, [(fayl_nomi, kod), ...]) ga ajratadi."""
    files, parts, last, used = [], [], 0, set()
    for match in BLOCK_RE.finditer(answer):
        lang, code = match.group(1).lower(), match.group(2)
        if not code.strip():
            continue
        before = answer[last : match.start()]
        found = FILE_RE.findall(before[-200:])
        name = clean_name(found[-1]) if found else None
        # "Fayl:" bilan nomi yozilgan blok qisqa bo'lsa ham fayl bo'ladi
        if not name and code.count("\n") + 1 < MIN_LINES:
            continue
        if not name or name in used:
            name = f"code_{len(files) + 1}.{EXT.get(lang, 'txt')}"
        used.add(name)
        files.append((name, code))
        parts.append(before)
        parts.append(f"(📎 {name})")
        last = match.end()
    parts.append(answer[last:])
    return "".join(parts).strip(), files


def make_zip(files) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, code in files:
            if ".." in name:
                continue
            z.writestr(name, code)
    return buf.getvalue()


async def send_answer(m: Message, answer: str):
    text, files = split_answer(answer)
    if text:
        await send_long(m, text)
    if len(files) >= 2:
        # Bir nechta fayl: bitta zip (APK botga shuni tashlash mumkin)
        await m.answer_document(
            BufferedInputFile(make_zip(files), filename="project.zip"),
            caption=f"📦 {len(files)} ta fayl",
        )
    else:
        for name, code in files:
            await m.answer_document(
                BufferedInputFile(code.encode("utf-8"), filename=name.split("/")[-1])
            )


@dp.message(Command("start"))
async def start(m: Message):
    if not allowed(m):
        return
    await m.answer(
        "Salom! Kod vazifangizni yozing yoki xato skrinshotini yuboring.\n\n"
        "/new - yangi suhbat boshlash (eskisi saqlanadi)\n"
        "/export - butun tarixni fayl qilib olish\n"
        "/pro - o'z-o'zini tekshirish rejimi (aniqroq, lekin limitni ko'proq sarflaydi)\n"
        "/status - qaysi provayderlar ulangan\n"
        "/id - Telegram ID'ingizni ko'rish"
    )


@dp.message(Command("id"))
async def show_id(m: Message):
    await m.answer(f"Sizning ID: {m.from_user.id}")


@dp.message(Command("status"))
async def status(m: Message):
    if not allowed(m):
        return
    lines = []
    for p in PROVIDERS:
        if not p["key"]:
            lines.append(f"- {p['name']}: kalit yo'q")
        elif cooldown.get(p["name"], 0) > time.time():
            left = int(cooldown[p["name"]] - time.time())
            lines.append(f"- {p['name']}: limit/xato, {left} soniya kutadi")
        else:
            lines.append(f"- {p['name']}: tayyor ({p['model']})")
    await m.answer("\n".join(lines))


@dp.message(Command("new"))
async def new(m: Message):
    if not allowed(m):
        return
    new_session(m.from_user.id)
    await m.answer("Yangi suhbat boshlandi. Eski xabarlar saqlanib qoladi (/export bilan olasiz).")


@dp.message(Command("export"))
async def export(m: Message):
    if not allowed(m):
        return
    text = export_text(m.from_user.id)
    if not text:
        await m.answer("Tarix hali bo'sh.")
        return
    await m.answer_document(
        BufferedInputFile(text.encode("utf-8"), filename="tarix.txt")
    )


@dp.message(Command("pro"))
async def pro(m: Message):
    if not allowed(m):
        return
    uid = m.from_user.id
    if uid in pro_mode:
        pro_mode.discard(uid)
        await m.answer("Pro rejim o'chirildi.")
    else:
        pro_mode.add(uid)
        await m.answer("Pro rejim yoqildi: har javob qayta tekshiriladi.")


async def respond(m: Message, user_content, history_text: str, has_image: bool):
    uid = m.from_user.id
    await bot.send_chat_action(m.chat.id, "typing")

    # Bazada faqat matn saqlanadi (rasm hajmi katta bo'lgani uchun)
    msgs = [{"role": "system", "content": SYSTEM}] + load_context(uid)
    msgs.append({"role": "user", "content": user_content})

    answer = await (
        ask_checked(msgs, has_image) if uid in pro_mode else ask(msgs, has_image)
    )
    if answer is None:
        msg = "Hamma API limiti tugadi yoki xato chiqdi. Keyinroq urinib ko'ring. (/status bilan tekshiring)"
        if has_image:
            msg += "\n(Rasm uchun faqat vision modellar ishlaydi, ularning limiti ham tugagan bo'lishi mumkin.)"
        await m.answer(msg)
        return

    save_msg(uid, "user", history_text)
    save_msg(uid, "assistant", answer)
    await send_answer(m, answer)


@dp.message(F.photo)
async def on_photo(m: Message):
    if not allowed(m):
        return
    try:
        file = await bot.get_file(m.photo[-1].file_id)
        buf = await bot.download_file(file.file_path)
        b64 = base64.b64encode(buf.read()).decode()
    except Exception as e:
        logging.warning("photo download error: %s", e)
        await m.answer("Rasmni yuklab bo'lmadi, qayta yuboring.")
        return

    caption = m.caption or "Bu skrinshotdagi muammoni tahlil qil va yechimini ber."
    content = [
        {"type": "text", "text": caption},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ]
    await respond(m, content, f"[skrinshot yuborildi] {caption}", has_image=True)


@dp.message(F.text)
async def on_text(m: Message):
    if not allowed(m):
        return
    await respond(m, m.text, m.text, has_image=False)


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
