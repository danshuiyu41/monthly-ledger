"""界面层的文本排版：月度报表、月度汇总、趋势和日历热力图。

排版原则：
1. 所有报表行宽度不超过 80 个字符，中英文按显示宽度对齐；
2. 金额统一右对齐、千分位、两位小数，占比保留一位小数并带百分号；
3. 分类构成用字符条形图，条形长度按占比等比缩放，非零占比至少一格；
4. 预算超支项用感叹号醒目标记，并输出超支金额；
5. 月报按题目要求输出八项指标，指标开关关闭时显示已关闭说明；
6. 无流水的月份只返回“该月无记账数据”，不输出其他内容；
7. 同一月份重复生成时，除生成时间外文本内容保持完全一致。

主要排版函数：
- format_monthly_report：完整月报，包含八项指标和附加异常提醒；
- format_summary：月度汇总和预算控制菜单使用的精简版面；
- format_trend：近几个月收入、支出、结余字符柱状趋势；
- format_calendar_heatmap：按星期排列的日历支出热力图；
- format_budget_status：记账后即时显示的预算状态。

本模块只负责把 ReportService 的结果排版成文本，不重新计算任何指标；
宽度计算和补空格工具来自 views_common。
"""

from decimal import Decimal

from entities import HeatmapDay, MonthlyReport, TrendPoint
from validators import (
    format_money,
    format_percent,
    month_bounds,
    month_days,
    month_label,
)
from views_common import LINE, THIN_LINE, clip_text, pad_text

BAR_WIDTH = 18
TREND_BAR_WIDTH = 24
WEEKDAY_NAMES = ("一", "二", "三", "四", "五", "六", "日")
HEATMAP_SYMBOLS = ("□", "░", "▒", "▓", "█")


def category_table(report: MonthlyReport) -> list[str]:
    """支出分类构成：金额、占比和字符条形图三列对齐。"""
    if not report.category_shares:
        return ["  本月无支出。"]
    lines = [
        "  排名  "
        + pad_text("一级分类", 12)
        + pad_text("金额(元)", 12, "right")
        + pad_text("占比", 7, "right")
        + "  构成"
    ]
    for index, share in enumerate(report.category_shares, start=1):
        lines.append(_composition_row(index, share))
    total = sum(
        (item.percent for item in report.category_shares), Decimal("0.0")
    )
    lines.append(
        "  合计  "
        + pad_text("", 12)
        + pad_text(format_money(report.expense), 12, "right")
        + pad_text(format_percent(total), 7, "right")
    )
    return lines


def _composition_row(index: int, share) -> str:
    """分类条形图长度按占比映射，非零分类至少显示一格。"""
    bar_length = int(share.percent / Decimal("100") * BAR_WIDTH)
    bar = "█" * max(1, bar_length) if share.percent > 0 else ""
    return (
        f"  {index:>4}  "
        + pad_text(clip_text(share.name, 12), 12)
        + pad_text(format_money(share.amount), 12, "right")
        + pad_text(format_percent(share.percent), 7, "right")
        + "  "
        + bar
    )


def _ranking_lines(report: MonthlyReport) -> list[str]:
    """支出排行只取前 5 个二级分类，金额降序。"""
    if not report.second_level_top5:
        return ["  本月无支出。"]
    lines = ["  序号  " + pad_text("二级分类", 22) + pad_text("金额(元)", 12, "right")]
    for index, share in enumerate(report.second_level_top5, start=1):
        lines.append(
            f"  {index:>4}  "
            + pad_text(clip_text(share.name, 22), 22)
            + pad_text(format_money(share.amount), 12, "right")
        )
    return lines


def _budget_lines(report: MonthlyReport) -> list[str]:
    """预算执行：总预算概况加上各分类预算的已用、执行率和超支额。"""
    if report.budget is None and not report.category_budget_statuses:
        return ["  未设置预算。"]
    lines = []
    if report.budget is not None:
        lines.extend(_total_budget_lines(report))
    if not report.category_budget_statuses:
        lines.append("  未设置分类预算。")
    for item in report.category_budget_statuses:
        lines.append(_category_budget_line(item))
    return lines


