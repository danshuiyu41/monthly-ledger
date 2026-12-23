"""界面层：收支记账、修改和软删除菜单。

菜单功能：
1. 新增收入；2. 新增支出；3. 账户转账；
4. 修改记录（作废旧记录并生成关联更正记录）；
5. 删除记录（二次确认后软删除）。

录入流程：
1. 日期默认当天，金额必须为正数并保留两位小数；
2. 收入和支出选择两级分类和启用账户；转账选择不同转出和转入账户；
3. 填写备注和商户或对方；
4. 保存前通过 LedgerService.find_duplicates 检测同日期、同金额、同分类的
   重复记录，发现疑似重复时列出明细并要求用户确认（选做功能）；
5. 写入成功后显示新流水、相关账户余额和当月预算状态。

异常与提示：
- 记录号不存在、记录已作废等业务错误由 LedgerError 统一提示；
- 取消选择时直接返回菜单，不写入任何数据。
"""

from datetime import date

from entities import ACTIVE, EXPENSE, INCOME, TRANSFER
from errors import BusinessError
from ui_base import BaseMenu
from validators import format_money
from views import format_budget_status
from views_common import format_record_detail, format_record_line


class RecordMenu(BaseMenu):
    """记账子菜单，所有写入最终都交给 LedgerService。

    菜单自身只负责收集输入和显示结果：
    - 日期、金额、分类、账户均由 BaseMenu 的输入助手校验；
    - 流水写入、修改、删除和重复检测由 LedgerService 完成；
    - 记账后通过 ReportingService 刷新相关账户余额和当月预算状态。
    任何业务异常都会向上抛出 LedgerError，由主菜单统一显示中文提示。
    """

    def run(self) -> None:
        while True:
            print("\n【收支记账】")
            print("1. 新增收入")
            print("2. 新增支出")
            print("3. 账户转账")
            print("4. 修改记录")
            print("5. 删除记录")
            print("0. 返回主菜单")
            choice = input("请选择：").strip()
            if choice == "0":
                return
            if choice == "1":
                self._add_record(INCOME)
            elif choice == "2":
                self._add_record(EXPENSE)
            elif choice == "3":
                self._add_record(TRANSFER)
            elif choice == "4":
                self._edit_record()
            elif choice == "5":
                self._delete_record()
            else:
                print("请输入 0 到 5 之间的菜单编号。")
                continue
            self.pause()

    def _add_record(self, record_type: str) -> None:
        """按类型收集字段，分类和账户选择都由基类校验。

        流程：日期（默认当天）→ 金额 → 分类/账户（或转账双向账户）
        → 备注和商户 → 重复记账检测 → 调用 LedgerService.add_record。
        用户在选择过程中输入 0 取消时直接返回，不产生任何写入；
        重复检测发现疑似重复时默认不保存，只有用户明确确认才继续。
        写入成功后显示新流水、相关账户余额和当月预算执行情况。
        """
        record_date = self.ask_date("日期", default=date.today())
        amount = self.ask_money()
        targets = self._ask_record_targets(record_type)
        if targets is None:
            return
        category1_id, category2_id, account_id, to_id = targets
        note = self.ask_note()
        merchant = self.ask_text(
            "商户或对方", "本人账户" if record_type == TRANSFER else ""
        )
        if not self._confirm_duplicate(
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_id,
        ):
            print("已取消保存。")
            return
        record = self.ledger.add_record(
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_id,
            note,
            merchant,
        )
        print("\n新增成功：")
        self._print_record(record)
        self._show_after_change(record)

    def _ask_record_targets(self, record_type: str):
        """选择分类和账户；转账选择转出与转入账户，取消时返回 None。

        返回值统一为四元组 (一级分类, 二级分类, 账户, 转入账户)，
        收入和支出的转入账户为空字符串，转账的两个分类为空字符串。
        这样上层保存逻辑可以用同一套参数调用 add_record。
        """
        if record_type == TRANSFER:
            from_id = self.choose_account("转出账户")
            if from_id is None:
                return None
            to_id = self.choose_account("转入账户", exclude=from_id)
            if to_id is None:
                return None
            return "", "", from_id, to_id
        pair = self.ask_category_pair(record_type)
        if pair is None:
            return None
        account_id = self.choose_account("账户")
        if account_id is None:
            return None
        return pair[0], pair[1], account_id, ""

    def _edit_record(self) -> None:
        """修改记录：重新收集字段，业务层负责软删除和更正留痕。
        作废记录不可修改，保存前检测重复并排除自身。"""
        record = self._read_record("输入要修改的记录号：")
        if record is None:
            return
        self._print_record(record)
        if record.status != ACTIVE:
            print("该记录已经作废，不能修改。")
            return
        record_type = self.ask_record_type(default=record.record_type)
        record_date = self.ask_date("新日期", default=record.record_date)
        amount = self.ask_money("新金额（元）", default=record.amount)
        values = self._edit_category_account(record, record_type)
        if values is None:
            return
        category1_id, category2_id, account_id, to_id = values
        note = self.ask_note(default=record.note)
        merchant = self.ask_text("商户或对方", record.merchant)
        if not self._confirm_duplicate(
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_id,
            exclude_id=record.record_id,
        ):
            print("已取消修改。")
            return
        new_record = self.ledger.edit_record(
            record.record_id,
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_id,
            note,
            merchant,
        )
        print(
            f"\n已作废原记录 {record.record_id}，"
            f"并生成更正记录 {new_record.record_id}："
        )
        self._print_record(new_record)
        self._show_after_change(new_record)

    def _edit_category_account(self, record, record_type: str):
        """修改时优先保留原分类和账户，减少重复输入。

        如果新类型与原类型一致且原记录带二级分类，则把原分类作为默认值；
        如果修改为转账，则把原转出账户作为默认转出账户，转入账户默认值
        与原转出账户相同时自动清空，避免默认值违反“转出转入不能相同”规则。
        取消任何一步选择时返回 None，由上层直接返回菜单。
        """
        if record_type == TRANSFER:
            from_id = self.choose_account("转出账户", default=record.account_id)
            if from_id is None:
                return None
            to_default = record.to_account_id
            if to_default == from_id:
                to_default = None
            to_id = self.choose_account(
                "转入账户", default=to_default, exclude=from_id
            )
            if to_id is None:
                return None
            return "", "", from_id, to_id
        default_pair = None
        if record.record_type == record_type and record.category2_id:
            default_pair = (record.category1_id, record.category2_id)
        pair = self.ask_category_pair(record_type, default_pair)
        if pair is None:
            return None
        account_id = self.choose_account("账户", default=record.account_id)
        if account_id is None:
            return None
        return pair[0], pair[1], account_id, ""

    def _delete_record(self) -> None:
        """删除前显示完整内容并二次确认。

        已作废的记录不能重复删除；用户确认后只标为软删除，
        原流水仍然保存在 transactions.csv 中，后续可以追溯。
        删除成功后同样刷新账户余额和当月预算状态。
        """
        record = self._read_record("输入要删除的记录号：")
        if record is None:
            return
        self._print_record(record)
        if record.status != ACTIVE:
            print("该记录已经作废。")
            return
        if not self.ask_yes_no("确认软删除这条记录吗？"):
            print("已取消删除。")
            return
        self.ledger.delete_record(record.record_id)
        print(f"已标记为已删除，原记录仍然保留：{record.record_id}")
        self._show_after_change(record)

    def _confirm_duplicate(
        self,
        record_type: str,
        record_date: date,
        amount,
        category1_id: str,
        category2_id: str,
        account_id: str,
        to_account_id: str,
        exclude_id: str = "",
    ) -> bool:
        """检测到同日期、同金额、同分类的有效流水时要求确认。

        参数与 add_record 保持一致，exclude_id 用于修改场景排除原记录。
        没有重复时直接返回 True；发现重复时逐条列出匹配流水，
        默认选项为不保存，防止重复记账误操作。
        """
        duplicates = self.ledger.find_duplicates(
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_account_id,
            exclude_id,
        )
        if not duplicates:
            return True
        print(
            f"\n提示：发现 {len(duplicates)} 条同日期、同金额、同分类的记录："
        )
        paths = self.category_names()
        names = self.account_names()
        for item in duplicates:
            print(format_record_line(item, paths, names))
        return self.ask_yes_no("仍要保存吗？", default=False)

    def _show_after_change(self, record) -> None:
        """记账、修改或删除后立即显示相关账户余额和本月预算状态。

        余额直接读取 ReportingService.asset_summary，预算状态调用
        当月月报后排版显示；转账会同时展示转出和转入两个账户的余额。
        月份取自流水日期，因此补记历史月份时显示的是那个月的预算状态。
        """
        summary = self.reporting.asset_summary()
        account_ids = {record.account_id}
        if record.to_account_id:
            account_ids.add(record.to_account_id)
        print("\n相关账户余额：")
        for item in summary.items:
            if item.account.account_id in account_ids:
                print(
                    f"  {item.account.name}："
                    f"{format_money(item.balance)} 元"
                )
        month = record.record_date.strftime("%Y-%m")
        report = self.reporting.monthly_report(month)
        print(f"\n{month} 预算状态：")
        print(format_budget_status(report))

    def _read_record(self, prompt: str):
        """读取记录号；不存在时给出提示而不是抛出 traceback。

        空输入直接提示并返回 None；业务层抛出的 BusinessError
        （例如流水不存在）在这里转换为中文提示，避免在主菜单直接报错。
        """
        raw = input(prompt).strip()
        if not raw:
            print("记录号不能为空。")
            return None
        try:
            return self.ledger.get_record(raw)
        except BusinessError as exc:
            print(f"错误：{exc}")
            return None

    def _print_record(self, record) -> None:
        """用当前分类和账户名称显示记录，历史记录按编号关联。

        分类改名后这里会自动显示新名称，但流水内部仍使用分类编号，
        所以历史归属不会因为改名而改变。
        """
        print(
            format_record_detail(
                record, self.category_names(), self.account_names()
            )
        )
