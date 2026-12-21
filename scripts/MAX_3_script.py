# -*- coding: utf-8 -*-
"""MAX_3 — пересылка тревог о Туапсе из канала radar_tuapse в MAX.

Читает веб-превью канала (t.me/s/radar_tuapse), отбирает посты
про Туапсе (формат канала: «🔴 Туапсе: угроза атаки БПЛА», «🟢 отбой ...»,
«🚀 Туапсе: ракетная опасность», «📍 Рядом · город: ...», «☀️ Сводка за сутки»)
и рассылает их в канал MAX (секрет MAX_3) в шаблоне MAX_2,
чтобы MAX_1 продолжал парсить канал и обновлять панель.

Соседние города («Рядом · Сочи/Геленджик») и суточные сводки пропускаются:
Сочи уже покрывается MAX_2 (sochi_txt), сводки не события.
"""
import os
import re
import json
import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- Настройки ---
CHANNEL = "radar_tuapse"
SOURCE_URL = f"https://t.me/s/{CHANNEL}"

MAX_TOKEN = os.environ["MAX_3"]                 # секрет MAX_3 из GitHub Actions
MAX_API = "https://platform-api2.max.ru"
DEST_CHAT_ID = -76288947045824                  # chat_id канала-приёмника в MAX

STATE_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_state.json")
SOURCE_TAG = "radar_tuapse"                     # метка источника в state
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

# города канала; пересылаем только Туапсе
CITIES = {"туапсе": "Туапсе", "сочи": "Сочи", "геленджик": "Геленджик"}
SEND_CITIES = {"Туапсе"}

# хвосты поста, которые не участвуют в разборе
TAIL_MARKERS = ["📡", "⚠️", "🕒", "✅", "⏱"]

# эмодзи в начале поста не важны — снимаем любую графику до первого слова
EMOJI_RE = re.compile(r"^[\W\d_]+", re.U)
HEAD_RE = re.compile(r"^(?:рядом\s*·\s*)?([^:]+):")

# слова типа в теле поста
TYPES = [
    ("бпла", "беспилотн", "drone"),
    ("ракетн", "ракета", "rocket"),
    ("авиационн", None, "aviation"),
    ("морск", "безэкипажн", "sea"),
    ("подводн", "необитаем", "underwater"),
    ("мвш", None, "mvsh"),
    ("мрш", None, "mrsh"),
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


def normalize(text: str) -> str:
    t = text.replace("ё", "е").replace("Ё", "Е")
    # латинские буквы-двойники -> кириллица
    for lat, cyr in [("a", "а"), ("e", "е"), ("o", "о"), ("c", "с"),
                     ("x", "х"), ("y", "у"), ("p", "р"), ("k", "к"),
                     ("m", "м"), ("t", "т"), ("h", "н")]:
        t = t.replace(lat, cyr)
    return t.lower()


def clean(text: str) -> str:
    """Нормализация и срез хвостов (метаданные, ссылки, подтверждения)."""
    t = normalize(text)
    idx = len(t)
    for marker in TAIL_MARKERS:
        i = t.find(marker)
        if i != -1:
            idx = min(idx, i)
    return t[:idx]


def classify(text: str):
    """Сообщение в шаблоне MAX_2 или None, если пост не о Туапсе."""
    t = clean(text)
    stripped = EMOJI_RE.sub("", t)
    m = HEAD_RE.match(stripped)
    if not m:
        return None
    city_raw = re.sub(r"\s+", " ", m.group(1)).strip()
    if city_raw not in CITIES:
        return None
    city = CITIES[city_raw]
    if city not in SEND_CITIES:
        return None

    body = stripped[m.end():]
    cancel = "отбой" in body or "отмен" in body
    alarm = ("угроза атаки" in body) or ("тревога" in body)

    kind = None
    for w1, w2, k in TYPES:
        if w1 in body or (w2 and w2 in body):
            kind = k
            break
    if kind is None:
        return None

    if cancel:
        if kind == "drone" and "отбой атаки" in body:
            return "Туапсе. Отбой атаки БПЛА"
        return CANCEL_MSG[kind]

    if kind == "drone":
        if alarm:
            return "Туапсе. Атака БПЛА"
        return DANGER_MSG[kind]

    return DANGER_MSG[kind]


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
    """Возвращает last_id или 0 (первый запуск). State содержит метку
    источника: если файл остался от другого канала — считаем запуск первым."""
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
            if state.get("source") == SOURCE_TAG:
                return state.get("last_id", 0)
        except (ValueError, OSError):
            pass
    return 0


def save_state(last_id):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"source": SOURCE_TAG, "last_id": last_id}, f)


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
