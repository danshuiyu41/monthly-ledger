"""数据层的底层文件读写与实体行转换。

这些函数只处理 CSV/JSON 的格式问题，不打印任何菜单，也不参与业务判断。

主要职责：
1. 定义 accounts、transactions、budgets 三张 CSV 的统一表头顺序；
2. write_csv 与 append_csv_row 统一使用 UTF-8 编码写入，写失败转成中文 DataFileError；
3. read_rows 一次读取表头和数据行，检查空文件、重复表头、字段数量不符和非法列数；
4. read_table 在 read_rows 基础上检查关键字段是否齐全（字段可以多但不能少）；
5. account_from_row / record_from_row 把 CSV 行转成实体对象，并校验状态、类型、金额和日期；
6. account_to_row / record_to_row 把实体对象转回 CSV 行，金额统一输出两位小数；
7. ensure_unique_ids 在写出前检查编号重复，防止脏数据进入文件；
8. write_records_file 用于软删除、更正和初始化时的整表回写；
9. write_text_file、write_export_file 处理报表和导出文件；
10. wrap_row_error 统一把某一行解析错误包装成包含文件名和行号的中文异常。

异常约定：
文件缺失、为空、缺表头、重复表头、列数不符、编码错误均抛 DataFileError；
单行字段非法在转换时抛出 ValueError 或 ValidationError，再由 DataStore 包装。

本模块不依赖 storage.py，避免循环导入；所有路径由调用方传入。
"""

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from entities import (
    ACCOUNT_DISABLED,
    ACCOUNT_ENABLED,
    ACTIVE,
    DELETED,
    EXPENSE,
    INCOME,
    TRANSFER,
    Account,
    Category,
    Record,
)
from errors import BusinessError, DataFileError
from validators import parse_balance, parse_date, parse_opening_balance

CATEGORY_HEADERS = [
    "category_id",
    "parent_id",
    "name",
    "category_type",
    "budget_controlled",
    "status",
]
ACCOUNT_HEADERS = [
    "account_id",
    "name",
    "account_type",
    "opening_balance",
    "current_balance",
    "status",
]
TRANSACTION_HEADERS = [
    "transaction_id",
    "date",
    "type",
    "amount",
    "category1_id",
    "category2_id",
    "account_id",
    "to_account_id",
    "merchant",
    "note",
    "status",
    "created_at",
    "updated_at",
    "related_record_id",
]
# 旧名字作为别名保留，避免调用方因重命名被大面积改动。
RECORD_HEADERS = TRANSACTION_HEADERS
BUDGET_HEADERS = [
    "month",
    "scope",
    "category1_id",
    "category_name",
    "budget_amount",
]
CATEGORY_TYPES = (INCOME, EXPENSE)
RECORD_TYPES = (INCOME, EXPENSE, TRANSFER)
STATUS_VALUES = (ACTIVE, DELETED)


