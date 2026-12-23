"""界面层：快捷查询、组合筛选和分页显示。

菜单功能：
1. 查询本月有效流水；
2. 查询上月有效流水；
3. 查询自定义日期区间；
4. 组合条件查询：日期区间、收支类型、状态、一级分类、
   二级分类、账户、金额下限与上限、关键字。

分页展示：
- 每页条数来自 data/rules.json 的 page_size，修改规则后无需改代码；
- 显示当前页码、总页数和总条数；
- 支持 n 下一页、p 上一页、q 返回，到达边界时给出中文提示。

输入允许为空表示不限，所有条件最终组装为 RecordFilter 对象交给
QueryService.query_records 统一过滤，界面层不直接读取流水文件。
展示格式由 views_common.format_record_line 统一生成。
"""

from datetime import date

from entities import (
    ACTIVE,
    ALL_STATUS,
    DELETED,
    EXPENSE,
    INCOME,
    RecordFilter,
)
from ui_base import BaseMenu
from validators import month_bounds, previous_month
from views_common import format_record_line


class QueryMenu(BaseMenu):
    """查询子菜单，分页条数来自 rules.json。

    本菜单只负责把用户输入组装成 RecordFilter 对象并展示结果，
    真正的筛选和排序逻辑全部由 QueryService.query_records 完成：
    - 菜单 1 和 2 分别构造本月、上月日期区间；
    - 菜单 3 读取自定义开始和结束日期；
    - 菜单 4 逐项读取类型、状态、分类、账户、金额区间和关键字；
    - 查询结果按 page_size 分页，用 n/p/q 控制翻页或返回。
    """

    def run(self) -> None:
        while True:
            print("\n【账目查询】")
            print("1. 查询本月")
            print("2. 查询上月")
            print("3. 查询自定义日期区间")
            print("4. 组合条件查询")
            print("0. 返回主菜单")
            choice = input("请选择：").strip()
            if choice == "0":
                return
            if choice == "1":
                self._show_records(self.query.query_records(
                    self._month_filter(date.today().strftime("%Y-%m"))
                ))
            elif choice == "2":
                month = previous_month(date.today().strftime("%Y-%m"))
                self._show_records(
                    self.query.query_records(self._month_filter(month))
                )
            elif choice == "3":
                self._custom_range()
            elif choice == "4":
                self._query_with_filters()
            else:
                print("请输入 0 到 4 之间的菜单编号。")
                continue
            self.pause()

    @staticmethod
    def _month_filter(month: str) -> RecordFilter:
        """本月、上月快捷查询只限定日期区间和有效状态。

        使用 month_bounds 取当月第一天和最后一天，跨年的 12 月与
        次年 1 月由 previous_month 正确计算，不会出现串月。
        """
        start, end = month_bounds(month)
        return RecordFilter(start_date=start, end_date=end)

    def _custom_range(self) -> None:
        """自定义日期区间快捷查询。

        开始和结束日期都必填；如果开始日期晚于结束日期，
        QueryService 会抛出 ValidationError，由主菜单统一提示。
        结果只包含有效流水，并按日期倒序展示。
        """
        start = self.ask_date("开始日期")
        end = self.ask_date("结束日期")
        records = self.query.query_records(
            RecordFilter(start_date=start, end_date=end)
        )
        print(f"\n日期区间内共有 {len(records)} 条有效流水。")
        self._show_records(records)

    def _query_with_filters(self) -> None:
        """按日期、类型、分类、账户、金额、关键字和状态组合筛选。

        每一项都可以直接回车留空表示不限；一级分类选择后才继续选择
        其下的二级分类；账户列表包含已停用账户，便于查看历史流水。
        金额下限和上限若同时填写且下限大于上限，由业务层拒绝查询。
        所有条件最终一次性交给 QueryService，避免界面层写筛选逻辑。
        """
        start_date = self.ask_date("开始日期（可空）", optional=True)
        end_date = self.ask_date("结束日期（可空）", optional=True)
        record_type = self.ask_record_type(optional=True)
        status = self._ask_status()
        category1 = self._ask_top_category()
        category2 = ""
        if category1:
            category2 = self._ask_child_category(category1)
        account = self._ask_account()
        min_amount = self.ask_optional_money("金额下限（元，可空）")
        max_amount = self.ask_optional_money("金额上限（元，可空）")
        keyword = input("关键字（备注、流水号、分类、商户、账户，回车不限）：").strip()
        condition = RecordFilter(
            start_date=start_date,
            end_date=end_date,
            record_type=record_type,
            category1_id=category1,
            category2_id=category2,
            account_id=account,
            min_amount=min_amount,
            max_amount=max_amount,
            keyword=keyword,
            status=status,
        )
        records = self.query.query_records(condition)
        print(f"\n符合条件的记录共 {len(records)} 条。")
        self._show_records(records)

    def _ask_status(self) -> str:
        """读取查询状态，回车或非法输入默认按有效流水查询。"""
        print("状态：1有效（默认） 2已删除 3全部")
        raw = input("请选择：").strip()
        if raw == "2":
            return DELETED
        if raw == "3":
            return ALL_STATUS
        return ACTIVE

    def _ask_top_category(self) -> str:
        """读取一级分类筛选条件，空值或 0 表示不限。"""
        tops = [
            item
            for kind in (INCOME, EXPENSE)
            for item in self.ledger.top_categories(kind)
        ]
        if not tops:
            return ""
        print("一级分类（0 或回车表示不限）：")
        for item in tops:
            print(f"  {item.category_id}  {item.name}  （{item.category_type}）")
        while True:
            raw = input("一级分类编号：").strip()
            if not raw or raw == "0":
                return ""
            if any(item.category_id == raw for item in tops):
                return raw
            print("输入无效：请选择列表中的一级分类编号。")

    def _ask_child_category(self, parent_id: str) -> str:
        """读取所属一级分类下的二级分类条件，空值表示不限。"""
        children = self.ledger.child_categories(parent_id)
        if not children:
            return ""
        print("二级分类（0 或回车表示不限）：")
        for item in children:
            print(f"  {item.category_id}  {item.name}")
        while True:
            raw = input("二级分类编号：").strip()
            if not raw or raw == "0":
                return ""
            if any(item.category_id == raw for item in children):
                return raw
            print("输入无效：请选择列表中的二级分类编号。")

    def _ask_account(self) -> str:
        """账户筛选包含停用账户，便于查看历史流水。

        列表显示每个账户的当前状态，输入编号必须存在于列表中，
        空值或 0 表示不限账户。
        """
        accounts = self.ledger.list_accounts(include_inactive=True)
        if not accounts:
            return ""
        print("账户（0 或回车表示不限）：")
        for item in accounts:
            print(f"  {item.account_id}  {item.name}  [{item.status}]")
        while True:
            raw = input("账户编号：").strip()
            if not raw or raw == "0":
                return ""
            if any(item.account_id == raw for item in accounts):
                return raw
            print("输入无效：请选择列表中的账户编号。")

    def _show_records(self, records) -> None:
        """按 rules.json 的分页条数显示，n/p/q 控制翻页。

        分页条数每次从规则文件读取，修改 page_size 后无需改代码；
        每次翻页重新截取当前页并打印页码和总条数；
        只有一页时直接显示并返回，不再询问翻页命令。
        到达第一页或最后一页时给出边界提示，不改变当前页。
        """
        if not records:
            print("没有符合条件的记录。")
            return
        page_size = self.store.load_rules().page_size
        total_pages = max(1, (len(records) + page_size - 1) // page_size)
        page = 1
        paths = self.category_names()
        names = self.account_names()
        while True:
            start = (page - 1) * page_size
            print(f"\n第 {page}/{total_pages} 页，共 {len(records)} 条：")
            for record in records[start : start + page_size]:
                print(format_record_line(record, paths, names))
            if total_pages == 1:
                return
            command = input("n 下一页 / p 上一页 / q 返回：").strip().lower()
            if command == "q":
                return
            if command == "n" and page < total_pages:
                page += 1
            elif command == "p" and page > 1:
                page -= 1
            elif command in ("n", "p"):
                print("已经到边界了。")
            else:
                print("请输入 n、p 或 q。")