def _total_budget_lines(report: MonthlyReport) -> list[str]:
    """总预算一行展示，剩余为负时改写成超支金额。"""
    used = format_money(report.expense)
    budget = format_money(report.budget)
    if report.budget_over_amount and report.budget_over_amount > 0:
        tail = f"超支 {format_money(report.budget_over_amount)} 元"
    else:
        tail = f"剩余 {format_money(report.budget_remaining)} 元"
    return [
        f"  总预算 {pad_text(budget, 10, 'right')} 元  "
        f"已用 {pad_text(used, 10, 'right')} 元  {tail}  "
        f"执行率 {format_percent(report.budget_execution)}"
    ]


def _category_budget_line(item) -> str:
    """分类预算超支项用感叹号醒目标记，并给出超支金额。"""
    head = (
        "  "
        + pad_text(clip_text(item.category_name, 10), 10)
        + pad_text(f"预算 {format_money(item.budget_amount)}", 17)
        + pad_text(f"已用 {format_money(item.spent_amount)}", 17)
        + pad_text(f"执行 {format_percent(item.execution_pct)}", 14)
    )
    if item.is_over:
        return head + f"  ! 超支 {format_money(item.over_amount)}"
    return head + f"  剩余 {format_money(item.budget_amount - item.spent_amount)}"


def format_budget_status(report: MonthlyReport) -> str:
    """界面在记账后即时显示预算状态。"""
    return "\n".join(_budget_lines(report))


def _mom_lines(report: MonthlyReport) -> list[str]:
    """环比变化显示增减额和增长率，无上月数据时明确标注。"""
    if report.previous_expense is None:
        return ["  无对比数据（上月无流水）。"]
    if report.previous_expense == 0:
        return ["  无对比数据（上月无支出）。"]
    amount = report.expense_change_amount or Decimal("0.00")
    if amount == 0:
        return ["  本月支出与上月持平（0.0%）。"]
    direction = "增加" if amount > 0 else "减少"
    percent = report.expense_change_pct or Decimal("0.0")
    sign = "+" if amount > 0 else "-"
    return [
        f"  本月支出较上月{direction} {format_money(abs(amount))} 元"
        f"（{sign}{abs(percent):.1f}%）。"
    ]


def _stat_line(index: int, label: str, value: str) -> str:
    """指标行的金额右对齐，并在末尾追加单位。"""
    return (
        f"{index}. "
        + pad_text(label, 10)
        + pad_text(value, 14, "right")
        + " 元"
    )


def _overview_lines(report: MonthlyReport) -> list[str]:
    """前四项指标：收入、支出、结余、日均支出。"""
    rows = [
        (1, "总收入", format_money(report.income)),
        (2, "总支出", format_money(report.expense)),
        (
            3,
            "本月结余",
            f"{'-' if report.balance < 0 else ''}"
            f"{format_money(abs(report.balance))}",
        ),
        (4, "日均支出", format_money(report.daily_average)),
    ]
    return [
        _stat_line(index, label, value)
        for index, label, value in rows
    ]


def format_monthly_report(report: MonthlyReport) -> str:
    """按题目要求生成 80 列以内的月度报表文本。"""
    if report.active_count == 0:
        return "该月无记账数据"
    start, end = month_bounds(report.month)
    lines = [
        LINE,
        f"{month_label(report.month)} 个人收支报表",
        LINE,
        f"统计区间：{start.isoformat()} 至 {end.isoformat()}",
        f"有效流水：{report.active_count} 笔（收入 {report.income_count}，"
        f"支出 {report.expense_count}，转账 {report.transfer_count}）",
        THIN_LINE,
        "【八项指标】",
    ]
    lines.extend(_overview_lines(report))
    lines.extend(_indicator_sections(report))
    lines.append(THIN_LINE)
    lines.append(f"生成时间：{report.generated_at}")
    lines.append(LINE)
    return "\n".join(lines)


def _indicator_sections(report: MonthlyReport) -> list[str]:
    """后四项指标：分类构成、排行、预算执行和环比。"""
    lines = ["5. 支出分类构成"]
    lines.extend(category_table(report))
    lines.append("6. 支出排行（前5个二级分类）")
    lines.extend(_ranking_lines(report))
    lines.append("7. 预算执行")
    lines.extend(_budget_lines(report))
    lines.append("8. 环比变化")
    lines.extend(_mom_lines(report))
    return lines


