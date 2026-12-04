"""Chess.com game history and sample statistics."""
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime

import requests

API = "https://api.chess.com/pub/player"
DRAW_RESULTS = {
    "agreed", "repetition", "stalemate", "insufficient", "50move",
    "timevsinsufficient",
}


class HistoryError(Exception):
    pass


def fetch_json(url):
    try:
        response = requests.get(
            url, timeout=15, headers={"User-Agent": "ChessCoach/1.0 (local game review)"}
        )
        response.raise_for_status()
        return response.json()
    except requests.HTTPError as exc:
        status = exc.response.status_code
        if status == 429:
            raise HistoryError("Chess.com is rate limiting requests. Try again shortly.") from exc
        if status == 404 and url.endswith("/archives"):
            raise HistoryError("Chess.com could not find that username.") from exc
        raise HistoryError(f"Chess.com returned HTTP {status}. Try again shortly.") from exc
    except (requests.RequestException, ValueError) as exc:
        raise HistoryError("Could not read Chess.com game history. Try again shortly.") from exc


def recent_games(username):
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,50}", username):
        raise HistoryError("Enter a Chess.com username using letters, numbers, underscores or hyphens.")

    base = f"{API}/{username}/games"
    archives = fetch_json(f"{base}/archives").get("archives", [])
    months = sorted(
        {url for url in archives if re.fullmatch(re.escape(base) + r"/\d{4}/\d{2}", url)},
        reverse=True,
    )
    games = {}
    for month in months:
        for entry in fetch_json(month).get("games", []):
            if entry.get("rules") != "chess" or not entry.get("end_time") or not entry.get("url"):
                continue
            white, black = entry.get("white", {}), entry.get("black", {})
            if white.get("username", "").lower() == username:
                side, player, opponent = "White", white, black
            elif black.get("username", "").lower() == username:
                side, player, opponent = "Black", black, white
            else:
                continue

            if player.get("result") == "win":
                result = "Win"
            elif opponent.get("result") == "win":
                result = "Loss"
            elif player.get("result") in DRAW_RESULTS:
                result = "Draw"
            else:
                continue
            url = entry["url"]
            games[url] = {
                "url": url, "ended": entry["end_time"], "side": side, "result": result,
                "opponent": opponent["username"], "rating": player.get("rating"),
                "format": entry.get("time_class", "unknown"), "rated": bool(entry.get("rated")),
                "pgn": entry.get("pgn"),
            }
        if len(games) >= 100:
            break
    return sorted(games.values(), key=lambda game: (game["ended"], game["url"]), reverse=True)[:100]


def day(timestamp):
    return datetime.fromtimestamp(timestamp, UTC).date().isoformat()


def record(games):
    counts = Counter(game["result"] for game in games)
    return {
        "games": len(games), "wins": counts["Win"], "losses": counts["Loss"],
        "draws": counts["Draw"], "win_pct": round(100 * counts["Win"] / len(games), 1),
    }


def summarize(games):
    formats = defaultdict(list)
    colors = defaultdict(list)
    for game in games:
        formats[game["format"]].append(game)
        colors[game["side"]].append(game)
    return {
        "overall": record(games),
        "earliest_utc": day(games[-1]["ended"]),
        "latest_utc": day(games[0]["ended"]),
        "by_color": {key: record(group) for key, group in colors.items()},
        "by_format": {key: record(group) for key, group in sorted(formats.items())},
        "recent_rated_game_rating": {
            key: next((g["rating"] for g in group if g["rated"] and g["rating"] is not None), None)
            for key, group in formats.items()
        },
    }
