"""Telegram-бот, який стежить за новими лотами на маркетплейсах (поки що Mercari Japan).

Запуск:
    python bot.py loop [інтервал]  — працює постійно (сервер Oracle / VPS), перевірка кожні N секунд
    python bot.py once [секунди]   — один прохід (для тестів)

Змінні середовища:
    TELEGRAM_TOKEN  — токен від @BotFather (обов'язково)
    STATE_KEY       — будь-яка довга секретна фраза; дані користувачів шифруються нею
    ADMIN_ID        — твій Telegram ID: тобі приходитимуть повідомлення, якщо парсер зламався
    MAX_USERS       — скільки людей може користуватися ботом (за замовчуванням 30)
    MAX_SEARCHES    — скільки пошуків на одну людину (за замовчуванням 20)
"""

import asyncio
import base64
import hashlib
import html
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx
from cryptography.fernet import Fernet
from mercapi import Mercapi
from mercapi.requests import SearchRequestData as S

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
STATE_KEY = os.environ.get("STATE_KEY", "").strip()
ADMIN_ID = int(os.environ["ADMIN_ID"]) if os.environ.get("ADMIN_ID", "").strip().isdigit() else None
MAX_USERS = int(os.environ.get("MAX_USERS") or 30)
INVITE_CODE = os.environ.get("INVITE_CODE", "").strip()  # якщо задано — без коду в бота не потрапити
STATE_FILE = Path(os.environ.get("STATE_FILE", "state.enc" if STATE_KEY else "state.json"))

API = f"https://api.telegram.org/bot{TOKEN}"
MAX_SEARCHES = int(os.environ.get("MAX_SEARCHES") or 20)  # пошуків на одну людину
SEEN_LIMIT = 500           # скільки ID лотів пам'ятати на кожен пошук
FAILS_BEFORE_ALERT = 3     # після скількох помилок поспіль попередити адміна
MAX_NOTIFY_PER_CHECK = 10  # скільки лотів надсилати за раз (решту — за кнопкою «Показати ще»)
PENDING_LIMIT = 100        # скільки лотів максимум тримати в черзі «Показати ще» на один пошук
REQUEST_PAUSE = 2          # секунд між запитами до сайту
NAME_MAX_LEN = 40          # максимальна довжина імені
MAX_CODE_ATTEMPTS = 5      # скільки разів можна ввести неправильний код
FEEDBACK_MAP_LIMIT = 300   # скільки відгуків пам'ятати, щоб на них можна було відповісти
RATES_URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json"  # курси НБУ
RATES_TTL = 6 * 3600       # як часто оновлювати курс (секунд)
CURRENCIES = {"UAH": "грн", "USD": "$"}  # у що можна перераховувати єни

# Готові пошуки для швидкого вибору: (кнопка, що шукати)
QUICK_BRANDS = [
    ("Angelic Pretty", "アンジェリックプリティ"),
    ("BABY, the Stars Shine Bright", "ベイビーザスターズシャインブライト"),
    ("Metamorphose", "メタモルフォーゼ"),
    ("Innocent World", "イノセントワールド"),
    ("Victorian maiden", "ヴィクトリアンメイデン"),
    ("Mary Magdalene", "メアリーマグダレン"),
    ("Moi-même-Moitié", "モワメームモワティエ"),
]
PRICE_PRESETS = [10000, 20000, 30000, 50000]

# ---------- тексти ----------

