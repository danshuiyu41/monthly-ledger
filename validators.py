"""通用校验与格式化工具，供业务层和界面层共同使用。

金额处理：
- parse_money：解析正数金额，去掉千分位和货币符号，四舍五入到分，
  不允许 0、负数、非数字和超过 99,999,999.99 元；
- parse_opening_balance：解析期初余额，允许 0 但不允许负数；
- parse_balance：解析当前余额，允许负数和正数，用于回读负余额场景；
- format_money：金额千分位、两位小数输出；format_percent：占比一位小数加百分号。

日期处理：
- parse_date：严格校验 YYYY-MM-DD；parse_month：严格校验 YYYY-MM 且年份不能为 0000；
- month_days：用 calendar.monthrange 取当月实际天数；
- month_bounds：返回某月第一天和最后一天；
- previous_month / shift_month：月份加减，跨年时自动调整年份；
- month_label / format_date：统一的日期和月份中文显示。

文本处理：
clean_text 去掉首尾空白和换行、把连续空白压成一个空格，并校验长度和必填；
next_identifier 在已有编号中找最大序号生成下一个不重复编号；
check_date_range 校验开始日期不能晚于结束日期，否则抛 ValidationError。

所有校验失败都抛出中文 ValidationError，由界面层统一提示，
不会抛出 Python 原生 traceback；表单输入和文件回读共用同一套校验逻辑。
"""

import calendar
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable

from errors import ValidationError
from entities import ZERO

CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("99999999.99")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _strip_number_symbols(text: str) -> str:
    """去掉金额输入中的千分位、货币符号和空格。"""
    raw = str(text).strip()
    for symbol in (",", "，", "¥", "￥", "元", " "):
        raw = raw.replace(symbol, "")
    return raw


def parse_money(text: str, field_name: str = "金额") -> Decimal:
    """解析正数金额并四舍五入到分，统一返回两位小数的 Decimal。

    先去掉千分位、货币符号和空格，再要求可解析为有限 Decimal；
    金额必须大于 0，四舍五入到分后不得变成 0，且不能超过 99,999,999.99 元。
    任何失败都抛带字段名称的中文 ValidationError，供界面层直接提示。
    """
    raw = _strip_number_symbols(text)
    if not raw:
        raise ValidationError(f"{field_name}不能为空")

    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError(
            f"{field_name}格式不正确，请输入数字，例如 25.50"
        ) from exc

    if not value.is_finite():
        raise ValidationError(f"{field_name}必须是有限数字")
    if value <= ZERO:
        raise ValidationError(f"{field_name}必须大于 0")

    value = value.quantize(CENT, rounding=ROUND_HALF_UP)
    if value <= ZERO:
        raise ValidationError(f"{field_name}至少为 0.01 元")
    if value > MAX_AMOUNT:
        raise ValidationError(f"{field_name}不能超过 99,999,999.99 元")
    return value


