"""业务层：把查询条件和明细匹配逻辑从记账服务中分离出来。

支持的筛选条件：
- 日期区间：开始日期和结束日期都可为空，顺序错误时抛 ValidationError；
- 收支类型：收入、支出或转账，空字符串表示不限；
- 一级分类、二级分类：按分类编号精确匹配；
- 账户：匹配转出账户或转入账户，停用账户的历史流水也可查到；
- 金额区间：下限和上限均可为空，下限大于上限时拒绝查询；
- 关键字：在流水号、备注、商户、分类名称和账户名称中做不区分大小写的包含匹配；
- 状态：有效、已删除或全部，默认只查有效流水。

查询结果按日期倒序、同日按流水号倒序返回，分页由界面层根据 rules.json
中的 page_size 负责，本模块不关心终端显示和翻页。

数据加载策略：一次加载分类、账户和流水到字典或列表，再在内存中逐条匹配，
避免每条记录重复读文件；分类名称和账户名称只用于关键字匹配。
"""

from entities import (
    ACTIVE,
    ALL_STATUS,
    DELETED,
    Account,
    Category,
    Record,
    RecordFilter,
)
from errors import ValidationError
from storage import DataStore
from validators import check_date_range


class QueryService:
    """支持日期、类型、分类、账户、关键字和状态组合筛选。"""

    def __init__(self, store: DataStore) -> None:
        self.store = store

    def query_records(self, condition: RecordFilter) -> list[Record]:
        """按条件过滤并按日期倒序返回，分页由界面层负责。

        先集中校验日期区间、金额区间和状态取值，再一次性加载分类、账户和
        流水到内存中逐条匹配，最后按日期和流水号倒序排序。
        返回的列表包含匹配到的完整 Record 对象，界面层负责分页和排版。
        """
        check_date_range(condition.start_date, condition.end_date)
        if (
            condition.min_amount is not None
            and condition.max_amount is not None
            and condition.min_amount > condition.max_amount
        ):
            raise ValidationError("最小金额不能大于最大金额")
        if condition.status not in ("", ALL_STATUS, ACTIVE, DELETED):
            raise ValidationError("状态筛选只能是有效、已删除或全部")
        categories = {
            item.category_id: item for item in self.store.load_categories()
        }
        accounts = {item.account_id: item for item in self.store.load_accounts()}
        records = []
        for record in self.store.load_records():
            if self._matches(record, condition, categories, accounts):
                records.append(record)
        records.sort(
            key=lambda item: (item.record_date, item.record_id), reverse=True
        )
        return records

    def _matches(
        self,
        record: Record,
        condition: RecordFilter,
        categories: dict[str, Category],
        accounts: dict[str, Account],
    ) -> bool:
        """逐项判断一条记录是否命中筛选条件。

        判定顺序：状态 → 开始日期 → 结束日期 → 收支类型 → 一级分类 →
        二级分类 → 账户（转出或转入任一匹配）→ 金额下限 → 金额上限 → 关键字。
        任意一项不满足立即返回 False；所有条件为空时返回 True。
        """
        if condition.status in (ACTIVE, DELETED):
            if record.status != condition.status:
                return False
        if condition.start_date and record.record_date < condition.start_date:
            return False
        if condition.end_date and record.record_date > condition.end_date:
            return False
        if condition.record_type and record.record_type != condition.record_type:
            return False
        if condition.category1_id and record.category1_id != condition.category1_id:
            return False
        if condition.category2_id and record.category2_id != condition.category2_id:
            return False
        if condition.account_id and condition.account_id not in (
            record.account_id,
            record.to_account_id,
        ):
            return False
        if condition.min_amount is not None and record.amount < condition.min_amount:
            return False
        if condition.max_amount is not None and record.amount > condition.max_amount:
            return False
        return self._keyword_matches(record, condition.keyword, categories, accounts)

    def _keyword_matches(
        self,
        record: Record,
        keyword: str,
        categories: dict[str, Category],
        accounts: dict[str, Account],
    ) -> bool:
        """关键字匹配备注、编号、分类名和账户名。

        将流水号、备注、商户、一级分类名、二级分类名以及转出和转入账户名
        拼成一个文本后做不区分大小写的包含匹配；关键字为空时直接命中。
        改名后的分类和账户会使用新名称参与匹配，历史流水按编号映射。
        """
        if not keyword.strip():
            return True
        child = categories.get(record.category2_id)
        parent = categories.get(record.category1_id)
        names = [record.record_id, record.note, record.merchant]
        if child:
            names.append(child.name)
        if parent:
            names.append(parent.name)
        for account_id in (record.account_id, record.to_account_id):
            account = accounts.get(account_id)
            if account:
                names.append(account.name)
        text = " ".join(names).lower()
        return keyword.strip().lower() in text