T = {
    "uk": {
        "choose_lang": "Обери мову / Choose language:",
        "ask_name": "Введіть Ваше ім'я",
        "welcome": ("Приємно познайомитись, {name}! 🎀\n\n"
                    "Я стежу за маркетплейсами і пишу, якщо з'являється новий лот за твоїми пошуками.\n\n"
                    "<b>Доступні сервіси:</b>\n{sources}\n\nДодамо перший пошук?"),
        "hello_again": "З поверненням, {name}! 🎀",
        "btn_add": "➕ Додати пошук", "btn_list": "📋 Мої пошуки",
        "btn_settings": "⚙️ Налаштування", "btn_help": "❓ Допомога",
        "btn_feedback": "💬 Відгук або питання",
        "ask_feedback": ("Напиши, що подобається, що ні, або постав питання. Я передам, "
                         "а відповідь прийде сюди, в цей чат. Можна додати фото чи скріншот."),
        "fb_sent": "Дякую! Передала. Відповідь прийде в цей чат.",
        "fb_off": "Зараз ця функція недоступна.",
        "ask_query": ("Що шукаємо? Обери бренд або напиши свій запит.\n\n"
                      "Порада: японською знаходить найбільше. Можна виключити слова через мінус: "
                      "<code>イノセントワールド -靴 -バッグ</code>"),
        "ask_price": "Максимальна ціна? Обери або напиши число в єнах.",
        "no_limit": "Без обмеження",
        "added": ("✅ Додала: {search}\n\nНаявні зараз лоти я просто запам'ятаю, "
                  "а писатиму тільки про нові."),
        "limit_searches": "У тебе вже {n} пошуків - це максимум. Видали якийсь у «Мої пошуки».",
        "bot_full": "На жаль, бот уже заповнений :(",
        "bad_number": "Напиши просто число, наприклад 25000, або натисни кнопку.",
        "list_title": "<b>Твої пошуки:</b>", "list_empty": "Пошуків поки немає.",
        "pause": "⏸ Пауза", "resume": "▶️ Увімкнути", "delete": "🗑",
        "paused": "на паузі", "until": "до", "from": "від", "without": "без",
        "settings": "<b>Налаштування</b>\nІм'я: {name}\nМова: українська\nВалюта: {cur}\n\n<b>Сервіси:</b>\n{sources}",
        "btn_lang": "🌐 Мова", "btn_name": "✏️ Змінити ім'я",
        "lang_set": "Готово, пишу українською.",
        "name_set": "Добре, {name}!",
        "name_too_long": "Ім'я задовге: максимум {n} символів. Напиши коротше.",
        "btn_currency": "💱 Валюта",
        "ask_currency": "Показувати ціну ще й у іншій валюті? Курс НБУ, приблизно, без доставки й комісій.",
        "cur_none": "Єни", "cur_UAH": "Гривні", "cur_USD": "Долари",
        "currency_set": "Готово. Валюта: {cur}.",
        "help": ("<b>Як це працює</b>\n"
                 "Я перевіряю Mercari приблизно раз на хвилину і пишу про нові лоти за твоїми пошуками.\n\n"
                 "• «➕ Додати пошук» — новий пошук\n"
                 "• «📋 Мої пошуки» — пауза і видалення\n"
                 "• «⚙️ Налаштування» — мова, ім'я та валюта\n"
                 "• «💬 Відгук або питання» — написати, що подобається, що ні, або запитати\n\n"
                 "Швидко додати командою: <code>/add メタモルフォーゼ max:30000 -靴</code>\n"
                 "<code>max:</code> — не дорожче, <code>min:</code> — не дешевше, <code>-слово</code> — пропускати лоти з цим словом у назві чи описі.\n\n"
                 "Назви лотів японською — під кожним лотом є кнопка перекладу."),
        "open": "Відкрити на Mercari", "translate": "Переклад",
        "more_new": "Ще нових лотів за пошуком <code>{query}</code>: {n}.",
        "show_more": "Показати ще {n}",
        "open_search": "Відкрити пошук на Mercari",
        "more_gone": "Більше нових лотів немає.",
        "no_price": "ціна не вказана", "search_lbl": "пошук",
        "unknown": "Не зрозуміла. Скористайся кнопками внизу.",
        "src_soon": "• Інші — можливо, згодом",
    },
    "en": {
        "choose_lang": "Обери мову / Choose language:",
        "ask_name": "What's your name?",
        "welcome": ("Nice to meet you, {name}! 🎀\n\n"
                    "I watch marketplaces and message you as soon as a new listing matches your searches.\n\n"
                    "<b>Available services:</b>\n{sources}\n\nLet's add your first search:"),
        "hello_again": "Welcome back, {name}! 🎀",
        "btn_add": "➕ Add search", "btn_list": "📋 My searches",
        "btn_settings": "⚙️ Settings", "btn_help": "❓ Help",
        "btn_feedback": "💬 Feedback or question",
        "ask_feedback": ("Tell me what you like, what you don't, or ask a question. I'll pass it on, "
                         "and the answer will come here, in this chat. You can attach a photo or screenshot."),
        "fb_sent": "Thank you! Passed it on. The answer will come to this chat.",
        "fb_off": "This feature isn't available right now.",
        "ask_query": ("What are we looking for? Pick a brand or type your own query.\n\n"
                      "Tip: Japanese finds the most. Exclude words with a minus: "
                      "<code>イノセントワールド -靴 -バッグ</code>"),
        "ask_price": "Maximum price? Pick one or type a number in yen.",
        "no_limit": "No limit",
        "added": ("✅ Added: {search}\n\nI'll just remember the listings that are already there "
                  "and only tell you about new ones."),
        "limit_searches": "You already have {n} searches — that's the maximum. Delete one in “My searches”.",
        "bot_full": "Sorry, the bot is full :(",
        "bad_number": "Just type a number, e.g. 25000, or tap a button.",
        "list_title": "<b>Your searches:</b>", "list_empty": "No searches yet.",
        "pause": "⏸ Pause", "resume": "▶️ Resume", "delete": "🗑",
        "paused": "paused", "until": "up to", "from": "from", "without": "without",
        "settings": "<b>Settings</b>\nName: {name}\nLanguage: English\nCurrency: {cur}\n\n<b>Services:</b>\n{sources}",
        "btn_lang": "🌐 Language", "btn_name": "✏️ Change name",
        "lang_set": "Done, I'll write in English.",
        "name_set": "Okay, {name}!",
        "name_too_long": "That name is too long: {n} characters max. Please type a shorter one.",
        "btn_currency": "💱 Currency",
        "ask_currency": "Also show the price in another currency? NBU rate, approximate, without shipping and fees.",
        "cur_none": "Yen only", "cur_UAH": "Hryvnia", "cur_USD": "Dollars",
        "currency_set": "Done. Currency: {cur}.",
        "help": ("<b>How it works</b>\n"
                 "I check Mercari about once a minute and message you about new listings.\n\n"
                 "• “➕ Add search” — new search\n"
                 "• “📋 My searches” — pause and delete\n"
                 "• “⚙️ Settings” — language, name and currency\n"
                 "• “💬 Feedback or question” — tell what you like or don't, or ask something\n\n"
                 "Quick command: <code>/add メタモルフォーゼ max:30000 -靴</code>\n"
                 "<code>max:</code> — not more than, <code>min:</code> — not less than, <code>-word</code> — skip listings with this word in the title or description.\n\n"
                 "Listing titles are in Japanese — each listing has a translate button."),
        "open": "Open on Mercari", "translate": "Translate",
        "more_new": "More new listings for <code>{query}</code>: {n}.",
        "show_more": "Show {n} more",
        "open_search": "Open the search on Mercari",
        "more_gone": "No more new listings.",
        "no_price": "no price", "search_lbl": "search",
        "unknown": "Didn't get that. Use the buttons below.",
        "src_soon": "• More may come later",
    },
}