def write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    """用 UTF-8 覆盖写入 CSV，所有文件都使用统一的表头顺序。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(headers)
            writer.writerows(rows)
    except OSError as exc:
        raise DataFileError(f"写入 {path.name} 失败：{exc}") from exc


def create_csv_if_missing(path: Path, headers: list[str]) -> None:
    """只在文件不存在时创建空表，不覆盖已有数据。"""
    if not path.exists():
        write_csv(path, headers, [])


def _read_csv_with_header(
    path: Path,
) -> tuple[list[str], list[dict[str, str]]]:
    """一次读取 CSV 的表头和数据行，避免重复打开文件。"""
    if not path.exists():
        raise DataFileError(f"数据文件缺失：{path.name}")
    try:
        with path.open("r", encoding="utf-8", newline="") as file:
            reader = csv.reader(file)
            header = next(reader, None)
            if not header:
                raise DataFileError(f"{path.name} 是空文件或缺少表头")
            header = [name.lstrip("\ufeff").strip() for name in header]
            if len(set(header)) != len(header):
                raise DataFileError(f"{path.name} 存在重复表头")
            rows = []
            for line_no, values in enumerate(reader, start=2):
                if not values or all(not item.strip() for item in values):
                    continue
                if len(values) != len(header):
                    raise DataFileError(
                        f"{path.name} 第 {line_no} 行字段数量不符"
                    )
                rows.append(dict(zip(header, values)))
            return header, rows
    except DataFileError:
        raise
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DataFileError(f"读取 {path.name} 失败：{exc}") from exc


def read_rows(path: Path) -> list[dict[str, str]]:
    """读取 CSV 并检查表头、列数，空行会被跳过。"""
    _, rows = _read_csv_with_header(path)
    return rows


def read_table(path: Path, required: list[str]) -> list[dict[str, str]]:
    """读取表并检查关键字段，字段可以多但不能少。"""
    header, rows = _read_csv_with_header(path)
    missing = [name for name in required if name not in header]
    if missing:
        raise DataFileError(f"{path.name} 缺少字段：{'、'.join(missing)}")
    return rows


def append_csv_row(path: Path, headers: list[str], row: list[str]) -> None:
    """追加一行；若文件刚刚损坏或缺失则给出中文错误。"""
    if not path.exists():
        write_csv(path, headers, [])
    try:
        with path.open("a", encoding="utf-8", newline="") as file:
            csv.writer(file).writerow(row)
    except OSError as exc:
        raise DataFileError(f"写入 {path.name} 失败：{exc}") from exc


def parse_bool(text: str) -> bool:
    """兼容 1/0、是/否、true/false 三种布尔写法。"""
    value = str(text).strip().lower()
    if value in ("1", "true", "是", "y", "yes"):
        return True
    if value in ("0", "false", "否", "n", "no", ""):
        return False
    raise ValueError(f"无法识别的布尔值：{text}")


def require_value(value: str | None, field: str) -> str:
    """数据文件中的关键字段不能为空。"""
    cleaned = str(value or "").strip()
    if not cleaned:
        raise DataFileError(f"字段 {field} 不能为空")
    return cleaned


def ensure_unique_ids(items: list, label: str) -> None:
    """写出前检查编号重复，防止脏数据进入文件。"""
    seen = set()
    for item in items:
        code = getattr(item, "record_id", None) or getattr(
            item, "category_id", None
        ) or getattr(item, "account_id", None)
        if code in seen:
            raise BusinessError(f"{label}编号重复：{code}")
        seen.add(code)


def category_to_row(item: Category) -> list[str]:
    """分类对象转 CSV 行。"""
    return [
        item.category_id,
        item.parent_id,
        item.name,
        item.category_type,
        "1" if item.budget_controlled else "0",
        item.status,
    ]


def category_from_row(row: dict[str, str]) -> Category:
    """CSV 行转分类对象，非法方向或状态会抛出中文异常。"""
    category_type = row["category_type"].strip()
    if category_type not in CATEGORY_TYPES:
        raise ValueError(f"收支归属非法：{category_type}")
    status = row["status"].strip()
    if status not in STATUS_VALUES:
        raise ValueError(f"状态非法：{status}")
    return Category(
        category_id=require_value(row["category_id"], "category_id"),
        parent_id=row["parent_id"].strip(),
        name=require_value(row["name"], "name"),
        category_type=category_type,
        budget_controlled=parse_bool(row["budget_controlled"]),
        status=status,
    )


def account_to_row(item: Account) -> list[str]:
    """账户对象转 CSV 行，同时保存初始余额和当前余额。"""
    current = item.current_balance
    if current is None:
        current = item.opening_balance
    return [
        item.account_id,
        item.name,
        item.account_type,
        f"{item.opening_balance:.2f}",
        f"{current:.2f}",
        item.status,
    ]


def account_from_row(row: dict[str, str]) -> Account:
    """CSV 行转账户对象，当前余额必须单独保存。"""
    status = row["status"].strip()
    if status not in (ACCOUNT_ENABLED, ACCOUNT_DISABLED):
        raise ValueError(f"账户状态非法：{status}")
    return Account(
        account_id=require_value(row["account_id"], "account_id"),
        name=require_value(row["name"], "name"),
        account_type=require_value(row["account_type"], "account_type"),
        opening_balance=parse_opening_balance(row["opening_balance"]),
        current_balance=parse_balance(row["current_balance"], "当前余额"),
        status=status,
    )


def record_to_row(record: Record) -> list[str]:
    """记录对象转 transactions.csv 的一行。"""
    return [
        record.record_id,
        record.record_date.isoformat(),
        record.record_type,
        f"{record.amount:.2f}",
        record.category1_id,
        record.category2_id,
        record.account_id,
        record.to_account_id,
        record.merchant,
        record.note,
        record.status,
        record.created_at,
        record.updated_at,
        record.related_record_id,
    ]


def record_from_row(row: dict[str, str]) -> Record:
    """CSV 行转记录对象，金额必须为正且最多两位小数。"""
    record_type = row["type"].strip()
    if record_type not in RECORD_TYPES:
        raise ValueError(f"收支类型非法：{record_type}")
    status = row["status"].strip()
    if status not in STATUS_VALUES:
        raise ValueError(f"状态非法：{status}")
    try:
        amount = Decimal(row["amount"].strip())
    except InvalidOperation as exc:
        raise ValueError("金额格式非法") from exc
    if amount <= Decimal("0.00") or amount != amount.quantize(Decimal("0.01")):
        raise ValueError("金额必须为正数且最多两位小数")
    return Record(
        record_id=require_value(row["transaction_id"], "transaction_id"),
        record_date=parse_date(row["date"].strip(), "日期"),
        record_type=record_type,
        amount=amount,
        category1_id=row["category1_id"].strip(),
        category2_id=row["category2_id"].strip(),
        account_id=row["account_id"].strip(),
        to_account_id=row["to_account_id"].strip(),
        merchant=row["merchant"].strip(),
        note=row["note"].strip(),
        status=status,
        created_at=row["created_at"].strip(),
        updated_at=row["updated_at"].strip(),
        related_record_id=row["related_record_id"].strip(),
    )


def write_records_file(path: Path, records: list[Record]) -> None:
    """重写流水文件，供软删除、更正和初始化使用。"""
    ensure_unique_ids(records, "流水")
    write_csv(path, TRANSACTION_HEADERS, [record_to_row(item) for item in records])


def write_text_file(path: Path, text: str) -> Path:
    """写入 UTF-8 文本文件，用于报表。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise DataFileError(f"写入 {path.name} 失败：{exc}") from exc
    return path


def write_export_file(
    directory: Path,
    filename: str,
    headers: list[str],
    rows: list[list[str]],
) -> Path:
    """写入导出 CSV，并返回完整路径。"""
    path = directory / filename
    write_csv(path, headers, rows)
    return path


def reset_csv_files(paths: dict[str, Path]) -> None:
    """清空业务 CSV，分类 JSON 和规则 JSON 由数据层另行处理。"""
    headers_map = {
        "accounts": ACCOUNT_HEADERS,
        "records": TRANSACTION_HEADERS,
        "budgets": BUDGET_HEADERS,
    }
    for key, header in headers_map.items():
        write_csv(paths[key], header, [])


def wrap_row_error(filename: str, index: int, error: Exception) -> DataFileError:
    """统一把某一行的解析异常包装成带文件名的中文错误。"""
    return DataFileError(f"{filename} 第 {index} 条记录有误：{error}")
