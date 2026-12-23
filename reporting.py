"""业务层：八项月度指标、分类排行、预算执行和附加报表入口。

ReportService 是报表数据的唯一入口，所有数字都从有效流水重新聚合，
不保存中间统计值，保证任何月份都能从原始明细复算一致。

八项指标口径：
1. 总收入：当月有效收入流水金额之和，转账不计入；
2. 总支出：当月有效支出流水金额之和，转账不计入；
3. 本月结余：总收入减总支出，允许为负；
4. 日均支出：总支出除以当月实际自然日天数，四舍五入到分；
5. 支出分类构成：按一级分类汇总，金额降序，占比保留一位小数，尾差归入最大项；
6. 支出排行：按二级分类汇总，取金额最大的前五名；
7. 预算执行：各一级支出分类预算与实际支出对比，计算执行率和超支额；
8. 环比变化：本月支出与上月支出比较，输出增减额和增长率。

其他入口：
- asset_summary：直接读取账户存储的当前余额生成资产简表；
- trend：委托 trend_report 生成近几个月趋势；
- calendar_heatmap：委托 heatmap_report 生成每日支出热力图。

本模块不负责文本排版和文件保存，界面层通过 views.py 渲染报表文本，
再由 DataStore.write_report_text 保存到 reports 目录。
"""

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from entities import (
    ACTIVE,
    EXPENSE,
    INCOME,
    TRANSFER,
    AccountBalance,
    AssetSummary,
    Budget,
    BudgetStatus,
    Category,
    CategoryShare,
    HeatmapDay,
    MonthlyReport,
    Record,
    TrendPoint,
    ZERO,
)
from heatmap_report import build_calendar_heatmap
from storage import DataStore
from trend_report import build_trend
from validators import (
    month_bounds,
    month_days,
    parse_month,
    previous_month,
)

CENT = Decimal("0.01")
TENTH = Decimal("0.1")
HUNDRED = Decimal("100.0")


