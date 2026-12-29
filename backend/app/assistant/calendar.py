"""Supply local calendar facts without exposing a store's data or chat history."""

import re
from datetime import UTC, datetime, timedelta
from unicodedata import normalize
from zoneinfo import ZoneInfo

_DAYS = {"前天": -2, "昨天": -1, "今天": 0, "明天": 1, "后天": 2}
_QUESTION = re.compile(
    r"(?:(?:请问|问一下|请告诉我|告诉我),?)?"
    r"(?:(?P<day>前天|昨天|今天|明天|后天|现在)(?:是)?"
    r"(?:星期几|周几|礼拜几|几号|多少号|几月几[号日]|几月多少号|几月|什么日期)"
    r"|星期几|周几|礼拜几"
    r"|(?:今天的?|当前)日期(?:是什么|是多少)?"
    r"|(?P<time>(?:现在|当前)(?:时间)?(?:是)?几点(?:钟|几分)?))"
    r"(?:了|呀|啊|呢|吗)?"
)


def calendar_facts(question: str, created_at: datetime, timezone: str) -> dict | None:
    # Full matching keeps requests like “今天周几，营业额多少” on the normal agent path.
    text = re.sub(r"\s+", "", normalize("NFKC", question)).rstrip("?!。.")
    match = _QUESTION.fullmatch(text)
    if not match:
        return None
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    now = created_at.astimezone(ZoneInfo(timezone))
    if match["time"]:
        return {"门店当地时间": now.strftime("%H:%M")}
    day = match["day"] or "今天"
    if day == "现在":
        day = "今天"
    date = now.date() + timedelta(days=_DAYS[day])
    weekday = "一二三四五六日"[date.weekday()]
    return {"相对日期": day, "日期": date.isoformat(), "星期": "星期" + weekday}
