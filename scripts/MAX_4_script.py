# -*- coding: utf-8 -*-
"""MAX_4 (разведчик) — срез постов Telegram-каналов в scripts/.

Никаких рассылок: только сбор среза для анализа.
Часть A: t.me/s/radar_tuapse -> scripts/MAX_4_sample.txt

Если канал недоступен или превью пустое — это записывается в файл
с диагнозом, а не остаётся невидимым в логах.
"""
import os
import re
import requests
from bs4 import BeautifulSoup
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
LIMIT = 60  # сколько последних постов сохранять в срезе

REPO_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")

# канал -> имя файла среза
TARGETS = {
    "radar_tuapse": "MAX_4_sample.txt",
}


def fetch_preview(channel):
    """Забирает страницу-превью канала. Возвращает (posts, error)."""
    url = f"https://t.me/s/{channel}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
    except Exception as e:
        return [], f"сетевая ошибка: {type(e).__name__}: {e}"

    if r.status_code != 200:
        return [], f"HTTP {r.status_code} на {url}"

    soup = BeautifulSoup(r.text, "html.parser")
    posts = []
    for block in soup.select("div.tgme_widget_message"):
        post = block.get("data-post")
        if not post:
            continue
        msg_id = post.split("/")[-1]
        node = block.select_one(".tgme_widget_message_text")
        text = node.get_text(" ", strip=True) if node else "(без текста)"
        time_node = block.select_one("time")
        dt = time_node.get("datetime", "") if time_node else ""
        posts.append({"id": msg_id, "time": dt, "text": text})
    return posts, None


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


def save_sample(channel, path_name, posts, error):
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    stamp = now.strftime("%d.%m.%Y %H:%M UTC")

    lines = [f"=== t.me/s/{channel} — срез от {stamp} ==="]
    if error:
        lines.append(f"ОШИБКА: {error}")
        lines.append(
            "Возможные причины: канал не существует/приватный, "
            "превью t.me/s отключено у канала или недоступно с раннера."
        )
    elif not posts:
        lines.append("Страница открылась (HTTP 200), но постов не найдено.")
        lines.append("Возможно, канал приватный: t.me/s вернул пустую заглушку.")
    else:
        posts.sort(key=lambda p: int(p["id"]))
        tail = posts[-LIMIT:] if len(posts) > LIMIT else posts
        lines.append(f"Постов на странице: {len(posts)}, сохранено последних: {len(tail)}")
        lines.append("")
        for p in tail:
            lines.append(f"--- post {p['id']} | {p['time']}")
            lines.append(clean(p["text"]))
            lines.append("")

    path = os.path.join(SCRIPTS_DIR, path_name)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[OK] {channel}: {'ОШИБКА ' + error if error else f'{len(posts)} постов'} -> {path_name}")


def main():
    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    for channel, path_name in TARGETS.items():
        posts, error = fetch_preview(channel)
        save_sample(channel, path_name, posts, error)


if __name__ == "__main__":
    main()
