"""界面层公共基类：输入校验、分类/账户选择和暂停。

BaseMenu 集中提供所有控制台菜单共用的输入助手，避免重复写校验循环：
- ask_text / ask_note：读取可选文本，自动去空白和限制长度；
- ask_date：校验 YYYY-MM-DD 日期，查询时允许回车跳过；
- ask_month：校验 YYYY-MM，回车采用默认月份；
- ask_record_type：读取收入、支出或转账类型；
- ask_money / ask_optional_money：校验正数金额或可空金额条件；
- ask_opening_balance：校验期初余额，允许 0 但不允许负数；
- ask_yes_no：读取 y/n，默认值在回车时生效；
- choose_top / choose_child / ask_category_pair：按编号选择两级分类；
- choose_account：按编号选择启用账户，可排除转出账户；
- category_names / account_names：生成编号到显示名称的映射。

所有输入校验失败都只打印“输入无效：原因”并继续循环，不会让程序退出。
所有服务以关键字参数注入，菜单子类通过 self.store、self.ledger、
self.reporting、self.maintenance、self.budgeting、self.query 访问，
不直接读写文件。
"""

from datetime import date
from decimal import Decimal

from budgeting import BudgetService
from entities import EXPENSE, INCOME, TRANSFER
from errors import ValidationError
from ledger import LedgerService
from maintenance import MaintenanceService
from query_service import QueryService
from reporting import ReportService
from storage import DataStore
from validators import (
    clean_text,
    format_money,
    parse_date,
    parse_money,
    parse_month,
    parse_opening_balance,
)

MONTH_PROMPT = "月份（YYYY-MM，直接回车使用 {default}）"
TYPE_MAP = {
    "1": INCOME,
    "收入": INCOME,
    "2": EXPENSE,
    "支出": EXPENSE,
    "3": TRANSFER,
    "转账": TRANSFER,
}


