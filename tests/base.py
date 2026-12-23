"""测试公共夹具：一个最小但包含两级分类、多账户的临时项目。"""

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from budgeting import BudgetService
from entities import (
    ACTIVE,
    EXPENSE,
    INCOME,
    TRANSFER,
    Account,
    Category,
)
from ledger import LedgerService
from maintenance import MaintenanceService
from query_service import QueryService
from reporting import ReportService
from storage import DataStore


def _categories() -> list[Category]:
    """构造 5 个支出分类、2 个收入分类及各自二级分类。"""
    rows = [
        ("C001", "", "餐饮", EXPENSE, True),
        ("C101", "C001", "午餐", EXPENSE, False),
        ("C002", "", "交通", EXPENSE, True),
        ("C201", "C002", "公交", EXPENSE, False),
        ("C003", "", "学习", EXPENSE, True),
        ("C301", "C003", "书籍", EXPENSE, False),
        ("C004", "", "娱乐", EXPENSE, True),
        ("C401", "C004", "电影", EXPENSE, False),
        ("C005", "", "生活", EXPENSE, True),
        ("C501", "C005", "日用品", EXPENSE, False),
        ("C011", "", "生活费", INCOME, False),
        ("C111", "C011", "家庭给予", INCOME, False),
        ("C012", "", "兼职", INCOME, False),
        ("C112", "C012", "家教", INCOME, False),
    ]
    return [
        Category(
            category_id=code,
            parent_id=parent,
            name=name,
            category_type=kind,
            budget_controlled=controlled,
            status=ACTIVE,
        )
        for code, parent, name, kind, controlled in rows
    ]


def _accounts() -> list[Account]:
    """构造三个账户，期初余额合计 7000 元。"""
    return [
        Account("A001", "现金", "现金", Decimal("1000.00")),
        Account("A002", "银行卡", "储蓄卡", Decimal("5000.00")),
        Account("A003", "支付宝", "电子钱包", Decimal("1000.00")),
    ]


class LedgerCase(unittest.TestCase):
    """所有测试共享的初始化，不依赖项目 data 目录中的真实文件。"""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = DataStore(Path(self.temp.name) / "project")
        self.store.save_categories(_categories())
        self.store.save_accounts(_accounts())
        self.ledger = LedgerService(self.store)
        self.reporting = ReportService(self.store)
        self.budgeting = BudgetService(self.store, self.ledger)
        self.query = QueryService(self.store)
        self.maintenance = MaintenanceService(
            self.store, self.ledger, self.reporting
        )

    def add_income(
        self,
        day: int,
        amount: str,
        category1: str = "C011",
        category2: str = "C111",
        account: str = "A002",
        month: str = "2026-11",
        note: str = "",
        merchant: str = "",
    ):
        """新增一笔收入，方便测试月报收入口径。"""
        return self.ledger.add_record(
            INCOME,
            date(int(month[:4]), int(month[5:]), day),
            Decimal(amount),
            category1,
            category2,
            account,
            "",
            note,
            merchant,
        )

    def add_expense(
        self,
        day: int,
        amount: str,
        category1: str = "C001",
        category2: str = "C101",
        account: str = "A001",
        month: str = "2026-11",
        note: str = "",
        merchant: str = "",
    ):
        """新增一笔支出，默认使用餐饮/午餐和现金账户。"""
        return self.ledger.add_record(
            EXPENSE,
            date(int(month[:4]), int(month[5:]), day),
            Decimal(amount),
            category1,
            category2,
            account,
            "",
            note,
            merchant,
        )

    def add_transfer(
        self,
        day: int,
        amount: str,
        from_account: str = "A002",
        to_account: str = "A003",
        month: str = "2026-11",
    ):
        """新增一笔账户间转账，不应影响收支合计。"""
        return self.ledger.add_record(
            TRANSFER,
            date(int(month[:4]), int(month[5:]), day),
            Decimal(amount),
            "",
            "",
            from_account,
            to_account,
            "测试转账",
            "本人账户",
        )
