# Lolita Alert Bot 🎀

*[Українська версія нижче ↓](#українська)*

A Telegram bot that watches **Mercari Japan** for new listings and messages you right away with a photo, the price, a link and a translate button. Several people can use one bot: each has their own searches, language (English or Ukrainian) and name. It checks for new listings about once a minute and answers commands instantly.

## Features

1. `/start` → choose a language (🇺🇦 / 🇬🇧) → "What's your name?"
2. A welcome message, the list of available services (Mercari Japan for now) and straight away the first search: pick a brand with a button or type a query, then pick a maximum price.
3. A menu that's always at the bottom: **➕ Add search**, **📋 My searches** (pause / delete), **⚙️ Settings** (language, name, currency), **❓ Help**, **💬 Feedback or question**.
4. Optional currency: in **⚙️ Settings → 💱 Currency** prices can also be shown in hryvnias or dollars, e.g. `25 000¥ (≈ 6 750 грн)`. It uses the NBU exchange rate (updated every 6 hours) and is only approximate: shipping and fees are not included.
5. **💬 Feedback or question**: the user writes a message (photos and screenshots work too), and the bot forwards it to the admin. The admin answers with **Reply** on that message in their own chat with the bot, and the bot sends the answer to the user on its own behalf.
6. If more than 10 new listings appear for one search at once, the bot sends the 10 newest and then a message with two buttons: **Show 10 more** and **Open the search on Mercari**.
7. Optional invite code: only people with the code (or a link like `https://t.me/YOUR_BOT?start=CODE`) can use the bot.
8. Brand buttons search by Mercari's own brand filter (the brand the seller picked in the listing), so unrelated items that only mention the brand don't come through. Brands that Mercari doesn't list are matched by the brand name in the listing title.
9. Search by link: set up a search with filters on jp.mercari.com (brand, category, size, price…) and send the page address to the bot — it will watch exactly that search.

Quick command: `/add イノセントワールド max:30000 -靴 -バッグ`
(`max:` — not more than, `min:` — not less than, `-word` — skip listings with this word in the title or description).

## Settings (`.env`)

Copy `.env.example` to `.env` and fill it in:

| Variable | Required | What it is |
|---|---|---|
| `TELEGRAM_TOKEN` | yes | Bot token from @BotFather |
| `STATE_KEY` | recommended | Any long phrase without spaces. Users' data is encrypted with it. **Don't change it later**, or the bot will forget all users. |
| `ADMIN_ID` | recommended | Your Telegram ID (ask @userinfobot). Feedback and "Mercari is down" alerts go here. Press `/start` in the bot once yourself. |
| `INVITE_CODE` | no | If set, only people with this code can join. Latin letters, digits, `_` and `-` only. |
| `MAX_USERS` | no | Max number of users, default 30 |
| `MAX_SEARCHES` | no | Max searches per user, default 20 |

## Limits
- Each search is one request to Mercari per check, with a 2-second pause between requests so the bot doesn't get blocked. Up to ~25 different searches in total fit into one minute; with more, checks just happen less often.
- Identical searches from different people are checked with a single request.
- If Mercari returns errors 3 checks in a row, the bot messages the admin, and again once it's working.

---

## Українська

Telegram-бот, який стежить за новими лотами на **Mercari Japan** і одразу пише з фото, ціною, посиланням і кнопкою перекладу. Одним ботом можуть користуватися кілька людей: у кожного свої пошуки, мова (українська або англійська) та ім'я. Бот перевіряє нові лоти приблизно раз на хвилину і відповідає на команди одразу.

### Можливості

1. `/start` → вибір мови (🇺🇦 / 🇬🇧) → «Як тебе звати?»
2. Привітання, список доступних сервісів (поки що Mercari Japan) і одразу перший пошук: обрати бренд кнопкою або написати свій запит, потім обрати максимальну ціну.
3. Меню, яке завжди внизу: **➕ Додати пошук**, **📋 Мої пошуки** (пауза / видалення), **⚙️ Налаштування** (мова, ім'я, валюта), **❓ Допомога**, **💬 Відгук або питання**.
4. Валюта за бажанням: у **⚙️ Налаштування → 💱 Валюта** ціну можна показувати ще й у гривнях або доларах, наприклад `25 000¥ (≈ 6 750 грн)`. Курс НБУ (оновлюється раз на 6 годин), ціна приблизна: без доставки й комісій.
5. **💬 Відгук або питання**: користувач пише повідомлення (можна з фото чи скріншотом), і бот пересилає його адміну. Адмін відповідає через **Reply** на це повідомлення у своєму чаті з ботом, і бот надсилає відповідь користувачу від свого імені.
6. Якщо за одним пошуком за раз з'явилося понад 10 нових лотів, бот надсилає 10 найновіших, а потім повідомлення з двома кнопками: **Показати ще 10** і **Відкрити пошук на Mercari**.
7. Код запрошення за бажанням: ботом можуть користуватися лише ті, хто має код (або посилання виду `https://t.me/ТВІЙ_БОТ?start=КОД`).
8. Кнопки брендів шукають за фільтром бренду Mercari (бренд, який продавець обрав у картці товару), тож речі, де бренд лише згадано, не приходять. Бренди, яких немає у списку Mercari, шукаються за назвою бренду в заголовку лота.
9. Пошук за посиланням: налаштуй пошук фільтрами на jp.mercari.com (бренд, категорія, розмір, ціна…) і надішли боту адресу сторінки — він стежитиме саме за таким пошуком.

Швидка команда: `/add イノセントワールド max:30000 -靴 -バッグ`
(`max:` — не дорожче, `min:` — не дешевше, `-слово` — пропускати лоти з цим словом у назві чи описі).

### Налаштування (`.env`)

Скопіюй `.env.example` у `.env` і заповни:

| Змінна | Обов'язкова | Що це |
|---|---|---|
| `TELEGRAM_TOKEN` | так | Токен бота від @BotFather |
| `STATE_KEY` | бажано | Будь-яка довга фраза без пробілів. Нею шифруються дані користувачів. **Потім не змінюй**, інакше бот забуде всіх користувачів. |
| `ADMIN_ID` | бажано | Твій Telegram ID (дізнатися в @userinfobot). Сюди приходять відгуки й повідомлення, що Mercari не працює. Сама хоч раз натисни `/start` у боті. |
| `INVITE_CODE` | ні | Якщо задано, приєднатися можна лише з цим кодом. Тільки латинські літери, цифри, `_` і `-`. |
| `MAX_USERS` | ні | Максимум користувачів, за замовчуванням 30 |
| `MAX_SEARCHES` | ні | Максимум пошуків на людину, за замовчуванням 20 |

### Запуск

Потрібен Python 3.10+.

```bash
python -m venv venv
venv/bin/pip install -r requirements.txt        # Windows: venv\Scripts\pip install -r requirements.txt
venv/bin/python bot.py loop 60                  # перевірка кожні 60 секунд, працює, доки не зупиниш
```

### Обмеження
- Кожен пошук — це один запит до Mercari за перевірку, між запитами пауза 2 секунди, щоб бота не заблокували. До ~25 різних пошуків загалом вкладаються в хвилину; якщо більше — перевірки просто йдуть рідше.
- Однакові пошуки різних людей перевіряються одним запитом.
- Якщо Mercari 3 перевірки поспіль відповідає помилкою, бот пише адміну, а коли все відновиться — ще раз.

---

Brand list (`mercari_brands.json`) is taken from [mercapi](https://github.com/take-kun/mercapi) (MIT).
