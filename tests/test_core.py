"""核心业务测试：分类账户、记账、软删除、查询和外置规则。"""

from datetime import date
from decimal import Decimal

from entities import (
    ACTIVE,
    ALL_STATUS,
    DELETED,
    EXPENSE,
    INCOME,
    TRANSFER,
    RecordFilter,
)
from errors import BusinessError, ValidationError
from tests.base import LedgerCase
from validators import month_days, parse_date, parse_money, shift_month


class CoreTests(LedgerCase):
    """覆盖正常、边界和异常输入，重点检查留痕与查询。"""

    def test_money_and_date_validators(self):
        """金额四舍五入到分，日期和月份格式必须严格校验。"""
        self.assertEqual(parse_money("1,234.5"), Decimal("1234.50"))
        self.assertEqual(parse_money("1.005"), Decimal("1.01"))
        self.assertEqual(parse_date("2026-11-02"), date(2026, 11, 2))
        self.assertEqual(month_days("2024-02"), 29)
        self.assertEqual(shift_month("2026-01", -1), "2025-12")
        with self.assertRaises(ValidationError):
            parse_money("0")
        with self.assertRaises(ValidationError):
            parse_date("2026-02-30")

    def test_add_record_persists_to_csv(self):
        """新增记录后退出再读，数据仍然存在且金额保持两位小数。"""
        self.add_income(1, "1000.00")
        self.add_expense(2, "250.50")
        fresh = self.store.__class__(self.store.base_dir)
        records = fresh.load_records()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1].amount, Decimal("250.50"))
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.income, Decimal("1000.00"))
        self.assertEqual(report.expense, Decimal("250.50"))
        self.assertEqual(report.balance, Decimal("749.50"))

    def test_transfer_excluded_from_income_and_expense(self):
        """转账计入账户余额，但不计入月收入、月支出和结余。"""
        self.add_income(1, "1000.00", account="A002")
        self.add_expense(2, "200.00", account="A001")
        self.add_transfer(3, "300.00", "A002", "A003")
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.income, Decimal("1000.00"))
        self.assertEqual(report.expense, Decimal("200.00"))
        self.assertEqual(report.balance, Decimal("800.00"))
        self.assertEqual(report.transfer_count, 1)
        summary = self.reporting.asset_summary()
        self.assertEqual(summary.total_balance, Decimal("7800.00"))
        balances = {
            item.account.account_id: item.balance for item in summary.items
        }
        self.assertEqual(balances["A002"], Decimal("5700.00"))
        self.assertEqual(balances["A003"], Decimal("1300.00"))

    def test_transfer_same_account_is_rejected(self):
        """转出和转入账户相同时整笔拒绝，不能生成无效转账。"""
        with self.assertRaises(ValidationError):
            self.add_transfer(1, "100.00", "A001", "A001")

    def test_category_pair_and_precision_are_validated(self):
        """二级分类必须属于一级分类，金额最多两位小数。"""
        with self.assertRaises(ValidationError):
            self.add_expense(1, "10.00", "C001", "C201")
        with self.assertRaises(ValidationError):
            self.ledger.add_record(
                EXPENSE,
                date(2026, 11, 1),
                Decimal("1.005"),
                "C001",
                "C101",
                "A001",
            )
        with self.assertRaises(ValidationError):
            self.add_expense(1, "10.00", "C011", "C111")

    def test_edit_keeps_old_record_and_adds_correction(self):
        """修改不覆盖原金额，而是作废旧记录并追加一条关联新记录。"""
        old = self.add_expense(2, "100.00", note="原记录")
        new = self.ledger.edit_record(
            old.record_id,
            EXPENSE,
            date(2026, 11, 2),
            Decimal("120.00"),
            "C001",
            "C101",
            "A001",
            "",
            "更正后",
        )
        records = {item.record_id: item for item in self.store.load_records()}
        self.assertEqual(records[old.record_id].status, DELETED)
        self.assertEqual(records[old.record_id].amount, Decimal("100.00"))
        self.assertEqual(new.related_record_id, old.record_id)
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.expense, Decimal("120.00"))

    def test_delete_is_soft_delete(self):
        """删除只改状态，CSV 中仍然保留原记录和原金额。"""
        old = self.add_expense(3, "88.00", note="待删除")
        self.ledger.delete_record(old.record_id)
        records = self.store.load_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].status, DELETED)
        self.assertEqual(records[0].amount, Decimal("88.00"))
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.expense, Decimal("0.00"))

    def test_category_rename_uses_stable_id(self):
        """分类改名不影响历史记录归属，报表显示新名称。"""
        record = self.add_expense(4, "50.00")
        self.ledger.rename_category("C001", "饮食")
        updated = self.ledger.get_record(record.record_id)
        self.assertEqual(updated.category1_id, "C001")
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.category_shares[0].name, "饮食")
        self.assertIn("饮食 / 午餐", self.ledger.category_path("C101"))

    def test_category_and_account_management(self):
        """分类、账户可以新增改名，重复名称会被拒绝。"""
        category = self.ledger.add_top_category("医疗", EXPENSE)
        child = self.ledger.add_child_category(category.category_id, "药品")
        renamed = self.ledger.rename_category(child.category_id, "常备药")
        self.assertEqual(renamed.name, "常备药")
        with self.assertRaises(BusinessError):
            self.ledger.add_top_category("医疗", EXPENSE)
        account = self.ledger.add_account("校园卡", "电子钱包", Decimal("0.00"))
        renamed_account = self.ledger.rename_account(account.account_id, "饭卡")
        self.assertEqual(renamed_account.name, "饭卡")
        with self.assertRaises(BusinessError):
            self.ledger.add_account("现金", "现金", Decimal("0.00"))

    def test_query_combination_and_status_filter(self):
        """日期、类型、分类、账户、关键字可以组合，状态可以区分有效和已删除。"""
        dining = self.add_expense(3, "25.00", note="和同学吃午饭")
        self.add_expense(
            4,
            "6.00",
            "C002",
            "C201",
            "A002",
            note="公交车",
        )
        self.add_income(5, "1000.00", note="生活费")
        self.add_transfer(6, "100.00")
        self.ledger.delete_record(dining.record_id)
        active = self.query.query_records(
            RecordFilter(
                start_date=date(2026, 11, 1),
                end_date=date(2026, 11, 30),
                record_type=EXPENSE,
                category1_id="C001",
                status=ACTIVE,
            )
        )
        self.assertEqual(active, [])
        deleted = self.query.query_records(
            RecordFilter(keyword="午饭", status=DELETED)
        )
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0].record_id, dining.record_id)
        all_records = self.query.query_records(
            RecordFilter(record_type=INCOME, keyword="生活费", status=ALL_STATUS)
        )
        self.assertEqual(len(all_records), 1)

    def test_rules_are_externalized(self):
        """修改 rules.json 后，分页条数和趋势月数随之变化。"""
        rules = self.store.load_rules()
        rules.page_size = 2
        rules.recent_months = 3
        self.store.save_rules(rules)
        loaded = self.store.load_rules()
        self.assertEqual(loaded.page_size, 2)
        self.assertEqual(loaded.recent_months, 3)
        self.assertEqual(len(self.reporting.trend("2026-11")), 3)

    def test_invalid_amount_and_type_are_rejected(self):
        """负数、零金额和非法记录类型都必须在业务层被拒绝。"""
        with self.assertRaises(ValidationError):
            self.add_expense(1, "-1.00")
        with self.assertRaises(ValidationError):
            self.ledger.add_record(
                "退款",
                date(2026, 11, 1),
                Decimal("1.00"),
                "C001",
                "C101",
                "A001",
            )
        with self.assertRaises(ValidationError):
            self.ledger.add_record(
                TRANSFER,
                date(2026, 11, 1),
                Decimal("1.00"),
                "C001",
                "C101",
                "A001",
                "A002",
            )
