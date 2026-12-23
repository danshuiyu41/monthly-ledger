"""首次运行使用的示例数据，覆盖跨年月份、连续月份和预算场景。

生成流程：
1. 调用 DataStore.reset_data_files 清空业务 CSV，并清空分类文件；
2. 写入 33 条两级分类（餐饮、交通、学习、生活、娱乐、医疗、其他、服装、收入等）；
3. 写入 4 个账户：现金、银行卡、支付宝、微信零钱；
4. 按 SAMPLE_MONTHS 生成普通月份和 11 月的收入、支出、转账流水；
5. 追加一条被更正的已删除旧流水，并让新流水通过 related_record_id 关联它；
6. 调用 refresh_account_balances 重算并回写账户余额；
7. 写入 8 个有流水月份的预算（含 2026-11 总预算超支和餐饮预算超支）。

重要约定：
- 示例数据只在首次运行或用户主动重置时生成，不会覆盖已存在的用户数据；
- 流水日期使用固定历史日期，保证示例报表数字稳定可复核；
- 普通月份支出金额随月份编号小幅变化，模拟真实波动但保持模板结构一致；
- 2026-02 至 2026-05 无流水，用于演示空月份提示且不生成空报表文件。

本模块只在 MaintenanceService 中调用，不参与到日常记账和查询流程。
"""

from datetime import date
from decimal import Decimal

from balances import refresh_account_balances
from entities import (
    ACCOUNT_ENABLED,
    ACTIVE,
    DELETED,
    EXPENSE,
    INCOME,
    TRANSFER,
    Account,
    Budget,
    Category,
    Record,
)
from sample_constants import (
    ACCOUNT_ROWS,
    BASE_EXPENSES,
    CATEGORY_ROWS,
    MERCHANT_MAP,
    NOVEMBER_EXPENSES,
)
from storage import DataStore
from validators import next_identifier

# 2026-02 至 2026-05 故意不写流水，用于演示“该月无记账数据”。
SAMPLE_MONTHS = (
    "2025-12",
    "2026-01",
    "2026-06",
    "2026-07",
    "2026-08",
    "2026-09",
    "2026-10",
    "2026-11",
)

# 分类主数据：一级分类 parent_id 为空，二级分类的 parent_id 指向一级分类。
def _build_categories() -> list[Category]:
    """把分类元组转成 Category 对象。

    CATEGORY_ROWS 中每行包含编号、上级编号、名称、收支方向和预算控制标志。
    一级分类的 parent_id 为空，二级分类的 parent_id 指向对应一级分类。
    所有示例分类默认都是启用状态，每个二级分类的名称在所属一级分类下唯一。
    """
    return [
        Category(
            category_id=code,
            parent_id=parent,
            name=name,
            category_type=kind,
            budget_controlled=controlled,
            status=ACTIVE,
        )
        for code, parent, name, kind, controlled in CATEGORY_ROWS
    ]


def _new_record(
    records: list[Record],
    record_date: date,
    record_type: str,
    amount: str,
    category1_id: str,
    category2_id: str,
    account_id: str,
    note: str,
    to_account_id: str = "",
) -> Record:
    """创建示例流水，编号采用 T+日期+当日顺序号。

    编号通过 next_identifier 按当日已有流水递增，商户名称按一级分类
    从 MERCHANT_MAP 自动填充，转账固定为“本人账户”；创建后追加到
    records 列表并返回，非法参数不在此处校验，因为示例数据由常量保证合法。
    """
    prefix = "T" + record_date.strftime("%Y%m%d")
    merchant = MERCHANT_MAP.get(category1_id, "校园商户")
    if record_type == TRANSFER:
        merchant = "本人账户"
    record = Record(
        record_id=next_identifier(
            prefix, [item.record_id for item in records], 3
        ),
        record_date=record_date,
        record_type=record_type,
        amount=Decimal(amount),
        category1_id=category1_id,
        category2_id=category2_id,
        account_id=account_id,
        to_account_id=to_account_id,
        merchant=merchant,
        note=note,
        created_at=f"{record_date.isoformat()} 12:00:00",
    )
    records.append(record)
    return record


def _month_date(month: str, day: int) -> date:
    """把月份和日号拼成日期，示例月份都至少有 30 天。

    示例数据使用的月份列表中，2 月只出现在空月份段而不生成流水，
    因此所有实际生成流水的月份都能安全使用 1 到 30 日。
    """
    return date(int(month[:4]), int(month[5:]), day)


def _add_common_income(
    records: list[Record], month: str, index: int
) -> None:
    """普通月份的固定收入、偶发奖学金和账户转账。

    每月固定收入、家教课酬和 2 日银行转入支付宝的 500 元转账；
    2026-09 额外增加一笔奖学金，转账不计入收支统计。
    """
    _new_record(
        records,
        _month_date(month, 1),
        INCOME,
        "2000.00",
        "C011",
        "C111",
        "A002",
        "家长转来本月生活费",
    )
    _new_record(
        records,
        _month_date(month, 15),
        INCOME,
        f"{800 + index * 10:.2f}",
        "C012",
        "C112",
        "A003",
        "周末家教课酬",
    )
    if month == "2026-09":
        _new_record(
            records,
            date(2026, 9, 20),
            INCOME,
            "500.00",
            "C013",
            "C131",
            "A002",
            "校级奖学金",
        )
    _new_record(
        records,
        _month_date(month, 2),
        TRANSFER,
        "500.00",
        "",
        "",
        "A002",
        "银行卡转入支付宝",
        "A003",
    )


