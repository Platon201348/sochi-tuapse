# -*- coding: utf-8 -*-
"""Одноразовый сборщик постов канала tuapse_radar для анализа MAX_3.

Забирает последние ~400 постов с веб-превью канала и сохраняет
их в scripts/MAX_3_sample.txt. После анализа файл заменится
на настоящий скрипт MAX_3.
"""
import os
import requests
from bs4 import BeautifulSoup

CHANNEL = "tuapse_radar"
SOURCE_URL = f"https://t.me/s/{CHANNEL}"
OUT_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_sample.txt")
MAX_PAGES = 25

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}


def fetch_posts():
    messages = {}
    before = None
    for _ in range(MAX_PAGES):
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
        before = min(m["id"] for m in batch)

    return sorted(messages.values(), key=lambda m: m["id"])


def main():
    posts = fetch_posts()
    print(f"Собрано постов: {len(posts)}")
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        for m in posts:
            f.write(f"=== пост {m['id']} ===\n{m['text']}\n\n")
    for m in posts[-3:]:
        print(f"--- {m['id']}: {m['text'][:80]}")


if __name__ == "__main__":
    main()
