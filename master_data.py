"""业务层（主数据部分）：两级分类和多账户管理。

分类主数据（CategoryService）：
- 分类严格保持两级结构：parent_id 为空表示一级分类，否则指向所属一级分类；
- 一级分类带 category_type 区分收入或支出，二级分类继承一级分类的方向；
- 新增同级同名分类会被拒绝，分类改名只改名称，不修改任何流水的关联编号；
- 删除分类前检查子分类和全部历史流水引用，只要被流水引用（包括已删除流水）
  就拒绝删除，避免一致性校验出现未知分类。

账户主数据（AccountService）：
- 支持现金、储蓄卡、信用卡、电子钱包四种账户类型；
- 账户名称不允许重复，账户编号由程序按 A001、A002 递增生成；
- 初始余额允许为 0，但不允许负数；
- 账户可以停用或重新启用，停用后不能新增流水，但历史流水和余额仍然保留；
- 分类和账户都通过编号关联流水，改名不会影响历史归属。

这两个服务都依赖 DataStore 读写主数据，不直接处理流水金额和报表；
LedgerService 通过继承复用它们的方法，BudgetService 只用到分类查询能力。
"""

from decimal import Decimal

from entities import (
    ACCOUNT_DISABLED,
    ACCOUNT_ENABLED,
    ACTIVE,
    EXPENSE,
    INCOME,
    Account,
    Category,
    ZERO,
)
from errors import BusinessError, ValidationError
from validators import clean_text, next_identifier

ACCOUNT_TYPES = ("现金", "储蓄卡", "信用卡", "电子钱包")


class CategoryService:
    """分类主数据：两级结构、改名不改历史、未引用分类可删除。

    分类编号采用 C001、C002 递增，两级分类共享同一个编号序列；
    收入分类和支出分类通过 category_type 区分，二级分类继承一级分类方向。
    分类只保存名称和上级关系，不保存任何金额或流水数据。
    """

    def list_categories(self, include_inactive: bool = False) -> list[Category]:
        """列出分类，默认只返回有效分类。"""
        items = self.store.load_categories()
        if include_inactive:
            return items
        return [item for item in items if item.status == ACTIVE]

    def top_categories(self, category_type: str) -> list[Category]:
        """返回某收支方向下的一级分类，用于记账和预算选择菜单。"""
        return [
            item
            for item in self.list_categories()
            if item.parent_id == "" and item.category_type == category_type
        ]

    def child_categories(self, parent_id: str) -> list[Category]:
        """返回某个一级分类下的有效二级分类，用于记账和查询选择。"""
        return [
            item
            for item in self.list_categories()
            if item.parent_id == parent_id
        ]

    def get_category(self, category_id: str) -> Category:
        """按编号取得分类，不存在时抛业务异常。"""
        for item in self.store.load_categories():
            if item.category_id == category_id:
                return item
        raise BusinessError(f"分类不存在：{category_id}")

    def category_path(self, category_id: str) -> str:
        """显示“一级分类 / 二级分类”，历史流水用编号关联。

        如果编号对应一级分类则返回一级名称；如果对应二级分类则拼接
        父分类名称；找不到编号时返回“未知分类(编号)”以兼容脏数据。
        """
        categories = self.store.load_categories()
        child = next(
            (item for item in categories if item.category_id == category_id),
            None,
        )
        if child is None:
            return f"未知分类({category_id})"
        if not child.parent_id:
            return child.name
        parent = next(
            (item for item in categories if item.category_id == child.parent_id),
            None,
        )
        return f"{parent.name} / {child.name}" if parent else child.name

    def add_top_category(
        self, name: str, category_type: str, budget_controlled: bool = False
    ) -> Category:
        """新增一级分类；同级同名分类会被拒绝。

        名称先去空白并限制 20 字，方向只能是收入或支出；
        同方向下不允许出现同名一级分类，即使状态不同也视为重名。
        """
        if category_type not in (INCOME, EXPENSE):
            raise ValidationError("分类方向只能是收入或支出")
        name = clean_text(name, "分类名称", 20, required=True)
        categories = self.store.load_categories()
        if any(
            item.parent_id == ""
            and item.category_type == category_type
            and item.name == name
            for item in categories
        ):
            raise BusinessError(f"一级分类已存在：{name}")
        category = Category(
            category_id=next_identifier(
                "C", [item.category_id for item in categories], 3
            ),
            parent_id="",
            name=name,
            category_type=category_type,
            budget_controlled=budget_controlled,
            status=ACTIVE,
        )
        categories.append(category)
        self.store.save_categories(categories)
        return category

    def add_child_category(self, parent_id: str, name: str) -> Category:
        """新增二级分类，收支方向继承一级分类。

        只允许在有效的一级分类下新增，同一一级分类下不允许重名；
        二级分类的 budget_controlled 固定为 False，预算只挂在一级分类上。
        """
        name = clean_text(name, "分类名称", 20, required=True)
        categories = self.store.load_categories()
        parent = self._find_category(categories, parent_id)
        if parent.parent_id or parent.status != ACTIVE:
            raise BusinessError("只能在有效的一级分类下新增二级分类")
        if any(
            item.parent_id == parent_id and item.name == name
            for item in categories
        ):
            raise BusinessError(f"二级分类已存在：{name}")
        child = Category(
            category_id=next_identifier(
                "C", [item.category_id for item in categories], 3
            ),
            parent_id=parent_id,
            name=name,
            category_type=parent.category_type,
            budget_controlled=False,
            status=ACTIVE,
        )
        categories.append(child)
        self.store.save_categories(categories)
        return child

    def rename_category(self, category_id: str, new_name: str) -> Category:
        """只改分类名称，不修改任何历史流水的关联编号。

        改名后如果同级同方向已存在同名分类则拒绝；历史流水仍然使用原编号，
        因此新名称会立刻体现在查询结果、报表和月报分类构成中。
        """
        new_name = clean_text(new_name, "分类名称", 20, required=True)
        categories = self.store.load_categories()
        target = self._find_category(categories, category_id)
        self._check_category_name(categories, target, new_name)
        target.name = new_name
        self.store.save_categories(categories)
        return target

    @staticmethod
    def _find_category(categories: list[Category], category_id: str) -> Category:
        for item in categories:
            if item.category_id == category_id:
                return item
        raise BusinessError(f"分类不存在：{category_id}")

    @staticmethod
    def _check_category_name(
        categories: list[Category], target: Category, new_name: str
    ) -> None:
        for item in categories:
            if item.category_id == target.category_id:
                continue
            same_parent = item.parent_id == target.parent_id
            same_type = item.category_type == target.category_type
            if same_parent and same_type and item.name == new_name:
                raise BusinessError(f"同级分类已存在：{new_name}")

    def delete_category(self, category_id: str) -> None:
        """只允许删除没有被任何历史流水引用的分类。

        删除前先检查子分类引用，再检查全部流水（包括已删除流水）的一级、
        二级分类引用，任一引用存在都拒绝删除。已删除流水也参与检查是为了
        保证一致性校验不会报“使用了不存在的分类”。
        """
        categories = self.store.load_categories()
        target = self._find_category(categories, category_id)
        if any(item.parent_id == category_id for item in categories):
            raise BusinessError("该一级分类下还有二级分类，不能删除")
        for record in self.store.load_records():
            if category_id in (record.category1_id, record.category2_id):
                raise BusinessError("该分类已被历史流水引用，不能删除")
        categories.remove(target)
        self.store.save_categories(categories)