def format_summary(report: MonthlyReport) -> str:
    """月度汇总菜单使用的精简版面，保留分类构成和预算提示。"""
    if report.active_count == 0:
        return "该月无记账数据"
    lines = [
        LINE,
        f"{month_label(report.month)} 月度汇总",
        LINE,
        f"总收入：{format_money(report.income)} 元",
        f"总支出：{format_money(report.expense)} 元",
        f"本月结余：{format_money(report.balance)} 元",
        THIN_LINE,
        "支出分类构成",
    ]
    lines.extend(category_table(report))
    lines.extend(_budget_lines(report))
    return "\n".join(lines)


def _bar(value: Decimal, maximum: Decimal) -> str:
    """按最大值等比生成趋势字符柱。"""
    if maximum <= 0 or value <= 0:
        return ""
    length = int(value * Decimal(TREND_BAR_WIDTH) / maximum)
    return "█" * max(1, length)


def _change_text(value: Decimal | None) -> str:
    """环比变化保留一位小数，无法计算时显示破折号。"""
    if value is None:
        return "—"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.1f}%"


def format_calendar_heatmap(
    points: list[HeatmapDay], month: str
) -> str:
    """生成按星期排列的日历支出热力图，整行宽度不超过 80 列。"""
    lines = [
        LINE,
        f"{month_label(month)} 每日支出热力图",
        THIN_LINE,
        "图例：□ 无支出　░ 低　▒ 中　▓ 高　█ 很高",
        "  " + "".join(pad_text(name, 8) for name in WEEKDAY_NAMES),
    ]
    # 月初第一天的 weekday() 为 0 表示周一，前面补空格对齐星期列。
    first_weekday = points[0].day.weekday() if points else 0
    cells = [pad_text("", 8) for _ in range(first_weekday)]
    for point in points:
        level = max(0, min(len(HEATMAP_SYMBOLS) - 1, point.level))
        cells.append(pad_text(f"{point.day.day:02d}{HEATMAP_SYMBOLS[level]}", 8))
    for index in range(0, len(cells), 7):
        lines.append("  " + "".join(cells[index : index + 7]))
    lines.append(THIN_LINE)
    total = sum((item.amount for item in points), Decimal("0.00"))
    lines.append(f"当月支出合计：{format_money(total)} 元")
    peak = max(points, key=lambda item: item.amount, default=None)
    if peak is not None and peak.amount > 0:
        lines.append(
            f"最高消费日：{peak.day.isoformat()} "
            f"{format_money(peak.amount)} 元"
        )
    else:
        lines.append("当月无支出记录。")
    return "\n".join(lines)


def format_trend(points: list[TrendPoint]) -> str:
    """生成近六个月收入、支出、结余三条字符柱状趋势。"""
    maximum = max(
        (
            max(item.income, item.expense, abs(item.balance))
            for item in points
        ),
        default=Decimal("0.00"),
    )
    lines = [
        LINE,
        f"近 {len(points)} 个月收入、支出、结余趋势",
        THIN_LINE,
        f"柱长按区间最大金额等比缩放，满格为 {TREND_BAR_WIDTH} 格。",
    ]
    for point in points:
        lines.extend(_trend_month_lines(point, maximum))
    return "\n".join(lines)


def _trend_month_lines(point: TrendPoint, maximum: Decimal) -> list[str]:
    """一个月份显示收入、支出、结余三行，每行都有金额、柱和环比。"""
    return [
        f"{point.month}  收入 {format_money(point.income)} 元  "
        f"{pad_text(_bar(point.income, maximum), TREND_BAR_WIDTH)}  "
        f"环比 {_change_text(point.income_change)}",
        f"          支出 {format_money(point.expense)} 元  "
        f"{pad_text(_bar(point.expense, maximum), TREND_BAR_WIDTH)}  "
        f"环比 {_change_text(point.expense_change)}",
        f"          结余 {format_money(point.balance)} 元  "
        f"{pad_text(_bar(abs(point.balance), maximum), TREND_BAR_WIDTH)}  "
        f"环比 {_change_text(point.balance_change)}",
    ]