INVITE_TEXTS = {
    "ask": "Це приватний бот. Введи код запрошення.\nThis is a private bot. Please enter the invite code.",
    "wrong": "Невірний код. Спробуй ще раз.\nWrong code. Please try again.",
    "blocked": "Забагато спроб.\nToo many attempts.",
}

MENU_ACTIONS = {}
for _lang, _t in T.items():
    for _key in ("btn_add", "btn_list", "btn_settings", "btn_help", "btn_feedback"):
        MENU_ACTIONS[_t[_key]] = _key


def t(user, key, **kw):
    return T[user.get("lang") or "uk"][key].format(**kw)


# ---------- сервіси (маркетплейси) ----------

class MercariSource:
    key = "mercari"
    title = "Mercari Japan"

    def __init__(self):
        self.api = Mercapi()

    async def search(self, s: dict) -> list[dict]:
        res = await self.api.search(
            s["query"],
            sort_by=S.SortBy.SORT_CREATED_TIME,
            sort_order=S.SortOrder.ORDER_DESC,
            status=[S.Status.STATUS_ON_SALE],
            price_min=s.get("price_min") or None,
            price_max=s.get("price_max") or None,
            exclude=" ".join(s.get("exclude", [])) or None,
        )
        out = []
        for it in res.items or []:
            if it.item_type == "ITEM_TYPE_BEYOND":  # лоти з Mercari Shops
                url = f"https://jp.mercari.com/shops/product/{it.id_}"
            else:
                url = f"https://jp.mercari.com/item/{it.id_}"
            out.append({
                "id": it.id_, "name": it.name, "url": url,
                "price": None if it.is_no_price else it.price,
                "photo": it.thumbnails[0] if it.thumbnails else None,
            })
        return out


    @staticmethod
    def search_url(s: dict) -> str:
        """Посилання на такий самий пошук на сайті Mercari."""
        params = {"keyword": s["query"], "status": "on_sale", "sort": "created_time", "order": "desc"}
        if s.get("price_min"):
            params["price_min"] = s["price_min"]
        if s.get("price_max"):
            params["price_max"] = s["price_max"]
        if s.get("exclude"):
            params["exclude_keyword"] = " ".join(s["exclude"])
        return "https://jp.mercari.com/search?" + urlencode(params)


SOURCE_CLASSES = {MercariSource.key: MercariSource}


def sources_text(user):
    lines = [f"• {cls.title} ✅" for cls in SOURCE_CLASSES.values()]
    lines.append(t(user, "src_soon"))
    return "\n".join(lines)


# ---------- стан (зашифрований) ----------

def _fernet():
    if not STATE_KEY:
        return None
    key = base64.urlsafe_b64encode(hashlib.sha256(STATE_KEY.encode()).digest())
    return Fernet(key)


def load_state() -> dict:
    state = {}
    if STATE_FILE.exists():
        raw = STATE_FILE.read_bytes()
        f = _fernet()
        state = json.loads(f.decrypt(raw) if f else raw)
    state.setdefault("offset", 0)
    state.setdefault("users", {})       # chat_id (рядком) -> дані користувача
    state.setdefault("fails", {})       # source -> помилок поспіль
    state.setdefault("last_check", 0)
    return state