class BaseMenu:
    """所有菜单共享的输入助手，避免重复写校验循环。

    每个 ask_ 方法都遵循统一约定：
    1. 先打印提示和默认值，再读取一行输入并去掉首尾空白；
    2. 输入为空时根据 default 或 optional 决定返回默认值、跳过或重新输入；
    3. 输入非法时打印“输入无效：原因”并继续循环，不抛出 traceback；
    4. 日期、金额、月份、编号的底层校验复用 validators 模块的函数。

    服务对象在构造时以关键字参数注入，菜单子类通过实例属性访问，
    不直接创建 DataStore 或业务服务实例，方便在测试中替换临时目录。
    """

    def __init__(
        self,
        *,
        store: DataStore,
        ledger: LedgerService,
        reporting: ReportService,
        maintenance: MaintenanceService,
        budgeting: BudgetService,
        query: QueryService,
    ) -> None:
        self.store = store
        self.ledger = ledger
        self.reporting = reporting
        self.maintenance = maintenance
        self.budgeting = budgeting
        self.query = query

    def pause(self) -> None:
        """给用户留出阅读输出的时间，按回车继续。

        读取输入时忽略 EOF 和 Ctrl+C 异常，保证退出过程仍然整洁。
        """
        input("\n按回车返回...")

    def ask_text(self, prompt: str, default: str = "") -> str:
        """读取可选文本，回车时使用默认值。

        返回原始文本，不在本方法内截断，后续由业务层 clean_text 统一校验。
        """
        hint = f" [{default}]" if default else ""
        raw = input(f"{prompt}{hint}：").strip()
        return raw if raw else default

    def ask_date(
        self,
        prompt: str = "日期",
        default: date | None = None,
        optional: bool = False,
    ) -> date | None:
        """校验日期；查询条件允许回车跳过。

        有默认值时直接回车返回默认日期；optional=True 且无默认值时返回 None；
        两者都不满足时提示日期不能为空并重新输入。日期格式由 parse_date 校验。
        """
        while True:
            hint = f" [{default.isoformat()}]" if default else ""
            raw = input(f"{prompt}（YYYY-MM-DD）{hint}：").strip()
            if not raw:
                if default is not None:
                    return default
                if optional:
                    return None
                print("日期不能为空。")
                continue
            try:
                return parse_date(raw)
            except ValidationError as exc:
                print(f"输入无效：{exc}")

    def ask_month(self, default: str | None = None) -> str:
        """读取月份，回车默认当前月份。

        默认值由调用方传入（例如报表菜单传上月），未传入时取系统当前月。
        月份统一由 parse_month 校验为 YYYY-MM 格式。
        """
        if default is None:
            default = date.today().strftime("%Y-%m")
        while True:
            raw = input(MONTH_PROMPT.format(default=default) + "：").strip()
            if not raw:
                return default
            try:
                return parse_month(raw)
            except ValidationError as exc:
                print(f"输入无效：{exc}")

    def ask_record_type(
        self,
        prompt: str = "类型（1收入 2支出 3转账）",
        default: str | None = None,
        optional: bool = False,
    ) -> str:
        """读取收入、支出或转账类型。

        支持输入 1/2/3 或中文“收入/支出/转账”；optional=True 时输入空或 0
        表示不限，若有默认值则回车保留默认值，否则返回空字符串。
        """
        while True:
            hint = f" [{default}]" if default else ""
            raw = input(f"{prompt}{hint}：").strip()
            if (not raw or raw == "0") and optional:
                if default is not None:
                    return default
                return ""
            if not raw:
                if default is not None:
                    return default
                print("请选择类型。")
                continue
            if raw in TYPE_MAP:
                return TYPE_MAP[raw]
            print("输入无效：请输入 1、2、3 或对应中文。")

    def ask_money(
        self, prompt: str = "金额（元）", default: Decimal | None = None
    ) -> Decimal:
        """读取正数金额，允许回车使用默认值。

        输入交由 parse_money 去掉千分位并四舍五入到分，
        0、负数、字母和超过上限的金额都会提示并重新输入。
        """
        while True:
            hint = f" [{format_money(default)}]" if default is not None else ""
            raw = input(f"{prompt}{hint}：").strip()
            if not raw and default is not None:
                return default
            try:
                return parse_money(raw)
            except ValidationError as exc:
                print(f"输入无效：{exc}")

    def ask_optional_money(
        self, prompt: str = "金额下限（元，可空）"
    ) -> Decimal | None:
        """读取可空的金额条件，直接回车表示不限。

        用于查询的金额下限和上限，非空时仍必须满足正数金额校验。
        """
        while True:
            raw = input(f"{prompt}：").strip()
            if not raw:
                return None
            try:
                return parse_money(raw)
            except ValidationError as exc:
                print(f"输入无效：{exc}")

    def ask_opening_balance(self) -> Decimal:
        """读取期初余额，允许为 0，但不允许负数。

        账户初始余额必须是非负数，由 parse_opening_balance 校验。
        """
        while True:
            raw = input("期初余额（元）：").strip()
            try:
                return parse_opening_balance(raw)
            except ValidationError as exc:
                print(f"输入无效：{exc}")

    def ask_note(self, default: str = "") -> str:
        """读取备注，自动去掉换行并限制长度。

        由 clean_text 校验长度不超过 50，非法时循环重输；修改记录时
        回车可保留原备注默认值。
        """
        while True:
            raw = input(f"备注 [{default}]：" if default else "备注（可空）：")
            try:
                return clean_text(raw, "备注", 50)
            except ValidationError as exc:
                print(f"输入无效：{exc}")

    def ask_yes_no(self, prompt: str, default: bool = False) -> bool:
        """读取是/否，默认值在直接回车时生效。

        接受 y/yes/是/1 和 n/no/否/0，其他输入提示后循环重输。
        删除、恢复备份、重置示例数据和重复记账确认都使用本方法。
        """
        hint = "Y/n" if default else "y/N"
        while True:
            raw = input(f"{prompt} [{hint}]：").strip().lower()
            if not raw:
                return default
            if raw in ("y", "yes", "是", "1"):
                return True
            if raw in ("n", "no", "否", "0"):
                return False
            print("请输入 y 或 n。")

    def category_names(self) -> dict[str, str]:
        """生成分类编号到“一级 / 二级”的显示映射，只读取一次分类文件。"""
        categories = self.ledger.list_categories(include_inactive=True)
        by_id = {item.category_id: item for item in categories}
        names = {}
        for item in categories:
            if not item.parent_id:
                names[item.category_id] = item.name
                continue
            parent = by_id.get(item.parent_id)
            names[item.category_id] = (
                f"{parent.name} / {item.name}" if parent else item.name
            )
        return names

    def account_names(self) -> dict[str, str]:
        """生成账户编号到名称的显示映射，包含已停用账户。"""
        return {
            item.account_id: item.name
            for item in self.ledger.list_accounts(include_inactive=True)
        }

    def choose_top(
        self, category_type: str, default: str | None = None
    ) -> str | None:
        """选择一级分类，返回 None 表示取消。

        列表只显示指定收支方向的有效一级分类；输入编号必须存在于列表中；
        有默认值时回车保留当前分类，输入 0 表示取消。
        """
        tops = self.ledger.top_categories(category_type)
        if not tops:
            print(f"当前没有可用的{category_type}一级分类。")
            return None
        print(f"请选择{category_type}一级分类：")
        for item in tops:
            print(f"  {item.category_id}  {item.name}")
        hint = "回车保留当前，0 取消" if default else "0 取消"
        while True:
            raw = input(f"一级分类编号（{hint}）：").strip()
            if not raw and default:
                return default
            if raw == "0":
                return None
            if any(item.category_id == raw for item in tops):
                return raw
            print("输入无效：请从列表中选择一级分类编号。")

    def choose_child(
        self, parent_id: str, default: str | None = None
    ) -> str | None:
        """选择二级分类，返回 None 表示取消。

        只列出指定一级分类下的有效二级分类；若该一级分类下没有二级分类，
        会提示先去“分类与账户”中添加，然后返回 None。
        """
        children = self.ledger.child_categories(parent_id)
        if not children:
            print("当前一级分类下没有二级分类，请先到“分类与账户”中添加。")
            return None
        print("请选择二级分类：")
        for item in children:
            print(f"  {item.category_id}  {item.name}")
        hint = "回车保留当前，0 取消" if default else "0 取消"
        while True:
            raw = input(f"二级分类编号（{hint}）：").strip()
            if not raw and default:
                return default
            if raw == "0":
                return None
            if any(item.category_id == raw for item in children):
                return raw
            print("输入无效：请从列表中选择二级分类编号。")

    def ask_category_pair(
        self,
        category_type: str,
        default_pair: tuple[str, str] | None = None,
    ) -> tuple[str, str] | None:
        """选择完整的两级分类；取消时返回 None。

        修改记录时传入 default_pair，如果一级分类没有改变则二级分类
        也保留原值作为默认值；如果一级分类改变则二级分类需要重新选择。
        """
        default_top = default_pair[0] if default_pair else None
        default_child = default_pair[1] if default_pair else None
        top_id = self.choose_top(category_type, default_top)
        if top_id is None:
            return None
        child_default = default_child if top_id == default_top else None
        child_id = self.choose_child(top_id, child_default)
        if child_id is None:
            return None
        return top_id, child_id

    def choose_account(
        self,
        label: str = "账户",
        default: str | None = None,
        exclude: str | None = None,
    ) -> str | None:
        """选择有效账户，返回 None 表示取消。

        列表只包含启用账户；exclude 用于转账时禁止转入账户与转出账户相同；
        修改记录时若原账户仍可用，直接回车可保留默认账户。
        """
        accounts = self.ledger.list_accounts()
        if not accounts:
            print("当前没有可用账户，请先到“分类与账户”中添加。")
            return None
        print(f"请选择{label}：")
        for item in accounts:
            print(f"  {item.account_id}  {item.name}  {item.account_type}")
        hint = "回车保留当前，0 取消" if default else "0 取消"
        while True:
            raw = input(f"账户编号（{hint}）：").strip()
            if not raw and default:
                return default
            if raw == "0":
                return None
            if exclude and raw == exclude:
                print("转入账户不能与转出账户相同。")
                continue
            if any(item.account_id == raw for item in accounts):
                return raw
            print("输入无效：请从列表中选择账户编号。")