class ReportService:
    """所有报表都从有效流水重新聚合，不保存中间统计值。"""

    def __init__(self, store: DataStore) -> None:
        self.store = store

    def monthly_report(self, month: str) -> MonthlyReport:
        """计算八项指标：收入、支出、结余、日均、分类、排行、预算和环比。"""
        parse_month(month)
        active_records = self._load_active_records()
        records = self._records_between(active_records, month)
        expenses = [item for item in records if item.record_type == EXPENSE]
        incomes = [item for item in records if item.record_type == INCOME]
        income = sum((item.amount for item in incomes), ZERO)
        expense = sum((item.amount for item in expenses), ZERO)
        categories = self._category_map()
        budget = self._month_budget(month)
        budget_value, execution, remaining, over = self._budget_values(
            expense, budget
        )
        previous_expense = self._previous_expense(month, active_records)
        return MonthlyReport(
            month=month,
            income=income,
            expense=expense,
            balance=income - expense,
            category_shares=self._category_shares(expenses, categories, expense),
            second_level_top5=self._second_level_top5(
                expenses, categories, expense
            ),
            daily_average=self._daily_average(expense, month),
            budget=budget_value,
            budget_execution=execution,
            budget_remaining=remaining,
            budget_over_amount=over,
            category_budget_statuses=self._budget_statuses(
                expenses, budget, categories
            ),
            previous_expense=previous_expense,
            expense_change_amount=self._change_amount(expense, previous_expense),
            expense_change_pct=self._change_percent(expense, previous_expense),
            active_count=len(records),
            income_count=len(incomes),
            expense_count=len(expenses),
            transfer_count=self._count_transfers(records),
            generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    def _load_active_records(self) -> list[Record]:
        """一次性加载全部有效流水，月报当月和上月对比共用一份。"""
        return [
            item
            for item in self.store.load_records()
            if item.status == ACTIVE
        ]

    def _category_map(self) -> dict[str, Category]:
        """把分类列表转为以编号为键的字典，供报表取名。"""
        return {
            item.category_id: item for item in self.store.load_categories()
        }

    @staticmethod
    def _daily_average(expense: Decimal, month: str) -> Decimal:
        """总支出除以当月实际自然日天数，四舍五入到分。"""
        return (expense / Decimal(month_days(month))).quantize(
            CENT, rounding=ROUND_HALF_UP
        )

    @staticmethod
    def _count_transfers(records: list[Record]) -> int:
        """统计转账笔数，不影响收入和支出。"""
        return sum(
            1 for item in records if item.record_type == TRANSFER
        )

    def _budget_values(
        self, expense: Decimal, budget: Budget
    ) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
        """集中计算总预算、执行率、剩余额和超支额四个值。"""
        total = budget.total_budget
        if total is None:
            return None, None, None, None
        return (
            total,
            self._percent(expense, total),
            total - expense,
            max(ZERO, expense - total),
        )

    def asset_summary(self) -> AssetSummary:
        """直接读取账户存储的当前余额，停用账户也保留在资产合计中。"""
        accounts = self.store.load_accounts()
        items = []
        for account in accounts:
            balance = account.current_balance
            if balance is None:
                balance = account.opening_balance
            items.append(AccountBalance(account=account, balance=balance))
        total = sum((item.balance for item in items), ZERO)
        return AssetSummary(items=items, total_balance=total)

    @staticmethod
    def _records_between(
        active_records: list[Record], month: str
    ) -> list[Record]:
        """从已加载的有效流水中筛出指定月份，转账保留用于数量统计。"""
        start, end = month_bounds(month)
        return [
            item
            for item in active_records
            if start <= item.record_date <= end
        ]

    def _month_budget(self, month: str) -> Budget:
        """读取预算，没有预算时返回空 Budget，不抛异常。"""
        for budget in self.store.load_budgets():
            if budget.month == month:
                return budget
        return Budget(month=month)

    def _previous_expense(
        self,
        month: str,
        active_records: list[Record] | None = None,
    ) -> Decimal | None:
        """上月没有任何有效流水时返回 None，用于“无对比数据”。"""
        if active_records is None:
            active_records = [
                item
                for item in self.store.load_records()
                if item.status == ACTIVE
            ]
        records = self._records_between(
            active_records, previous_month(month)
        )
        if not records:
            return None
        return sum(
            (item.amount for item in records if item.record_type == EXPENSE),
            ZERO,
        )

    @staticmethod
    def _percent(value: Decimal, base: Decimal | None) -> Decimal | None:
        """金额占比保留一位小数，分母为 0 时返回 None。"""
        if base is None or base == ZERO:
            return None
        return (value / base * HUNDRED).quantize(
            TENTH, rounding=ROUND_HALF_UP
        )

    @staticmethod
    def _change_amount(
        current: Decimal, previous: Decimal | None
    ) -> Decimal | None:
        """环比增减额；没有上月数据时为 None。"""
        if previous is None:
            return None
        return current - previous

    @staticmethod
    def _change_percent(
        current: Decimal, previous: Decimal | None
    ) -> Decimal | None:
        """环比增长率，保留一位小数；上月为 0 时不做除数。"""
        if previous is None or previous == ZERO:
            return None
        return ((current - previous) / previous * HUNDRED).quantize(
            TENTH, rounding=ROUND_HALF_UP
        )

    def _category_shares(
        self,
        expenses: list[Record],
        categories: dict[str, Category],
        total: Decimal,
    ) -> list[CategoryShare]:
        """按一级分类汇总，占比保留一位小数，尾差归入金额最大项。"""
        if total == ZERO:
            return []
        grouped: dict[str, Decimal] = {}
        for item in expenses:
            grouped[item.category1_id] = (
                grouped.get(item.category1_id, ZERO) + item.amount
            )
        rows = []
        for category_id, amount in sorted(
            grouped.items(), key=lambda pair: (-pair[1], pair[0])
        ):
            category = categories.get(category_id)
            percent = self._percent(amount, total) or ZERO
            rows.append(
                CategoryShare(
                    category_id=category_id,
                    name=category.name if category else f"未知分类({category_id})",
                    amount=amount,
                    percent=percent,
                )
            )
        difference = HUNDRED - sum((item.percent for item in rows), ZERO)
        rows[0].percent += difference
        return rows

    def _second_level_top5(
        self,
        expenses: list[Record],
        categories: dict[str, Category],
        total: Decimal,
    ) -> list[CategoryShare]:
        """按二级分类汇总支出，金额降序取前五名。"""
        if total == ZERO:
            return []
        grouped: dict[str, Decimal] = {}
        for item in expenses:
            grouped[item.category2_id] = (
                grouped.get(item.category2_id, ZERO) + item.amount
            )
        rows = []
        for category_id, amount in sorted(
            grouped.items(), key=lambda pair: (-pair[1], pair[0])
        )[:5]:
            child = categories.get(category_id)
            parent = categories.get(child.parent_id) if child else None
            if child and parent:
                name = f"{parent.name} / {child.name}"
            elif child:
                name = child.name
            else:
                name = f"未知分类({category_id})"
            rows.append(
                CategoryShare(
                    category_id=category_id,
                    name=name,
                    amount=amount,
                    percent=self._percent(amount, total) or ZERO,
                )
            )
        return rows

    def _budget_statuses(
        self,
        expenses: list[Record],
        budget: Budget,
        categories: dict[str, Category],
    ) -> list[BudgetStatus]:
        """逐个分类预算计算已用、执行率、是否超支和超支金额。"""
        statuses = []
        for category_id, budget_amount in sorted(
            budget.category_budgets.items()
        ):
            spent = sum(
                (
                    item.amount
                    for item in expenses
                    if item.category1_id == category_id
                ),
                ZERO,
            )
            category = categories.get(category_id)
            execution = self._percent(spent, budget_amount) or ZERO
            statuses.append(
                BudgetStatus(
                    category_id=category_id,
                    category_name=category.name if category else category_id,
                    budget_amount=budget_amount,
                    spent_amount=spent,
                    execution_pct=execution,
                    over_amount=max(ZERO, spent - budget_amount),
                    is_over=spent > budget_amount,
                )
            )
        return statuses

    def trend(
        self, end_month: str, months: int | None = None
    ) -> list[TrendPoint]:
        """生成截至 end_month 的近几个月趋势，聚合逻辑在 trend_report 中。"""
        return build_trend(self.store, end_month, months)

    def calendar_heatmap(self, month: str) -> list[HeatmapDay]:
        """生成指定月份每日支出热力图，聚合逻辑在 heatmap_report 中。"""
        return build_calendar_heatmap(self.store, month)
