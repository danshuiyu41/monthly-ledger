"""数据层：DataStore 把 CSV/JSON 行转换成实体对象，
并统一管理 data、reports、exports、backups 目录及全部持久化入口。"""

import json
from datetime import datetime
from pathlib import Path

from entities import (
    ACTIVE,
    DELETED,
    Budget,
    Category,
    Record,
    RuleConfig,
    Account,
)
from errors import BusinessError, DataFileError, ValidationError
from storage_io import (
    ACCOUNT_HEADERS,
    BUDGET_HEADERS,
    RECORD_HEADERS,
    TRANSACTION_HEADERS,
    account_from_row,
    account_to_row,
    append_csv_row,
    create_csv_if_missing,
    ensure_unique_ids,
    parse_bool,
    read_table,
    record_from_row,
    record_to_row,
    reset_csv_files,
    write_csv,
    write_export_file,
    write_records_file,
    write_text_file,
    wrap_row_error,
)
from validators import parse_money, parse_month


class DataStore:
    """所有文件路径都相对项目目录，复制项目后仍可直接运行。"""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        if base_dir is None:
            base_dir = Path(__file__).resolve().parent
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        self.reports_dir = self.base_dir / "reports"
        self.exports_dir = self.base_dir / "exports"
        self.backups_dir = self.base_dir / "backups"
        self.categories_path = self.data_dir / "categories.json"
        self.accounts_path = self.data_dir / "accounts.csv"
        self.transactions_path = self.data_dir / "transactions.csv"
        self.records_path = self.transactions_path
        self.budgets_path = self.data_dir / "budgets.csv"
        self.rules_path = self.data_dir / "rules.json"
        self.ensure_files()

    def ensure_files(self) -> None:
        """创建目录和缺失的文件，已有数据不会被覆盖。"""
        for directory in (
            self.data_dir,
            self.reports_dir,
            self.exports_dir,
            self.backups_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        if not self.categories_path.exists():
            self._write_categories([])
        create_csv_if_missing(self.accounts_path, ACCOUNT_HEADERS)
        create_csv_if_missing(self.transactions_path, TRANSACTION_HEADERS)
        create_csv_if_missing(self.budgets_path, BUDGET_HEADERS)
        if not self.rules_path.exists():
            self.save_rules(RuleConfig())

    def _write_categories(self, categories: list[Category]) -> None:
        """把分类对象写成 categories.json，保持布尔值而不是字符串。"""
        ensure_unique_ids(categories, "分类")
        data = [
            {
                "category_id": item.category_id,
                "parent_id": item.parent_id,
                "name": item.name,
                "category_type": item.category_type,
                "budget_controlled": bool(item.budget_controlled),
                "status": item.status,
            }
            for item in categories
        ]
        try:
            with self.categories_path.open("w", encoding="utf-8") as file:
                json.dump(data, file, ensure_ascii=False, indent=2)
                file.write("\n")
        except OSError as exc:
            raise DataFileError(f"写入 categories.json 失败：{exc}") from exc

    def load_categories(self) -> list[Category]:
        """读取 categories.json；空数组返回空列表。"""
        if not self.categories_path.exists():
            raise DataFileError("分类文件缺失：categories.json")
        try:
            with self.categories_path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            if not isinstance(data, list):
                raise ValueError("分类文件根节点必须是数组")
            return [
                self._category_from_dict(item, index)
                for index, item in enumerate(data, start=1)
            ]
        except DataFileError:
            raise
        except (OSError, ValueError, json.JSONDecodeError, ValidationError) as exc:
            raise DataFileError(f"categories.json 内容有误：{exc}") from exc

    def _category_from_dict(self, item: dict, index: int) -> Category:
        """从 JSON 对象构造分类，并校验方向、状态和布尔字段。"""
        if not isinstance(item, dict):
            raise DataFileError(f"categories.json 第 {index} 项不是对象")
        try:
            kind = str(item.get("category_type", "")).strip()
            if kind not in ("收入", "支出"):
                raise ValueError(f"收支归属非法：{kind}")
            status = str(item.get("status", ACTIVE)).strip()
            if status not in (ACTIVE, DELETED):
                raise ValueError(f"状态非法：{status}")
            budget = item.get("budget_controlled", False)
            if not isinstance(budget, bool):
                budget = parse_bool(str(budget))
            category_id = str(item.get("category_id", "")).strip()
            name = str(item.get("name", "")).strip()
            if not category_id or not name:
                raise ValueError("分类编号和名称不能为空")
            return Category(
                category_id=category_id,
                parent_id=str(item.get("parent_id", "")).strip(),
                name=name,
                category_type=kind,
                budget_controlled=budget,
                status=status,
            )
        except (ValueError, TypeError) as exc:
            raise DataFileError(
                f"categories.json 第 {index} 项有误：{exc}"
            ) from exc

    def save_categories(self, categories: list[Category]) -> None:
        """分类是主数据，允许整体保存；编号必须唯一。"""
        self._write_categories(categories)

    def load_accounts(self) -> list[Account]:
        """读取账户文件，后续余额由明细重新计算。"""
        rows = read_table(self.accounts_path, ACCOUNT_HEADERS)
        items = []
        for index, row in enumerate(rows, start=1):
            try:
                items.append(account_from_row(row))
            except (ValueError, DataFileError, ValidationError) as exc:
                raise wrap_row_error("accounts.csv", index, exc) from exc
        return items

    def save_accounts(self, accounts: list[Account]) -> None:
        """保存账户主数据，编号必须唯一。"""
        ensure_unique_ids(accounts, "账户")
        write_csv(
            self.accounts_path,
            ACCOUNT_HEADERS,
            [account_to_row(item) for item in accounts],
        )

    def load_records(self) -> list[Record]:
        """读取明细文件，逐行还原 Record 对象。"""
        rows = read_table(self.transactions_path, TRANSACTION_HEADERS)
        items = []
        for index, row in enumerate(rows, start=1):
            try:
                items.append(record_from_row(row))
            except (ValueError, DataFileError, ValidationError) as exc:
                raise wrap_row_error("transactions.csv", index, exc) from exc
        return items

    def append_record(self, record: Record) -> None:
        """追加明细；记录号重复时拒绝写入。"""
        records = self.load_records()
        if any(item.record_id == record.record_id for item in records):
            raise BusinessError(f"记录编号重复：{record.record_id}")
        append_csv_row(
            self.transactions_path, TRANSACTION_HEADERS, record_to_row(record)
        )

    def replace_record(self, old_id: str, new_record: Record) -> None:
        """作废旧记录并追加更正记录，原金额和分类字段不变。"""
        records = self.load_records()
        old = self._find_record(records, old_id)
        if old.status != ACTIVE:
            raise BusinessError(f"记录 {old_id} 已经作废，不能再次修改")
        if any(item.record_id == new_record.record_id for item in records):
            raise BusinessError(f"记录编号重复：{new_record.record_id}")
        old.status = DELETED
        old.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        records.append(new_record)
        self._write_records(records)

    def mark_record_deleted(self, record_id: str) -> None:
        """只修改状态字段，不物理删除明细。"""
        records = self.load_records()
        record = self._find_record(records, record_id)
        if record.status != ACTIVE:
            raise BusinessError(f"记录 {record_id} 已经作废")
        record.status = DELETED
        record.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._write_records(records)

    @staticmethod
    def _find_record(records: list[Record], record_id: str) -> Record:
        for record in records:
            if record.record_id == record_id:
                return record
        raise BusinessError(f"记录不存在：{record_id}")

    def _write_records(self, records: list[Record]) -> None:
        write_records_file(self.transactions_path, records)

    def write_records(self, records: list[Record]) -> None:
        """仅供示例数据初始化使用，正常记账走 append_record。"""
        write_records_file(self.transactions_path, records)

    def load_budgets(self) -> list[Budget]:
        """把预算行合并成每个月一个 Budget 对象。"""
        rows = read_table(self.budgets_path, BUDGET_HEADERS)
        budgets: dict[str, Budget] = {}
        for index, row in enumerate(rows, start=1):
            try:
                self._apply_budget_row(budgets, row)
            except (ValueError, DataFileError, ValidationError) as exc:
                raise wrap_row_error("budgets.csv", index, exc) from exc
        return list(budgets.values())

    def _apply_budget_row(
        self, budgets: dict[str, Budget], row: dict[str, str]
    ) -> None:
        """预算范围是总预算或分类预算，两类行的字段组合不同。"""
        month = parse_month(row["month"].strip())
        scope = row["scope"].strip()
        category_id = row["category1_id"].strip()
        amount_text = row["budget_amount"].strip()
        budget = budgets.setdefault(month, Budget(month=month))
        if scope == "总预算":
            if category_id:
                raise ValueError("总预算行不能填写分类")
            if budget.total_budget is not None:
                raise ValueError("同一月份设置了多次总预算")
            budget.total_budget = parse_money(amount_text, "总预算")
        elif scope == "分类预算":
            if not category_id:
                raise ValueError("分类预算行必须填写分类编号")
            if category_id in budget.category_budgets:
                raise ValueError(f"分类预算重复：{category_id}")
            budget.category_budgets[category_id] = parse_money(
                amount_text, "分类预算"
            )
        else:
            raise ValueError("预算范围只能是总预算或分类预算")

    def save_budgets(self, budgets: list[Budget]) -> None:
        """预算允许修改，按范围写入总预算行和分类预算行。"""
        category_names = {
            item.category_id: item.name
            for item in self.load_categories()
        }
        rows: list[list[str]] = []
        for budget in sorted(budgets, key=lambda item: item.month):
            if budget.total_budget is not None:
                rows.append(
                    [
                        budget.month,
                        "总预算",
                        "",
                        "",
                        f"{budget.total_budget:.2f}",
                    ]
                )
            for category_id, amount in sorted(
                budget.category_budgets.items()
            ):
                rows.append(
                    [
                        budget.month,
                        "分类预算",
                        category_id,
                        category_names.get(category_id, category_id),
                        f"{amount:.2f}",
                    ]
                )
        write_csv(self.budgets_path, BUDGET_HEADERS, rows)

    def load_rules(self) -> RuleConfig:
        """读取 rules.json，格式错误时抛出 DataFileError。"""
        if not self.rules_path.exists():
            raise DataFileError("规则文件缺失：rules.json")
        try:
            with self.rules_path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            if not isinstance(data, dict):
                raise ValueError("规则文件根节点必须是对象")
            return self._parse_rules(data)
        except (
            OSError,
            ValueError,
            TypeError,
            json.JSONDecodeError,
        ) as exc:
            raise DataFileError(f"rules.json 内容有误：{exc}") from exc

    def _parse_rules(self, data: dict) -> RuleConfig:
        """逐项校验外置的分页条数和趋势月份数。"""
        page_size = int(data.get("page_size", 5))
        recent_months = int(data.get("recent_months", 6))
        if page_size <= 0:
            raise ValueError("page_size 必须大于 0")
        if recent_months <= 0:
            raise ValueError("recent_months 必须大于 0")
        return RuleConfig(
            page_size=page_size,
            recent_months=recent_months,
        )

    def save_rules(self, rules: RuleConfig) -> None:
        """保存规则参数，用于初始化和恢复默认值。"""
        try:
            with self.rules_path.open("w", encoding="utf-8") as file:
                json.dump(rules.to_dict(), file, ensure_ascii=False, indent=2)
                file.write("\n")
        except OSError as exc:
            raise DataFileError(f"写入 rules.json 失败：{exc}") from exc

    def write_report_text(self, filename: str, text: str) -> Path:
        """把月报或趋势文本保存到 reports 目录。"""
        return write_text_file(self.reports_dir / filename, text)

    def write_export_csv(
        self, filename: str, headers: list[str], rows: list[list[str]]
    ) -> Path:
        """把导出数据写入 exports 目录。"""
        return write_export_file(self.exports_dir, filename, headers, rows)

    def reset_data_files(self) -> None:
        """供示例数据重置使用，只清空 CSV，不影响 rules.json。"""
        reset_csv_files(
            {
                "accounts": self.accounts_path,
                "records": self.transactions_path,
                "budgets": self.budgets_path,
            }
        )
        self._write_categories([])
