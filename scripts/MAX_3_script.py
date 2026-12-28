# -*- coding: utf-8 -*-
"""MAX_3 — тревоги Туапсе с карты «Радара Кубани» (kuban-radar.ru).

Источник: официальный API карты проекта «Радар Кубани»:
    https://kuban-radar.ru/api/events.php
Это их собственный сайт (не Telegram и не MAX). API отдаёт АКТИВНЫЕ
события по районам края: district (например "tuapse"), kind
(тип угрозы), id, text, created_at. Карта обновляет данные каждые
25 секунд. Когда опасность снимается, событие исчезает из списка —
поэтому отбой вычисляется по исчезновению события.

Правила рассылки в канал MAX (шаблон MAX_2, чтобы MAX_1 обновлял
панель city_statuses.json):

- за один запуск уходит НЕ БОЛЕЕ ОДНОГО сообщения на панель: итог
  последнего сообщения определяет панель, поэтому в канал уходит
  только сообщение СИЛЬНЕЙШЕГО активного типа. Порядок силы:
  атака (alarm*) > ракетная опасность > прочие опасности/внимание;
  предупреждение (attention*/warning) слабее опасности (danger*).
- если итоговое сообщение совпадает с предыдущим отправленным —
  оно не дублируется (панель уже показывает верный итог).
- события без влияния на панель (pvo, незнакомые типы) не блокируют
  отбой и не повторяются.
- работа ПВО -> «Туапсе. Работа ПВО.» (информация в канал,
  панель не меняет).
- незнакомый тип события -> ничего не отправляется, только строка
  в журнал (мы увидим тип и добавим правильное соответствие).
- отбой: когда активных событий, влияющих на панель, не осталось и
  это подтвердилось на двух запусках подряд (защита от кратковременных
  сбоев API) -> «Туапсе. Отбой атаки БПЛА» / «Отбой <типа> опасности».

Формулировки: единый шаблон MAX_2 — «Туапсе. <Тип> опасность — на
территории соседнего муниципалитета …» для danger/attention/warning,
«Туапсе. Атака БПЛА» / «Ракетная атака.» / «Авиационная атака.» для
alarm*.

Каждый опрос и каждое решение пишется в scripts/MAX_3_decisions.log
(хвост 400 строк) — он коммитится в репозиторий, по нему видно,
что отдал API и почему сообщение не отправлено.
"""
import os
import re
import json
import time

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- Настройки ---
API_URL = os.environ.get("RADAR_API_URL") or "https://kuban-radar.ru/api/events.php"
CITY = "tuapse"

MAX_TOKEN = os.environ["MAX_3"]                 # секрет MAX_3 из GitHub Actions
MAX_API = "https://platform-api2.max.ru"
DEST_CHAT_ID = -76288947045824                  # chat_id канала-приёмника в MAX

STATE_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_state.json")
LOG_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_decisions.log")
SOURCE_TAG = "kuban_radar_api"
INIT_TAG = "initialized"

LOG_TAIL = 400                                  # сколько последних строк хранить в журнале
OFF_CONFIRM_SEC = 60                            # событие должно отсутствовать дольше этого
                                                # (два запуска подряд при ежеминутных вызовах)

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

# сообщения в шаблоне MAX_2
# атаки — событие в самом Туапсе (в каждом фрагменте MAX_1 опасность
# приоритетнее атаки, поэтому формулировки не смешивают слова)
ATTACK_MSG = {
    "drone": "Туапсе. Атака БПЛА",
    "rocket": "Туапсе. Ракетная атака.",
    "aviation": "Туапсе. Авиационная атака.",
}
# опасность/внимание — единый шаблон MAX_2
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
ATTACK_CANCEL = "Туапсе. Отбой атаки БПЛА"
PVO_MSG = "Туапсе. Работа ПВО."

