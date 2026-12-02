"""Мониторинг новых заказов на фриланс-биржах с уведомлениями в Telegram.

Источники:
  * FL.ru — официальная RSS-лента заказов + число откликов со страницы списка;
  * Kwork — публичная лента проектов (по умолчанию выключен).

Скрипт отбирает заказы по фильтрам (ключевые слова, бюджет, число откликов)
и присылает новые в Telegram. Отправленные заказы запоминаются в файле,
чтобы не было повторов после перезапуска.

Запуск:
    python order_monitor.py            # бесконечный цикл
    python order_monitor.py --once     # одна проверка (для планировщика)
    python order_monitor.py --dry-run  # без Telegram, вывод в консоль
"""
from __future__ import annotations

import argparse
import html
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9",
}
ROOT = Path(__file__).resolve().parent
log = logging.getLogger("order_monitor")


# ---------------------------------------------------------------- модель

@dataclass
class Project:
    source: str           # "fl" | "kwork"
    id: int
    title: str
    description: str
    url: str
    price: float = 0          # бюджет; 0 — по договорённости
    price_max: float = 0      # допустимый бюджет (если биржа его даёт)
    offers: int | None = None  # число откликов, если известно
    category: str = ""
    buyer: str = ""
    buyer_projects: int = 0
    buyer_hired: int | None = None

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"


def _to_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


# ---------------------------------------------------------------- FL.ru

FL_RSS = "https://www.fl.ru/rss/all.xml"
BUDGET_RE = re.compile(r"\s*\(Бюджет:\s*([\d\s ]+)[^)]*\)\s*$")


