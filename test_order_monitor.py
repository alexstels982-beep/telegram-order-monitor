import json

import order_monitor as om

RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
<item>
  <title><![CDATA[Telegram-бот для записи (Бюджет: 15 000  &#8381;, для всех)]]></title>
  <link>https://www.fl.ru/projects/555/telegram-bot.html</link>
  <description><![CDATA[Нужен <b>бот</b> на Python]]></description>
  <category><![CDATA[Программирование / Боты]]></category>
</item>
<item>
  <title><![CDATA[Парсер сайта ]]></title>
  <link>https://www.fl.ru/projects/556/parser.html</link>
  <description><![CDATA[Собрать данные]]></description>
</item>
</channel></rss>"""

LISTING = (
    '<div id="project-item555"><a>Telegram-бот</a> Откликнуться Заказ 2 часа назад <span>7 ответов</span></div>'
    '<div id="project-item556"><a>Парсер</a> Откликнуться</div>'
)

KWORK_RAW = {
    "id": 101, "name": "Бот", "description": "Python", "priceLimit": "3000.00",
    "possiblePriceLimit": 9000, "kwork_count": 4, "category_id": "41",
    "user": {"username": "client", "data": {"wants_count": "12", "wants_hired_percent": "50"}},
}


def test_parse_fl_rss_budget_and_title():
    p1, p2 = om.parse_fl_rss(RSS)
    assert (p1.id, p1.title, p1.price) == (555, "Telegram-бот для записи", 15000)
    assert p1.description == "Нужен бот на Python"
    assert p1.key == "fl:555"
    assert p2.price == 0 and p2.title == "Парсер сайта"


def test_parse_fl_offers():
    assert om.parse_fl_offers(LISTING) == {555: 7, 556: 0}


def test_kwork_parse():
    page = '<script>x={"wants":' + json.dumps([KWORK_RAW]) + "}</script>"
    p = om.parse_kwork(om.extract_kwork_wants(page)[0])
    assert (p.key, p.price_max, p.offers, p.buyer_hired) == ("kwork:101", 9000, 4, 50)


def test_filters():
    p1, p2 = om.parse_fl_rss(RSS)
    p1.offers = 7
    assert om.matches(p1, {"keywords_include": ["бот"], "min_budget": 1000, "max_offers": 10})
    assert not om.matches(p1, {"max_offers": 5})
    assert not om.matches(p1, {"min_budget": 20000})
    assert not om.matches(p1, {"keywords_exclude": ["python"]})
    assert om.matches(p2, {"min_budget": 1000})                       # без бюджета — пропускаем
    assert not om.matches(p2, {"min_budget": 1000, "allow_no_budget": False})
    assert om.matches(p2, {"max_offers": 0})                          # откликов не знаем — не фильтруем


def test_message_escapes_html():
    p = om.Project(source="fl", id=1, title="<script>", description="a & b", url="https://x")
    msg = om.format_message(p)
    assert "&lt;script&gt;" in msg and "a &amp; b" in msg and "по договорённости" in msg


def test_seen_store(tmp_path):
    path = tmp_path / "seen.json"
    s = om.SeenStore(path)
    s.add("fl:1")
    s.save()
    assert "fl:1" in om.SeenStore(path)