# тип события API -> (семейство для сообщений, уровень, класс).
# Уровень 0 — атака (самая сильная), 1 — ракетная опасность,
# 2 — прочие опасности/внимание, 3 — ПВО, 4 — незнакомый тип.
# Класс уточняет силу внутри уровня: danger сильнее attention.
KINDS = {
    "alarm":              ("drone", 0, "attack"),
    "alarm_drone":        ("drone", 0, "attack"),
    "alarm_rocket":       ("rocket", 0, "attack"),
    "alarm_aviation":     ("aviation", 0, "attack"),
    "alarm_jet":          ("aviation", 0, "attack"),
    "danger_rocket":      ("rocket", 1, "danger"),
    "attention_rocket":   ("rocket", 1, "attention"),
    "danger":             ("drone", 2, "danger"),
    "danger_drone":       ("drone", 2, "danger"),
    "aviation":           ("aviation", 2, "danger"),
    "warning":            ("drone", 2, "attention"),
    "attention":          ("drone", 2, "attention"),
    "attention_drone":    ("drone", 2, "attention"),
    "attention_aviation": ("aviation", 2, "attention"),
    "attention_jet":      ("aviation", 2, "attention"),
    "pvo":                ("pvo", 3, "pvo"),
}

CLASS_RANK = {"attack": 0, "danger": 1, "attention": 2, "pvo": 3, "other": 4}


def normalize_kind(kind: str):
    """(семейство, уровень, класс) или ('other', 4, 'other') для незнакомых."""
    if kind in KINDS:
        return KINDS[kind]
    # незнакомые типы (включая неизвестные alarm_*) не рассылаются:
    # тип попадёт в журнал, и мы добавим правильное соответствие
    return ("other", 4, "other")


def kind_sort_key(kind: str):
    """Сортировка по силе: слабые раньше, сильнейший — последним в списке."""
    family, level, klass = normalize_kind(kind)
    return (level, CLASS_RANK[klass], kind)


def message_for(kind: str):
    family, level, klass = normalize_kind(kind)
    if klass == "attack":
        return ATTACK_MSG.get(family)
    if klass in ("danger", "attention"):
        return DANGER_MSG.get(family)
    if klass == "pvo":
        return PVO_MSG
    return None


def cancel_for(kind: str):
    family, level, klass = normalize_kind(kind)
    if klass == "attack":
        return ATTACK_CANCEL if family == "drone" else CANCEL_MSG[family]
    if klass in ("danger", "attention"):
        return CANCEL_MSG.get(family)
    return None


def log_line(text: str):
    lines = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    lines.append(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text)
    lines = lines[-LOG_TAIL:]
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def fetch_events():
    """Активные события Туапсе: {kind: [id, ...]}. None — если API сбойнул."""
    r = requests.get(API_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    try:
        data = r.json()
    except ValueError:
        log_line(f"ОШИБКА: API вернул не-JSON ({len(r.text)} байт: {r.text[:200]!r})")
        return None
    if not isinstance(data, list):
        log_line(f"ОШИБКА: неожиданный формат ответа: {str(data)[:200]}")
        return None

    active = {}
    for ev in data:
        district = str(ev.get("district") or "").lower()
        if district != CITY:
            continue
        kind = str(ev.get("kind") or "other")
        active.setdefault(kind, []).append(ev.get("id"))
    return active


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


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
                state.setdefault("open", {})
                state.setdefault("pending", {})
                state.setdefault("initialized", False)
                state.setdefault("last_msg", "")
                return state
        except (ValueError, OSError):
            pass
    return {"source": SOURCE_TAG, "open": {}, "pending": {},
            "initialized": False, "last_msg": ""}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"source": SOURCE_TAG,
                   "initialized": bool(state.get(INIT_TAG)),
                   "open": state["open"],
                   "pending": state["pending"],
                   "last_msg": state.get("last_msg", "")}, f, ensure_ascii=False)


