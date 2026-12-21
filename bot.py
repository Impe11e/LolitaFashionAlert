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
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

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

# Як упізнати бренд у назві лота. Для пошуків, що збігаються з кнопками брендів, бот пропускає
# лише лоти, у назві яких є одне з цих написань (а не просто згадка бренду в описі).
# brand_id — номер бренду на Mercari (з адреси пошуку: ...&brand_id=ЧИСЛО). Якщо задано,
# Mercari сам шукає лише речі, де продавець обрав цей бренд у картці.
BRANDS = {
    "アンジェリックプリティ": {"title": "Angelic Pretty", "brand_id": 188,
        "aliases": ["アンジェリックプリティ", "angelic pretty", "angelicpretty", "アンプリ"]},
    "ベイビーザスターズシャインブライト": {"title": "BABY, the Stars Shine Bright", "brand_id": 3897,
        "aliases": ["ベイビーザスターズシャインブライト", "ベイビーザスターズ", "baby the stars shine bright",
                    "baby,the stars", "btssb"]},
    "メタモルフォーゼ": {"title": "Metamorphose", "brand_id": 1223,
        "aliases": ["メタモルフォーゼ", "metamorphose", "タンドゥフィーユ", "temps de fille"]},
    "イノセントワールド": {"title": "Innocent World", "brand_id": 4046,
        "aliases": ["イノセントワールド", "innocent world", "innocentworld"]},
    "ヴィクトリアンメイデン": {"title": "Victorian maiden", "brand_id": 4455,
        "aliases": ["ヴィクトリアンメイデン", "victorian maiden", "victorianmaiden"]},
    "メアリーマグダレン": {"title": "Mary Magdalene", "brand_id": None,
        "aliases": ["メアリーマグダレン", "mary magdalene", "marymagdalene"]},
    "モワメームモワティエ": {"title": "Moi-même-Moitié", "brand_id": None,
        "aliases": ["モワメームモワティエ", "moi-meme-moitie", "moi meme moitie", "moimememoitie"]},
}


# Назви всіх брендів Mercari (номер → назва), щоб гарно показувати пошуки з посилань.
try:
    MERCARI_BRAND_NAMES = json.loads((Path(__file__).parent / "mercari_brands.json").read_text(encoding="utf-8"))
except Exception:
    MERCARI_BRAND_NAMES = {}

# Фільтри з посилання на пошук Mercari: параметр в адресі → назва фільтра в боті
URL_FILTERS = {"brand_id": "brands", "category_id": "categories", "size_id": "sizes",
               "item_condition_id": "item_conditions", "color_id": "colors", "shipping_payer_id": "shipping_payer"}


