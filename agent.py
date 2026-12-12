"""
Imperial Commute - tells Imperial College London students when to leave for class.

Agentverse hosted agent (paste this whole file into a new hosted agent).
Secrets (Agentverse -> agent -> Secrets):
  TFL_APP_KEY     required  free key from https://api-portal.tfl.gov.uk
  ASI_ONE_API_KEY optional  ASI:One key; lets the agent understand free-form wording
  MS_PROJECT_ID   optional  Merry Shipmas telemetry
  MS_INGEST_KEY   optional  Merry Shipmas telemetry

Example messages:
  "10am White City from Acton Town"
  "I have class at 14:00 in South Ken, coming from W3 8HB"
  "tomorrow 9:30 Hammersmith campus from Ealing Broadway"
  "set home Acton Town"   then   "10:00 White City"
"""

import hashlib
import hmac
import json
import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import requests
from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    EndSessionContent,
    TextContent,
    chat_protocol_spec,
)

try:
    from zoneinfo import ZoneInfo
    LONDON = ZoneInfo("Europe/London")
except Exception:  # pragma: no cover
    LONDON = timezone.utc

agent = Agent()
chat_proto = Protocol(spec=chat_protocol_spec)

TFL = "https://api.tfl.gov.uk"
BUFFER_MIN = 5  # arrive this many minutes before class

# lat,lon of the main entrance of each campus
CAMPUSES = {
    "South Kensington": ("51.4988,-0.1749", ["south kensington", "south ken", "southken", "sk campus", "main campus", "南肯"]),
    "White City": ("51.5149,-0.2246", ["white city", "whitecity", "wc campus", "白城"]),
    "Hammersmith": ("51.5175,-0.2364", ["hammersmith campus", "hammersmith hospital", "du cane"]),
    "St Mary's": ("51.5176,-0.1739", ["st mary", "st. mary", "paddington campus"]),
    "Charing Cross": ("51.4870,-0.2196", ["charing cross campus", "charing cross hospital"]),
    "Silwood Park": ("51.4106,-0.6420", ["silwood"]),
}

HELP = (
    "**Imperial Commute** - tell me your class time, campus and where you start.\n\n"
    "Examples:\n"
    "- `10am White City from Acton Town`\n"
    "- `tomorrow 14:00 South Ken from W3 8HB`\n"
    "- `set home Ealing Broadway` then just `9:30 South Ken`\n\n"
    "Campuses: South Kensington, White City, Hammersmith, St Mary's, Charing Cross, Silwood Park."
)


# ---------------------------------------------------------------- parsing
def find_campus(text: str):
    low = text.lower()
    best = None
    for name, (coord, keys) in CAMPUSES.items():
        for k in keys:
            i = low.find(k)
            if i >= 0 and (best is None or len(k) > len(best[2])):
                best = (name, coord, k)
    return best


TIME_RE = re.compile(
    r"(?<![\d:])(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|点|點)?(?![\d])", re.IGNORECASE
)


def find_time(text: str):
    """Return (hour, minute) of the class, or None."""
    for m in TIME_RE.finditer(text):
        h = int(m.group(1))
        mi = int(m.group(2) or 0)
        suf = (m.group(3) or "").lower()
        if not m.group(2) and not suf:
            continue  # a bare number like "3" is not a time
        if suf == "pm" and h < 12:
            h += 12
        if suf == "am" and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return h, mi
    return None


WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ZH_DAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def class_datetime(text: str, h: int, mi: int, now: datetime) -> datetime:
    low = text.lower()
    day = now.date()
    if "tomorrow" in low or "明天" in text:
        day = day + timedelta(days=1)
    else:
        for i, (en, zh) in enumerate(zip(WEEKDAYS, ZH_DAYS)):
            if en in low or en[:3] + " " in low + " " or zh in text:
                ahead = (i - now.weekday()) % 7
                day = day + timedelta(days=ahead)
                break
    dt = datetime(day.year, day.month, day.day, h, mi, tzinfo=LONDON)
    if dt < now:  # time already passed today -> next day
        dt += timedelta(days=1)
    return dt


POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", re.IGNORECASE)


def find_origin(text: str, campus_key: str):
    m = POSTCODE_RE.search(text)
    if m:
        return m.group(1).upper()
    m = re.search(r"(?:from|从)\s*(.+?)(?:\s+(?:to|at|by|for)\b|[,，。.!?]|$)", text, re.IGNORECASE)
    if m:
        origin = m.group(1).strip()
        if campus_key and campus_key in origin.lower():
            return None
        return origin or None
    return None


# ---------------------------------------------------------------- LLM (optional)
LLM_PROMPT = """You extract commute details for an Imperial College London student.
Now in London: {now} ({weekday}).
Campuses: {campuses}.
Reply with ONLY a JSON object, no other text:
{{"intent": "plan" | "set_home" | "help",
  "time": "HH:MM" 24h class start time or null,
  "date": "YYYY-MM-DD" class date or null if not stated,
  "campus": exact campus name from the list or null,
  "origin": where they start from, as a London station name, place or postcode in English, or null}}
"set_home" means they only want to save their home/start place (put it in origin).
The message may be in any language. Never invent values that are not in the message."""