def main():
    state = load_state()
    open_kinds = state["open"]          # kind -> "1" (событие открыто)
    pending = state["pending"]          # kind -> iso первого отсутствия

    active = fetch_events()
    if active is None:
        print("API недоступен — отбои не отправляются, состояние не меняется")
        return

    first_run = not state.get(INIT_TAG)
    if first_run:
        # первый запуск: запоминаем активные события, ничего не рассылаем
        for kind in active:
            open_kinds[kind] = "1"
        state[INIT_TAG] = True
        save_state(state)
        print(f"Первый запуск: открыто типов {len(open_kinds)}, рассылки не было")
        log_line("первый запуск, активные типы: " + (", ".join(sorted(open_kinds)) or "нет"))
        return

    # 1) подтверждённые исчезновения
    ended = []          # kind, подтвердённо исчезнувшие в этом запуске
    for kind in sorted(pending):
        first_absence = pending[kind]
        if kind in active:
            del pending[kind]
            continue
        elapsed = time.time() - time.mktime(time.strptime(first_absence, "%Y-%m-%dT%H:%M:%S"))
        if elapsed < OFF_CONFIRM_SEC:
            continue
        del pending[kind]
        if kind in open_kinds:
            del open_kinds[kind]
        if normalize_kind(kind)[1] >= 3:
            # ПВО и незнакомые типы панель не меняют — отбой не нужен
            log_line(f"SKIP отбой (kind={kind}): информационный тип, панель не меняет")
            continue
        ended.append(kind)

    real_active = sorted(
        (k for k in active if normalize_kind(k)[1] <= 2), key=kind_sort_key)

    # 2) новые события
    new_panel = []      # новые типы с влиянием на панель
    for kind in sorted(active):
        if kind in open_kinds:
            continue
        open_kinds[kind] = "1"
        family, level, klass = normalize_kind(kind)
        if klass == "other":
            log_line(f"SKIP (kind={kind}): незнакомый тип события")
            continue
        if klass == "pvo":
            # информация в канал, на панель не влияет
            try:
                send_to_max(PVO_MSG)
                log_line(f"SENT (новое событие, kind={kind}): {PVO_MSG}")
                print(f"Отправлено (новое событие): {PVO_MSG}")
            except Exception as e:
                log_line(f"ОШИБКА отправки (kind={kind}): {e.__class__.__name__}: {e}")
            continue
        new_panel.append(kind)

    # 3) итоговое сообщение на панель: одно на запуск, сильнейший активный тип
    if real_active:
        for kind in ended:
            log_line(f"SKIP отбой (kind={kind}): ещё активны типы {', '.join(sorted(real_active))}")
        best = real_active[0]
        final_msg = message_for(best)
        if final_msg is None:
            log_line(f"SKIP (kind={best}): для типа нет сообщения в шаблоне")
        elif final_msg == state.get("last_msg"):
            log_line(f"SKIP повтор: панель уже показывает итог (kind={best})")
            print("Панель уже показывает нужный итог")
        else:
            why = "новое событие" if best in new_panel else "повтор активного"
            send_to_max(final_msg)
            log_line(f"SENT ({why}, kind={best}): {final_msg}")
            print(f"Отправлено ({why}): {final_msg}")
            state["last_msg"] = final_msg
    elif ended:
        # отбой по сильнейшему из закончившихся типов
        best = sorted(ended, key=kind_sort_key)[0]
        msg = cancel_for(best)
        if msg:
            send_to_max(msg)
            log_line(f"SENT (отбой, kind={best}): {msg}")
            print(f"Отправлено (отбой): {msg}")
            state["last_msg"] = msg
        else:
            log_line(f"SKIP отбой (kind={best}): для типа нет сообщения в шаблоне")
        for kind in ended:
            if kind != best:
                log_line(f"SKIP отбой (kind={kind}): дублирует уже отправленный отбой")

    # 4) фиксируем первые отсутствия
    for kind in list(open_kinds):
        if kind not in active and kind not in pending:
            pending[kind] = now_iso()
            log_line(f"событие kind={kind} пропало, ждём подтверждение")

    save_state(state)
    if not real_active and not ended:
        print(f"Изменений нет (активные типы: {', '.join(sorted(active)) or 'нет'})")


if __name__ == "__main__":
    main()
