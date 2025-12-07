#!/usr/bin/env python3
"""
GDPS Rate Notifier (Python)
Ported from user's PHP script to a Python CLI/daemon.
Usage:
  python gdps_rate_notifier.py check
  python gdps_rate_notifier.py daemon --interval 30
  python gdps_rate_notifier.py notifications
  python gdps_rate_notifier.py clear
"""

import argparse
import base64
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Dict, Tuple, List, Any

import requests

# ====== CONFIG ======
API_URL = "https://jurnixxgdps.ps.fhgdps.com/api/api.php?table=levels"
STATE_FILE = "level_states.json"
NOTIFICATIONS_FILE = "level_notifications.json"
DISCORD_WEBHOOK = "https://discord.com/api/webhooks/1447158024530559039/4zG25Q2Ip6rWLnFhvHir2G7SiKFVyogBi2dya0f93zXG0AvVXH2adsFO3Mflji4mU0Rk"
DISCORD_ROLE_ID = "1436117076174573588"
VERIFY_SSL = False  # PHP had CURLOPT_SSL_VERIFYPEER = false; set True if you want SSL verification
NOTIFICATIONS_KEEP = 1000
LOGLEVEL = logging.INFO
# ====================

logging.basicConfig(
    level=LOGLEVEL,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)


def fetch_levels() -> List[Dict[str, Any]]:
    """
    Try to fetch levels from API with a couple of fallbacks:
      1) GET with browser-like headers
      2) POST with same headers if GET returns 403
    Returns list on success, [] on any failure (and logs failure details).
    """
    session = requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        # "Referer": "https://jurnixxgdps.ps.fhgdps.com/",  # uncomment if needed
    }

    try:
        # Try GET first
        logging.debug("fetch_levels: trying GET %s", API_URL)
        r = session.get(API_URL, headers=headers, timeout=30, verify=VERIFY_SSL)
        logging.debug("fetch_levels: GET HTTP %s", getattr(r, "status_code", None))
        if r.status_code == 200:
            try:
                data = r.json()
                return data if isinstance(data, list) else list(data) if data else []
            except Exception:
                logging.exception("fetch_levels: JSON decode failed for GET response")
                return []

        # If forbidden, try POST (some APIs expect POST or block simple GETs)
        if r.status_code == 403:
            logging.warning("fetch_levels: GET returned 403, trying POST fallback")
            try:
                r2 = session.post(API_URL, headers=headers, timeout=30, verify=VERIFY_SSL)
                logging.debug("fetch_levels: POST HTTP %s", getattr(r2, "status_code", None))
                if r2.status_code == 200:
                    try:
                        data = r2.json()
                        return data if isinstance(data, list) else list(data) if data else []
                    except Exception:
                        logging.exception("fetch_levels: JSON decode failed for POST response")
                        return []
                else:
                    # Log the body to help debug
                    logging.error("fetch_levels: POST failed HTTP %s, body: %s", r2.status_code, (r2.text or "")[:1000])
                    return []
            except Exception:
                logging.exception("fetch_levels: POST attempt raised exception")
                return []

        # Other non-200 responses: log body and return empty
        logging.error("fetch_levels: GET failed HTTP %s, body: %s", r.status_code, (r.text or "")[:1000])
        return []

    except requests.RequestException:
        logging.exception("fetch_levels: request error")
        return []


def load_json_file(path: str) -> Any:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        logging.exception("Failed to read %s", path)
        return None


def save_json_file(path: str, data: Any):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception:
        logging.exception("Failed to write %s", path)


def get_rating_badge(level: Dict[str, Any]) -> str:
    if not level:
        return "star"
    sf = int(level.get("starFeatured", level.get("starFeature", 0)) or 0)
    se = int(level.get("starEpic", level.get("epic", 0)) or 0)
    sh = int(level.get("starHall", level.get("hall", 0)) or 0)
    if se >= 3:
        return "mythic"
    if se == 2 or sh > 0:
        return "legendary"
    if se == 1:
        return "epic"
    if sf >= 1:
        return "featured"
    return "star"