def save_state(state: dict) -> None:
    data = json.dumps(state, ensure_ascii=False).encode()
    f = _fernet()
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_bytes(f.encrypt(data) if f else data)
    tmp.replace(STATE_FILE)


# ---------- Telegram ----------

async def tg(client: httpx.AsyncClient, method: str, **params):
    r = await client.post(f"{API}/{method}", json=params, timeout=45)
    data = r.json()
    if not data.get("ok"):
        print(f"Telegram {method} error: {data.get('description')}", file=sys.stderr)
    return data.get("result")


async def send(client, chat_id, text, **extra):
    return await tg(client, "sendMessage", chat_id=int(chat_id), text=text,
                    parse_mode="HTML", disable_web_page_preview=True, **extra)


def menu_kb(user):
    return {"keyboard": [[{"text": t(user, "btn_add")}, {"text": t(user, "btn_list")}],
                         [{"text": t(user, "btn_settings")}, {"text": t(user, "btn_help")}],
                         [{"text": t(user, "btn_feedback")}]],
            "resize_keyboard": True, "is_persistent": True}


def lang_kb():
    return {"inline_keyboard": [[{"text": "🇺🇦 Українська", "callback_data": "lang:uk"},
                                 {"text": "🇬🇧 English", "callback_data": "lang:en"}]]}


def brands_kb():
    rows = [[{"text": title, "callback_data": f"brand:{i}"}] for i, (title, _) in enumerate(QUICK_BRANDS)]
    return {"inline_keyboard": rows}


def price_kb(user):
    presets = [{"text": f"{p:,}¥".replace(",", " "), "callback_data": f"price:{p}"} for p in PRICE_PRESETS]
    return {"inline_keyboard": [presets[:2], presets[2:],
                                [{"text": t(user, "no_limit"), "callback_data": "price:0"}]]}


# ---------- пошуки ----------

def parse_search(text: str) -> dict:
    words, exclude = [], []
    price_min = price_max = 0
    for tok in text.split():
        low = tok.lower()
        if low.startswith("max:") and low[4:].isdigit():
            price_max = int(low[4:])
        elif low.startswith("min:") and low[4:].isdigit():
            price_min = int(low[4:])
        elif tok.startswith("-") and len(tok) > 1:
            exclude.append(tok[1:])
        else:
            words.append(tok)
    return {"query": " ".join(words), "price_min": price_min,
            "price_max": price_max, "exclude": exclude}


def yen(n):
    return f"{n:,}¥".replace(",", " ")


# ---------- курси валют ----------

RATES = {"UAH": None, "USD": None, "ts": 0}  # скільки грн / доларів за 1 єну
_rates_task = None


async def refresh_rates(client):
    """Тягне курси НБУ. Якщо не вийшло — лишаються старі, ціни просто будуть в єнах."""
    try:
        r = await client.get(RATES_URL, timeout=15)
        rows = {row["cc"]: row["rate"] for row in r.json()}
        jpy, usd = rows["JPY"], rows["USD"]  # НБУ дає: скільки гривень за 1 одиницю валюти
        RATES.update(UAH=jpy, USD=jpy / usd, ts=time.time())
    except Exception as e:
        print(f"rates error: {e!r}", file=sys.stderr)
        RATES["ts"] = time.time() - RATES_TTL + 600  # повторити спробу через 10 хвилин


def maybe_refresh_rates(client):
    """Оновлює курс у фоні, щоб не затримувати сповіщення."""
    global _rates_task
    if time.time() - RATES["ts"] > RATES_TTL and (_rates_task is None or _rates_task.done()):
        _rates_task = asyncio.create_task(refresh_rates(client))


def converted(user, price):
    cur = user.get("currency")
    rate = RATES.get(cur) if cur else None
    if not rate:
        return ""
    value = round(price * rate)
    if cur == "USD":
        return f" (≈ ${value:,})".replace(",", " ")
    return f" (≈ {value:,} {CURRENCIES[cur]})".replace(",", " ")


def currency_name(user):
    return t(user, f"cur_{user.get('currency') or 'none'}")


def currency_kb(user):
    return {"inline_keyboard": [[{"text": t(user, "cur_none"), "callback_data": "cur:none"}],
                                [{"text": t(user, "cur_UAH"), "callback_data": "cur:UAH"},
                                 {"text": t(user, "cur_USD"), "callback_data": "cur:USD"}]]}


