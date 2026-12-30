# SPDX-License-Identifier: GPL-3.0-or-later
"""Past prints from klippy.log, for the first learning and for tests.

Written for the Snapmaker U1's log, whose lines begin with the date and time
("11-08 09:40:37.847:"). Stock Klipper's lines have no time: such a log
gives nothing."""

import re
from typing import Any, Dict, Iterable, Iterator, List, NamedTuple, Optional
from typing import Union

from ..core import events as ev
from ..core.job import TOOL_CHANGE

RX_TIME = re.compile(
    r"(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)\.(\d{3}):(.*)", re.S)
RX_START = re.compile(r"Starting SD card print, file: (.+), position (\d+)")
RX_EXIT = re.compile(r"Exiting SD card print.*file_position=(\d+)")
RX_PLACE = re.compile(r"\bsd_pos=(\d+)")
RX_ACTION = re.compile(r"Success: (?:Set action code|Changed main state to "
                       r"\w+ with action) (\w+)")
RX_SWITCH = re.compile(r"(extruder\d*) -> (extruder\d*)$")
MOST_LINE = 4096
IDLE = "IDLE"

# The U1 says what it is doing (an "action"); these are the same steps as
# the commands in its files
COMMANDS = {
    "BED_PREHEATING": "BED_MESH_CALIBRATE",
    "BED_PRESCANNING": "BED_MESH_CALIBRATE",
    "BED_LEVELING": "BED_MESH_CALIBRATE",
    "DETECT_PLATE": "DETECT_BED_PLATE",
    "PRINT_BED_DETECTING": "DEFECT_DETECTION_DETECT_BED",
    "PRINT_SWITCH_CHECKING": "SM_PRINT_CHECK_SWITCH_EXTRUDER",
    "PRINT_AUTO_FEEDING": "SM_PRINT_AUTO_FEED",
    "PRINT_PREEXTRUDING": "SM_PRINT_PREEXTRUDE",
    "PREHEAT_CHAMBER": "WAIT_CHAMBER_TEMP"}
RX_FLOW = re.compile(r"EXTRUDER\d*_FLOW_CALIBRATING$")


class LoggedJob(NamedTuple):
    file: str
    whole: bool             # seen from its start to its end
    events: List[tuple]     # for row_from_events
    size: int               # the last place in the file that was seen


def command(action: str) -> str:
    if RX_FLOW.match(action):
        return "SM_PRINT_FLOW_CALIBRATE"
    return COMMANDS.get(action, action)


def _days(year: int, month: int, day: int) -> int:
    """Days since 1970. (Not Python's calendar: it brings
    others along, half a megabyte of a small printer's memory.)"""
    if month < 3:
        year, month = year - 1, month + 12
    return 365 * year + year // 4 - year // 100 + year // 400 \
        + (153 * month - 457) // 5 + day - 719469


class _Clock:
    def __init__(self, year: int) -> None:
        self.year, self.last = year, 0.

    def at(self, m: Any) -> Optional[float]:
        month, day, h, mi, s, ms = (int(x) for x in m.groups()[:6])
        if not (1 <= month <= 12 and 1 <= day <= 31 and h < 24):
            return None

        def when(year: int) -> float:
            return _days(year, month, day) * 86400. + h * 3600 + mi * 60 \
                + s + ms / 1000
        t = when(self.year)
        if t < self.last - 300 * 86400:         # (New Year)
            self.year += 1
            t = when(self.year)
        self.last = t
        return t


def jobs_in_log(lines: Iterable[Union[str, bytes]], year: int
                ) -> Iterator[LoggedJob]:
    """Each print in the log, oldest line first; several log files can be
    chained. `year`: of the first line, which doesn't say."""
    clock = _Clock(year)
    cur: Optional[Dict[str, Any]] = None

    def close(job: Dict[str, Any], whole: bool) -> LoggedJob:
        return LoggedJob(job["file"], whole, job["events"], job["place"])

    for line in lines:
        if isinstance(line, bytes):
            line = line[:MOST_LINE].decode("utf-8", "replace")
        line = line[:MOST_LINE].rstrip("\r\n")
        if "Starting Klippy" in line:
            if cur:
                cur["events"].append((cur["last"], ev.CANCEL))
                yield close(cur, False)
                cur = None
            continue
        m = RX_TIME.match(line)
        t = clock.at(m) if m else None
        if m is None or t is None:
            continue
        text = m[7]
        s = RX_START.match(text)
        if s:
            name, place = s[1].split("gcodes/")[-1], int(s[2])
            if cur and place > 0 and cur["paused"] and cur["file"] == name:
                # (the printer has heated and primed again by now)
                cur["events"].append((t, ev.CONTINUE))
                cur["paused"] = False
                continue
            if cur:
                cur["events"].append((cur["last"], ev.CANCEL))
                yield close(cur, False)
            cur = dict(file=name, place=place, paused=False, last=t,
                       doing=None, switch=False, done=False, events=[
                           (t, ev.START)] if place == 0 else [])
            continue
        if cur is None:
            continue
        cur["last"] = t
        found = cur["events"]
        if text.startswith("Stats "):
            p = RX_PLACE.search(text)
            if p and not cur["paused"] and int(p[1]) != cur["place"]:
                cur["place"] = int(p[1])
                found.append((t, ev.POSITION, cur["place"]))
            elif p and not found[1:]:
                found.append((t, ev.POSITION, int(p[1])))
        elif text.startswith("Finished SD card print"):
            found.append((t, ev.FINISH))
            cur["done"] = True
        elif text.startswith("Exiting SD card print"):
            if cur["done"]:
                yield close(cur, bool(found) and found[0][1] == ev.START)
                cur = None
            else:
                found.append((t, ev.PAUSE))
                cur["paused"] = True
        elif text.startswith("Success: "):
            a = RX_ACTION.match(text)
            if a:
                _action(cur, command(a[1]), t)
        elif text.startswith("extruder"):
            if RX_SWITCH.match(text):
                x = RX_SWITCH.match(text)
                cur["switch"] = bool(x) and x[1] != x[2]
                if cur["switch"]:
                    found.append((t, ev.BEGIN, TOOL_CHANGE))
        elif text.startswith("Activating extruder") and cur["switch"]:
            cur["switch"] = False
            found.append((t, ev.DONE, TOOL_CHANGE))
    if cur:
        cur["events"].append((cur["last"], ev.CANCEL))
        yield close(cur, False)


def _action(cur: Dict[str, Any], name: str, t: float) -> None:
    doing: Optional[str] = cur["doing"]
    if doing == name:
        return                      # (a mesh says three things on its way)
    if doing is not None:
        cur["events"].append((t, ev.DONE, doing))
    cur["doing"] = None if name == IDLE else name
    if name != IDLE:
        cur["events"].append((t, ev.BEGIN, name))


