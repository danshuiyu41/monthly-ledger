"""界面层公共排版：明细、分类、账户、资产、模板和规则说明。

显示宽度处理：
- display_width：使用 unicodedata.east_asian_width 把中文和全角字符按 2 列计算；
- pad_text：按显示宽度左右补空格，解决中英文混排对齐问题；
- clip_text：按显示宽度截断长文本，超出部分用两个点号代替。

主要文本函数：
- format_record_line：组合查询结果中的单行明细，包含转账账户方向；
- format_record_detail：修改和删除确认时的多行明细；
- format_category_list：一级分类加缩进的树形分类列表；
- format_accounts：账户列表，显示初始余额、当前余额和状态；
  **注意**：当前余额为 Decimal("0.00") 时不能用 or 回退到初始余额，
  必须用 is not None 判断，否则零余额会被错误显示成初始余额；
- format_asset_summary：多账户资产简表与合计；
- format_rule_summary：外置规则参数概览，指标开关使用中文名称。

本模块不读取文件也不修改任何业务对象，只接收实体列表并返回字符串。
"""

import unicodedata

from entities import (
    TRANSFER,
    AssetSummary,
    Category,
    Record,
    RuleConfig,
)
from validators import format_money

LINE = "=" * 62
THIN_LINE = "-" * 62


def display_width(text: str) -> int:
    """估算终端显示宽度，中文按两列计算。

    使用 unicodedata.east_asian_width 判断宽字符（W）和全角字符（F），
    其余字符按 1 列计算；用于所有表格的列宽对齐和 80 列宽度校验。
    """
    return sum(
        2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        for char in str(text)
    )


def pad_text(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补空格，使中英文混排的表格尽量对齐。

    align 为 right 时在左侧补空格，否则在右侧补空格；
    文本显示宽度已经超过目标宽度时不截断，由调用方配合 clip_text 使用。
    """
    gap = max(0, width - display_width(text))
    if align == "right":
        return " " * gap + str(text)
    return str(text) + " " * gap


def clip_text(text: str, width: int) -> str:
    """按显示宽度截断长文本，超出部分用两个点号代替。

    逐字符累加显示宽度，保证中文不被拆成半个字符，
    最多保留 width - 2 列内容，最后追加两个点号。
    """
    if display_width(text) <= width:
        return str(text)
    result = ""
    for char in str(text):
        if display_width(result + char) > width - 2:
            break
        result += char
    return result + ".."


def format_asset_summary(summary: AssetSummary) -> str:
    """生成多账户资产简表。

    每一行显示账户编号、名称、类型和当前余额，最后输出资产合计，
    并说明转账只在账户之间移动、不改变资产合计。
    """
    lines = [
        LINE,
        "账户余额与资产简表",
        THIN_LINE,
        "编号   账户名            类型        当前余额(元)",
    ]
    for item in summary.items:
        lines.append(
            pad_text(item.account.account_id, 7)
            + pad_text(item.account.name, 18)
            + pad_text(item.account.account_type, 12)
            + pad_text(format_money(item.balance), 14, "right")
        )
    lines.append(THIN_LINE)
    lines.append(f"资产合计：{format_money(summary.total_balance)} 元")
    lines.append("说明：转账只在账户之间移动，不改变资产合计。")
    return "\n".join(lines)


def format_record_line(
    record: Record,
    category_paths: dict[str, str],
    account_names: dict[str, str],
) -> str:
    """把一条明细格式化成查询结果中的一行。

    收入支出显示“一级 / 二级”分类路径和单个账户；转账显示
    “账户转账”以及“转出账户 -> 转入账户”的方向；同时显示状态、备注和商户。
    分类和账户名称按编号从映射中取得，名称变动后显示最新名称。
    """
    if record.record_type == TRANSFER:
        category = "账户转账"
        account = (
            f"{account_names.get(record.account_id, record.account_id)} -> "
            f"{account_names.get(record.to_account_id, record.to_account_id)}"
        )
    else:
        category = category_paths.get(record.category2_id, "未知分类")
        account = account_names.get(record.account_id, record.account_id)
    note = record.note or "无备注"
    return (
        f"{record.record_id} {record.record_date.isoformat()} "
        f"{record.record_type} {format_money(record.amount)} 元 "
        f"{category} [{account}] [{record.status}] {note}"
        f" 商户:{record.merchant or '无'}"
    )


def format_record_detail(
    record: Record,
    category_paths: dict[str, str],
    account_names: dict[str, str],
) -> str:
    """生成修改或删除确认时显示的多行明细。

    通常用于流水修改、删除前展示完整字段，包括记录号、日期、类型、金额、
    分类、账户、商户、备注、状态和关联原记录号，方便用户二次确认。
    """
    if record.record_type == TRANSFER:
        category = "账户转账"
        account = (
            f"{account_names.get(record.account_id, record.account_id)} -> "
            f"{account_names.get(record.to_account_id, record.to_account_id)}"
        )
    else:
        category = category_paths.get(record.category2_id, "未知分类")
        account = account_names.get(record.account_id, record.account_id)
    return "\n".join(
        [
            f"记录号：{record.record_id}",
            f"日期：{record.record_date.isoformat()}",
            f"类型：{record.record_type}",
            f"金额：{format_money(record.amount)} 元",
            f"分类：{category}",
            f"账户：{account}",
            f"商户或对方：{record.merchant or '无'}",
            f"备注：{record.note or '无备注'}",
            f"状态：{record.status}",
            f"关联原记录：{record.related_record_id or '无'}",
        ]
    )


def format_category_list(categories: list[Category]) -> str:
    """分类列表采用一级分类加缩进的树形显示。

    先按 parent_id 把二级分类分组，再遍历一级分类依次输出并缩进显示，
    同时显示一级分类的收支方向和预算控制标志。
    """
    lines = [LINE, "分类列表（编号、名称、收支方向、预算控制）", THIN_LINE]
    tops = [item for item in categories if not item.parent_id]
    children = {}
    for item in categories:
        if item.parent_id:
            children.setdefault(item.parent_id, []).append(item)
    for parent in tops:
        flag = "是" if parent.budget_controlled else "否"
        lines.append(
            f"{parent.category_id}  {parent.name}  "
            f"{parent.category_type}  预算控制:{flag}"
        )
        for child in children.get(parent.category_id, []):
            lines.append(
                f"    {child.category_id}  {child.name}  "
                f"{child.category_type}"
            )
    return "\n".join(lines)


def format_accounts(accounts: list) -> str:
    """账户列表同时显示初始余额、当前余额和启用状态。

    当前余额必须用 is not None 判断再回退到初始余额；
    因为 Decimal("0.00") 在布尔上下文中为假，用 or 会把零余额错显示为初始余额。
    """
    lines = [LINE, "账户列表（初始余额与当前余额）", THIN_LINE]
    for item in accounts:
        current = (
            item.current_balance
            if item.current_balance is not None
            else item.opening_balance
        )
        lines.append(
            f"{item.account_id}  {item.name}  {item.account_type}  "
            f"初始 {format_money(item.opening_balance)}  "
            f"当前 {format_money(current)} 元  [{item.status}]"
        )
    return "\n".join(lines)


def format_rule_summary(rules: RuleConfig) -> str:
    """在数据维护菜单中显示分页条数和趋势月份数。"""
    return "\n".join(
        [
            LINE,
            "当前规则参数（data/rules.json）",
            THIN_LINE,
            f"分页条数：{rules.page_size}",
            f"趋势月份数：{rules.recent_months}",
        ]
    )
