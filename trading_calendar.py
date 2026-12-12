# -*- coding: utf-8 -*-
"""
A 股交易日判定
==============
规则：周末必休市（注意：国内调休上班的周六/周日，股市同样休市）；
      法定节假日及交易所临时休市日不触发任务。

判定优先级（逐级降级，避免单一依赖失效导致误触发）：
  1. 用户自定义覆盖文件 holidays.json / trading_days.json（最高优先级，可修正临时休市）
  2. exchange_calendars 的 XSHG（上交所）交易日历 —— 最准确，含节假日与调休
  3. chinese_calendar 库（仅识别法定节假日）
  4. 兜底：仅按周一至周五判断，并通过日志明确提示"降级为粗略判定"
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Tuple

from config import BASE_DIR, TZ


class TradingCalendar:
    def __init__(self, base_dir: Path = BASE_DIR):
        self.base_dir = Path(base_dir)
        # 自定义覆盖：添加休市日 / 添加交易日（用于临时通知未及时同步到库的情况）
        self._extra_holidays = self._load_date_set("holidays.json")
        self._extra_sessions = self._load_date_set("trading_days.json")
        self._xshg = None
        self._chinese_calendar = None
        self.degraded_reason = ""

        try:
            import exchange_calendars as xcals  # type: ignore

            self._xshg = xcals.get_calendar("XSHG")
        except Exception as exc:  # 库未安装或初始化失败
            self.degraded_reason = f"exchange_calendars 不可用（{type(exc).__name__}）"

        if self._xshg is None:
            try:
                import chinese_calendar  # type: ignore

                self._chinese_calendar = chinese_calendar
            except Exception:
                self.degraded_reason += "；chinese_calendar 也不可用，将按工作日粗略判定"

    def _load_date_set(self, filename: str) -> set[str]:
        """读取用户自定义的日期覆盖列表，格式：["2026-10-01", ...]"""
        path = self.base_dir / filename
        if not path.exists():
            return set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {str(x) for x in data}
        except Exception:
            # 配置文件损坏时不影响主流程，只当作没有覆盖
            return set()

    def check(self, day: date | None = None) -> Tuple[bool, str]:
        """
        返回 (是否交易日, 判定依据说明)。
        day 为 None 时使用北京时间"今天"。
        """
        if day is None:
            day = datetime.now(TZ).date()
        iso = day.isoformat()

        # 用户覆盖优先
        if iso in self._extra_holidays:
            return False, "用户自定义休市日（holidays.json）"
        if iso in self._extra_sessions:
            return True, "用户自定义交易日（trading_days.json）"

        # 周末无条件休市
        if day.weekday() >= 5:
            return False, "周末休市（调休上班日股市同样休市）"

        # 首选：上交所官方交易日历
        if self._xshg is not None:
            try:
                import pandas as pd  # type: ignore

                is_session = bool(self._xshg.is_session(pd.Timestamp(day)))
                return is_session, "exchange_calendars XSHG 交易日历"
            except Exception as exc:
                self.degraded_reason = f"XSHG 判定异常：{type(exc).__name__}"

        # 次选：中国法定节假日库
        if self._chinese_calendar is not None:
            try:
                is_holiday = self._chinese_calendar.is_holiday(day)
                if is_holiday:
                    return False, "法定节假日（chinese_calendar）"
                return True, "工作日且非法定节假日（chinese_calendar 粗略判定）"
            except Exception:
                pass

        # 兜底
        return True, "仅按周一至周五判定（降级模式）" + (
            f"：{self.degraded_reason}" if self.degraded_reason else ""
        )
