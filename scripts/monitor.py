import json
import os
import requests

BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
API = f"https://api.telegram.org/bot{BOT_TOKEN}"

# ЗАПОЛНИ ПОД СЕБЯ:
SOURCE_CHANNEL = "@channel_sochi_tuapse"
MY_CHANNEL = -1006047666382

STATE_FILE = "city_statuses.json"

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


def get_updates():
    r = requests.get(f"{API}/getUpdates", params={"timeout": 10}, timeout=20)
    r.raise_for_status()
    return r.json().get("result", [])


def extract_texts(update):
    msg = update.get("channel_post") or update.get("message") or {}
    return msg.get("text") or ""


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
        if city not in state:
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


def notify(changes: list):
    for change in changes:
        text = "⚠️ " + change if "⚠️" in change else "✅ " + change
        requests.post(
            f"{API}/sendMessage",
            json={"chat_id": MY_CHANNEL, "text": text},
            timeout=20,
        )


def main():
    all_changes = []
    for update in get_updates():
        text = extract_texts(update)
        if not text:
            continue
        all_changes.extend(update_state(normalize(text)))
    if not all_changes:
        print("Изменений нет")
        return
    print("Изменения:", all_changes)
    notify(all_changes)


if __name__ == "__main__":
    main()
