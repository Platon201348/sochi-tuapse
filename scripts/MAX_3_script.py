# -*- coding: utf-8 -*-
"""MAX_3 — тревоги Туапсе из канала «Оповещение | Радар Кубани» в MAX.

Источник: веб-страница MAX-канала https://max.ru/kuban_radar —
основной канал проекта «Радар Кубани» (Telegram у них резервный,
сайт kuban-radar.ru рекомендует именно MAX). Канал освещает весь
Краснодарский край, включая Туапсе, и публикует и тревоги, и отбои.

Скрипт забирает последние посты веб-превью, отбирает посты про
Туапсе и рассылает их в канал MAX (секрет MAX_3) в шаблоне MAX_2,
чтобы MAX_1 продолжал обновлять панель city_statuses.json.

Особенности источника:
- веб-превью отдаёт только последние ~10 постов, листания вглубь нет.
  При всплеске >10 постов между запусками часть может пропасть —
  это фиксируется предупреждением в MAX_3_decisions.log;
- полный текст поста берётся с отдельной страницы поста;
- каждое новое сообщение записывается в MAX_3_decisions.log
  (SENT/SKIP + до 300 символов текста) — по нему можно донастроить
  классификатор, если канал изменит формулировки.

Отбои: «отбой тревоги/угрозы» -> «Туапсе. Отбой атаки БПЛА»,
«отбой опасности» -> «Туапсе. Отбой беспилотной опасности»;
краевой отбой «Краснодарский край ... по БПЛА» тоже закрывает
Туапсе — тревога Туапсе объявлялась этим же каналом.
"""
import os
import re
import json
import time

import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- Настройки ---
CHANNEL_URL = "https://max.ru/kuban_radar"
POST_URL = "https://max.ru/kuban_radar/{key}"

MAX_TOKEN = os.environ["MAX_3"]                 # секрет MAX_3 из GitHub Actions
MAX_API = "https://platform-api2.max.ru"
DEST_CHAT_ID = -76288947045824                  # chat_id канала-приёмника в MAX

STATE_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_state.json")
LOG_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_decisions.log")
SOURCE_TAG = "kuban_radar_max"

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
LIST_LIMIT = 10                                 # сколько постов отдаёт веб-превью
LOG_TAIL = 400                                  # сколько последних строк хранить в журнале
POST_SLEEP = 0.4                                # пауза между запросами страниц постов

# слова типа в тексте поста
# порядок важен: частные типы проверяем раньше общего БПЛА
KIND_RULES = [
    ("mvsh", ["мвш"]),
    ("mrsh", ["мрш"]),
    ("underwater", ["подводн", "необитаем"]),
    ("sea", ["морск", "безэкипажн", "бэк"]),
    ("rocket", ["ракетн", "ракета"]),
    ("aviation", ["авиационн", "реактивн"]),
    ("drone", ["бпла", "беспилотн", "дрон"]),
]

DANGER_MSG = {
    "drone": "Туапсе. Беспилотная опасность — на территории соседнего муниципалитета атака БПЛА.",
    "rocket": "Туапсе. Ракетная опасность — на территории соседнего муниципалитета ракетная атака.",
    "aviation": "Туапсе. Авиационная опасность — на территории соседнего муниципалитета налёт пилотируемой авиации.",
    "sea": "Туапсе. Морская опасность — на территории соседнего муниципалитета атака безэкипажных катеров.",
    "underwater": "Туапсе. Подводная опасность — на территории соседнего муниципалитета применение автономных необитаемых подводных аппаратов.",
    "mvsh": "Туапсе. Опасность МВШ — на территории соседнего муниципалитета перемещение малоразмерных воздушных шаров.",
    "mrsh": "Туапсе. Опасность МРШ — на территории соседнего муниципалитета перемещение малоразмерных разведывательных шаров.",
}
CANCEL_MSG = {
    "drone": "Туапсе. Отбой беспилотной опасности",
    "rocket": "Туапсе. Отбой ракетной опасности",
    "aviation": "Туапсе. Отбой авиационной опасности",
    "sea": "Туапсе. Отбой морской опасности",
    "underwater": "Туапсе. Отбой подводной опасности",
    "mvsh": "Туапсе. Отбой опасности МВШ",
    "mrsh": "Туапсе. Отбой опасности МРШ",
}
ALARM_CANCEL = {"drone": "Туапсе. Отбой атаки БПЛА"}
ALARM_MSG = {"drone": "Туапсе. Атака БПЛА"}
PVO_MSG = "Туапсе. Работа ПВО."

# краевые слова для отбоев без упоминания Туапсе
EDGE_WORDS = ["краснодарск", "адыгея", "края", "весь край"]


def normalize(text: str) -> str:
    t = text.replace("ё", "е").replace("Ё", "Е")
    # латинские буквы-двойники -> кириллица
    for lat, cyr in [("a", "а"), ("b", "б"), ("c", "с"), ("e", "е"),
                     ("h", "х"), ("k", "к"), ("m", "м"), ("o", "о"),
                     ("p", "р"), ("t", "т"), ("x", "х"), ("y", "у")]:
        t = t.replace(lat, cyr)
    return t.lower()


