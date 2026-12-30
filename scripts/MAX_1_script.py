import json
import os
import re
import time
import urllib3
import requests

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

MAX_1 = os.environ["MAX_1"]
API = "https://platform-api2.max.ru"
HEADERS = {"Authorization": MAX_1}
VERIFY = False

SOURCE_CHAT_ID = -76288947045824   # id канала-источника с оповещениями

STATE_FILE = "city_statuses.json"
SEQ_FILE = "scripts/MAX_1_last_seq.txt"
LOG_FILE = "scripts/MAX_1_decisions.log"

# максимум API — 100 (документация GET /messages: count 1-100);
# при всплеске постов старые не выпадают из окна между запусками
FETCH_COUNT = 100

# слово в посте -> имя блока в city_statuses.json
CITIES = {
    "сочи":               "Сочи",
    "туапсе":             "Туапсе",
    "краснодарский край": "Краснодарский край",
    "краснодар":          "Краснодарский край",
}

# тип -> (слова опасности, слова атаки).
# В одном фрагменте опасность всегда приоритетнее атаки,
# поэтому пояснение "Ракетная опасность — ... ракетная атака"
# не включает rocket-attack.
TYPES = [
    ("rocket",     ["ракетная опасность"],      ["атака ракет", "ракетная атака"]),
    ("drone",      ["беспилотная опасность"],   ["атака бпла"]),
    ("aviation",   ["авиационная опасность"],   ["авиационная атака", "пилотируемой авиации"]),
    ("sea",        ["морская опасность"],       ["морская атака", "безэкипажных катеров"]),
    ("underwater", ["подводная опасность"],     ["подводная атака", "подводных аппаратов"]),
    ("mvsh",       ["опасность мвш"],           ["атака мвш", "воздушных шаров"]),
    ("mrsh",       ["опасность мрш"],           ["атака мрш", "разведывательных шаров"]),
]

# корни слов типа для отбоя: снимать только флаги названного типа
OTBOY_STEMS = {
    "rocket":     ["ракетн"],
    "drone":      ["беспилотн", "бпла"],
    "aviation":   ["авиационн", "пилотируем"],
    "sea":        ["морск"],
    "underwater": ["подводн"],
    "mvsh":       ["мвш"],
    "mrsh":       ["мрш"],
}

# порядок флагов для инициализации нового города — как в city_statuses.json
FLAGS = ([f"{t}-danger" for t, _, _ in TYPES] +
         [f"{t}-attack" for t, _, _ in TYPES])

LOG_TAIL = 400   # сколько последних строк хранить в журнале


def log_line(text: str):
    lines = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    lines.append(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text)
    lines = lines[-LOG_TAIL:]
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def normalize(text: str) -> str:
    return text.lower().replace("ё", "е")


def get_messages():
    r = requests.get(
        f"{API}/messages",
        params={"chat_id": SOURCE_CHAT_ID, "count": FETCH_COUNT},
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


def split_segments(text_norm: str) -> list:
    parts = re.split(r"[.!?\n]+", text_norm)
    return [p.strip() for p in parts if p.strip()]


def update_state(text_norm: str) -> list:
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)

    changes = []
    current_cities = []

    for seg in split_segments(text_norm):
        # города, упомянутые во фрагменте
        for word, name in CITIES.items():
            if word in seg and name not in current_cities:
                current_cities.append(name)

        if not current_cities:
            continue

        is_otboy = "отбой" in seg

        if is_otboy:
            # снимаем только флаги типов, названных в отбое;
            # если тип не распознан — снимаем все (РСЧС шлёт и общий отбой)
            otboy_types = [base for base, stems in OTBOY_STEMS.items()
                           if any(stem in seg for stem in stems)]
        else:
            otboy_types = []

        # флаги фрагмента: опасность приоритетнее атаки внутри каждого типа
        seg_flags = []
        if not is_otboy:
            for base, danger_words, attack_words in TYPES:
                if any(w in seg for w in danger_words):
                    seg_flags.append(f"{base}-danger")
                elif any(w in seg for w in attack_words):
                    seg_flags.append(f"{base}-attack")

        if not is_otboy and not seg_flags:
            continue

        for city in current_cities:
            if city not in state or not isinstance(state[city], dict):
                state[city] = {flag: False for flag in FLAGS}
                state[city]["calm"] = True

            if is_otboy:
                flags_to_clear = ([f"{base}-danger" for base in otboy_types] +
                                  [f"{base}-attack" for base in otboy_types]) or FLAGS
                for flag in flags_to_clear:
                    if state[city].get(flag):
                        state[city][flag] = False
                        changes.append(f"{city} — {flag} ✅")
                # calm ставится только когда после отбоя не осталось флагов
                if all(not state[city].get(flag) for flag in FLAGS) and not state[city]["calm"]:
                    state[city]["calm"] = True
                    changes.append(f"{city} — calm ✅")
            else:
                for flag in FLAGS:
                    if flag in seg_flags:
                        if not state[city].get(flag):
                            state[city][flag] = True
                            changes.append(f"{city} — {flag} ⚠️")
                    elif state[city].get(flag):
                        state[city][flag] = False
                        changes.append(f"{city} — {flag} ✅")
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
        save_last_seq(max(m["body"]["seq"] for m in fresh))
        print("Первый запуск — позиция запомнена")
        log_line("первый запуск, позиция запомнена")
        return

    fresh.sort(key=lambda m: m["body"]["seq"])

    all_changes = []
    for m in fresh:
        text = (m.get("body") or {}).get("text") or ""
        seq = m["body"]["seq"]
        snippet = normalize(text)[:200]
        if text:
            changes = update_state(normalize(text))
            if changes:
                log_line(f"ПОСТ seq={seq}: {snippet}")
                log_line("   изменения: " + ", ".join(changes))
                all_changes.extend(changes)
            else:
                log_line(f"ПОСТ seq={seq} (без изменений): {snippet}")
        save_last_seq(seq)

    if not all_changes:
        print("Изменений нет")
        return
    print("Изменения:", all_changes)


if __name__ == "__main__":
    main()
