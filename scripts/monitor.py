import json
import os
import urllib3
import requests

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

MAX_TOKEN = os.environ["MAX_TOKEN"]
API = "https://platform-api2.max.ru"
HEADERS = {"Authorization": MAX_TOKEN}
VERIFY = False

# ЗАПОЛНИ ПОД СЕБЯ:
SOURCE_CHAT_ID = -76288947045824   # id канала-источника с оповещениями

STATE_FILE = "city_statuses.json"
SEQ_FILE = "max_last_seq.txt"

# слово в посте -> имя блока в city_statuses.json
CITIES = {
    "сочи":               "Сочи",
    "туапсе":             "Туапсе",
    "краснодарский край": "Краснодарский край",
    "краснодар":          "Краснодарский край",
}

# Порядок важен: "опасности" проверяем раньше "атак",
# иначе "беспилотная опасность ... атака БПЛА" сработает как атака.
FLAGS = [
    ("rocket-danger",     ["ракетная опасность"]),
    ("drone-danger",      ["беспилотная опасность"]),
    ("aviation-danger",   ["авиационная опасность"]),
    ("sea-danger",        ["морская опасность"]),
    ("underwater-danger", ["подводная опасность"]),
    ("mvsh-danger",       ["опасность мвш"]),
    ("mrsh-danger",       ["опасность мрш"]),
    ("rocket-attack",     ["атака ракет", "ракетная атака"]),
    ("drone-attack",      ["атака бпла"]),
    ("aviation-attack",   ["авиационная атака"]),
    ("sea-attack",        ["морская атака"]),
    ("underwater-attack", ["подводная атака"]),
    ("mvsh-attack",       ["атака мвш"]),
    ("mrsh-attack",       ["атака мрш"]),
]


def normalize(text: str) -> str:
    return text.lower().replace("ё", "е")


def get_messages():
    r = requests.get(
        f"{API}/messages",
        params={"chat_id": SOURCE_CHAT_ID, "count": 20},
        headers=HEADERS,
        verify=VERIFY,
        timeout=20,
    )
    r.raise_for_status()
    return r.json().get("messages", [])


def get_last_seq():
    try:
        with open(SEQ_FILE) as f:
            return int(f.read().strip())
    except (FileNotFoundError, ValueError):
        return 0


def save_last_seq(seq: int):
    with open(SEQ_FILE, "w") as f:
        f.write(str(seq))


def update_state(text_norm: str) -> list:
    cities = [name for word, name in CITIES.items() if word in text_norm]
    if not cities:
        return []

    is_otboy = "отбой" in text_norm

    new_flag = None
    if not is_otboy:
        for key, words in FLAGS:
            if any(w in text_norm for w in words):
                new_flag = key
                break  # опасности раньше атак

    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    changes = []
    for city in cities:
        if city not in state or not isinstance(state[city], dict):
            # новый город: сразу все флаги, как в существующей структуре
            state[city] = {key: False for key, _ in FLAGS}
            state[city]["calm"] = True

        if is_otboy:
            for key, _ in FLAGS:
                if state[city].get(key):
                    state[city][key] = False
                    changes.append(f"{city} — {key} ✅")
            if not state[city]["calm"]:
                state[city]["calm"] = True
                changes.append(f"{city} — calm ✅")
        elif new_flag is not None:
            for key, _ in FLAGS:
                if key == new_flag:
                    if not state[city].get(key):
                        state[city][key] = True
                        changes.append(f"{city} — {key} ⚠️")
                elif state[city].get(key):
                    state[city][key] = False
                    changes.append(f"{city} — {key} ✅")
            if state[city]["calm"]:
                state[city]["calm"] = False
                changes.append(f"{city} — calm ⚠️")

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    return changes


def main():
    last_seq = get_last_seq()
    messages = get_messages()

    fresh = [m for m in messages if (m.get("body") or {}).get("seq", 0) > last_seq]
    if not fresh:
        print("Новых сообщений нет")
        return

    if last_seq == 0:
        # первый запуск: запоминаем позицию, старые посты не обрабатываем
        save_last_seq(max(m["body"]["seq"] for m in fresh))
        print("Первый запуск — позиция запомнена")
        return

    fresh.sort(key=lambda m: m["body"]["seq"])  # старые первыми

    all_changes = []
    for m in fresh:
        text = (m.get("body") or {}).get("text") or ""
        if text:
            all_changes.extend(update_state(normalize(text)))
        save_last_seq(m["body"]["seq"])

    if not all_changes:
        print("Изменений нет")
        return
    print("Изменения:", all_changes)


if __name__ == "__main__":
    main()
