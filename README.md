# Order Monitor — новые заказы с фриланс-бирж в Telegram

![Обложка](cover.png)

Бот следит за биржами и присылает в Telegram только подходящие заказы, пока на них мало откликов.

**Источники:**
- **FL.ru:** официальная RSS-лента заказов, плюс число откликов со страницы списка;
- **Kwork:** публичная лента проектов (в конфиге можно включить или выключить).

## Что умеет
- Проверяет биржи каждые N минут (по умолчанию 5).
- Фильтрует по ключевым словам (нужные и стоп-слова), минимальному бюджету и максимальному числу откликов. Заказы «по договорённости» можно пропускать или отсекать.
- Показывает в уведомлении биржу и рубрику, бюджет, число откликов (🟢 мало / 🟡 средне / 🔴 много); для Kwork также статистику заказчика.
- Не присылает повторы, даже после перезапуска.
- При первом запуске не засыпает старыми заказами.

Пример уведомления:
```
Telegram Mini App (личный кабинет + подписки)
🏷 FL.ru · Программирование / Разработка Чат-ботов
💰 2 000 ₽
🟡 Откликов: 22
...
Открыть заказ
```

## Установка
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
Copy-Item config.example.json config.json
```
В `config.json` укажите:
- `telegram_token`: токен бота от @BotFather;
- `telegram_chat_id`: ваш chat id (можно узнать у @userinfobot);
- `sources`: какие биржи включены и какие рубрики смотреть (FL.ru: `rss_categories`, 5 — «Программирование»);
- `filters`: ключевые слова, бюджет, лимит откликов.

## Запуск
```powershell
.\.venv\Scripts\python order_monitor.py --dry-run   # проверка: вывод в консоль, без Telegram
.\.venv\Scripts\python order_monitor.py             # постоянная работа
.\.venv\Scripts\python order_monitor.py --once      # одна проверка (для Планировщика заданий или cron)
```

### Автозапуск в Windows (Планировщик заданий)
Задача «Order Monitor» запускает `pythonw order_monitor.py --once --log-file monitor.log` каждые 5 минут и при входе в систему, без окна консоли.
```powershell
Get-ScheduledTaskInfo -TaskName "Order Monitor"                  # когда был последний запуск
Get-Content monitor.log -Tail 20 -Encoding UTF8                   # лог
Disable-ScheduledTask -TaskName "Order Monitor"                   # приостановить
Unregister-ScheduledTask -TaskName "Order Monitor" -Confirm:$false  # удалить
```

## Как устроено
- **FL.ru:** RSS разбирается стандартным `xml.etree`. Бюджет берётся из заголовка («Бюджет: 15 000 ₽»), число откликов со страницы списка по id заказа.
- **Kwork:** список проектов встроен в страницу как JSON, массив `"wants"` разбирается через `json.JSONDecoder.raw_decode`.
- Каждый источник — отдельная функция `fetch_*`, новые биржи добавляются в словарь `SOURCES`.
- Telegram подключён через Bot API на `requests`, лимит частоты (HTTP 429) обрабатывается.

Стек: Python 3.10+, requests, pytest.

## Тесты
```powershell
.\.venv\Scripts\pip install pytest
.\.venv\Scripts\python -m pytest
```
