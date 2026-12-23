"""界面层：分类、账户和资产简表菜单。

菜单功能：
1. 查看分类（含一级、二级和预算控制标志）；
2. 新增一级分类，选择收入或支出方向，支出分类可设置是否预算控制；
3. 新增二级分类，先选择一级分类再输入名称；
4. 分类改名，只修改名称不改变历史流水归属；
5. 删除未被任何流水引用的分类；
6. 查看账户（初始余额、当前余额、状态）；
7. 新增账户，选择现金、储蓄卡、信用卡或电子钱包；
8. 账户改名；
9. 停用或重新启用账户；
10. 查看多账户资产简表与合计。

交互约定：
- 菜单选项非法时只提示并重新显示菜单，不退出程序；
- 业务异常（分类不存在、名称重复、分类被引用、账户不存在等）
  统一捕获 LedgerError 并输出中文提示；
- 名称输入通过 clean_text 校验长度和空值，非法时循环重输；
- 本菜单不直接修改流水和历史数据，只调用分类/账户服务。
"""

from entities import EXPENSE, INCOME
from errors import LedgerError, ValidationError
from ui_base import BaseMenu
from validators import clean_text
from views_common import (
    format_accounts,
    format_asset_summary,
    format_category_list,
)


class CategoryAccountMenu(BaseMenu):
    """维护分类和账户主数据，不直接改历史明细。

    分类和账户都是主数据：流水只保存编号，改名不会改变历史归属；
    账户停用后不能新增流水，但历史流水和当前余额仍然保留在资产简表中。
    删除分类前会检查子分类和历史流水引用，避免产生孤立引用。
    所有业务校验在 LedgerService 中完成，本菜单只收集输入和显示结果。
    """

    def run(self) -> None:
        while True:
            print("\n【分类与账户】")
            print("1. 查看分类")
            print("2. 新增一级分类")
            print("3. 新增二级分类")
            print("4. 分类改名")
            print("5. 删除未使用的分类")
            print("6. 查看账户")
            print("7. 新增账户")
            print("8. 账户改名")
            print("9. 停用或启用账户")
            print("10. 资产简表")
            print("0. 返回主菜单")
            choice = input("请选择：").strip()
            if choice == "0":
                return
            if choice == "1":
                self._show_categories()
            elif choice == "2":
                self._add_top_category()
            elif choice == "3":
                self._add_child_category()
            elif choice == "4":
                self._rename_category()
            elif choice == "5":
                self._delete_category()
            elif choice == "6":
                self._show_accounts()
            elif choice == "7":
                self._add_account()
            elif choice == "8":
                self._rename_account()
            elif choice == "9":
                self._toggle_account()
            elif choice == "10":
                print()
                print(format_asset_summary(self.reporting.asset_summary()))
            else:
                print("请输入 0 到 10 之间的菜单编号。")
                continue
            self.pause()

    def _show_categories(self) -> None:
        """显示全部分类，包括已停用分类。"""
        print()
        print(
            format_category_list(
                self.ledger.list_categories(include_inactive=True)
            )
        )

    def _add_top_category(self) -> None:
        """新增一级分类，只有支出分类会询问是否受预算控制。"""
        direction = input("收支方向（1收入 2支出）：").strip()
        if direction not in ("1", "2", "收入", "支出"):
            print("输入无效：请选择收入或支出。")
            return
        category_type = INCOME if direction in ("1", "收入") else EXPENSE
        name = self._ask_name("一级分类名称")
        controlled = False
        if category_type == EXPENSE:
            controlled = self.ask_yes_no("是否受分类预算控制？")
        category = self.ledger.add_top_category(
            name, category_type, controlled
        )
        print(f"已新增一级分类：{category.category_id} {category.name}")

    def _add_child_category(self) -> None:
        """先选择一级分类，再新增其下的二级分类。"""
        tops = [
            item
            for kind in (INCOME, EXPENSE)
            for item in self.ledger.top_categories(kind)
        ]
        if not tops:
            print("请先新增一级分类。")
            return
        print("请选择所属一级分类：")
        for item in tops:
            print(
                f"  {item.category_id}  {item.name}  "
                f"（{item.category_type}）"
            )
        parent_id = input("一级分类编号（0 取消）：").strip()
        if parent_id == "0":
            print("已取消。")
            return
        if not any(item.category_id == parent_id for item in tops):
            print("输入无效：一级分类不存在。")
            return
        name = self._ask_name("二级分类名称")
        category = self.ledger.add_child_category(parent_id, name)
        print(f"已新增二级分类：{category.category_id} {category.name}")

    def _rename_category(self) -> None:
        """修改分类名称，历史流水仍通过编号关联，归属不变。"""
        category_id = input("要改名的分类编号：").strip()
        try:
            category = self.ledger.get_category(category_id)
        except LedgerError as exc:
            print(f"错误：{exc}")
            return
        print(f"当前名称：{category.name}")
        name = self._ask_name("新分类名称")
        updated = self.ledger.rename_category(category_id, name)
        print(f"分类已改名：{updated.category_id} {updated.name}")

    def _delete_category(self) -> None:
        """删除未被有效流水和子分类引用的分类，保留历史可追溯性。"""
        category_id = input("要删除的分类编号：").strip()
        try:
            self.ledger.delete_category(category_id)
        except LedgerError as exc:
            print(f"错误：{exc}")
            return
        print(f"已删除未被使用的分类：{category_id}")

    def _toggle_account(self) -> None:
        """停用后不能新增流水，重新启用后可以继续使用，历史不删除。

        停用账户不会从 accounts.csv 删除，也不会影响历史流水和余额；
        资产简表仍会包含停用账户，便于核对全部资金。
        """
        account_id = input("要切换状态的账户编号：").strip()
        accounts = self.ledger.list_accounts(include_inactive=True)
        target = next(
            (item for item in accounts if item.account_id == account_id),
            None,
        )
        if target is None:
            print("错误：账户不存在。")
            return
        print(f"当前状态：{target.status}")
        enabled = self.ask_yes_no("是否设为启用状态？", default=True)
        updated = self.ledger.set_account_status(account_id, enabled)
        print(f"账户 {updated.account_id} 状态已改为：{updated.status}")

    def _show_accounts(self) -> None:
        """显示全部账户，包括已停用账户。"""
        print()
        print(
            format_accounts(
                self.ledger.list_accounts(include_inactive=True)
            )
        )

    def _add_account(self) -> None:
        """新增账户，账户类型限定为现金、储蓄卡、信用卡、电子钱包。"""
        name = self._ask_name("账户名称")
        print("账户类型：1现金 2储蓄卡 3信用卡 4电子钱包")
        raw = input("请选择账户类型：").strip()
        mapping = {
            "1": "现金",
            "2": "储蓄卡",
            "3": "信用卡",
            "4": "电子钱包",
        }
        account_type = mapping.get(raw)
        if account_type is None:
            print("输入无效：请选择 1 到 4。")
            return
        opening = self.ask_opening_balance()
        account = self.ledger.add_account(name, account_type, opening)
        print(f"已新增账户：{account.account_id} {account.name}")

    def _rename_account(self) -> None:
        """修改账户名称，流水仍通过账户编号关联。"""
        account_id = input("要改名的账户编号：").strip()
        accounts = self.ledger.list_accounts(include_inactive=True)
        target = next(
            (item for item in accounts if item.account_id == account_id),
            None,
        )
        if target is None:
            print("错误：账户不存在。")
            return
        print(f"当前账户名：{target.name}")
        name = self._ask_name("新账户名")
        updated = self.ledger.rename_account(account_id, name)
        print(f"账户已改名：{updated.account_id} {updated.name}")

    @staticmethod
    def _ask_name(label: str) -> str:
        """反复读取名称，直到满足长度要求。"""
        while True:
            raw = input(f"{label}：")
            try:
                return clean_text(raw, label, 20, required=True)
            except ValidationError as exc:
                print(f"输入无效：{exc}")