def describe(user, s):
    parts = [f"<b>{s['id']}.</b> <code>{html.escape(s['query'])}</code>"]
    if s.get("price_min"):
        parts.append(f"{t(user, 'from')} {yen(s['price_min'])}")
    if s.get("price_max"):
        parts.append(f"{t(user, 'until')} {yen(s['price_max'])}")
    if s.get("exclude"):
        parts.append(f"{t(user, 'without')}: " + ", ".join(html.escape(w) for w in s["exclude"]))
    if s.get("paused"):
        parts.append(f"⏸ {t(user, 'paused')}")
    return " · ".join(parts)


def add_search(user, s: dict) -> dict:
    user["next_id"] = user.get("next_id", 1)
    s.update(id=user["next_id"], source="mercari", paused=False, seen=[], primed=False)
    user["next_id"] += 1
    user["searches"].append(s)
    return s


def list_view(user):
    if not user["searches"]:
        return t(user, "list_empty"), None
    text = t(user, "list_title") + "\n" + "\n".join(describe(user, s) for s in user["searches"])
    rows = [[{"text": f"{s['id']}. {t(user, 'resume') if s.get('paused') else t(user, 'pause')}",
              "callback_data": f"toggle:{s['id']}"},
             {"text": f"{t(user, 'delete')} {s['id']}", "callback_data": f"del:{s['id']}"}]
            for s in user["searches"]]
    return text, {"inline_keyboard": rows}


def find_search(user, sid):
    return next((s for s in user["searches"] if s["id"] == sid), None)


# ---------- діалог ----------

async def start_add(client, chat_id, user):
    if len(user["searches"]) >= MAX_SEARCHES:
        await send(client, chat_id, t(user, "limit_searches", n=MAX_SEARCHES))
        return
    user["step"] = "add_query"
    await send(client, chat_id, t(user, "ask_query"), reply_markup=brands_kb())


async def got_query(client, chat_id, user, text):
    s = parse_search(text)
    if not s["query"]:
        await send(client, chat_id, t(user, "ask_query"), reply_markup=brands_kb())
        return
    user["draft"] = s
    if s["price_max"]:  # ціну вже вказали в запиті
        await finish_add(client, chat_id, user)
    else:
        user["step"] = "add_price"
        await send(client, chat_id, t(user, "ask_price"), reply_markup=price_kb(user))


async def finish_add(client, chat_id, user):
    s = add_search(user, user.pop("draft"))
    user["step"] = None
    await send(client, chat_id, t(user, "added", search=describe(user, s)), reply_markup=menu_kb(user))


async def show_settings(client, chat_id, user):
    kb = {"inline_keyboard": [[{"text": t(user, "btn_lang"), "callback_data": "settings:lang"},
                               {"text": t(user, "btn_name"), "callback_data": "settings:name"}],
                              [{"text": t(user, "btn_currency"), "callback_data": "settings:currency"}]]}
    await send(client, chat_id, t(user, "settings", name=html.escape(user.get("name") or "—"),
                                  cur=currency_name(user), sources=sources_text(user)), reply_markup=kb)


# ---------- відгуки ----------

async def forward_feedback(client, state, chat_id, user, msg):
    """Пересилає відгук адміну: спершу шапка (хто написав), потім саме повідомлення."""
    head = await send(client, ADMIN_ID,
                      f"💬 <b>Відгук</b> від {html.escape(user.get('name') or '—')} "
                      f"(мова: {user.get('lang') or '—'}, пошуків: {len(user['searches'])})\n"
                      f"Щоб відповісти — зроби Reply на повідомлення нижче.")
    copy = await tg(client, "copyMessage", chat_id=ADMIN_ID, from_chat_id=int(chat_id),
                    message_id=msg["message_id"])
    if not copy:
        return False
    fb = state.setdefault("fb_map", {})
    target = {"chat": chat_id, "msg": msg["message_id"]}
    for m in (head, copy):
        if m and m.get("message_id"):
            fb[str(m["message_id"])] = target
    while len(fb) > FEEDBACK_MAP_LIMIT:  # найстаріші забуваємо
        fb.pop(next(iter(fb)))
    return True


async def handle_admin_reply(client, state, msg) -> bool:
    """Адмін відповів (Reply) на відгук — надсилаємо відповідь людині від імені бота."""
    replied = msg.get("reply_to_message") or {}
    target = state.get("fb_map", {}).get(str(replied.get("message_id")))
    if not target:
        return False
    res = await tg(client, "copyMessage", chat_id=int(target["chat"]), from_chat_id=ADMIN_ID,
                   message_id=msg["message_id"],
                   reply_parameters={"message_id": target["msg"], "allow_sending_without_reply": True})
    await send(client, ADMIN_ID, "✓ Надіслано" if res else "✗ Не вдалося надіслати (можливо, бота заблокували)")
    return True