def parse_fl_rss(xml_text: str) -> list[Project]:
    root = ET.fromstring(xml_text)
    projects = []
    for item in root.iter("item"):
        title = html.unescape(item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        m_id = re.search(r"/projects/(\d+)/", link)
        if not m_id:
            continue
        price = 0.0
        m_budget = BUDGET_RE.search(title)
        if m_budget:
            price = float(re.sub(r"\D", "", m_budget.group(1)) or 0)
            title = title[: m_budget.start()].strip()
        title = re.sub(r"\s*\(для всех\)\s*$", "", title).strip()
        projects.append(Project(
            source="fl",
            id=int(m_id.group(1)),
            title=title,
            description=_clean(item.findtext("description")),
            url=link,
            price=price,
            price_max=price,
            category=(item.findtext("category") or "").strip(),
        ))
    return projects


def parse_fl_offers(listing_html: str) -> dict[int, int]:
    """Число откликов по id заказа со страницы списка FL.ru («14 ответов»)."""
    counts: dict[int, int] = {}
    for block in re.split(r'id="project-item(?=\d)', listing_html)[1:]:
        pid = int(re.match(r"\d+", block).group())
        text = _clean(block[:12000])
        m = re.search(r"(\d+)\s+ответ", text)
        counts[pid] = int(m.group(1)) if m else 0
    return counts


def fetch_fl(session: requests.Session, cfg: dict) -> list[Project]:
    projects: list[Project] = []
    for cat in cfg.get("rss_categories") or [None]:
        params = {"category": cat} if cat else {}
        resp = session.get(FL_RSS, params=params, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        projects.extend(parse_fl_rss(resp.text))
    offers: dict[int, int] = {}
    for url in cfg.get("listing_urls", []):
        try:
            resp = session.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            offers.update(parse_fl_offers(resp.text))
        except requests.RequestException as e:
            log.warning("FL.ru: не удалось получить число откликов (%s): %s", url, e)
    for p in projects:
        p.offers = offers.get(p.id)
    return projects


# ---------------------------------------------------------------- Kwork

KWORK_URL = "https://kwork.ru/projects"


def extract_kwork_wants(page_html: str) -> list[dict]:
    marker = '"wants":['
    start = page_html.find(marker)
    if start == -1:
        raise ValueError("Kwork: на странице не найден список заказов")
    wants, _ = json.JSONDecoder().raw_decode(page_html, start + len(marker) - 1)
    return wants


def parse_kwork(raw: dict) -> Project:
    user = raw.get("user") or {}
    data = user.get("data") or {}
    hired = data.get("wants_hired_percent")
    pid = _to_int(raw.get("id"))
    return Project(
        source="kwork",
        id=pid,
        title=(raw.get("name") or "").strip(),
        description=(raw.get("description") or "").strip(),
        url=f"https://kwork.ru/projects/{pid}",
        price=float(raw.get("priceLimit") or 0),
        price_max=float(raw.get("possiblePriceLimit") or raw.get("priceLimit") or 0),
        offers=_to_int(raw.get("kwork_count")),
        category=str(raw.get("category_id") or ""),
        buyer=user.get("username") or "",
        buyer_projects=_to_int(data.get("wants_count")),
        buyer_hired=_to_int(hired) if hired is not None else None,
    )


def fetch_kwork(session: requests.Session, cfg: dict) -> list[Project]:
    projects: list[Project] = []
    for cat in cfg.get("categories") or [None]:
        for page in range(1, cfg.get("pages", 2) + 1):
            params = {"page": page, **({"c": cat} if cat else {})}
            resp = session.get(KWORK_URL, params=params, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            wants = extract_kwork_wants(resp.text)
            if not wants:
                break
            projects.extend(parse_kwork(w) for w in wants)
    return projects


SOURCES = {"fl": fetch_fl, "kwork": fetch_kwork}
SOURCE_NAMES = {"fl": "FL.ru", "kwork": "Kwork"}


# ---------------------------------------------------------------- фильтры

def matches(p: Project, f: dict) -> bool:
    text = f"{p.title}\n{p.description}\n{p.category}".lower()
    include = [k.lower() for k in f.get("keywords_include", [])]
    exclude = [k.lower() for k in f.get("keywords_exclude", [])]
    if include and not any(k in text for k in include):
        return False
    if any(k in text for k in exclude):
        return False
    budget = max(p.price, p.price_max)
    if budget == 0:
        if not f.get("allow_no_budget", True):
            return False
    elif budget < f.get("min_budget", 0):
        return False
    max_offers = f.get("max_offers")
    if max_offers is not None and p.offers is not None and p.offers > max_offers:
        return False
    return True


# ---------------------------------------------------------------- хранилище

class SeenStore:
    """Запоминает ключи уже отправленных заказов ("fl:123")."""

    def __init__(self, path: Path, limit: int = 5000):
        self.path = path
        self.limit = limit
        self.keys: list[str] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        self._set = set(self.keys)

    def __contains__(self, key: str) -> bool:
        return key in self._set

    def add(self, key: str) -> None:
        if key not in self._set:
            self.keys.append(key)
            self._set.add(key)

    def save(self) -> None:
        self.keys = self.keys[-self.limit:]
        self._set = set(self.keys)
        self.path.write_text(json.dumps(self.keys), encoding="utf-8")


# ---------------------------------------------------------------- Telegram

def _rub(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def format_message(p: Project) -> str:
    desc = p.description
    if len(desc) > 400:
        desc = desc[:400].rstrip() + "…"
    if p.price:
        budget = f"{_rub(p.price)} ₽"
        if p.price_max > p.price:
            budget += f" (допустимо до {_rub(p.price_max)} ₽)"
    else:
        budget = "по договорённости"
    lines = [f"<b>{html.escape(p.title)}</b>", f"🏷 {SOURCE_NAMES.get(p.source, p.source)}"
             + (f" · {html.escape(p.category)}" if p.category and not p.category.isdigit() else ""),
             f"💰 {budget}"]
    if p.offers is not None:
        mark = "🟢" if p.offers <= 10 else "🟡" if p.offers <= 30 else "🔴"
        lines.append(f"{mark} Откликов: {p.offers}")
    if p.buyer:
        buyer = html.escape(p.buyer)
        if p.buyer_projects:
            buyer += f" · проектов {p.buyer_projects}"
            if p.buyer_hired is not None:
                buyer += f" · нанимает {p.buyer_hired}%"
        lines.append(f"👤 {buyer}")
    lines += ["", html.escape(desc), "", f'<a href="{html.escape(p.url)}">Открыть заказ</a>']
    return "\n".join(lines)


def send_telegram(session: requests.Session, token: str, chat_id: str, text: str) -> None:
    resp = session.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=30,
    )
    if resp.status_code == 429:  # слишком часто — ждём, сколько просит Telegram
        time.sleep(resp.json().get("parameters", {}).get("retry_after", 5))
        return send_telegram(session, token, chat_id, text)
    resp.raise_for_status()


# ---------------------------------------------------------------- основной цикл

def load_config(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"Не найден {path.name}. Скопируйте config.example.json в config.json и заполните.")
    return json.loads(path.read_text(encoding="utf-8"))


def collect(cfg: dict, session: requests.Session) -> list[Project]:
    found: dict[str, Project] = {}
    for name, src_cfg in (cfg.get("sources") or {}).items():
        if not src_cfg.get("enabled", True) or name not in SOURCES:
            continue
        try:
            for p in SOURCES[name](session, src_cfg):
                found[p.key] = p
        except (requests.RequestException, ValueError, ET.ParseError) as e:
            log.warning("Ошибка источника %s: %s", name, e)
    return list(found.values())


def check_once(cfg: dict, store: SeenStore, session: requests.Session, dry_run: bool) -> int:
    projects = collect(cfg, session)
    filters = cfg.get("filters", {})
    first_run = not store.keys and not dry_run
    sent = 0
    for p in projects:
        if p.key in store or not matches(p, filters):
            continue
        if first_run and cfg.get("skip_existing_on_first_run", True):
            store.add(p.key)  # при первом запуске не заваливаем старыми заказами
            continue
        sent += 1
        if dry_run:  # пробный прогон ничего не запоминает
            print(re.sub(r"</?b>", "", format_message(p)), "\n" + "-" * 40)
            continue
        send_telegram(session, cfg["telegram_token"], str(cfg["telegram_chat_id"]), format_message(p))
        store.add(p.key)
        time.sleep(1)
    if not dry_run:
        store.save()
    log.info("Проверено заказов: %d, новых подходящих: %d", len(projects), sent)
    return sent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    parser.add_argument("--once", action="store_true", help="одна проверка и выход")
    parser.add_argument("--dry-run", action="store_true", help="не отправлять в Telegram, печатать в консоль")
    parser.add_argument("--log-file", help="писать лог в файл (для запуска без консоли)")
    args = parser.parse_args()

    log_kwargs = {"filename": args.log_file, "encoding": "utf-8"} if args.log_file else {}
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", **log_kwargs)
    cfg = load_config(Path(args.config))
    store = SeenStore(ROOT / cfg.get("seen_file", "seen_orders.json"))
    session = requests.Session()

    while True:
        try:
            check_once(cfg, store, session, args.dry_run)
        except Exception:
            log.exception("Сбой проверки")
            if args.once:
                raise
        if args.once or args.dry_run:
            break
        time.sleep(max(60, int(cfg.get("interval_seconds", 300))))


if __name__ == "__main__":
    main()