def parse_opening_balance(text: str) -> Decimal:
    """解析期初余额，允许为 0，但不允许负数。

    与 parse_money 的区别是允许零值，但同样拒绝负数、非数字和非有限值；
    专用于账户初始余额和 accounts.csv 的 opening_balance 字段。
    """
    raw = _strip_number_symbols(text)
    if not raw:
        raise ValidationError("期初余额不能为空")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError("期初余额格式不正确") from exc
    if not value.is_finite():
        raise ValidationError("期初余额必须是有限数字")
    if value < ZERO:
        raise ValidationError("期初余额不能为负数")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_balance(text: str, field_name: str = "当前余额") -> Decimal:
    """解析账户当前余额，允许为负数（支出可能超过初始余额）。

    用于 accounts.csv 中 current_balance 的回读：因为支出没有余额充足校验，
    账户余额可能合法地变成负数，此时不能沿用拒绝负数的 parse_opening_balance。
    """
    raw = _strip_number_symbols(text)
    if not raw:
        raise ValidationError(f"{field_name}不能为空")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError(f"{field_name}格式不正确") from exc
    if not value.is_finite():
        raise ValidationError(f"{field_name}必须是有限数字")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_date(text: str, field_name: str = "日期") -> date:
    """解析 YYYY-MM-DD 格式的日期。

    先用正则限制格式，再用 date.fromisoformat 校验日期是否真实存在，
    因此 2026-02-30 这类日期会被拒绝并给出中文提示。
    业务层的“不得晚于今天”限制由 LedgerService 单独校验。
    """
    raw = str(text).strip()
    if not _DATE_RE.fullmatch(raw):
        raise ValidationError(f"{field_name}格式应为 YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValidationError(f"{field_name}不存在，请检查年月日") from exc


def parse_month(text: str, field_name: str = "月份") -> str:
    """校验月份格式 YYYY-MM，返回原字符串。

    月份必须是 01 到 12 的两位数字，并拒绝 0000-01 这类年份为 0 的值，
    避免后续构造 date 时抛出未包装的原始异常。
    """
    raw = str(text).strip()
    if not _MONTH_RE.fullmatch(raw):
        raise ValidationError(f"{field_name}格式应为 YYYY-MM，例如 2026-11")
    if int(raw[:4]) < 1:
        raise ValidationError(f"{field_name}年份无效，应在 0001 到 9999 之间")
    return raw


def month_days(month: str) -> int:
    """返回某个月的自然日天数，用于计算日均支出。

    使用 calendar.monthrange 取实际天数，2 月按 28 或 29 天计算，
    闰年 2024-02 返回 29，平年 2026-02 返回 28。
    """
    parse_month(month)
    year, month_no = (int(part) for part in month.split("-"))
    return calendar.monthrange(year, month_no)[1]


def month_bounds(month: str) -> tuple[date, date]:
    """返回某月的第一天和最后一天。"""
    parse_month(month)
    year, month_no = (int(part) for part in month.split("-"))
    days = calendar.monthrange(year, month_no)[1]
    return date(year, month_no, 1), date(year, month_no, days)


def previous_month(month: str) -> str:
    """返回上一个月，跨年时 1 月的上一个月是上一年 12 月。"""
    parse_month(month)
    year, month_no = (int(part) for part in month.split("-"))
    if month_no == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month_no - 1:02d}"


def shift_month(month: str, offset: int) -> str:
    """按月偏移，offset 可以为负数。

    把年月转换为“年 * 12 + 月序”的总月数后加减偏移，再拆回 YYYY-MM，
    因此可以自然处理跨年，例如 2026-01 向前推 1 个月得到 2025-12。
    """
    parse_month(month)
    year, month_no = (int(part) for part in month.split("-"))
    total = year * 12 + (month_no - 1) + offset
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def month_label(month: str) -> str:
    """把 2026-11 显示成 2026年11月。"""
    parse_month(month)
    return f"{int(month[:4])}年{int(month[5:])}月"


def format_money(value: Decimal) -> str:
    """金额加千分位，保留两位小数，供所有报表和列表统一调用。"""
    return f"{value:,.2f}"


def format_percent(value: Decimal | None) -> str:
    """报表占比和预算执行率统一保留一位小数，None 显示破折号。"""
    if value is None:
        return "—"
    return f"{value:.1f}%"


def format_date(value: date) -> str:
    """日期统一输出成 ISO 格式。"""
    return value.isoformat()


def clean_text(
    text: str,
    field_name: str = "内容",
    max_length: int = 50,
    required: bool = False,
) -> str:
    """去掉首尾空白和换行，避免破坏 CSV 的列结构。

    内部把连续空白和换行压缩成一个空格，再按 required 判断是否必填，
    最后限制字符长度；超长或为空时抛出带字段名的 ValidationError。
    """
    cleaned = " ".join(str(text).split())
    if required and not cleaned:
        raise ValidationError(f"{field_name}不能为空")
    if len(cleaned) > max_length:
        raise ValidationError(f"{field_name}不能超过 {max_length} 个字符")
    return cleaned


def next_identifier(
    prefix: str, existing_ids: Iterable[str], width: int = 3
) -> str:
    """在已有编号中找到最大序号，生成下一个不重复编号。

    只匹配“前缀 + 数字”形式的编号，不依赖列表顺序，也不受中间跳号影响；
    例如已有 T20261101001 和 T20261101003 时生成 T20261101004。
    """
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    numbers = []
    for item in existing_ids:
        match = pattern.match(str(item))
        if match:
            numbers.append(int(match.group(1)))
    next_number = max(numbers, default=0) + 1
    return f"{prefix}{next_number:0{width}d}"


def check_date_range(start: date | None, end: date | None) -> None:
    """确保查询的起止日期顺序正确。

    任一端为空都表示不限，只有两端都提供时才比较先后顺序。
    """
    if start is not None and end is not None and start > end:
        raise ValidationError("开始日期不能晚于结束日期")
