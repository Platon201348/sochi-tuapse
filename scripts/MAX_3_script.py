# -*- coding: utf-8 -*-
"""MAX_3 — пересылка тревог о Туапсе из канала kuban_radar в MAX.

Читает веб-превью канала (t.me/s/tuapse_radar), отбирает посты,
касающиеся Туапсе, и рассылает их в канал MAX (секрет MAX_3)
в том же шаблоне сообщений, что и MAX_2_script.py.
"""
import os
import re
import json
import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- Настройки ---
CHANNEL = "tuapse_radar"
SOURCE_URL = f"https://t.me/s/{CHANNEL}"

MAX_TOKEN = os.environ["MAX_3"]                 # секрет MAX_3 из GitHub Actions
MAX_API = "https://platform-api2.max.ru"
DEST_CHAT_ID = -76288947045824                  # chat_id канала-приёмника в MAX

STATE_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_state.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

# хвосты (реклама, ссылки, подписи), которые отрезаем перед анализом
TAIL_MARKERS = [
    "👉", "👋", "подписывайтесь", "наш канал",
    "оповещения по краснодарскому краю", "радар кубани",
    "техконтроль", "карта опасностей", "cloudtips", "т-банк",
]


def clean(text: str) -> str:
    """Нижний регистр, срез рекламных хвостов, схлопывание пробелов."""
    t = text.lower()
    for marker in TAIL_MARKERS:
        idx = t.find(marker)
        if idx != -1:
            t = t[:idx]
    return re.sub(r"\s+", " ", t).strip()


def classify(text: str):
    """Возвращает сообщение в шаблоне MAX_2 или None, если пост не о Туапсе."""
    t = clean(text)

    if "туапсе" not in t and "туапсинск" not in t:
        return None
    if "учебные стрельбы" in t or "учения" in t:
        return None  # учебные мероприятия не пересылаем

    cancel = ("отбой" in t) or ("отмена" in t)
    alarm = "тревога" in t

    if "ракетн" in t:
        if cancel:
            return "Туапсе. Отбой ракетной опасности"
        return "Туапсе. Ракетная опасность — на территории соседнего муниципалитета ракетная атака."

    if "авиационн" in t:
        if cancel:
            return "Туапсе. Отбой авиационной опасности"
        return "Туапсе. Авиационная опасность — на территории соседнего муниципалитета налёт пилотируемой авиации."

    if "мвш" in t:
        if cancel:
            return "Туапсе. Отбой опасности МВШ"
        return "Туапсе. Опасность МВШ — на территории соседнего муниципалитета перемещение малоразмерных воздушных шаров."

    if "мрш" in t:
        if cancel:
            return "Туапсе. Отбой опасности МРШ"
        return "Туапсе. Опасность МРШ — на территории соседнего муниципалитета перемещение малоразмерных разведывательных шаров."

    if ("бпла" in t) or ("беспилотн" in t):
        if cancel:
            return "Туапсе. Отбой беспилотной опасности"
        if alarm:
            return "Туапсе. Атака БПЛА"
        return "Туапсе. Беспилотная опасность — на территории соседнего муниципалитета атака БПЛА."

    return None


def fetch_messages(need_since=None):
    """Забирает посты с веб-превью канала, при need_since листает вглубь."""
    messages = {}
    before = None
    while True:
        params = {"before": before} if before else {}
        r = requests.get(SOURCE_URL, params=params, headers=HEADERS, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        batch = []
        for block in soup.select("div.tgme_widget_message"):
            post = block.get("data-post")
            if not post:
                continue
            msg_id = int(post.split("/")[-1])
            node = block.select_one(".tgme_widget_message_text")
            text = node.get_text(" ", strip=True) if node else ""
            batch.append({"id": msg_id, "text": text})

        if not batch:
            break
        for m in batch:
            messages[m["id"]] = m

        if need_since is None:
            break  # нужен только свежий пост (первый запуск)
        oldest = min(m["id"] for m in batch)
        if oldest <= need_since or before == oldest:
            break  # дошли до обработанного или Telegram отдаёт то же самое
        before = oldest

    return sorted(messages.values(), key=lambda m: m["id"])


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
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f).get("last_id", 0)
    return 0


def save_state(last_id):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"last_id": last_id}, f)


def main():
    last_id = load_state()
    msgs = fetch_messages(need_since=last_id if last_id else None)

    if not msgs:
        print(f"Новых постов нет (last_id = {last_id})")
        return

    if last_id == 0:
        # первый запуск: запоминаем свежий пост, ничего не рассылаем
        newest = max(m["id"] for m in msgs)
        save_state(newest)
        print(f"Первый запуск, last_id = {newest}")
        return

    new = [m for m in msgs if m["id"] > last_id]
    if not new:
        print(f"Новых постов нет (last_id = {last_id})")
        return

    matched = 0
    for m in new:
        message = classify(m["text"])
        if message:
            send_to_max(message)
            matched += 1
            print(f"Отправлено по посту {m['id']}: {message}")

    save_state(new[-1]["id"])
    print(f"Проверено постов: {len(new)}, совпадений: {matched}, last_id = {new[-1]['id']}")


if __name__ == "__main__":
    main()