def fetch_page(url: str):
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.text


def fetch_list():
    """Последние посты веб-превью канала (новые сверху)."""
    soup = BeautifulSoup(fetch_page(CHANNEL_URL), "html.parser")
    posts = []
    for a in soup.select("li.channel-posts__item a.channel-post"):
        href = a.get("href") or ""
        m = re.search(r"/kuban_radar/([A-Za-z0-9_-]+)/?$", href)
        if not m:
            continue
        tm = a.select_one("time")
        dt = tm.get("datetime") if tm else None
        preview_el = a.select_one(".channel-post__content")
        preview = preview_el.get_text(" ", strip=True) if preview_el else ""
        posts.append({"key": m.group(1), "dt": dt, "preview": preview})
    # в HTML новые сверху; печатаем в хронологическом порядке
    posts.reverse()
    return posts


def fetch_post_text(key: str) -> str:
    soup = BeautifulSoup(fetch_page(POST_URL.format(key=key)), "html.parser")
    full = soup.select_one("div.description--full")
    if not full:
        # страница могла не отдать полный текст — вернём хотя бы заголовок
        return ""
    paras = [p.get_text(" ", strip=True) for p in full.select("p.paragraph")]
    return "\n".join(x for x in paras if x)


def classify(text: str):
    """Сообщение в шаблоне MAX_2 или None, если пост не для Туапсе."""
    t = normalize(text)

    tuapse = ("туапсе" in t) or ("туапсинск" in t)
    otboy = ("отбой" in t) or ("отмен" in t)
    alarm = "тревога" in t
    pvo = "пво" in t

    kind = None
    for k, words in KIND_RULES:
        if any(w in t for w in words):
            kind = k
            break

    if tuapse:
        if otboy:
            if kind == "drone" and ("отбой тревоги" in t or "отбой угрозы" in t):
                return ALARM_CANCEL["drone"]
            if kind:
                return CANCEL_MSG[kind]
            return CANCEL_MSG["drone"]          # отбой без явного типа -> беспилотный
        if alarm and kind == "drone":
            return ALARM_MSG["drone"]
        if alarm and kind:
            return DANGER_MSG[kind]
        if kind:
            return DANGER_MSG[kind]
        if pvo:
            return PVO_MSG
        return None

    # посты без Туапсе: закрываем Туапсе только краевым отбоем
    if otboy and kind:
        if any(w in t for w in EDGE_WORDS):
            return CANCEL_MSG[kind]
    return None


def log_decision(key, dt, text, action):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if dt:
        stamp = f"{dt[:19].replace('T', ' ')}"
    line = f"[{stamp}] post {key} {action} | {text[:300].replace(chr(10), ' / ')}"
    lines = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    lines.append(line)
    lines = lines[-LOG_TAIL:]
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def send_to_max(text):
    resp = requests.post(
        f"{MAX_API}/messages",
        params={"chat_id": DEST_CHAT_ID},
        headers={"Authorization": MAX_TOKEN},
        json={"text": text},
        timeout=15,
        verify=False,          # у MAX сертификат Минцифры, раннер его не знает
    )
    resp.raise_for_status()


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
            if state.get("source") == SOURCE_TAG:
                return state
        except (ValueError, OSError):
            pass
    return {"source": SOURCE_TAG, "seen": []}


def save_state(state):
    state["seen"] = state["seen"][-100:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"source": SOURCE_TAG, "seen": state["seen"]}, f)


def main():
    state = load_state()
    # первый запуск — когда список виденных постов пуст
    first_run = len(state["seen"]) == 0

    posts = fetch_list()
    if not posts:
        print("Веб-превью не вернул постов")
        return

    known = set(state["seen"])
    new = [p for p in posts if p["key"] not in known]

    if not new:
        print(f"Новых постов нет (известных ключей: {len(known)})")
        return

    if first_run:
        # первый запуск: запоминаем текущие посты, ничего не рассылаем
        state["seen"] = [p["key"] for p in posts] + state["seen"]
        save_state(state)
        print(f"Первый запуск: запомнено {len(state['seen'])} постов, рассылки не было")
        return

    if len(new) >= LIST_LIMIT:
        print("Предупреждение: список постов заполнен — возможен пропуск постов между запусками")

    matched = 0
    for p in new:                       # от старых к новым
        try:
            text = fetch_post_text(p["key"]) or p["preview"]
        except Exception as e:
            print(f"Пост {p['key']}: не удалось получить текст ({e})")
            log_decision(p["key"], p["dt"], f"ОШИБКА ЗАГРУЗКИ ТЕКСТА: {e}", "SKIP")
            continue
        message = classify(text)
        if message:
            send_to_max(message)
            matched += 1
            print(f"Отправлено по посту {p['key']}: {message}")
            log_decision(p["key"], p["dt"], text, "SENT: " + message)
        else:
            log_decision(p["key"], p["dt"], text, "SKIP")

    state["seen"] = [p["key"] for p in posts] + state["seen"]
    save_state(state)
    print(f"Проверено постов: {len(new)}, совпадений: {matched}")


if __name__ == "__main__":
    main()
