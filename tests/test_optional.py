"""选做功能测试：重复记账检测和日历热力图。"""

from datetime import date
from decimal import Decimal

from entities import EXPENSE
from tests.base import LedgerCase
from views import format_calendar_heatmap
from views_common import display_width


class OptionalFeatureTests(LedgerCase):
    """覆盖两项选做功能：重复检测和日历热力图。"""

    def test_duplicate_record_detection(self):
        """同日期、同金额、同分类的有效流水会被识别为重复记录。"""
        first = self.add_expense(1, "25.00", "C001", "C101", note="午饭")
        duplicates = self.ledger.find_duplicates(
            EXPENSE, date(2026, 11, 1), Decimal("25.00"), "C001", "C101"
        )
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(duplicates[0].record_id, first.record_id)
        self.assertEqual(
            self.ledger.find_duplicates(
                EXPENSE, date(2026, 11, 2), Decimal("25.00"), "C001", "C101"
            ),
            [],
        )
        self.assertEqual(
            self.ledger.find_duplicates(
                EXPENSE, date(2026, 11, 1), Decimal("25.01"), "C001", "C101"
            ),
            [],
        )
        self.assertEqual(
            self.ledger.find_duplicates(
                EXPENSE,
                date(2026, 11, 1),
                Decimal("25.00"),
                "C001",
                "C101",
                exclude_id=first.record_id,
            ),
            [],
        )
        self.ledger.delete_record(first.record_id)
        self.assertEqual(
            self.ledger.find_duplicates(
                EXPENSE, date(2026, 11, 1), Decimal("25.00"), "C001", "C101"
            ),
            [],
        )

    def test_duplicate_transfer_detection(self):
        """转账重复按同日期、同金额、同转出转入账户判断。"""
        self.add_transfer(3, "100.00", "A002", "A003")
        duplicates = self.ledger.find_duplicates(
            "转账",
            date(2026, 11, 3),
            Decimal("100.00"),
            account_id="A002",
            to_account_id="A003",
        )
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(
            self.ledger.find_duplicates(
                "转账",
                date(2026, 11, 3),
                Decimal("100.00"),
                account_id="A003",
                to_account_id="A002",
            ),
            [],
        )

    def test_calendar_heatmap_levels_and_render(self):
        """热力图按日汇总支出，等级 0 到 4 递增，收入转账不参与。"""
        self.add_expense(1, "10.00", account="A001")
        self.add_expense(5, "50.00", account="A001")
        self.add_expense(5, "50.00", account="A002")
        self.add_income(5, "1000.00")
        self.add_transfer(5, "200.00")
        points = self.reporting.calendar_heatmap("2026-11")
        self.assertEqual(len(points), 30)
        by_day = {item.day.day: item for item in points}
        self.assertEqual(by_day[1].amount, Decimal("10.00"))
        self.assertEqual(by_day[5].amount, Decimal("100.00"))
        self.assertEqual(by_day[1].level, 1)
        self.assertEqual(by_day[5].level, 4)
        self.assertEqual(by_day[2].level, 0)
        text = format_calendar_heatmap(points, "2026-11")
        self.assertIn("2026年11月 每日支出热力图", text)
        self.assertIn("当月支出合计：110.00 元", text)
        self.assertIn("2026-11-05 100.00 元", text)
        self.assertIn("█", text)
        self.assertLessEqual(
            max(display_width(line) for line in text.splitlines()), 80
        )

    def test_calendar_heatmap_empty_month(self):
        """无支出月份热力图全部为 0 级，并显示无支出说明。"""
        points = self.reporting.calendar_heatmap("2026-02")
        self.assertEqual(len(points), 28)
        self.assertTrue(all(item.level == 0 for item in points))
        text = format_calendar_heatmap(points, "2026-02")
        self.assertIn("当月无支出记录。", text)