async def handle_message(client, state, msg):
    chat_id = str(msg["chat"]["id"])
    if msg["chat"].get("type") != "private":
        return
    if ADMIN_ID and int(chat_id) == ADMIN_ID and msg.get("reply_to_message"):
        if await handle_admin_reply(client, state, msg):
            return
    text = (msg.get("text") or "").strip()
    users = state["users"]
    user = users.get(chat_id)

    if user is None:
        if INVITE_CODE and not (ADMIN_ID and int(chat_id) == ADMIN_ID):
            waiting = state.setdefault("awaiting_code", {})  # chat_id -> невдалих спроб
            attempts = waiting.get(chat_id, 0)
            if attempts >= MAX_CODE_ATTEMPTS:
                return  # більше не відповідаємо
            if text.startswith("/start"):
                code = text.partition(" ")[2].strip()  # код із посилання t.me/бот?start=КОД
                if not code:
                    waiting[chat_id] = attempts
                    await send(client, chat_id, INVITE_TEXTS["ask"])
                    return
            else:
                code = text
            if code.lower() != INVITE_CODE.lower():
                attempts += 1
                waiting[chat_id] = attempts
                await send(client, chat_id, INVITE_TEXTS["blocked" if attempts >= MAX_CODE_ATTEMPTS else "wrong"])
                return
            waiting.pop(chat_id, None)
        if len(users) >= MAX_USERS:
            await send(client, chat_id, T["uk"]["bot_full"])
            return
        user = users[chat_id] = {"lang": None, "name": None, "step": "lang", "searches": []}
        await send(client, chat_id, T["uk"]["choose_lang"], reply_markup=lang_kb())
        return

    if not text and user.get("step") != "feedback":
        return
    if text.startswith("/start"):
        user["step"] = None
        if not user.get("lang"):
            user["step"] = "lang"
            await send(client, chat_id, T["uk"]["choose_lang"], reply_markup=lang_kb())
        elif not user.get("name"):
            user["step"] = "name"
            await send(client, chat_id, t(user, "ask_name"))
        else:
            await send(client, chat_id, t(user, "hello_again", name=html.escape(user["name"])),
                       reply_markup=menu_kb(user))
        return

    if user["step"] == "lang":
        await send(client, chat_id, T["uk"]["choose_lang"], reply_markup=lang_kb())
        return

    if user["step"] == "name":
        if len(text) > NAME_MAX_LEN:
            await send(client, chat_id, t(user, "name_too_long", n=NAME_MAX_LEN))
            return
        first_time = not user.get("name")
        user["name"] = text
        user["step"] = None
        if first_time:
            await send(client, chat_id, t(user, "welcome", name=html.escape(user["name"]),
                                          sources=sources_text(user)), reply_markup=menu_kb(user))
            await start_add(client, chat_id, user)
        else:
            await send(client, chat_id, t(user, "name_set", name=html.escape(user["name"])),
                       reply_markup=menu_kb(user))
        return

    action = MENU_ACTIONS.get(text)
    if action:
        user["step"] = None
        user.pop("draft", None)
        if action == "btn_add":
            await start_add(client, chat_id, user)
        elif action == "btn_list":
            body, kb = list_view(user)
            await send(client, chat_id, body, **({"reply_markup": kb} if kb else {}))
        elif action == "btn_settings":
            await show_settings(client, chat_id, user)
        elif action == "btn_feedback":
            if not ADMIN_ID:
                await send(client, chat_id, t(user, "fb_off"), reply_markup=menu_kb(user))
            else:
                user["step"] = "feedback"
                await send(client, chat_id, t(user, "ask_feedback"))
        else:
            await send(client, chat_id, t(user, "help"), reply_markup=menu_kb(user))
        return

    if text.startswith("/add"):
        if len(user["searches"]) >= MAX_SEARCHES:
            await send(client, chat_id, t(user, "limit_searches", n=MAX_SEARCHES))
            return
        arg = text.partition(" ")[2].strip()
        if not arg:
            await start_add(client, chat_id, user)
            return
        s = parse_search(arg)
        if s["query"]:
            s = add_search(user, s)
            await send(client, chat_id, t(user, "added", search=describe(user, s)), reply_markup=menu_kb(user))
        return

    if text.startswith("/help"):
        await send(client, chat_id, t(user, "help"), reply_markup=menu_kb(user))
        return

    if user["step"] == "feedback":
        user["step"] = None
        ok = await forward_feedback(client, state, chat_id, user, msg)
        await send(client, chat_id, t(user, "fb_sent" if ok else "fb_off"), reply_markup=menu_kb(user))
        return

    if user["step"] == "add_query":
        await got_query(client, chat_id, user, text)
        return

    if user["step"] == "add_price":
        digits = text.replace(" ", "").replace(",", "").replace("¥", "")
        if not digits.isdigit():
            await send(client, chat_id, t(user, "bad_number"), reply_markup=price_kb(user))
            return
        user["draft"]["price_max"] = int(digits)
        await finish_add(client, chat_id, user)
        return

    await send(client, chat_id, t(user, "unknown"), reply_markup=menu_kb(user))


