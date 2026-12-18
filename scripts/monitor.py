import base64
import json
import os
import re
import requests

TG_TOKEN = os.environ["TG_BOT_TOKEN"]
GH_TOKEN = os.environ["GH_TOKEN"]
REPO = os.environ["REPO"]
FILE = "city_statuses.json"

API = f"https://api.telegram.org/bot{TG_TOKEN}"
GH = f"https://api.github.com/repos/{REPO}"
HEAD = {"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"}

CITIES = ["Сочи", "Туапсе", "Краснодарский край"]

# фраза из канала -> режим (какой тумблер включить, остальные сбросятся)
THREATS = {
    "ракетная атака":         "rocket-attack",
    "ракетная опасность":     "rocket-danger",
    "атака бпла":             "drone-attack",
    "беспилотная опасность":  "drone-danger",
    "авиационная атака":      "aviation-attack",
    "авиационная опасность":  "aviation-danger",
    "морская атака":          "sea-attack",
    "морская опасность":      "sea-danger",
    "подводная атака":        "underwater-attack",
    "подводная опасность":    "underwater-danger",
    "атака мвш":              "mvsh-attack",
    "опасность мвш":          "mvsh-danger",
    "атака мрш":              "mrsh-attack",
    "опасность мрш":          "mrsh-danger",
}

# родительные формы угроз для отбоев: "отбой <форма>"
THREATS_GENITIVE = [
    "ракетной атаки",
    "ракетной опасности",
    "атаки бпла",
    "беспилотной опасности",
    "авиационной атаки",
    "авиационной опасности",
    "морской атаки",
    "морской опасности",
    "подводной атаки",
    "подводной опасности",
    "атаки мвш",
    "опасности мвш",
    "атаки мрш",
    "опасности мрш",
]

# фразы отбоя -> режим calm (все тумблеры false, calm true).
# Реакция только на «отбой», на «отмену» не реагируем.
CLEARS = [f"отбой {g}" for g in THREATS_GENITIVE] + ["отбой"]

ALL_FLAGS = ["calm"] + list(THREATS.values())

# автоматическая сборка триггеров: "<город> - <фраза>"
TRIGGERS = {}
for city in CITIES:
    c = city.lower()
    rules = {f"{c} - {phrase}": mode for phrase, mode in THREATS.items()}
    rules.update({f"{c} - {phrase}": "calm" for phrase in CLEARS})
    TRIGGERS[city] = rules


def normalize(text: str) -> str:
    """Нижний регистр, без ё, однотипные тире и пробелы —
    чтобы регистр букв в посте не влиял на распознавание."""
    t = text.lower().replace("ё", "е")
    t = t.replace("—", "-").replace("–", "-")
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s*-\s*", " - ", t)
    return t.strip()


def get_updates():
    r = requests.get(f"{API}/getUpdates", params={"timeout": 10})
    r.raise_for_status()
    return r.json().get("result", [])


def confirm_updates(last_id: int):
    if last_id:
        r = requests.get(f"{API}/getUpdates", params={"offset": last_id + 1})
        r.raise_for_status()


def load_file():
    r = requests.get(f"{GH}/contents/{FILE}", headers=HEAD)
    r.raise_for_status()
    data = r.json()
    return data["sha"], json.loads(base64.b64decode(data["content"]).decode("utf-8"))


def save_file(sha: str, obj, commit_msg: str):
    content = base64.b64encode(
        json.dumps(obj, ensure_ascii=False, indent=2).encode()
    ).decode()
    r = requests.put(
        f"{GH}/contents/{FILE}",
        headers=HEAD,
        json={"message": commit_msg, "content": content, "sha": sha},
    )
    r.raise_for_status()


def main():
    updates = get_updates()
    last_id = updates[-1]["update_id"] if updates else 0

    if not updates:
        confirm_updates(last_id)
        print("Новых постов нет")
        return

    changes = []  # (город, триггер, режим)

    for upd in updates:
        msg = upd.get("channel_post") or upd.get("message")
        if not msg or not msg.get("text"):
            continue
        t = normalize(msg["text"])
        for city, rules in TRIGGERS.items():
            for trigger, mode in rules.items():
                if trigger in t:
                    changes.append((city, trigger, mode))

    if changes:
        sha, data = load_file()
        for city, trigger, mode in changes:
            if city not in data:
                print(f"Внимание: города {city} нет в {FILE}")
                continue
            # сбрасываем все тумблеры города и включаем только нужный
            for flag in ALL_FLAGS:
                data[city][flag] = False
            data[city][mode] = True
            print(f"{city}: '{trigger}' -> {mode}=true")
        save_file(sha, data, f"Триггер из канала: {', '.join(c for c, _, _ in changes)}")
    else:
        print(f"Постов получено: {len(updates)}, триггеров не найдено")

    confirm_updates(last_id)


if __name__ == "__main__":
    main()
