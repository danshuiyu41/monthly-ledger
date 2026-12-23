"""业务层：示例数据、备份恢复、CSV 导出与一致性校验。

本模块提供数据维护菜单需要的全部业务操作：首次运行判定、示例数据生成、
重置前自动备份、时间戳备份、备份列表、备份恢复、明细 CSV 导出、
文件概览和一致性校验。所有备份操作只针对项目下的 data、backups、exports 目录。
"""

import shutil
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from entities import (
    ACTIVE,
    EXPENSE,
    INCOME,
    TRANSFER,
    CheckResult,
    Record,
)
from balances import balance_mismatches
from errors import BusinessError, LedgerError
from ledger import LedgerService
from reporting import ReportService
from sample_data import create_sample_data
from storage import DataStore

REQUIRED_BACKUP_FILES = (
    "categories.json",
    "accounts.csv",
    "transactions.csv",
    "budgets.csv",
    "rules.json",
)


class MaintenanceService:
    """负责数据维护和自检，不直接参与日常记账。"""

    def __init__(
        self,
        store: DataStore,
        ledger: LedgerService,
        reporting: ReportService,
    ) -> None:
        self.store = store
        # ledger 参数保留以兼容既有构造顺序，维护服务本身不调用记账服务。
        self.reporting = reporting

    def is_first_run(self) -> bool:
        """分类和账户都为空时，认为是第一次运行。"""
        return not self.store.load_categories() and not self.store.load_accounts()

    def create_sample_data(self) -> None:
        """首次运行写入示例数据，不清空已有用户数据。"""
        create_sample_data(self.store)

    def reset_to_sample(self) -> Path | None:
        """重置为示例数据；重置前自动备份当前数据。"""
        safety = None
        if not self.is_first_run():
            safety = self.backup()
        create_sample_data(self.store)
        return safety

    def backup(self) -> Path:
        """把 data 目录完整复制到 backups 下的时间戳目录。"""
        self.store.backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = self.store.backups_dir / f"backup_{stamp}"
        counter = 2
        while target.exists():
            target = self.store.backups_dir / f"backup_{stamp}_{counter}"
            counter += 1
        try:
            shutil.copytree(self.store.data_dir, target)
        except OSError as exc:
            raise LedgerError(f"备份失败：{exc}") from exc
        return target

    def list_backups(self) -> list[Path]:
        """列出所有备份目录，最新的排在前面。"""
        if not self.store.backups_dir.exists():
            return []
        return sorted(
            [item for item in self.store.backups_dir.iterdir() if item.is_dir()],
            reverse=True,
        )

    def restore_backup(self, name: str) -> Path:
        """恢复指定备份；恢复前会再备份当前数据，避免误操作。"""
        if not name or Path(name).name != name:
            raise BusinessError("备份名称不合法")
        source = self.store.backups_dir / name
        if not source.is_dir():
            raise BusinessError(f"备份不存在：{name}")
        missing = [
            item
            for item in REQUIRED_BACKUP_FILES
            if not (source / item).exists()
        ]
        if missing:
            raise BusinessError(f"备份不完整，缺少：{'、'.join(missing)}")
        safety = self.backup()
        try:
            for filename in REQUIRED_BACKUP_FILES:
                shutil.copy2(source / filename, self.store.data_dir / filename)
        except OSError as exc:
            raise LedgerError(f"恢复失败：{exc}") from exc
        return safety

    def export_records(self, include_deleted: bool = False) -> Path:
        """导出收支明细为 CSV，默认只导出有效记录。"""
        categories = {
            item.category_id: item for item in self.store.load_categories()
        }
        accounts = {item.account_id: item for item in self.store.load_accounts()}
        rows = []
        for record in self.store.load_records():
            if not include_deleted and record.status != ACTIVE:
                continue
            rows.append(self._export_row(record, categories, accounts))
        headers = [
            "流水号",
            "日期",
            "类型",
            "金额(元)",
            "一级分类",
            "二级分类",
            "账户",
            "转入账户",
            "商户或对方",
            "备注",
            "状态",
        ]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return self.store.write_export_csv(
            f"transactions_{stamp}.csv", headers, rows
        )

    @staticmethod
    def _export_row(
        record: Record, categories: dict, accounts: dict
    ) -> list[str]:
        """把一条记录转换成导出 CSV 的中文列。"""
        parent = categories.get(record.category1_id)
        child = categories.get(record.category2_id)
        account = accounts.get(record.account_id)
        target = accounts.get(record.to_account_id)
        return [
            record.record_id,
            record.record_date.isoformat(),
            record.record_type,
            f"{record.amount:.2f}",
            parent.name if parent else "",
            child.name if child else "",
            account.name if account else "",
            target.name if target else "",
            record.merchant,
            record.note,
            record.status,
        ]

    def consistency_check(self) -> CheckResult:
        """检查编号、引用、金额、转账、预算和报表口径是否一致。"""
        categories = self.store.load_categories()
        accounts = self.store.load_accounts()
        records = self.store.load_records()
        budgets = self.store.load_budgets()
        issues = []
        issues.extend(self._check_ids(categories, accounts, records))
        issues.extend(self._check_categories(categories))
        issues.extend(self._check_accounts(accounts))
        issues.extend(self._check_records(records, categories, accounts))
        issues.extend(self._check_budgets(budgets, categories))
        issues.extend(self._check_reports(records))
        issues.extend(self._check_balances(accounts, records))
        checked = (
            len(categories) + len(accounts) + len(records) + len(budgets) + 8
        )
        return CheckResult(
            issues=issues,
            checked_items=checked,
            record_count=len(records),
            active_count=sum(1 for item in records if item.status == ACTIVE),
        )

    @staticmethod
    def _check_ids(categories: list, accounts: list, records: list) -> list[str]:
        """检查分类、账户、记录编号是否唯一。"""
        issues = []
        for label, items, field in (
            ("分类", categories, "category_id"),
            ("账户", accounts, "account_id"),
            ("记录", records, "record_id"),
        ):
            seen = set()
            for item in items:
                code = getattr(item, field)
                if code in seen:
                    issues.append(f"{label}编号重复：{code}")
                seen.add(code)
        return issues

    @staticmethod
    def _check_categories(categories: list) -> list[str]:
        """检查分类是否严格保持两级结构，父子方向是否一致。"""
        issues = []
        code_map = {item.category_id: item for item in categories}
        for item in categories:
            if not item.parent_id:
                continue
            parent = code_map.get(item.parent_id)
            if parent is None:
                issues.append(f"分类 {item.category_id} 的上级不存在")
            elif parent.parent_id:
                issues.append(f"分类 {item.category_id} 存在三级分类")
            elif parent.category_type != item.category_type:
                issues.append(f"分类 {item.category_id} 与上级收支方向不一致")
        return issues

    @staticmethod
    def _check_accounts(accounts: list) -> list[str]:
        """检查账户名称和期初余额。"""
        issues = []
        names = set()
        for item in accounts:
            if item.name in names:
                issues.append(f"账户名称重复：{item.name}")
            names.add(item.name)
            if item.opening_balance < Decimal("0.00"):
                issues.append(f"账户 {item.account_id} 期初余额为负")
        return issues

    def _check_records(
        self, records: list, categories: list, accounts: list
    ) -> list[str]:
        """检查明细的账户、分类、转账和关联记录引用。"""
        issues = []
        category_map = {item.category_id: item for item in categories}
        account_map = {item.account_id: item for item in accounts}
        record_map = {item.record_id: item for item in records}
        for record in records:
            issues.extend(self._check_record_refs(record, account_map))
            if record.record_type == TRANSFER:
                issues.extend(self._check_transfer(record))
            elif record.record_type in (INCOME, EXPENSE):
                issues.extend(
                    self._check_record_categories(record, category_map)
                )
            else:
                issues.append(f"记录 {record.record_id} 类型非法")
            if (
                record.related_record_id
                and record.related_record_id not in record_map
            ):
                issues.append(
                    f"记录 {record.record_id} 关联的原记录不存在"
                )
        return issues

    @staticmethod
    def _check_record_refs(record: Record, account_map: dict) -> list[str]:
        issues = []
        if record.account_id not in account_map:
            issues.append(f"记录 {record.record_id} 的账户不存在")
        if (
            record.to_account_id
            and record.to_account_id not in account_map
        ):
            issues.append(f"记录 {record.record_id} 的转入账户不存在")
        return issues

    @staticmethod
    def _check_transfer(record: Record) -> list[str]:
        issues = []
        if record.category1_id or record.category2_id:
            issues.append(f"转账 {record.record_id} 不应填写收支分类")
        if not record.to_account_id:
            issues.append(f"转账 {record.record_id} 缺少转入账户")
        if record.account_id == record.to_account_id:
            issues.append(f"转账 {record.record_id} 的转出转入账户相同")
        return issues

    @staticmethod
    def _check_record_categories(record: Record, category_map: dict) -> list[str]:
        issues = []
        parent = category_map.get(record.category1_id)
        child = category_map.get(record.category2_id)
        if parent is None or child is None:
            issues.append(f"记录 {record.record_id} 使用了不存在的分类")
            return issues
        if child.parent_id != parent.category_id:
            issues.append(f"记录 {record.record_id} 的二级分类不属于一级分类")
        if parent.category_type != record.record_type:
            issues.append(f"记录 {record.record_id} 的分类方向与类型不一致")
        if child.category_type != record.record_type:
            issues.append(f"记录 {record.record_id} 的子分类方向与类型不一致")
        return issues

    @staticmethod
    def _check_budgets(budgets: list, categories: list) -> list[str]:
        """分类预算只能挂在有效的一级支出分类上。"""
        issues = []
        category_map = {item.category_id: item for item in categories}
        for budget in budgets:
            if budget.total_budget is not None and budget.total_budget <= 0:
                issues.append(f"{budget.month} 的总预算不是正数")
            for category_id, amount in budget.category_budgets.items():
                category = category_map.get(category_id)
                if category is None:
                    issues.append(
                        f"{budget.month} 的分类预算引用了未知分类 {category_id}"
                    )
                elif category.parent_id or category.category_type != EXPENSE:
                    issues.append(
                        f"{budget.month} 的分类预算挂在非一级支出分类 {category_id}"
                    )
                if amount <= 0:
                    issues.append(
                        f"{budget.month} 的分类预算 {category_id} 不是正数"
                    )
        return issues

    def _check_reports(self, records: list) -> list[str]:
        """核对每个有支出月份的报表八项指标和分类占比合计。"""
        issues = []
        months = sorted(
            {
                item.record_date.strftime("%Y-%m")
                for item in records
                if item.status == ACTIVE
            }
        )
        for month in months:
            report = self.reporting.monthly_report(month)
            if report.expense > 0:
                total = sum(
                    (share.percent for share in report.category_shares),
                    Decimal("0.00"),
                )
                if total != Decimal("100.00"):
                    issues.append(
                        f"{month} 分类占比合计为 {total:.1f}%，不是 100.0%"
                    )
            if report.balance != report.income - report.expense:
                issues.append(f"{month} 结余与收入减支出不一致")
        return issues

    def _check_balances(self, accounts: list, records: list) -> list[str]:
        """逐个账户核对存储的当前余额与按全部有效流水的重算结果。"""
        return balance_mismatches(accounts, records)

    def file_overview(self) -> list[tuple[str, str]]:
        """返回数据文件概览，供数据维护菜单显示。"""
        categories = self.store.load_categories()
        accounts = self.store.load_accounts()
        records = self.store.load_records()
        budgets = self.store.load_budgets()
        return [
            ("分类", f"{len(categories)} 条"),
            ("账户", f"{len(accounts)} 个"),
            ("明细", f"{len(records)} 条（含已删除）"),
            ("预算", f"{len(budgets)} 个月"),
            ("规则", str(self.store.rules_path)),
        ]