async def handle_callback(client, state, cb):
    await tg(client, "answerCallbackQuery", callback_query_id=cb["id"])
    msg = cb.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id"))
    user = state["users"].get(chat_id)
    if not user:
        return
    action, _, value = cb.get("data", "").partition(":")

    if action == "lang" and value in T:
        first_time = not user.get("lang")
        user["lang"] = value
        await tg(client, "editMessageText", chat_id=int(chat_id), message_id=msg["message_id"],
                 text="🇺🇦 Українська" if value == "uk" else "🇬🇧 English")
        if not user.get("name"):
            user["step"] = "name"
            await send(client, chat_id, t(user, "ask_name"))
        else:
            user["step"] = None
            if not first_time:
                await send(client, chat_id, t(user, "lang_set"), reply_markup=menu_kb(user))

    elif action == "settings":
        if value == "lang":
            user["step"] = "lang"
            await send(client, chat_id, T["uk"]["choose_lang"], reply_markup=lang_kb())
        elif value == "name":
            user["step"] = "name"
            await send(client, chat_id, t(user, "ask_name"))
        elif value == "currency":
            await send(client, chat_id, t(user, "ask_currency"), reply_markup=currency_kb(user))

    elif action == "cur" and (value == "none" or value in CURRENCIES):
        user["currency"] = None if value == "none" else value
        await tg(client, "editMessageText", chat_id=int(chat_id), message_id=msg["message_id"],
                 text=t(user, "currency_set", cur=currency_name(user)))
        if user["currency"]:
            maybe_refresh_rates(client)

    elif action == "brand" and user.get("step") == "add_query" and value.isdigit():
        title, query = QUICK_BRANDS[int(value)]
        await got_query(client, chat_id, user, query)

    elif action == "price" and user.get("step") == "add_price" and value.isdigit():
        user["draft"]["price_max"] = int(value)
        await finish_add(client, chat_id, user)

    elif action == "more" and value.isdigit():
        s = find_search(user, int(value))
        # прибираємо кнопки зі старого повідомлення, щоб не натиснули двічі
        await tg(client, "editMessageReplyMarkup", chat_id=int(chat_id), message_id=msg["message_id"],
                 reply_markup={"inline_keyboard": []})
        if not s or not s.get("pending"):
            await send(client, chat_id, t(user, "more_gone"))
            return
        src = SOURCE_CLASSES.get(s.get("source", "mercari"))
        await send_batch(client, user, chat_id, s, src)

    elif action in ("toggle", "del") and value.isdigit():
        s = find_search(user, int(value))
        if not s:
            return
        if action == "del":
            user["searches"].remove(s)
        else:
            s["paused"] = not s.get("paused")
        body, kb = list_view(user)
        await tg(client, "editMessageText", chat_id=int(chat_id), message_id=msg["message_id"],
                 text=body, parse_mode="HTML", **({"reply_markup": kb} if kb else {}))


async def process_updates(client, state, wait: int = 0) -> bool:
    updates = await tg(client, "getUpdates", offset=state["offset"], timeout=wait,
                       allowed_updates=["message", "callback_query"]) or []
    for upd in updates:
        state["offset"] = upd["update_id"] + 1
        try:
            if "message" in upd:
                await handle_message(client, state, upd["message"])
            elif "callback_query" in upd:
                await handle_callback(client, state, upd["callback_query"])
        except Exception as e:  # одна погана команда не повинна ламати бота
            print(f"update error: {e!r}", file=sys.stderr)
    return bool(updates)


# ---------- перевірка ----------

async def send_item(client, user, chat_id, s, item):
    price = t(user, "no_price") if item["price"] is None else yen(item["price"]) + converted(user, item["price"])
    caption = (f"🎀 <b>{html.escape(item['name'])}</b>\n💴 {price}\n"
               f"🔎 {t(user, 'search_lbl')}: <code>{html.escape(s['query'])}</code>")
    target = "uk" if (user.get("lang") or "uk") == "uk" else "en"
    tr_url = f"https://translate.google.com/?sl=ja&tl={target}&op=translate&text={quote(item['name'])}"
    kb = {"inline_keyboard": [[{"text": t(user, "open"), "url": item["url"]},
                               {"text": t(user, "translate"), "url": tr_url}]]}
    res = None
    if item["photo"]:
        res = await tg(client, "sendPhoto", chat_id=int(chat_id), photo=item["photo"],
                       caption=caption, parse_mode="HTML", reply_markup=kb)
    if not res:  # фото не завантажилось — шлемо текстом
        await send(client, chat_id, caption, reply_markup=kb)


