"""专项需求测试：流水号、余额校验、金额区间、账户停用和报表版面。"""

from datetime import date, timedelta
from decimal import Decimal

from entities import EXPENSE, RecordFilter
from errors import BusinessError, DataFileError, ValidationError
from tests.base import LedgerCase
from validators import parse_month, previous_month
from views import format_monthly_report
from views_common import display_width, format_accounts, format_rule_summary


class RequirementTests(LedgerCase):
    """逐条覆盖题目中容易被检查到的硬性口径。"""

    def test_transaction_id_merchant_and_realtime_balance(self):
        """流水号形如 T20261101001，商户字段可查询，余额即时回写。"""
        record = self.add_income(1, "500.00", note="生活费", merchant="家庭")
        self.assertTrue(record.record_id.startswith("T20261101"))
        self.assertEqual(record.merchant, "家庭")
        accounts = {item.account_id: item for item in self.store.load_accounts()}
        self.assertEqual(accounts["A002"].current_balance, Decimal("5500.00"))
        found = self.query.query_records(RecordFilter(keyword="家庭"))
        self.assertEqual(len(found), 1)

    def test_future_date_is_rejected(self):
        """流水日期晚于当天时拒绝写入，之前的流水不受影响。"""
        with self.assertRaises(ValidationError):
            self.ledger.add_record(
                EXPENSE,
                date.today() + timedelta(days=1),
                Decimal("10.00"),
                "C001",
                "C101",
                "A001",
            )
        self.assertEqual(self.store.load_records(), [])

    def test_amount_range_filter(self):
        """金额下限和上限包含边界，能够与其它条件组合使用。"""
        self.add_expense(1, "50.00", note="小额")
        self.add_expense(2, "100.00", note="边界")
        self.add_expense(3, "150.00", note="大额")
        records = self.query.query_records(
            RecordFilter(min_amount=Decimal("100.00"), max_amount=Decimal("150.00"))
        )
        self.assertEqual(len(records), 2)
        with self.assertRaises(ValidationError):
            self.query.query_records(
                RecordFilter(
                    min_amount=Decimal("200.00"), max_amount=Decimal("100.00")
                )
            )

    def test_disable_account_keeps_history_and_blocks_new_records(self):
        """停用账户后不能再记账，但历史流水与余额仍然存在。"""
        self.add_income(1, "200.00", account="A003")
        account = self.ledger.set_account_status("A003", False)
        self.assertEqual(account.status, "停用")
        self.assertEqual(len(self.store.load_records()), 1)
        active_ids = [item.account_id for item in self.ledger.list_accounts()]
        self.assertNotIn("A003", active_ids)
        with self.assertRaises(BusinessError):
            self.add_expense(2, "10.00", account="A003")
        summary = {
            item.account.account_id: item
            for item in self.reporting.asset_summary().items
        }
        self.assertEqual(summary["A003"].account.status, "停用")
        self.assertEqual(summary["A003"].balance, Decimal("1200.00"))

    def test_budget_can_be_cancelled(self):
        """总预算和分类预算都可以取消，取消后执行率显示为空。"""
        self.budgeting.set_total_budget("2026-11", Decimal("100.00"))
        self.budgeting.set_category_budget("2026-11", "C001", Decimal("50.00"))
        self.budgeting.clear_total_budget("2026-11")
        budget = self.budgeting.get_budget("2026-11")
        self.assertIsNone(budget.total_budget)
        self.assertIn("C001", budget.category_budgets)
        self.budgeting.clear_category_budget("2026-11", "C001")
        report = self.reporting.monthly_report("2026-11")
        self.assertIsNone(report.budget)
        self.assertEqual(report.category_budget_statuses, [])

    def test_category_delete_only_when_unused(self):
        """未被引用的分类可以删除，已被流水引用的分类必须保留。"""
        top = self.ledger.add_top_category("临时分类", EXPENSE)
        child = self.ledger.add_child_category(top.category_id, "临时子类")
        self.ledger.delete_category(child.category_id)
        self.ledger.delete_category(top.category_id)
        with self.assertRaises(BusinessError):
            self.ledger.delete_category("C001")

    def test_top5_second_level_ranking(self):
        """支出排行按二级分类汇总，最多输出 5 行且金额降序。"""
        self.add_expense(1, "100.00", "C001", "C101")
        self.add_expense(2, "80.00", "C002", "C201")
        self.add_expense(3, "60.00", "C003", "C301")
        self.add_expense(4, "40.00", "C004", "C401")
        self.add_expense(5, "20.00", "C005", "C501")
        report = self.reporting.monthly_report("2026-11")
        ranking = report.second_level_top5
        self.assertEqual(len(ranking), 5)
        self.assertEqual(ranking[0].amount, Decimal("100.00"))
        self.assertGreaterEqual(ranking[0].amount, ranking[-1].amount)
        self.assertIn("/", ranking[0].name)

    def test_report_contains_eight_indicators_within_80_columns(self):
        """完整报表包含八项指标，中文按显示宽度计算不超过 80 列。"""
        self.add_income(1, "1000.00")
        self.add_expense(2, "200.00")
        text = format_monthly_report(
            self.reporting.monthly_report("2026-11")
        )
        for label in ("1. 总收入", "2. 总支出", "3. 本月结余", "4. 日均支出"):
            self.assertIn(label, text)
        for label in ("5. 支出分类构成", "6. 支出排行", "7. 预算执行", "8. 环比变化"):
            self.assertIn(label, text)
        self.assertLessEqual(max(display_width(line) for line in text.splitlines()), 80)

    def test_empty_month_message_and_no_save(self):
        """无流水月份只返回提示，不生成空报表文件。"""
        report = self.reporting.monthly_report("2026-02")
        self.assertEqual(report.active_count, 0)
        self.assertEqual(
            format_monthly_report(report),
            "该月无记账数据",
        )
        self.assertEqual(list(self.store.reports_dir.glob("2026-02.txt")), [])

    def test_edit_amount_updates_current_balance(self):
        """修改金额后，账户存储余额应按照更正后的流水同步变化。"""
        old = self.add_expense(1, "100.00", account="A001")
        self.ledger.edit_record(
            old.record_id,
            EXPENSE,
            old.record_date,
            Decimal("150.00"),
            "C001",
            "C101",
            "A001",
            "",
            "更正金额",
            "校园食堂",
        )
        accounts = {item.account_id: item for item in self.store.load_accounts()}
        self.assertEqual(accounts["A001"].current_balance, Decimal("850.00"))

    def test_report_repeatable_except_generation_time(self):
        """同一月份连续生成两次，除生成时间外内容完全一致。"""
        self.add_income(1, "1000.00")
        self.add_expense(2, "100.00")
        first = format_monthly_report(
            self.reporting.monthly_report("2026-11")
        ).splitlines()
        second = format_monthly_report(
            self.reporting.monthly_report("2026-11")
        ).splitlines()
        first = [line for line in first if not line.startswith("生成时间：")]
        second = [line for line in second if not line.startswith("生成时间：")]
        self.assertEqual(first, second)

    def test_default_report_month_is_last_month(self):
        """月度报表默认月份必须是上个月。"""
        from ui_reports import _last_month

        current = date.today().strftime("%Y-%m")
        self.assertEqual(_last_month(), previous_month(current))

    def test_account_balance_mismatch_is_detected(self):
        """人为改坏 accounts.csv 的当前余额后，一致性校验应指出账户编号。"""
        self.add_income(1, "100.00", account="A002")
        text = self.store.accounts_path.read_text(encoding="utf-8")
        broken = text.replace(
            "A002,银行卡,储蓄卡,5000.00,5100.00,启用",
            "A002,银行卡,储蓄卡,5000.00,4999.00,启用",
        )
        self.store.accounts_path.write_text(broken, encoding="utf-8")
        result = self.maintenance.consistency_check()
        self.assertTrue(
            any("A002" in issue and "重算余额" in issue for issue in result.issues)
        )

    def test_negative_current_balance_roundtrip(self):
        """支出超过账户余额后，负的当前余额必须能重新加载并通过一致性校验。"""
        self.add_expense(1, "1200.00", account="A001")
        accounts = {
            item.account_id: item for item in self.store.load_accounts()
        }
        self.assertEqual(accounts["A001"].current_balance, Decimal("-200.00"))
        result = self.maintenance.consistency_check()
        self.assertEqual(result.issues, [])

    def test_category_referenced_by_deleted_record_cannot_be_deleted(self):
        """已被已删除流水引用的分类同样不能删除，避免一致性校验报错。"""
        record = self.add_expense(1, "20.00", "C001", "C101")
        self.ledger.delete_record(record.record_id)
        with self.assertRaises(BusinessError):
            self.ledger.delete_category("C101")
        with self.assertRaises(BusinessError):
            self.ledger.delete_category("C001")
        self.assertEqual(self.maintenance.consistency_check().issues, [])

    def test_invalid_rules_json_raises_data_file_error(self):
        """rules.json 中非法分页条数或空配置应给出中文 DataFileError。"""
        for payload in (
            '{"page_size": "abc"}',
            '{"page_size": null}',
        ):
            self.store.rules_path.write_text(payload, encoding="utf-8")
            with self.assertRaises(DataFileError):
                self.store.load_rules()

    def test_zero_current_balance_is_displayed(self):
        """当前余额为 0 时账户列表应显示 0.00，而不是回退到初始余额。"""
        self.add_expense(1, "1000.00", account="A001")
        text = format_accounts(self.store.load_accounts())
        self.assertIn("当前 0.00 元", text)

    def test_invalid_month_year_is_rejected(self):
        """0000-01 不是合法月份，应报中文校验错误。"""
        with self.assertRaises(ValidationError):
            parse_month("0000-01")

    def test_query_invalid_status_raises_without_records(self):
        """没有流水时，非法状态条件也应立即报错。"""
        with self.assertRaises(ValidationError):
            self.query.query_records(RecordFilter(status="未知状态"))

    def test_transaction_error_message_uses_real_filename(self):
        """transactions.csv 解析失败时错误信息应指向真实文件名。"""
        self.store.transactions_path.write_text(
            "transaction_id,date,type,amount,category1_id,category2_id,"
            "account_id,to_account_id,merchant,note,status,created_at,"
            "updated_at,related_record_id\n"
            "T1,2026-11-01,支出,abc,C001,C101,A001,,,,有效,,,\n",
            encoding="utf-8",
        )
        with self.assertRaises(DataFileError) as ctx:
            self.store.load_records()
        self.assertIn("transactions.csv", str(ctx.exception))

    def test_rule_summary_shows_page_and_trend(self):
        """规则参数概览显示分页条数和趋势月份数。"""
        text = format_rule_summary(self.store.load_rules())
        self.assertIn("分页条数：5", text)
        self.assertIn("趋势月份数：6", text)

    def test_console_app_initializes_menus(self):
        """界面层服务组装使用关键字参数，构造过程不依赖参数顺序。"""
        from ui import ConsoleApp

        app = ConsoleApp(self.store)
        self.assertIsNotNone(app.record_menu)
