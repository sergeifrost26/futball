"""Скачивает матчи Ла Лиги и Серии А с highlightly.net в football_data.json.
Запускается на GitHub (см. .github/workflows/update.yml)."""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = "https://soccer.highlightly.net"
LEAGUES = {"Ла Лига (Испания)": 119924, "Серия А (Италия)": 115669}
SEASON = 2026  # сезон 2026/27
FOLDER = Path(__file__).resolve().parent
DATA_FILE = FOLDER / "football_data.json"


class ApiError(Exception):
    pass


class LimitReached(ApiError):
    pass


def api_get(path, key, **params):
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url, headers={"x-rapidapi-key": key, "User-Agent": "football-stats/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise LimitReached("Лимит запросов исчерпан. Продолжим при следующем запуске.")
        if e.code in (401, 403):
            raise ApiError(f"Сервер отклонил запрос (код {e.code}). Проверьте ключ.")
        raise ApiError(f"Ошибка сервера: код {e.code}.")
    except (urllib.error.URLError, TimeoutError) as e:
        raise ApiError(f"Нет связи с сервером: {getattr(e, 'reason', e)}")
    except ValueError:
        raise ApiError("Сервер прислал непонятный ответ.")


# ---------- хранение ----------
def load_data():
    if DATA_FILE.exists():
        try:
            return json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            DATA_FILE.replace(DATA_FILE.with_suffix(".broken.json"))
    return {"matches": {}}


def save_data(data):
    temp = DATA_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(DATA_FILE)


# ---------- разбор ответа ----------
def parse_match(detail, league_id):
    """Из полного ответа о матче оставляет только нужное."""
    if isinstance(detail, list):
        detail = detail[0] if detail else {}
    if "homeTeam" not in detail or "awayTeam" not in detail:
        raise ApiError("Формат ответа сервера отличается от ожидаемого.")
    result = {
        "league": league_id,
        "date": detail.get("date", ""),
        "referee": ((detail.get("referee") or {}).get("name") or "").strip(),
    }
    by_team = {}
    for block in detail.get("statistics") or []:
        by_team[(block.get("team") or {}).get("id")] = {
            str(row.get("displayName", "")).lower(): row.get("value")
            for row in block.get("statistics") or []}
    events = detail.get("events") or []
    for side, key in (("home", "homeTeam"), ("away", "awayTeam")):
        team = detail[key]
        stats = by_team.get(team.get("id"), {})
        yellow = stats.get("yellow cards")
        # если строки о карточках нет, считаем их по событиям матча
        if yellow is None and stats and events:
            yellow = sum(1 for e in events if e.get("type") == "Yellow Card"
                         and (e.get("team") or {}).get("id") == team.get("id"))
        result[side] = {"team": team.get("name", "?"), "corners": stats.get("corners"),
                        "fouls": stats.get("fouls"), "yellow": yellow}
    return result


def is_incomplete(match):
    return (not match["referee"] or match["home"]["fouls"] is None
            or match["home"]["corners"] is None)


def is_recent(match):
    try:
        date = datetime.fromisoformat(match["date"].replace("Z", "+00:00"))
        return datetime.now(timezone.utc) - date < timedelta(days=4)
    except (ValueError, TypeError):
        return False


def update(key, data, report):
    """Скачивает список матчей, затем подробности недостающих (сначала свежие)."""
    finished = []
    for name, league_id in LEAGUES.items():
        offset = 0
        while True:
            report(f"Получаю список матчей: {name}…")
            page = api_get("/matches", key, leagueId=league_id, season=SEASON,
                           limit=100, offset=offset)
            rows = page.get("data") or []
            for row in rows:
                if (row.get("state") or {}).get("description", "").startswith("Finished"):
                    finished.append((row.get("date", ""), str(row["id"]), league_id))
            offset += len(rows)
            if not rows or offset >= (page.get("pagination") or {}).get("totalCount", 0):
                break
    if not finished:
        raise ApiError("Сервер не вернул ни одного сыгранного матча.")
    stored = data["matches"]
    todo = [m for m in sorted(finished, reverse=True)
            if m[1] not in stored
            or (is_incomplete(stored[m[1]]) and is_recent(stored[m[1]]))]
    for number, (_, match_id, league_id) in enumerate(todo, 1):
        report(f"Скачиваю матч {number} из {len(todo)}…")
        stored[match_id] = parse_match(api_get(f"/matches/{match_id}", key), league_id)
        save_data(data)
        time.sleep(0.5)


def main():
    key = os.environ.get("HIGHLIGHTLY_API_KEY", "").strip()
    if not key:
        sys.exit("Не задан секрет HIGHLIGHTLY_API_KEY.")
    data = load_data()
    try:
        update(key, data, print)
    except LimitReached as e:
        print(e)
    except ApiError as e:
        sys.exit(str(e))
    finally:
        save_data(data)
        m = list(data["matches"].values())
        print(f"Матчей в базе: {len(m)}. "
              f"Без судьи: {sum(not x['referee'] for x in m)}, "
              f"без фолов: {sum(x['home']['fouls'] is None for x in m)}, "
              f"без угловых: {sum(x['home']['corners'] is None for x in m)}.")


if __name__ == "__main__":
    main()