async def send_batch(client, user, chat_id, s, src):
    """Надсилає наступні MAX_NOTIFY_PER_CHECK лотів із черги s["pending"],
    а якщо в черзі ще щось лишилось — повідомлення з кнопкою «Показати ще»."""
    pending = s.get("pending", [])
    batch, s["pending"] = pending[:MAX_NOTIFY_PER_CHECK], pending[MAX_NOTIFY_PER_CHECK:]
    for it in reversed(batch):  # від старіших до новіших, щоб найсвіжіший був унизу чату
        await send_item(client, user, chat_id, s, it)
    left = len(s["pending"])
    if left:
        row = [{"text": t(user, "show_more", n=min(left, MAX_NOTIFY_PER_CHECK)),
                "callback_data": f"more:{s['id']}"}]
        if hasattr(src, "search_url"):
            row.append({"text": t(user, "open_search"), "url": src.search_url(s)})
        await send(client, chat_id, t(user, "more_new", n=left, query=html.escape(s["query"])),
                   reply_markup={"inline_keyboard": [row]})


def search_key(s):
    return json.dumps([s.get("source", "mercari"), s["query"], s.get("price_min", 0),
                       s.get("price_max", 0), sorted(s.get("exclude", []))], ensure_ascii=False)


async def check_all(sources, client, state):
    if any(u.get("currency") for u in state["users"].values()):
        maybe_refresh_rates(client)
    cache = {}   # однакові пошуки різних людей робимо одним запитом
    failed = {}
    for chat_id, user in list(state["users"].items()):
        for s in user["searches"]:
            if s.get("paused"):
                continue
            src_key = s.get("source", "mercari")
            key = search_key(s)
            if key not in cache:
                try:
                    cache[key] = await sources[src_key].search(s)
                    failed.setdefault(src_key, False)
                except Exception as e:
                    print(f"{src_key} '{s['query']}' failed: {e!r}", file=sys.stderr)
                    cache[key] = None
                    failed[src_key] = True
                await asyncio.sleep(REQUEST_PAUSE)
            items = cache[key]
            if items is None:
                continue
            seen = set(s["seen"])
            new = [it for it in items if it["id"] not in seen]
            if s.get("primed") and new:
                # нові — на початок черги; старі невидані лишаються за ними
                s["pending"] = (new + s.get("pending", []))[:PENDING_LIMIT]
                await send_batch(client, user, chat_id, s, sources[src_key])
            s["primed"] = True
            s["seen"] = ([it["id"] for it in new] + s["seen"])[:SEEN_LIMIT]

    for src_key, did_fail in failed.items():
        before = state["fails"].get(src_key, 0)
        if did_fail:
            state["fails"][src_key] = before + 1
            if before + 1 == FAILS_BEFORE_ALERT and ADMIN_ID:
                await send(client, ADMIN_ID, f"⚠️ {SOURCE_CLASSES[src_key].title}: помилки "
                                             f"{FAILS_BEFORE_ALERT} перевірки поспіль. Подивись логи.")
        else:
            if before >= FAILS_BEFORE_ALERT and ADMIN_ID:
                await send(client, ADMIN_ID, f"✅ {SOURCE_CLASSES[src_key].title} знову працює.")
            state["fails"][src_key] = 0
    state["last_check"] = time.time()


# ---------- запуск ----------

async def run(duration: int | None, interval: int):
    """duration=None — працювати вічно; інакше вийти через duration секунд."""
    state = load_state()
    sources = {k: cls() for k, cls in SOURCE_CLASSES.items()}
    started = time.time()
    next_check = started
    async with httpx.AsyncClient() as client:
        await process_updates(client, state)
        while True:
            now = time.time()
            if now >= next_check:
                await check_all(sources, client, state)
                save_state(state)
                next_check = time.time() + interval
            if duration is not None and time.time() - started >= duration:
                break
            limit = next_check - time.time()
            if duration is not None:
                limit = min(limit, started + duration - time.time())
            try:
                if await process_updates(client, state, wait=int(max(1, min(limit, 30)))):
                    save_state(state)
            except httpx.HTTPError as e:
                print(f"telegram poll error: {e!r}", file=sys.stderr)
                await asyncio.sleep(5)
        await process_updates(client, state)
    save_state(state)


def main():
    if not TOKEN:
        sys.exit("Немає TELEGRAM_TOKEN. Задай змінну середовища з токеном від @BotFather.")
    mode = sys.argv[1] if len(sys.argv) > 1 else "once"
    if mode == "loop":
        interval = int(sys.argv[2]) if len(sys.argv) > 2 else 60
        asyncio.run(run(None, interval))
    else:
        duration = int(sys.argv[2]) if len(sys.argv) > 2 else 0
        asyncio.run(run(duration, 60))


if __name__ == "__main__":
    main()