def _norm(text: str) -> str:
    """Для порівняння: нижній регістр, без пробілів/розділових знаків і без акцентів (é → e)."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if ch.isalnum())


def brand_for(s: dict):
    return BRANDS.get(s["query"].strip())


def title_matches_brand(title: str, brand: dict) -> bool:
    t = _norm(title)
    return any(_norm(a) in t for a in brand["aliases"])


def effective(s: dict) -> dict:
    """Як саме шукати для цього пошуку.
    - пошук із посилання — фільтри з посилання;
    - кнопка бренду, у якого є номер на Mercari — фільтр бренду Mercari (слова не важливі);
    - кнопка бренду без номера — за словами, але лише лоти з брендом у назві;
    - решта — просто за словами."""
    filters = {k: list(v) for k, v in (s.get("filters") or {}).items() if v}
    keyword, title_brand = s["query"], None
    if not filters:
        brand = brand_for(s)
        if brand and brand["brand_id"]:
            filters, keyword = {"brands": [brand["brand_id"]]}, ""
        elif brand:
            title_brand = brand
    return {"keyword": keyword, "filters": filters, "price_min": s.get("price_min") or 0,
            "price_max": s.get("price_max") or 0, "exclude": s.get("exclude", []), "title_brand": title_brand}


def parse_mercari_url(url: str):
    """Посилання на пошук jp.mercari.com → пошук для бота (або None, якщо це не посилання на пошук)."""
    u = urlparse(url.strip())
    if "mercari.com" not in u.netloc or not u.path.rstrip("/").endswith("/search"):
        return None
    q = parse_qs(u.query)
    one = lambda k: (q.get(k) or [""])[0].strip()
    filters = {}
    for param, name in URL_FILTERS.items():
        ids = [int(x) for v in q.get(param, []) for x in v.split(",") if x.strip().isdigit()]
        if ids:
            filters[name] = ids
    price = lambda k: int(one(k)) if one(k).isdigit() else 0
    return {"query": one("keyword"), "filters": filters, "price_min": price("price_min"),
            "price_max": price("price_max"), "exclude": one("exclude_keyword").split()}


def find_url(text: str):
    return next((w for w in text.split() if w.startswith("http")), None)

# ---------- тексти ----------

T = {
    "uk": {
        "choose_lang": "Обери мову / Choose language:",
        "ask_name": "Введіть Ваше ім'я",
        "welcome": ("Приємно познайомитись, {name}! 🎀\n\n"
                    "Я стежу за маркетплейсами і пишу, якщо з'являється новий лот за твоїми пошуками.\n\n"
                    "<b>Доступні сервіси:</b>\n{sources}"),
        "start_choice": ("Раджу спершу переглянути інструкцію: там коротко, як шукати, щоб приходили "
                         "саме потрібні речі. Або одразу додай перший пошук 👇"),
        "btn_guide": "📖 Інструкція", "btn_add_first": "➕ Додати пошук",
        "reset_ask": ("⚠️ <b>Ти точно хочеш скинути всі дані?</b>\n\n"
                      "Зникнуть ім'я, мова, валюта й усі пошуки. Повернути їх не вийде.\n"
                      "Після цього /start почне знайомство заново."),
        "reset_yes": "Так, скинути все", "reset_no": "Скасувати",
        "reset_done": "Готово, я все забула. Щоб почати заново, натисни /start",
        "reset_cancel": "Скасовано, нічого не видалила.",
        "hello_again": "З поверненням, {name}! 🎀",
        "btn_add": "➕ Додати пошук", "btn_list": "📋 Мої пошуки",
        "btn_settings": "⚙️ Налаштування", "btn_help": "❓ Допомога",
        "btn_feedback": "💬 Відгук або питання",
        "ask_feedback": ("Напиши, що подобається, що ні, або постав питання. Я передам, "
                         "а відповідь прийде сюди, в цей чат. Можна додати фото чи скріншот."),
        "fb_sent": "Дякую! Передала. Відповідь прийде в цей чат.",
        "fb_off": "Зараз ця функція недоступна.",
        "ask_query": ("Що шукаємо? Обери бренд, напиши свій запит або надішли посилання на пошук з jp.mercari.com.\n\n"
                      "Порада: японською знаходить найбільше. Можна виключити слова через мінус:\n"
                      "<code>イノセントワールド -靴 -バッグ</code>\n"
                      "<code>innocent world -shoes -bag</code>"),
        "ask_price": "Максимальна ціна? Обери або напиши число в єнах.",
        "no_limit": "Без обмеження",
        "added": ("✅ Додала: {search}\n\nНаявні зараз лоти я просто запам'ятаю, "
                  "а писатиму тільки про нові."),
        "limit_searches": "У тебе вже {n} пошуків - це максимум. Видали якийсь у «Мої пошуки».",
        "bot_full": "На жаль, бот уже заповнений :(",
        "bad_number": "Напиши просто число, наприклад 25000, або натисни кнопку.",
        "list_title": "<b>Твої пошуки:</b>", "list_empty": "Пошуків поки немає.",
        "pause": "⏸ Пауза", "resume": "▶️ Увімкнути", "delete": "🗑",
        "from_link": "🔗 фільтри з посилання",
        "bad_link": ("Це не схоже на посилання на пошук Mercari. Відкрий jp.mercari.com, налаштуй пошук "
                     "і скопіюй адресу сторінки — вона має містити <code>/search?</code>."),
        "link_too_broad": "У посиланні немає ні слів, ні фільтрів — такий пошук знайде все підряд. Додай бренд, категорію або слова.",
        "paused": "на паузі", "until": "до", "from": "від", "without": "без",
        "settings": "<b>Налаштування</b>\nІм'я: {name}\nМова: українська\nВалюта: {cur}\n\n<b>Сервіси:</b>\n{sources}",
        "btn_lang": "🌐 Мова", "btn_name": "✏️ Змінити ім'я",
        "lang_set": "Готово, пишу українською.",
        "name_set": "Добре, {name}!",
        "name_too_long": "Ім'я задовге: максимум {n} символів. Напиши коротше.",
        "btn_currency": "💱 Валюта",
        "ask_currency": ("Ціна в єнах показується завжди. Можна додати ще гривні чи долари — натисни, щоб увімкнути або вимкнути. "
                         "Курс НБУ, приблизно, без доставки й комісій.\n\nЗараз: <b>{cur}</b>"),
        "cur_none": "Єни", "cur_UAH": "Гривні", "cur_USD": "Долари",
        "help": ("<b>Як це працює</b>\n"
                 "Я перевіряю Mercari Japan приблизно раз на хвилину і пишу про нові лоти за твоїми пошуками. "
                 "Під кожним лотом є кнопки «Відкрити на Mercari» і «Переклад».\n\n"
                 "<b>Як шукати</b>\n"
                 "• Пошук іде за словами — як у рядку пошуку на сайті Mercari.\n"
                 "• Японською знаходить найбільше: японські продавці пишуть переважно японською.\n"
                 "• Кнопки брендів шукають за брендом, який продавець обрав у картці товару, тож зайвого майже не буває.\n"
                 "• Одразу після додавання пошуку я лише запам'ятовую лоти, які вже є на сайті, "
                 "і далі пишу тільки про нові.\n\n"
                 "<b>Пошук за посиланням</b>\n"
                 "Найточніший спосіб: на jp.mercari.com налаштуй пошук фільтрами (ブランド — бренд, "
                 "カテゴリー — категорія, サイズ — розмір, ціна) і надішли мені адресу сторінки. "
                 "Я стежитиму саме за таким пошуком.\n\n"
                 "<b>Як прибрати зайве</b>\n"
                 "Додай слово з мінусом — лоти з ним у назві чи описі не прийдуть:\n"
                 "<code>イノセントワールド -靴 -バッグ</code> — без взуття й сумок\n"
                 "Мінус-слова працюють лише тією мовою, якою написані: <code>-shoes</code> прибере "
                 "«shoes», але не <code>靴</code>. Тому краще писати їх японською.\n\n"
                 "<b>Швидка команда</b>\n"
                 "<code>/add メタモルフォーゼ max:30000 -靴</code>\n"
                 "<code>max:</code> — не дорожче, <code>min:</code> — не дешевше (у єнах).\n\n"
                 "<b>Меню</b>\n"
                 "• «➕ Додати пошук» — новий пошук\n"
                 "• «📋 Мої пошуки» — пауза і видалення\n"
                 "• «⚙️ Налаштування» — мова, ім'я та валюта\n"
                 "• «💬 Відгук або питання» — написати, що подобається, що ні, або запитати"),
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
                    "<b>Available services:</b>\n{sources}"),
        "start_choice": ("I'd suggest reading the guide first: it shows briefly how to search so you get "
                         "exactly the things you want. Or add your first search right away 👇"),
        "btn_guide": "📖 Guide", "btn_add_first": "➕ Add search",
        "reset_ask": ("⚠️ <b>Are you sure you want to reset all your data?</b>\n\n"
                      "Your name, language, currency and all searches will be deleted. This can't be undone.\n"
                      "After that, /start will begin from scratch."),
        "reset_yes": "Yes, reset everything", "reset_no": "Cancel",
        "reset_done": "Done, I've forgotten everything. To start again, tap /start",
        "reset_cancel": "Cancelled, nothing was deleted.",
        "hello_again": "Welcome back, {name}! 🎀",
        "btn_add": "➕ Add search", "btn_list": "📋 My searches",
        "btn_settings": "⚙️ Settings", "btn_help": "❓ Help",
        "btn_feedback": "💬 Feedback or question",
        "ask_feedback": ("Tell me what you like, what you don't, or ask a question. I'll pass it on, "
                         "and the answer will come here, in this chat. You can attach a photo or screenshot."),
        "fb_sent": "Thank you! Passed it on. The answer will come to this chat.",
        "fb_off": "This feature isn't available right now.",
        "ask_query": ("What are we looking for? Pick a brand, type your own query or send a search link from jp.mercari.com.\n\n"
                      "Tip: Japanese finds the most. Exclude words with a minus:\n"
                      "<code>イノセントワールド -靴 -バッグ</code>\n"
                      "<code>innocent world -shoes -bag</code>"),
        "ask_price": "Maximum price? Pick one or type a number in yen.",
        "no_limit": "No limit",
        "added": ("✅ Added: {search}\n\nI'll just remember the listings that are already there "
                  "and only tell you about new ones."),
        "limit_searches": "You already have {n} searches — that's the maximum. Delete one in “My searches”.",
        "bot_full": "Sorry, the bot is full :(",
        "bad_number": "Just type a number, e.g. 25000, or tap a button.",
        "list_title": "<b>Your searches:</b>", "list_empty": "No searches yet.",
        "pause": "⏸ Pause", "resume": "▶️ Resume", "delete": "🗑",
        "from_link": "🔗 filters from the link",
        "bad_link": ("This doesn't look like a Mercari search link. Open jp.mercari.com, set up the search "
                     "and copy the page address — it should contain <code>/search?</code>."),
        "link_too_broad": "The link has no words and no filters — it would find everything. Add a brand, category or words.",
        "paused": "paused", "until": "up to", "from": "from", "without": "without",
        "settings": "<b>Settings</b>\nName: {name}\nLanguage: English\nCurrency: {cur}\n\n<b>Services:</b>\n{sources}",
        "btn_lang": "🌐 Language", "btn_name": "✏️ Change name",
        "lang_set": "Done, I'll write in English.",
        "name_set": "Okay, {name}!",
        "name_too_long": "That name is too long: {n} characters max. Please type a shorter one.",
        "btn_currency": "💱 Currency",
        "ask_currency": ("The price in yen is always shown. You can add hryvnias or dollars — tap to turn each one on or off. "
                         "NBU rate, approximate, without shipping and fees.\n\nNow: <b>{cur}</b>"),
        "cur_none": "Yen", "cur_UAH": "Hryvnia", "cur_USD": "Dollars",
        "help": ("<b>How it works</b>\n"
                 "I check Mercari Japan about once a minute and message you about new listings that match "
                 "your searches. Each listing has “Open on Mercari” and “Translate” buttons.\n\n"
                 "<b>How to search</b>\n"
                 "• Searching works by words, just like the search bar on the Mercari site.\n"
                 "• Japanese finds the most: Japanese sellers mostly write in Japanese.\n"
                 "• Brand buttons search by the brand the seller picked in the listing, so there's almost no noise.\n"
                 "• Right after you add a search, I just remember the listings already on the site "
                 "and then only tell you about new ones.\n\n"
                 "<b>Search by link</b>\n"
                 "The most precise way: on jp.mercari.com set up a search with filters (ブランド — brand, "
                 "カテゴリー — category, サイズ — size, price) and send me the page address. "
                 "I'll watch exactly that search.\n\n"
                 "<b>How to filter out extra stuff</b>\n"
                 "Add a word with a minus, and listings with it in the title or description won't come:\n"
                 "<code>イノセントワールド -靴 -バッグ</code> — no shoes or bags\n"
                 "Minus words only work in the language they're written in: <code>-shoes</code> removes "
                 "“shoes” but not <code>靴</code>. So it's better to write them in Japanese.\n\n"
                 "<b>Quick command</b>\n"
                 "<code>/add メタモルフォーゼ max:30000 -靴</code>\n"
                 "<code>max:</code> — not more than, <code>min:</code> — not less than (in yen).\n\n"
                 "<b>Menu</b>\n"
                 "• “➕ Add search” — new search\n"
                 "• “📋 My searches” — pause and delete\n"
                 "• “⚙️ Settings” — language, name and currency\n"
                 "• “💬 Feedback or question” — tell what you like or don't, or ask something"),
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
        eff = effective(s)
        res = await self.api.search(
            eff["keyword"],
            sort_by=S.SortBy.SORT_CREATED_TIME,
            sort_order=S.SortOrder.ORDER_DESC,
            status=[S.Status.STATUS_ON_SALE],
            price_min=eff["price_min"] or None,
            price_max=eff["price_max"] or None,
            exclude=" ".join(eff["exclude"]) or None,
            **eff["filters"],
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
        eff = effective(s)
        params = {"keyword": eff["keyword"], "status": "on_sale", "sort": "created_time", "order": "desc"}
        for param, name in URL_FILTERS.items():
            if eff["filters"].get(name):
                params[param] = ",".join(map(str, eff["filters"][name]))
        if eff["price_min"]:
            params["price_min"] = eff["price_min"]
        if eff["price_max"]:
            params["price_max"] = eff["price_max"]
        if eff["exclude"]:
            params["exclude_keyword"] = " ".join(eff["exclude"])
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


def user_currencies(user) -> list:
    """Увімкнені валюти користувача, у порядку CURRENCIES (стара настройка з однією валютою теж читається)."""
    cur = user.get("currencies")
    if cur is None:
        old = user.get("currency")
        cur = [old] if old else []
    return [c for c in CURRENCIES if c in cur]


def converted(user, price):
    parts = []
    for cur in user_currencies(user):
        rate = RATES.get(cur)
        if not rate:
            continue
        value = f"{round(price * rate):,}".replace(",", " ")
        parts.append(f"≈ ${value}" if cur == "USD" else f"≈ {value} {CURRENCIES[cur]}")
    return f" ({' · '.join(parts)})" if parts else ""


def currency_name(user):
    names = [t(user, "cur_none")] + [t(user, f"cur_{c}") for c in user_currencies(user)]
    return ", ".join(names)


def currency_kb(user):
    on = user_currencies(user)
    row = [{"text": ("✅ " if c in on else "") + t(user, f"cur_{c}"), "callback_data": f"cur:{c}"}
           for c in CURRENCIES]
    return {"inline_keyboard": [row]}


def search_label(s) -> str:
    """Як назвати пошук у списку: назва бренду з кнопки, слова з запиту або бренди з посилання."""
    brand = brand_for(s)
    if brand and not s.get("filters"):
        return brand["title"]
    names = [MERCARI_BRAND_NAMES.get(str(b), f"#{b}") for b in (s.get("filters") or {}).get("brands", [])]
    return " ".join(x for x in [s["query"], ", ".join(names)] if x) or "Mercari"


def describe(user, s):
    parts = [f"<b>{s['id']}.</b> <code>{html.escape(search_label(s))}</code>"]
    if s.get("filters"):
        parts.append(t(user, "from_link"))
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

async def search_from_link(client, url):
    """Розбирає посилання на пошук Mercari. Короткі посилання (з додатку) спершу розкриваємо."""
    s = parse_mercari_url(url)
    if s is None and urlparse(url).netloc != "jp.mercari.com":  # коротке посилання з додатку
        try:
            r = await client.get(url, follow_redirects=True, timeout=10)
            s = parse_mercari_url(str(r.url))
        except Exception as e:
            print(f"link resolve error: {e!r}", file=sys.stderr)
    return s


async def add_from_link(client, chat_id, user, url) -> None:
    s = await search_from_link(client, url)
    if s is None:
        await send(client, chat_id, t(user, "bad_link"))
        return
    if not s["query"] and not s["filters"]:
        await send(client, chat_id, t(user, "link_too_broad"))
        return
    if len(user["searches"]) >= MAX_SEARCHES:
        await send(client, chat_id, t(user, "limit_searches", n=MAX_SEARCHES))
        return
    user["draft"] = s
    await finish_add(client, chat_id, user)  # ціна вже в посиланні, якщо була — не питаємо


def start_choice_kb(user):
    return {"inline_keyboard": [[{"text": t(user, "btn_guide"), "callback_data": "start:guide"},
                                 {"text": t(user, "btn_add_first"), "callback_data": "start:add"}]]}


async def start_add(client, chat_id, user):
    if len(user["searches"]) >= MAX_SEARCHES:
        await send(client, chat_id, t(user, "limit_searches", n=MAX_SEARCHES))
        return
    user["step"] = "add_query"
    await send(client, chat_id, t(user, "ask_query"), reply_markup=brands_kb())


async def got_query(client, chat_id, user, text):
    url = find_url(text)
    if url:
        user["step"] = None
        await add_from_link(client, chat_id, user, url)
        return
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
            await send(client, chat_id, t(user, "start_choice"), reply_markup=start_choice_kb(user))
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
        if find_url(arg):
            await add_from_link(client, chat_id, user, find_url(arg))
            return
        s = parse_search(arg)
        if s["query"]:
            s = add_search(user, s)
            await send(client, chat_id, t(user, "added", search=describe(user, s)), reply_markup=menu_kb(user))
        return

    if text.startswith("/help"):
        await send(client, chat_id, t(user, "help"), reply_markup=menu_kb(user))
        return

    if text.startswith("/reset"):
        user["step"] = None
        await send(client, chat_id, t(user, "reset_ask"),
                   reply_markup={"inline_keyboard": [[{"text": t(user, "reset_yes"), "callback_data": "reset:yes"},
                                                      {"text": t(user, "reset_no"), "callback_data": "reset:no"}]]})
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

    if find_url(text) and "mercari" in text:
        await add_from_link(client, chat_id, user, find_url(text))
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

    elif action == "reset":
        if value == "yes":
            text = t(user, "reset_done")
            state["users"].pop(chat_id, None)  # людина зникає з бота повністю
            await tg(client, "editMessageText", chat_id=int(chat_id), message_id=msg["message_id"], text=text,
                     reply_markup={"inline_keyboard": []})
            await tg(client, "sendMessage", chat_id=int(chat_id), text="🎀",
                     reply_markup={"remove_keyboard": True})  # прибираємо меню внизу
        else:
            await tg(client, "editMessageText", chat_id=int(chat_id), message_id=msg["message_id"],
                     text=t(user, "reset_cancel"))

    elif action == "start":
        if value == "guide":
            # інструкція + кнопка, щоб одразу перейти до першого пошуку
            await send(client, chat_id, t(user, "help"),
                       reply_markup={"inline_keyboard": [[{"text": t(user, "btn_add_first"),
                                                           "callback_data": "start:add"}]]})
        elif value == "add":
            user.pop("draft", None)
            await start_add(client, chat_id, user)

    elif action == "settings":
        if value == "lang":
            user["step"] = "lang"
            await send(client, chat_id, T["uk"]["choose_lang"], reply_markup=lang_kb())
        elif value == "name":
            user["step"] = "name"
            await send(client, chat_id, t(user, "ask_name"))
        elif value == "currency":
            await send(client, chat_id, t(user, "ask_currency", cur=currency_name(user)),
                       reply_markup=currency_kb(user))

    elif action == "cur" and (value == "none" or value in CURRENCIES):
        on = user_currencies(user)
        if value == "none":
            on = []
        elif value in on:
            on.remove(value)
        else:
            on.append(value)
        user["currencies"] = [c for c in CURRENCIES if c in on]
        user.pop("currency", None)  # стара настройка більше не потрібна
        # оновлюємо те саме повідомлення: новий статус і галочки на кнопках
        await tg(client, "editMessageText", chat_id=int(chat_id), message_id=msg["message_id"],
                 text=t(user, "ask_currency", cur=currency_name(user)), parse_mode="HTML",
                 reply_markup=currency_kb(user))
        if user["currencies"]:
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
               f"🔎 {t(user, 'search_lbl')}: <code>{html.escape(search_label(s))}</code>")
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
        await send(client, chat_id, t(user, "more_new", n=left, query=html.escape(search_label(s))),
                   reply_markup={"inline_keyboard": [row]})


def search_key(s):
    eff = effective(s)
    return json.dumps([s.get("source", "mercari"), eff["keyword"], sorted(eff["filters"].items()),
                       eff["price_min"], eff["price_max"], sorted(eff["exclude"])], ensure_ascii=False)


async def check_all(sources, client, state):
    if any(user_currencies(u) for u in state["users"].values()):
        maybe_refresh_rates(client)
    cache = {}   # однакові пошуки різних людей робимо одним запитом
    failed = {}
    for chat_id, user in list(state["users"].items()):
        for s in user["searches"]:
            if s.get("paused"):
                continue
            src_key = s.get("source", "mercari")
            key = search_key(s)
            if s.get("sig") != key:
                # спосіб пошуку змінився (напр., бренд тепер шукається за номером) — тихо запам'ятовуємо
                # нові результати заново, щоб не прийшла купа старих лотів
                s["sig"], s["primed"], s["pending"] = key, False, []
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
            brand = effective(s)["title_brand"]
            if brand:  # бренд без номера на Mercari — лише лоти, де бренд є в назві
                items = [it for it in items if title_matches_brand(it["name"], brand)]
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
