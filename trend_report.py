"""业务层：近几个月收入、支出、结余趋势聚合。

职责说明：
1. 按月份汇总全部有效流水，收入与支出分别累计；
2. 转账既不算收入也不算支出，只影响账户余额；
3. 每个月的三项金额都与上一个月比较，生成环比百分比；
4. 当上月金额为 0 时不进行除法运算，避免除零异常；
5. 统计月数默认读取 rules.json 的 recent_months，也可由调用方显式指定。

实现要点：
- 先一次性加载全部有效流水，再按“月份 + 收支类型”预汇总，
  避免每个月重复扫描明细文件；
- 月份列表使用 shift_month 生成，跨年时自动调整年份；
- 环比计算使用 Decimal 并四舍五入到一位小数，上月为 0 时返回 None，
  界面显示“—”；
- 输入月份格式通过 parse_month 严格校验，月份数不大于 0 时抛 ValidationError。

该模块只做数据聚合，不包含任何终端输出和排版逻辑，
界面层通过 ReportService.trend() 取得 TrendPoint 列表后自行渲染。
"""

from decimal import Decimal, ROUND_HALF_UP

from entities import ACTIVE, EXPENSE, INCOME, Record, TrendPoint, ZERO
from errors import ValidationError
from storage import DataStore
from validators import parse_month, previous_month, shift_month

# 百分比计算统一使用这两个常量，保证各报表口径一致。
HUNDRED = Decimal("100.0")
TENTH = Decimal("0.1")


def build_trend(
    store: DataStore,
    end_month: str,
    months: int | None = None,
) -> list[TrendPoint]:
    """生成截至 end_month 的近几个月收入、支出、结余趋势。

    参数：
        store: 数据层对象，用于读取 rules.json 和流水文件。
        end_month: 结束月份，格式 YYYY-MM。
        months: 统计月数；为 None 时读取 rules.json 的 recent_months。

    返回：
        按时间从早到晚排列的 TrendPoint 列表，每个月包含收入、支出、
        结余以及相对上一个月的环比百分比。
    """
    parse_month(end_month)
    if months is None:
        # 趋势月数外置在 rules.json 中，修改规则后无需改动代码。
        months = store.load_rules().recent_months
    if months <= 0:
        raise ValidationError("趋势月份数必须大于 0")

    # 生成从早到晚的月份列表，例如 2026-11 向前推 5 个月到 2026-06。
    month_list = [
        shift_month(end_month, offset)
        for offset in range(-(months - 1), 1)
    ]
    # 只统计有效流水，已删除的更正旧记录不能进入趋势。
    records = [
        item
        for item in store.load_records()
        if item.status == ACTIVE
    ]
    totals = _monthly_totals(records)
    return [_build_point(month, totals) for month in month_list]


def _build_point(
    month: str, totals: dict[str, tuple[Decimal, Decimal]]
) -> TrendPoint:
    """构造单个趋势点，并读取上一个月数据计算三项环比。

    收入、支出和结余分别与上月比较；如果整个月没有流水，
    totals 中没有该键时使用 (ZERO, ZERO)，保证空月份也会出现在趋势中。
    上月数据不在当前展示区间时仍然可以通过 totals 查到，不影响环比。
    """
    income, expense = totals.get(month, (ZERO, ZERO))
    # 上月数据即使不在当前展示区间，也要参与本月环比计算。
    prev_income, prev_expense = totals.get(
        previous_month(month), (ZERO, ZERO)
    )
    balance = income - expense
    return TrendPoint(
        month=month,
        income=income,
        expense=expense,
        balance=balance,
        income_change=_trend_change(income, prev_income),
        expense_change=_trend_change(expense, prev_expense),
        balance_change=_trend_change(
            balance, prev_income - prev_expense
        ),
    )


def _monthly_totals(
    records: list[Record],
) -> dict[str, tuple[Decimal, Decimal]]:
    """先按月份和类型汇总，避免趋势计算时反复扫描全部明细。

    使用列表 [收入, 支出] 作为临时累计容器，金额累加全部使用 Decimal；
    转账类型直接跳过，因此最后生成的月度合计只包含收入和支出。
    返回值为普通字典，每个月份对应一个不可变的二元组。
    """
    totals: dict[str, list[Decimal]] = {}
    for item in records:
        # 转账不进入趋势统计，只影响账户余额。
        if item.record_type not in (INCOME, EXPENSE):
            continue
        month = item.record_date.strftime("%Y-%m")
        pair = totals.setdefault(month, [ZERO, ZERO])
        index = 0 if item.record_type == INCOME else 1
        pair[index] += item.amount
    # 转成普通元组，避免调用方无意中修改内部累计值。
    return {month: (pair[0], pair[1]) for month, pair in totals.items()}


def _trend_change(current: Decimal, previous: Decimal) -> Decimal | None:
    """计算环比百分比，上月为 0 时返回 None（界面显示“—”）。

    计算公式为 (本月 - 上月) / 上月 * 100，保留一位小数并四舍五入；
    上月为 0 时不能做除数，返回 None 交给界面层显示破折号，
    而不是抛出除零异常中断整个趋势生成。
    """
    if previous == ZERO:
        return None
    return ((current - previous) / previous * HUNDRED).quantize(
        TENTH, rounding=ROUND_HALF_UP
    )
