"""业务层：日历热力图数据聚合（选做功能）。

功能说明：
1. 按自然日汇总指定月份的有效支出流水；
2. 收入、转账和已删除流水不计入每日支出；
3. 以当月最大单日支出为基准，把每日支出映射为 0 到 4 级强度；
4. 零支出日期固定为 0 级，非零支出至少为 1 级，便于在终端用字符区分。

分档口径：
设某日支出为 a、当月最大单日支出为 m（m > 0），则比例为 a / m，
乘以 4 后向上取整得到等级，并限制在 1 到 4 之间：
- 0：当日无支出；
- 1：0 < a / m <= 0.25；
- 2：0.25 < a / m <= 0.50；
- 3：0.50 < a / m <= 0.75；
- 4：0.75 < a / m <= 1.00。

返回值始终包含当月每一天（1 日到月末），长度为当月自然日天数，
便于视图层直接按星期排列日历网格。月份格式非法时由 parse_month
抛出中文 ValidationError。

这里只返回 HeatmapDay 列表，字符方块和日历网格由视图层负责排版，
保持“数据聚合”和“界面渲染”分离；热力图不影响月报八项指标。
"""

from decimal import Decimal, ROUND_CEILING

from entities import ACTIVE, EXPENSE, HeatmapDay, ZERO
from storage import DataStore
from validators import month_bounds, parse_month

# 热力图共有 0、1、2、3、4 五个等级，其中 0 表示无支出。
LEVEL_COUNT = 4


def build_calendar_heatmap(
    store: DataStore, month: str
) -> list[HeatmapDay]:
    """返回指定月份每一天的支出金额与强度等级。

    参数：
        store: 数据层对象，用于读取流水。
        month: 月份，格式 YYYY-MM。

    返回：
        从当月 1 日到月末的 HeatmapDay 列表，长度等于当月自然日天数。

    实现步骤：
    1. 用 month_bounds 取得当月第一天和最后一天，并校验月份格式；
    2. 扫描全部流水，只保留该月、有效且类型为支出的记录；
    3. 按日号累加 Decimal 金额，未出现支出的日期保持 0.00；
    4. 求当月最大单日支出，再逐日调用 _intensity_level 计算 0 到 4 级。
    """
    parse_month(month)
    start, end = month_bounds(month)

    # 先按“日号”聚合支出，日号范围为 1 到当月天数。
    daily_totals: dict[int, Decimal] = {}
    for record in store.load_records():
        # 热力图只看有效支出，转账和收入都不参与消费强度统计。
        if record.status != ACTIVE or record.record_type != EXPENSE:
            continue
        if start <= record.record_date <= end:
            day_no = record.record_date.day
            daily_totals[day_no] = (
                daily_totals.get(day_no, ZERO) + record.amount
            )

    maximum = max(daily_totals.values(), default=ZERO)
    days_in_month = (end - start).days + 1
    points = []
    for day_no in range(1, days_in_month + 1):
        amount = daily_totals.get(day_no, ZERO)
        points.append(
            HeatmapDay(
                day=start.replace(day=day_no),
                amount=amount,
                level=_intensity_level(amount, maximum),
            )
        )
    return points


def _intensity_level(amount: Decimal, maximum: Decimal) -> int:
    """按当月最大单日支出把金额分为 0 到 4 级。

    零支出固定返回 0；最大值不大于 0 时返回 1；其余情况计算比例并
    乘以 4 后向上取整，最终限制在 1 到 4 之间，保证非零支出至少有颜色。
    """
    if amount <= ZERO:
        return 0
    if maximum <= ZERO:
        return 1
    ratio = amount / maximum
    # 使用向上取整划分区间：任何非零支出至少显示 1 级，
    # 与当月最高支出相同的日期显示 4 级。
    scaled = (ratio * Decimal(LEVEL_COUNT)).to_integral_value(
        rounding=ROUND_CEILING
    )
    return max(1, min(LEVEL_COUNT, int(scaled)))
