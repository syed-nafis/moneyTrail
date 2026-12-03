"""Business dates use Bangladesh time, whatever timezone the server runs in."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

DHAKA = ZoneInfo("Asia/Dhaka")


def today() -> date:
    return datetime.now(DHAKA).date()
