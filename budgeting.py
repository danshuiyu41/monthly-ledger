"""业务层：月度总预算和一级支出分类预算。

功能范围：
1. 按月份设置或修改总预算，金额必须为正数且最多两位小数；
2. 按月份和一级支出分类设置或修改分类预算，二级分类和收入分类不能设置预算；
3. 支持取消总预算或取消某个分类预算，取消时不影响同月其他预算；
4. 预算保存到 data/budgets.csv，界面层通过 get_budget 读取当月预算。

设计约定：
- 预算与流水分开保存，设置预算不会修改任何流水金额；
- 分类预算只允许挂在一级支出分类上，读取时通过 LedgerService 校验分类；
- 同月总预算和分类预算可以同时存在，也可以只设置其中一种；
- 取消预算时如果当月已没有任何预算项，会把该月整条记录从 budgets.csv 移除；
- 非法金额和非法分类在写入前抛 ValidationError 或 BusinessError，
  由界面层统一捕获并显示中文提示。

月度汇总和月报中的执行率、剩余额度和超支金额不在这里计算，
而是由 ReportService 根据流水和预算统一聚合成 BudgetStatus，保证口径唯一。
"""

from decimal import Decimal

from entities import EXPENSE, ZERO, Budget
from errors import ValidationError
from ledger import LedgerService
from storage import DataStore
from validators import parse_month


class BudgetService:
    """预算与流水分离管理，设置预算不会改动任何明细。

    所有预算按月份读取和保存：总预算允许同月唯一一份，
    分类预算以一级支出分类编号为键保存在 Budget.category_budgets 字典中。
    预算金额统一为正数、最多两位小数，非法输入在写入前拒绝。
    """

    def __init__(self, store: DataStore, ledger: LedgerService) -> None:
        self.store = store
        self.ledger = ledger

    def get_budget(self, month: str) -> Budget:
        """取得某月预算，未设置时返回空的 Budget 对象。

        返回的 Budget 即使没有任何预算项，也可以安全访问 total_budget
        和 category_budgets，不会返回 None，减小界面层判空负担。
        """
        parse_month(month)
        for budget in self.store.load_budgets():
            if budget.month == month:
                return budget
        return Budget(month=month)

    def set_total_budget(self, month: str, amount: Decimal) -> Budget:
        """设置或修改某月总预算；已有值会被覆盖。

        先校验月份格式和金额（大于 0、最多两位小数），再查找或新建
        该月 Budget 对象并保存到 budgets.csv；分类预算保持不变。
        """
        parse_month(month)
        if amount <= ZERO:
            raise ValidationError("总预算必须大于 0")
        if amount != amount.quantize(Decimal("0.01")):
            raise ValidationError("总预算最多保留两位小数")
        budgets = self.store.load_budgets()
        budget = next((item for item in budgets if item.month == month), None)
        if budget is None:
            budget = Budget(month=month)
            budgets.append(budget)
        budget.total_budget = amount
        self.store.save_budgets(budgets)
        return budget

    def set_category_budget(
        self, month: str, category_id: str, amount: Decimal
    ) -> Budget:
        """设置某月一级支出分类预算，二级分类和收入分类不能设置。

        分类必须存在、parent_id 为空且方向为支出；金额校验与总预算一致。
        同一月份同一分类重复设置时以新金额覆盖旧值，保存时重新写入分类名称。
        """
        parse_month(month)
        if amount <= ZERO:
            raise ValidationError("分类预算必须大于 0")
        if amount != amount.quantize(Decimal("0.01")):
            raise ValidationError("分类预算最多保留两位小数")
        category = self.ledger.get_category(category_id)
        if category.parent_id or category.category_type != EXPENSE:
            raise ValidationError("分类预算只能设置在一级支出分类上")
        budgets = self.store.load_budgets()
        budget = next((item for item in budgets if item.month == month), None)
        if budget is None:
            budget = Budget(month=month)
            budgets.append(budget)
        budget.category_budgets[category_id] = amount
        self.store.save_budgets(budgets)
        return budget

    def clear_total_budget(self, month: str) -> Budget:
        """取消某月总预算，分类预算继续保留。

        如果该月既没有总预算也没有分类预算，会从 budgets.csv 移除整月记录；
        月份或预算不存在时不报错，直接返回空 Budget 对象。
        """
        parse_month(month)
        budgets = self.store.load_budgets()
        budget = next((item for item in budgets if item.month == month), None)
        if budget is None:
            return Budget(month=month)
        budget.total_budget = None
        if not budget.category_budgets:
            budgets.remove(budget)
        self.store.save_budgets(budgets)
        return budget

    def clear_category_budget(self, month: str, category_id: str) -> Budget:
        """取消某月某个一级支出分类预算，总预算不受影响。

        使用 dict.pop(..., None) 容错，分类预算本来不存在时也不抛异常；
        如果取消后整月已无任何预算项，则从 budgets.csv 移除该月记录。
        """
        parse_month(month)
        budgets = self.store.load_budgets()
        budget = next((item for item in budgets if item.month == month), None)
        if budget is None:
            return Budget(month=month)
        budget.category_budgets.pop(category_id, None)
        if budget.total_budget is None and not budget.category_budgets:
            budgets.remove(budget)
        self.store.save_budgets(budgets)
        return budget