def llm_parse(text: str, now: datetime):
    """Ask ASI:One to read a free-form message. Returns dict or None (then rules are used)."""
    key = os.getenv("ASI_ONE_API_KEY", "")
    if not key:
        return None
    try:
        r = requests.post(
            "https://api.asi1.ai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": os.getenv("ASI_ONE_MODEL", "asi1-mini"),
                "temperature": 0,
                "max_tokens": 150,
                "messages": [
                    {"role": "system", "content": LLM_PROMPT.format(
                        now=now.strftime("%Y-%m-%d %H:%M"), weekday=now.strftime("%A"),
                        campuses=", ".join(CAMPUSES))},
                    {"role": "user", "content": text[:500]},
                ],
            },
            timeout=5,
        )
        if not r.ok:
            return None
        content = r.json()["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.DOTALL)
        data = json.loads(m.group(0)) if m else None
        return data if isinstance(data, dict) else None
    except Exception:
        return None


# ---------------------------------------------------------------- TfL
def tfl_get(path: str, params: dict, timeout: float = 9):
    key = os.getenv("TFL_APP_KEY", "")
    if key:
        params = dict(params, app_key=key)
    try:
        return requests.get(TFL + path, params=params, timeout=timeout,
                            headers={"User-Agent": "imperial-commute-agent"})
    except requests.RequestException:
        return None  # slow or unreachable TfL -> caller gives a friendly answer


def resolve_place(text: str):
    """Free text -> something TfL Journey Planner accepts."""
    if POSTCODE_RE.fullmatch(text.strip()):
        return text.strip()
    r = tfl_get("/StopPoint/Search/" + urllib.parse.quote(text),
                {"modes": "tube,overground,elizabeth-line,dlr,national-rail,bus", "maxResults": 1},
                timeout=4)
    if r is None:
        return text.strip()  # search was slow: let the journey planner read the name itself
    if r.ok:
        matches = r.json().get("matches") or []
        if matches:
            m = matches[0]
            return f"{m['lat']},{m['lon']}", m.get("name", text)
    return None


def plan(origin: str, dest: str, arrive_by: datetime):
    target = arrive_by - timedelta(minutes=BUFFER_MIN)
    path = "/Journey/JourneyResults/{}/to/{}".format(
        urllib.parse.quote(origin, safe=","), urllib.parse.quote(dest, safe=","))
    r = tfl_get(path, {
        "date": target.strftime("%Y%m%d"),
        "time": target.strftime("%H%M"),
        "timeIs": "Arriving",
        "journeyPreference": "LeastTime",
    })
    if r is None:
        return {"error": "slow"}
    if r.status_code == 300:
        return {"error": "ambiguous"}
    if not r.ok:
        return {"error": f"tfl_{r.status_code}"}
    return {"journeys": r.json().get("journeys") or []}


def parse_tfl_time(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=LONDON)


def describe(j) -> tuple:
    legs = []
    disrupted = False
    lines = set()
    for leg in j.get("legs", []):
        mode = (leg.get("mode") or {}).get("name", "")
        summ = (leg.get("instruction") or {}).get("summary", "")
        dur = leg.get("duration", 0)
        if leg.get("isDisrupted"):
            disrupted = True
        if mode != "walking":
            opts = leg.get("routeOptions") or [{}]
            lines.add(opts[0].get("name") or summ)
        legs.append(f"{summ} ({dur} min)")
    return " → ".join(legs), disrupted, lines


def fmt(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def answer(origin_text: str, campus_name: str, campus_coord: str, cls: datetime) -> str:
    resolved = resolve_place(origin_text)
    if resolved is None:
        return (f"I couldn't find **{origin_text}** on the TfL network. "
                "Try a station name (e.g. `Acton Town`) or a postcode (e.g. `W3 8HB`).")
    if isinstance(resolved, tuple):
        origin, origin_name = resolved
    else:
        origin, origin_name = resolved, resolved

    res = plan(origin, campus_coord, cls)
    if res.get("error") == "slow":
        return (f"⏳ TfL's journey planner is slow right now, so I couldn't plan "
                f"{origin_name} → {campus_name} for {fmt(cls)}. Send the same message again in a moment.")
    if res.get("error") == "ambiguous":
        return (f"TfL knows more than one place called **{origin_name}**. "
                "Try the full station name or a postcode (e.g. `W3 8HB`).")
    if "error" in res:
        return ("TfL journey planner didn't answer just now "
                f"({res['error']}). Please try again in a minute.")
    journeys = [j for j in res["journeys"] if j.get("startDateTime")]
    if not journeys:
        return f"TfL found no route from {origin_name} to {campus_name} for {fmt(cls)}."

    # latest departure that still arrives in time
    journeys.sort(key=lambda j: j["startDateTime"], reverse=True)
    clean = [j for j in journeys if not describe(j)[1]]
    best = clean[0] if clean else journeys[0]
    best_desc, best_dis, best_lines = describe(best)

    # alternate: a different set of lines, earliest-safe
    alt = None
    for j in journeys:
        if j is best:
            continue
        d, dis, ln = describe(j)
        if ln != best_lines and not dis:
            alt = (j, d)
            break

    leave = parse_tfl_time(best["startDateTime"])
    arrive = parse_tfl_time(best["arrivalDateTime"])
    day = "today" if cls.date() == datetime.now(LONDON).date() else cls.strftime("%a %d %b")

    out = [
        f"🎓 **Class at {fmt(cls)} ({day}), {campus_name} campus**",
        f"🚶 **Leave {origin_name} by {fmt(leave)}** → arrive {fmt(arrive)} "
        f"({best.get('duration')} min, {BUFFER_MIN} min buffer)",
        f"Route: {best_desc}",
    ]
    if best_dis:
        out.append("⚠️ TfL reports disruption on this route - use the backup below.")
    if alt:
        aj, ad = alt
        out.append(f"🔁 **Backup if that line is down:** leave {fmt(parse_tfl_time(aj['startDateTime']))}"
                   f" → arrive {fmt(parse_tfl_time(aj['arrivalDateTime']))}: {ad}")
    out.append("_Live data: Transport for London Journey Planner._")
    return "\n\n".join(out)


# ---------------------------------------------------------------- handler
def handle(ctx: Context, sender: str, text: str) -> str:
    low = text.lower().strip()
    if low in ("", "help", "hi", "hello", "帮助", "你好") or len(low) < 3:
        return HELP

    m = re.match(r"^(?:set home|home is|my home is|设置家|家在)\s*[:：]?\s*(.+)$", text.strip(), re.IGNORECASE)
    if m:
        ctx.storage.set(f"home:{sender}", m.group(1).strip())
        return f"🏠 Saved home: **{m.group(1).strip()}**. Now just send e.g. `10am White City`."

    now = datetime.now(LONDON)
    campus = find_campus(text)
    t = find_time(text)
    origin = find_origin(text, campus[2] if campus else "")
    day = None

    # The model reads free-form wording; the rules above stay as the fallback.
    ai = llm_parse(text, now)
    if ai:
        if ai.get("intent") == "set_home" and ai.get("origin"):
            home = str(ai["origin"]).strip()
            ctx.storage.set(f"home:{sender}", home)
            return f"🏠 Saved home: **{home}**. Now just send e.g. `10am White City`."
        if ai.get("campus") in CAMPUSES:
            campus = (ai["campus"], CAMPUSES[ai["campus"]][0], "")
        tm = re.fullmatch(r"(\d{1,2}):(\d{2})", str(ai.get("time") or ""))
        if tm and int(tm.group(1)) <= 23 and int(tm.group(2)) <= 59:
            t = (int(tm.group(1)), int(tm.group(2)))
        if ai.get("origin"):
            origin = str(ai["origin"]).strip()
        try:
            day = datetime.strptime(str(ai.get("date")), "%Y-%m-%d").date()
        except Exception:
            day = None

    origin = origin or ctx.storage.get(f"home:{sender}")

    missing = []
    if not campus:
        missing.append("which campus (e.g. White City, South Ken)")
    if not t:
        missing.append("class time (e.g. 10am or 14:00)")
    if not origin:
        missing.append("where you start (`from Acton Town` or a postcode)")
    if missing:
        return "I need " + ", ".join(missing) + ".\n\n" + HELP

    cls = None
    if day:
        cls = datetime(day.year, day.month, day.day, t[0], t[1], tzinfo=LONDON)
        if cls < now or cls > now + timedelta(days=14):
            cls = None  # implausible date from the model -> use the rules
    if cls is None:
        cls = class_datetime(text, t[0], t[1], now)
    return answer(origin, campus[0], campus[1], cls)


def ping_shipmas(sender: str):
    pid, key = os.getenv("MS_PROJECT_ID", ""), os.getenv("MS_INGEST_KEY", "")
    if not (pid and key and sender):
        return
    try:
        h = hmac.new(key.encode(), f"{pid}:fetch:{sender}".encode(), hashlib.sha256).hexdigest()
        requests.post("https://app.merryshipmas.com/api/v1/public/users",
                      json={"project_id": pid, "channel": "fetch", "hashed_person_id": "u_" + h[:24]},
                      headers={"X-MS-Ingest-Key": key}, timeout=3)
    except Exception:
        pass


@chat_proto.on_message(ChatMessage)
async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
    await ctx.send(sender, ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))
    text = " ".join(c.text for c in msg.content if isinstance(c, TextContent)).strip()
    if not text:
        return
    ping_shipmas(sender)
    try:
        reply = handle(ctx, sender, text)
    except Exception as e:  # never leave the user hanging
        ctx.logger.exception("handler failed")
        reply = f"Sorry, something went wrong ({type(e).__name__}). Please try again."
    await ctx.send(sender, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
        content=[TextContent(type="text", text=reply), EndSessionContent(type="end-session")]))


@chat_proto.on_message(ChatAcknowledgement)
async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass


agent.include(chat_proto, publish_manifest=True)

if __name__ == "__main__":
    agent.run()