def _add_base_expenses(
    records: list[Record], month: str, index: int
) -> None:
    """普通月份按固定模板生成支出，金额随月份小幅变化。

    固定日期集合中的若干天会按月份索引增加 0 到 5 元不等的小额波动，
    其余日期沿用模板原金额，用于模拟真实消费波动的同时保持结构稳定。
    """
    for day, c1, c2, raw, account, note in BASE_EXPENSES:
        extra = index if day in (3, 4, 6, 11, 18, 22, 25, 27) else 0
        amount = Decimal(raw) + Decimal(extra)
        _new_record(
            records,
            _month_date(month, day),
            EXPENSE,
            f"{amount:.2f}",
            c1,
            c2,
            account,
            note,
        )


def _add_common_month(
    records: list[Record], month: str, index: int
) -> None:
    """普通月份由收入部分和支出模板两部分组成。"""
    _add_common_income(records, month, index)
    _add_base_expenses(records, month, index)


def _add_november_income(records: list[Record]) -> None:
    """11 月收入更丰富，并加入一笔账户间转账。"""
    _new_record(
        records,
        date(2026, 11, 1),
        INCOME,
        "2000.00",
        "C011",
        "C111",
        "A002",
        "家长转来本月生活费",
    )
    _new_record(
        records,
        date(2026, 11, 10),
        INCOME,
        "800.00",
        "C012",
        "C112",
        "A003",
        "周末家教课酬",
    )
    _new_record(
        records,
        date(2026, 11, 20),
        INCOME,
        "500.00",
        "C013",
        "C131",
        "A002",
        "院级征文比赛奖金",
    )
    _new_record(
        records,
        date(2026, 11, 2),
        TRANSFER,
        "500.00",
        "",
        "",
        "A002",
        "银行卡转入支付宝",
        "A003",
    )


def _add_november_expenses(records: list[Record]) -> None:
    """逐条写入 11 月的完整支出明细。"""
    for day, c1, c2, raw, account, note in NOVEMBER_EXPENSES:
        _new_record(
            records,
            date(2026, 11, day),
            EXPENSE,
            raw,
            c1,
            c2,
            account,
            note,
        )


def _add_november(records: list[Record]) -> None:
    """11 月由收入部分和完整支出部分组成。"""
    _add_november_income(records)
    _add_november_expenses(records)


def _add_deleted_history(records: list[Record]) -> str:
    """保留一条被更正过的旧记录，并返回作废流水号。

    找到 2026-11-14 金额 22.00 元的有效流水，再追加一条状态为已删除、
    金额 20.00 元的旧流水，用 related_record_id 建立关联，报表只统计新流水。
    """
    target = next(
        item
        for item in records
        if item.record_date == date(2026, 11, 14)
        and item.amount == Decimal("22.00")
    )
    old_id = next_identifier(
        "T20261114", [item.record_id for item in records], 3
    )
    target.related_record_id = old_id
    records.append(
        Record(
            record_id=old_id,
            record_date=date(2026, 11, 14),
            record_type=EXPENSE,
            amount=Decimal("20.00"),
            category1_id="C001",
            category2_id="C101",
            account_id="A004",
            merchant="校园食堂",
            note="原记录：金额录入错误，已更正",
            status=DELETED,
            created_at="2026-11-14 08:30:00",
            updated_at="2026-11-14 09:10:00",
        )
    )
    return old_id


def _sample_budgets() -> list[Budget]:
    """生成 8 个有流水月份的预算；11 月故意设置成总预算和餐饮预算超支。"""
    budgets = []
    for month in SAMPLE_MONTHS:
        is_november = month == "2026-11"
        budgets.append(
            Budget(
                month=month,
                total_budget=Decimal("1500.00" if is_november else "1600.00"),
                category_budgets={
                    "C001": Decimal("600.00" if is_november else "700.00"),
                    "C003": Decimal("300.00"),
                    "C004": Decimal("250.00"),
                    "C005": Decimal("200.00"),
                    "C008": Decimal("250.00"),
                },
            )
        )
    return budgets


def create_sample_data(store: DataStore) -> None:
    """重置并写入跨年、连续月份和空月份组合的示例数据。

    按依赖顺序写入：清空旧数据 → 分类与账户 → 流水与更正留痕 →
    重算余额 → 预算。本函数会清空旧业务数据，
    首次运行和重置前由 MaintenanceService 负责确认与自动备份。
    """
    store.reset_data_files()
    store.save_categories(_build_categories())
    accounts = [
        Account(
            account_id=code,
            name=name,
            account_type=account_type,
            opening_balance=Decimal(opening),
            status=ACCOUNT_ENABLED,
        )
        for code, name, account_type, opening in ACCOUNT_ROWS
    ]
    store.save_accounts(accounts)

    records: list[Record] = []
    for index, month in enumerate(SAMPLE_MONTHS[:-1]):
        _add_common_month(records, month, index)
    _add_november(records)
    _add_deleted_history(records)
    store.write_records(records)
    refresh_account_balances(store)
    store.save_budgets(_sample_budgets())
