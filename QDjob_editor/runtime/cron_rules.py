"""网页调度与独立执行服务共享的定时规则，不加载网页应用。"""

DISABLE_MARK = ".qdjob_schedule_disabled"


def _match_field(field, value, min_v, max_v):
    if field == "*":
        return True
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            if not s.isdigit():
                continue
            step = int(s) or 1
        if part == "*":
            lo, hi = min_v, max_v
        elif "-" in part:
            a, b = part.split("-", 1)
            if not (a.isdigit() and b.isdigit()):
                continue
            lo, hi = int(a), int(b)
        elif part.isdigit():
            lo = hi = int(part)
        else:
            continue
        if lo <= value <= hi and (value - lo) % step == 0:
            return True
    return False


def match_cron(expr, now):
    """判断给定时间是否匹配 cron 表达式（支持 *、a-b、a,b、*/n、a/n）。"""
    parts = (expr or "").split()
    if len(parts) != 5:
        return False
    minute, hour, dom, mon, dow = parts
    cron_dow = (now.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> cron Sun=0..Sat=6
    return (
        _match_field(minute, now.minute, 0, 59)
        and _match_field(hour, now.hour, 0, 23)
        and _match_field(dom, now.day, 1, 31)
        and _match_field(mon, now.month, 1, 12)
        and _match_field(dow, cron_dow, 0, 6)
    )
