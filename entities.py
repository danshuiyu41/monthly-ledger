"""实体层：用对象承载分类、账户、记录、预算和报表结果。

本模块只定义数据结构和少量无副作用的辅助方法，不读写文件、不打印菜单。
所有模块之间传递的业务数据都以实体对象承载，避免裸字典随意流动。

主要实体：
- Category：收入或支出的两级分类，编号稳定，改名不影响历史流水归属；
- Account：资金账户，分别保存初始余额与当前余额，支持启用和停用状态；
- Record：一笔收入、支出或转账，金额统一为两位小数的 Decimal；
- Budget：某个月的总预算与分类预算字典；
- RuleConfig：外置在 rules.json 中的分页条数和趋势月数；
- MonthlyReport：月报八项指标的完整聚合结果；
- TrendPoint：近几个月趋势中的一个月，包含三项金额和三项环比；
- HeatmapDay：日历热力图的一天，包含日期、支出金额和 0 到 4 级强度；
- RecordFilter：组合查询条件，空字符串表示不限；
- CheckResult：一致性校验的结果摘要。

常量约定：
INCOME、EXPENSE、TRANSFER 统一收支类型取值；ACTIVE、DELETED 统一流水状态；
ACCOUNT_ENABLED、ACCOUNT_DISABLED 统一账户状态；ZERO 提供默认的 Decimal 零值。

金额类字段一律使用 Decimal，避免二进制浮点数带来的精度误差；
日期使用 datetime.date，记录时间使用统一的文本格式保存。
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

# 收支类型、状态和方向的统一取值，避免在代码中出现魔法字符串。
INCOME = "收入"
EXPENSE = "支出"
TRANSFER = "转账"
ACTIVE = "有效"
DELETED = "已删除"
ALL_STATUS = "全部"
ACCOUNT_ENABLED = "启用"
ACCOUNT_DISABLED = "停用"
ZERO = Decimal("0.00")


@dataclass
class Category:
    """收支分类；parent_id 为空表示一级分类。"""

    category_id: str
    parent_id: str
    name: str
    category_type: str
    budget_controlled: bool
    status: str = ACTIVE


@dataclass
class Account:
    """资金账户，初始余额与存储的当前余额分别保存。"""

    account_id: str
    name: str
    account_type: str
    opening_balance: Decimal
    current_balance: Decimal | None = None
    status: str = ACCOUNT_ENABLED

    def __post_init__(self) -> None:
        """未显式给出当前余额时，用初始余额作为初始值。"""
        if self.current_balance is None:
            self.current_balance = self.opening_balance


@dataclass
class Record:
    """一笔收支或账户间转账；金额统一保存为两位小数的 Decimal。"""

    record_id: str
    record_date: date
    record_type: str
    amount: Decimal
    category1_id: str = ""
    category2_id: str = ""
    account_id: str = ""
    to_account_id: str = ""
    merchant: str = ""
    note: str = ""
    status: str = ACTIVE
    created_at: str = ""
    updated_at: str = ""
    related_record_id: str = ""


@dataclass
class Budget:
    """某月的总预算和分类预算，分类预算按一级支出分类保存。"""

    month: str
    total_budget: Decimal | None = None
    category_budgets: dict[str, Decimal] = field(default_factory=dict)


@dataclass
class RuleConfig:
    """外置在 data/rules.json 中的分页和趋势规则参数。"""

    page_size: int = 5
    recent_months: int = 6

    def to_dict(self) -> dict:
        """转成可以写入 JSON 的普通字典。"""
        return {
            "page_size": self.page_size,
            "recent_months": self.recent_months,
        }


@dataclass
class CategoryShare:
    """分类占比的一行数据。"""

    category_id: str
    name: str
    amount: Decimal
    percent: Decimal


@dataclass
class BudgetStatus:
    """某一级支出分类的预算执行情况，未超支时 over_amount 为 0。"""

    category_id: str
    category_name: str
    budget_amount: Decimal
    spent_amount: Decimal
    execution_pct: Decimal
    over_amount: Decimal
    is_over: bool


@dataclass
class MonthlyReport:
    """月报的完整计算结果，八项指标都在这里，界面只负责输出。"""

    month: str
    income: Decimal
    expense: Decimal
    balance: Decimal
    category_shares: list[CategoryShare]
    second_level_top5: list[CategoryShare]
    daily_average: Decimal
    budget: Decimal | None
    budget_execution: Decimal | None
    budget_remaining: Decimal | None
    budget_over_amount: Decimal | None
    category_budget_statuses: list[BudgetStatus]
    previous_expense: Decimal | None
    expense_change_amount: Decimal | None
    expense_change_pct: Decimal | None
    active_count: int
    income_count: int
    expense_count: int
    transfer_count: int
    generated_at: str


@dataclass
class TrendPoint:
    """近几个月趋势中的一个月。"""

    month: str
    income: Decimal
    expense: Decimal
    balance: Decimal
    income_change: Decimal | None
    expense_change: Decimal | None
    balance_change: Decimal | None


@dataclass
class HeatmapDay:
    """日历热力图的一天：日期、当日支出和 0 到 4 级的支出强度。"""

    day: date
    amount: Decimal
    level: int = 0


@dataclass
class AccountBalance:
    """账户当前余额。"""

    account: Account
    balance: Decimal


@dataclass
class AssetSummary:
    """资产简表：各账户余额和合计。"""

    items: list[AccountBalance]
    total_balance: Decimal


@dataclass
class RecordFilter:
    """查询筛选条件；空字符串表示不限。"""

    start_date: date | None = None
    end_date: date | None = None
    record_type: str = ""
    category1_id: str = ""
    category2_id: str = ""
    account_id: str = ""
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    keyword: str = ""
    status: str = ACTIVE


@dataclass
class CheckResult:
    """一致性校验结果。"""

    issues: list[str]
    checked_items: int
    record_count: int
    active_count: int