class AccountService:
    """账户主数据：多账户、余额显示、停用保留历史流水。

    账户类型限定为现金、储蓄卡、信用卡、电子钱包；账户名唯一，
    编号按 A001、A002 递增。初始余额允许为 0，但不允许负数。
    账户本身不直接修改当前余额，余额统一由 balances.refresh_account_balances 计算。
    """

    def list_accounts(self, include_inactive: bool = False) -> list[Account]:
        """列出账户，默认只返回启用账户。"""
        items = self.store.load_accounts()
        if include_inactive:
            return items
        return [item for item in items if item.status == ACCOUNT_ENABLED]

    def add_account(
        self, name: str, account_type: str, opening_balance: Decimal
    ) -> Account:
        """新增账户，账户名不允许重复。

        校验名称、账户类型和初始余额后生成账户编号，当前余额初始等于
        初始余额；保存后立即出现在账户列表和资产简表中。
        """
        name = clean_text(name, "账户名称", 20, required=True)
        account_type = clean_text(
            account_type, "账户类型", 12, required=True
        )
        if account_type not in ACCOUNT_TYPES:
            raise ValidationError(f"账户类型只能是：{'、'.join(ACCOUNT_TYPES)}")
        if opening_balance < ZERO:
            raise ValidationError("初始余额不能为负数")
        accounts = self.store.load_accounts()
        if any(item.name == name for item in accounts):
            raise BusinessError(f"账户名已存在：{name}")
        account = Account(
            account_id=next_identifier(
                "A", [item.account_id for item in accounts], 3
            ),
            name=name,
            account_type=account_type,
            opening_balance=opening_balance,
            status=ACCOUNT_ENABLED,
        )
        accounts.append(account)
        self.store.save_accounts(accounts)
        return account

    def rename_account(self, account_id: str, new_name: str) -> Account:
        """修改账户名，历史流水仍然通过账户编号关联。

        除当前账户自身外，不允许与其他账户重名。
        """
        new_name = clean_text(new_name, "账户名称", 20, required=True)
        accounts = self.store.load_accounts()
        target = self._find_account(accounts, account_id)
        if any(
            item.account_id != account_id and item.name == new_name
            for item in accounts
        ):
            raise BusinessError(f"账户名已存在：{new_name}")
        target.name = new_name
        self.store.save_accounts(accounts)
        return target

    def set_account_status(self, account_id: str, enabled: bool) -> Account:
        """停用账户后不能新增流水，但历史记录和余额仍然保留。

        已停用账户会从记账和模板选择的账户列表中隐藏，但查询筛选和资产
        简表仍然包含它，便于查看历史流水和核对资产总额。
        """
        accounts = self.store.load_accounts()
        target = self._find_account(accounts, account_id)
        target.status = ACCOUNT_ENABLED if enabled else ACCOUNT_DISABLED
        self.store.save_accounts(accounts)
        return target

    @staticmethod
    def _find_account(accounts: list[Account], account_id: str) -> Account:
        for account in accounts:
            if account.account_id == account_id:
                return account
        raise BusinessError(f"账户不存在：{account_id}")