def get_difficulty_name(stars: int, is_demon: bool, demon_diff: int) -> str:
    if is_demon:
        mapping = {
            3: "Easy Demon",
            4: "Medium Demon",
            2: "Extreme Demon",
            1: "Insane Demon",
        }
        return mapping.get(int(demon_diff), "Hard Demon")
    else:
        s = int(stars)
        if s == 0:
            return "Not Rated"
        if s == 1:
            return "Auto"
        if s == 2:
            return "Easy"
        if s == 3:
            return "Normal"
        if s in (4, 5):
            return "Hard"
        if s in (6, 7):
            return "Harder"
        return "Insane"


def level_to_state(level: Dict[str, Any]) -> Dict[str, Any]:
    is_demon = int(level.get("starDemon", 0) or 0) == 1
    return {
        "levelID": level.get("levelID"),
        "levelName": level.get("levelName"),
        "userName": level.get("userName"),
        "starStars": int(level.get("starStars", 0) or 0),
        "starDemon": is_demon,
        "starDemonDiff": int(level.get("starDemonDiff", 0) or 0),
        "rateDate": int(level.get("rateDate", 0) or 0),
        "starFeatured": int(level.get("starFeatured", 0) or 0),
        "starEpic": int(level.get("starEpic", 0) or 0),
        "starHall": int(level.get("starHall", 0) or 0),
        "rating": get_rating_badge(level),
        "difficulty": get_difficulty_name(
            int(level.get("starStars", 0) or 0),
            is_demon,
            int(level.get("starDemonDiff", 0) or 0)
        ),
    }


