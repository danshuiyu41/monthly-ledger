"""报表与数据维护测试：八项指标、口径、趋势、备份和异常数据。"""

from decimal import Decimal

from errors import DataFileError
from tests.base import LedgerCase
from views import format_monthly_report, format_trend


class ReportTests(LedgerCase):
    """覆盖八项指标的计算口径、边界值和数据文件异常。"""

    def test_income_expense_and_balance(self):
        """月收入、月支出和结余按有效明细计算。"""
        self.add_income(1, "3000.00")
        self.add_expense(2, "1000.00")
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.income, Decimal("3000.00"))
        self.assertEqual(report.expense, Decimal("1000.00"))
        self.assertEqual(report.balance, Decimal("2000.00"))
        self.assertEqual(report.active_count, 2)

    def test_zero_income_still_shows_eight_indicators(self):
        """收入为 0 时仍应输出八项指标，且不出现除零异常。"""
        self.add_expense(2, "100.00")
        report = self.reporting.monthly_report("2026-11")
        text = format_monthly_report(report)
        self.assertIn("4. 日均支出", text)
        self.assertIn("8. 环比变化", text)
        self.assertIn("无对比数据", text)

    def test_daily_average_uses_natural_days(self):
        """2026 年 2 月按 28 个自然日计算日均，不用固定 30 天。"""
        self.add_expense(2, "280.00", month="2026-02")
        report = self.reporting.monthly_report("2026-02")
        self.assertEqual(report.daily_average, Decimal("10.00"))
        self.assertEqual(report.income, Decimal("0.00"))
        self.assertIsNone(report.budget_execution)

    def test_category_share_tail_is_adjusted(self):
        """占比保留一位小数，尾差 0.1% 归入金额最大项。"""
        self.add_expense(1, "100.00", "C001", "C101")
        self.add_expense(2, "100.00", "C002", "C201")
        self.add_expense(3, "100.00", "C003", "C301")
        report = self.reporting.monthly_report("2026-11")
        shares = {item.name: item.percent for item in report.category_shares}
        self.assertEqual(shares["餐饮"], Decimal("33.4"))
        self.assertEqual(
            sum(shares.values(), Decimal("0.0")), Decimal("100.0")
        )

    def test_budget_execution_and_category_overrun(self):
        """预算执行率、超支金额和分类超支提示必须同时给出。"""
        self.add_expense(1, "80.00", "C001", "C101")
        self.add_expense(2, "30.00", "C002", "C201")
        self.budgeting.set_total_budget("2026-11", Decimal("100.00"))
        self.budgeting.set_category_budget(
            "2026-11", "C001", Decimal("70.00")
        )
        self.budgeting.set_category_budget(
            "2026-11", "C002", Decimal("40.00")
        )
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.budget_execution, Decimal("110.0"))
        self.assertEqual(report.budget_over_amount, Decimal("10.00"))
        self.assertEqual(report.budget_remaining, Decimal("-10.00"))
        statuses = {item.category_id: item for item in report.category_budget_statuses}
        self.assertEqual(len(statuses), 2)
        self.assertTrue(statuses["C001"].is_over)
        self.assertEqual(statuses["C001"].over_amount, Decimal("10.00"))
        self.assertEqual(statuses["C001"].execution_pct, Decimal("114.3"))

    def test_trend_six_months_and_transfer_exclusion(self):
        """趋势输出 6 个月，转账不影响收支，环比百分比正确。"""
        self.add_income(1, "1000.00", month="2026-10")
        self.add_expense(2, "200.00", month="2026-10")
        self.add_income(1, "1200.00", month="2026-11")
        self.add_expense(2, "300.00", month="2026-11")
        self.add_transfer(3, "500.00", month="2026-11")
        points = self.reporting.trend("2026-11")
        self.assertEqual(len(points), 6)
        self.assertEqual(points[0].month, "2026-06")
        self.assertEqual(points[-1].income, Decimal("1200.00"))
        self.assertEqual(points[-1].expense, Decimal("300.00"))
        self.assertEqual(points[-1].income_change, Decimal("20.00"))
        self.assertEqual(points[-1].expense_change, Decimal("50.00"))
        text = format_trend(points)
        self.assertIn("近 6 个月收入、支出、结余趋势", text)
        self.assertIn("█", text)

    def test_sample_data_report_and_consistency(self):
        """示例数据覆盖跨年、连续月份、4 账户、5 个分类预算和超支。"""
        self.maintenance.create_sample_data()
        records = self.store.load_records()
        self.assertEqual(len(records), 254)
        self.assertEqual(len(self.store.load_categories()), 33)
        self.assertEqual(len(self.store.load_accounts()), 4)
        report = self.reporting.monthly_report("2026-11")
        self.assertEqual(report.income, Decimal("3300.00"))
        self.assertEqual(report.expense, Decimal("1535.40"))
        self.assertEqual(report.balance, Decimal("1764.60"))
        self.assertEqual(report.daily_average, Decimal("51.18"))
        self.assertEqual(report.budget, Decimal("1500.00"))
        self.assertEqual(report.budget_execution, Decimal("102.4"))
        self.assertEqual(report.budget_over_amount, Decimal("35.40"))
        self.assertEqual(report.transfer_count, 1)
        self.assertEqual(len(report.category_budget_statuses), 5)
        self.assertTrue(report.category_budget_statuses[0].is_over)
        self.assertEqual(len(report.second_level_top5), 5)
        deleted = [item for item in records if item.status == "已删除"]
        self.assertEqual(len(deleted), 1)
        self.assertTrue(deleted[0].record_id.startswith("T20261114"))
        result = self.maintenance.consistency_check()
        self.assertEqual(result.issues, [])
        self.assertEqual(result.record_count, 254)
        self.assertEqual(result.active_count, 253)

    def test_backup_restore_and_export(self):
        """备份后可恢复，导出 CSV 应包含中文表头和明细。"""
        self.add_income(1, "500.00")
        backup = self.maintenance.backup()
        self.add_expense(2, "80.00")
        self.assertEqual(len(self.store.load_records()), 2)
        self.maintenance.restore_backup(backup.name)
        self.assertEqual(len(self.store.load_records()), 1)
        export_path = self.maintenance.export_records(include_deleted=True)
        text = export_path.read_text(encoding="utf-8")
        self.assertIn("流水号,日期,类型,金额(元)", text)
        self.assertIn("500.00", text)

    def test_data_file_corruption_gives_chinese_error(self):
        """空文件、缺字段和字段数量不符都要抛出 DataFileError。"""
        self.store.records_path.write_text("", encoding="utf-8")
        with self.assertRaises(DataFileError):
            self.store.load_records()
        self.store.records_path.write_text(
            "record_id,date\nR000001,2026-11-01\n", encoding="utf-8"
        )
        with self.assertRaises(DataFileError):
            self.store.load_records()

    def test_report_file_is_saved_as_utf8(self):
        """月报文本保存到 reports 目录，包含八项指标名称。"""
        self.add_income(1, "100.00")
        text = format_monthly_report(
            self.reporting.monthly_report("2026-11")
        )
        path = self.store.write_report_text("monthly_report_test.txt", text)
        self.assertTrue(path.exists())
        saved = path.read_text(encoding="utf-8")
        self.assertIn("【八项指标】", saved)
        self.assertIn("总收入", saved)