def compare_states(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    changes = {}
    if old.get("rateDate") != new.get("rateDate"):
        changes["rated"] = True

    if old.get("starStars") != new.get("starStars"):
        changes["stars"] = {
            "old": old.get("starStars"),
            "new": new.get("starStars"),
            "oldDiff": get_difficulty_name(old.get("starStars", 0), old.get("starDemon", False), old.get("starDemonDiff", 0)),
            "newDiff": get_difficulty_name(new.get("starStars", 0), new.get("starDemon", False), new.get("starDemonDiff", 0)),
        }

    if old.get("starDemon") != new.get("starDemon"):
        changes["demon"] = {"old": old.get("starDemon"), "new": new.get("starDemon")}

    if old.get("starDemonDiff") != new.get("starDemonDiff") and new.get("starDemon"):
        changes["demonDiff"] = {
            "old": old.get("starDemonDiff"),
            "oldName": get_difficulty_name(old.get("starStars", 0), True, old.get("starDemonDiff", 0)),
            "new": new.get("starDemonDiff"),
            "newName": get_difficulty_name(new.get("starStars", 0), True, new.get("starDemonDiff", 0)),
        }

    if old.get("rating") != new.get("rating"):
        changes["rating"] = {"old": old.get("rating"), "new": new.get("rating")}

    if old.get("starFeatured") != new.get("starFeatured"):
        changes["featured"] = {"old": old.get("starFeatured"), "new": new.get("starFeatured")}

    if old.get("starEpic") != new.get("starEpic"):
        changes["epic"] = {"old": old.get("starEpic"), "new": new.get("starEpic")}

    if old.get("starHall") != new.get("starHall"):
        changes["hall"] = {"old": old.get("starHall"), "new": new.get("starHall")}

    return changes


def detect_changes(old_states: Dict[str, Dict[str, Any]], new_levels: List[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    notifications = []
    new_states = {}
    now = int(time.time())
    recency_threshold = 300

    for new_level in new_levels:
        level_id = str(new_level.get("levelID"))
        new_state = level_to_state(new_level)
        new_states[level_id] = new_state

        rate_date = int(new_level.get("rateDate", 0) or 0)
        is_recently_rated = rate_date > 0 and (now - rate_date) <= recency_threshold

        if level_id in old_states:
            old_state = old_states[level_id]
            changes = compare_states(old_state, new_state)
            if changes:
                notifications.append({
                    "timestamp": now,
                    "levelID": level_id,
                    "levelName": new_state.get("levelName"),
                    "creator": new_state.get("userName"),
                    "changes": changes,
                    "level": new_level
                })
        else:
            if is_recently_rated:
                notifications.append({
                    "timestamp": now,
                    "levelID": level_id,
                    "levelName": new_state.get("levelName"),
                    "creator": new_state.get("userName"),
                    "changes": {"rated": True},
                    "level": new_level
                })
    return new_states, notifications


def format_notification(notification: Dict[str, Any]) -> str:
    level_id = notification.get("levelID")
    level_name = notification.get("levelName") or ""
    creator = notification.get("creator") or ""
    changes = notification.get("changes", {})

    parts = [f"**{level_name}** by {creator} (ID: {level_id}) changed:"]
    if "rated" in changes:
        parts.append("- Level was rated")
    if "stars" in changes:
        st = changes["stars"]
        parts.append(f"- Stars: {st['old']} ({st['oldDiff']}) → {st['new']} ({st['newDiff']})")
    if "demon" in changes:
        old = "Yes" if changes["demon"]["old"] else "No"
        new = "Yes" if changes["demon"]["new"] else "No"
        parts.append(f"- Demon: {old} → {new}")
    if "demonDiff" in changes:
        dd = changes["demonDiff"]
        parts.append(f"- Demon Difficulty: {dd['oldName']} → {dd['newName']}")
    if "featured" in changes:
        f = changes["featured"]
        parts.append(f"- Featured: {f['old']} → {f['new']}")
    if "epic" in changes:
        e = changes["epic"]
        parts.append(f"- Epic: {e['old']} → {e['new']}")
    if "hall" in changes:
        h = changes["hall"]
        parts.append(f"- Hall of Fame: {h['old']} → {h['new']}")
    if "rating" in changes:
        r = changes["rating"]
        parts.append(f"- Rating: {r['old']} → {r['new']}")

    return "\n".join(parts)


def send_discord_webhook(notification: Dict[str, Any]) -> bool:
    level = notification.get("level", {})
    stars = int(level.get("starStars", 0) or 0)
    is_demon = int(level.get("starDemon", 0) or 0) == 1
    demon_diff = int(level.get("starDemonDiff", 0) or 0)
    difficulty = get_difficulty_name(stars, is_demon, demon_diff)

    description = level.get("levelDesc", "") or ""
    if description:
        try:
            # php script base64_decoded description, try to decode
            description = base64.b64decode(description).decode(errors="ignore")
        except Exception:
            # not base64? keep as-is
            pass
        if len(description) > 200:
            description = description[:200] + "..."

    downloads = int(level.get("downloads", 0) or 0)
    likes = int(level.get("likes", 0) or 0)
    requested_stars = int(level.get("requestedStars", 0) or 0)

    # Image logic
    difficulty_slug = difficulty.lower().replace(" ", "")
    if difficulty_slug == "notrated":
        image_filename = "na.png"
    else:
        rating_badge = get_rating_badge(level)
        
        suffix = ""
        if rating_badge != "star":
            suffix = rating_badge
            
        image_filename = f"{difficulty_slug}{suffix}.png"
        
    faces_dir = Path(__file__).parent / "faces"
    image_path = faces_dir / image_filename

    embed = {
        "title": "New rated level!",
        "color": 5793266,
        "fields": [
            {"name": "Level", "value": f"{notification.get('levelName')} by **{notification.get('creator')}**\nID: {notification.get('levelID')}", "inline": False},
            {"name": "Difficulty", "value": f"{difficulty}, {stars} stars", "inline": True},
            {"name": "Stats", "value": f"📥 {downloads} downloads\n👍 {likes} likes", "inline": True},
            {"name": "Creator requested", "value": f"{requested_stars} stars", "inline": False},
        ],
        "footer": {"text": f"Jurnix Rates • {time.strftime('%m/%d/%Y %I:%M %p')}"}
    }
    if description:
        embed["fields"].append({"name": "Description", "value": description, "inline": False})

    file_obj = None
    files = None
    if image_path.exists():
        embed["thumbnail"] = {"url": f"attachment://{image_filename}"}
        try:
            file_obj = open(image_path, "rb")
            files = {"file": (image_filename, file_obj, "image/png")}
        except Exception:
            logging.exception("Failed to open image file %s", image_path)

    payload = {
        "content": f"<@&{DISCORD_ROLE_ID}>",
        "embeds": [embed]
    }

    try:
        if files:
            resp = requests.post(
                DISCORD_WEBHOOK, 
                data={"payload_json": json.dumps(payload)}, 
                files=files, 
                timeout=10, 
                verify=VERIFY_SSL
            )
        else:
            resp = requests.post(DISCORD_WEBHOOK, json=payload, timeout=10, verify=VERIFY_SSL)
            
        logging.info("Discord webhook for level %s: HTTP %s", notification.get("levelID"), resp.status_code)
        if resp.status_code >= 400:
            logging.warning("Discord response: %s", resp.text)
        return 200 <= resp.status_code < 300
    except Exception:
        logging.exception("Failed to send Discord webhook")
        return False
    finally:
        if file_obj:
            file_obj.close()


def save_notifications(new_notifications: List[Dict[str, Any]]):
    existing = load_json_file(NOTIFICATIONS_FILE) or []
    all_notifs = existing + new_notifications
    # keep last N
    all_notifs = all_notifs[-NOTIFICATIONS_KEEP:]
    save_json_file(NOTIFICATIONS_FILE, all_notifs)


def get_notifications(page: int = 0, per_page: int = 20) -> Dict[str, Any]:
    all_notifs = load_json_file(NOTIFICATIONS_FILE) or []
    total = len(all_notifs)
    # return newest first
    start = page * per_page
    slice_ = list(reversed(all_notifs))[(start):(start + per_page)]
    return {"notifications": slice_, "total": total, "page": page}


def run_check_once() -> Dict[str, Any]:
    old_states_raw = load_json_file(STATE_FILE) or {}
    # make sure keys are strings
    old_states = {str(k): v for k, v in old_states_raw.items()}
    new_levels = fetch_levels()
    if not new_levels:
        raise RuntimeError("Failed to fetch levels from API or empty result")

    new_states, notifications = detect_changes(old_states, new_levels)
    save_json_file(STATE_FILE, new_states)
    webhooks_sent = 0
    if notifications:
        save_notifications(notifications)
        for n in notifications:
            if send_discord_webhook(n):
                webhooks_sent += 1
    return {
        "success": True,
        "levelsChecked": len(new_levels),
        "changesDetected": len(notifications),
        "webhooksSent": webhooks_sent,
        "notifications": notifications
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", nargs="?", choices=["check", "daemon", "notifications", "clear"], default="check")
    parser.add_argument("--interval", "-i", type=int, default=30, help="Interval seconds for daemon")
    parser.add_argument("--page", "-p", type=int, default=0, help="Notifications page")
    args = parser.parse_args()

    if args.action == "daemon":
        logging.info("Rate notifier daemon started, checking every %s seconds", args.interval)
        try:
            while True:
                try:
                    res = run_check_once()
                    logging.info("Checked %s levels, changes: %s, webhooks: %s", res["levelsChecked"], res["changesDetected"], res["webhooksSent"])
                except Exception as e:
                    logging.exception("Daemon check error: %s", e)
                time.sleep(max(1, args.interval))
        except KeyboardInterrupt:
            logging.info("Daemon stopped by user")
    elif args.action == "check":
        try:
            res = run_check_once()
            print(json.dumps(res, indent=2, ensure_ascii=False))
        except Exception as e:
            logging.exception("Check failed: %s", e)
            print(json.dumps({"success": False, "error": str(e)}))
            sys.exit(1)
    elif args.action == "notifications":
        result = get_notifications(page=args.page)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif args.action == "clear":
        save_json_file(NOTIFICATIONS_FILE, [])
        print(json.dumps({"success": True}))


if __name__ == "__main__":
    main()
