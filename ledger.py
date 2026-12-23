"""业务层（记账部分）：流水新增、修改、软删除和核心校验。

核心规则：
1. 流水分为收入、支出和转账三种类型，金额只能是正数且最多两位小数；
2. 流水日期不得晚于当天，日期格式由界面层先校验，业务层再次检查；
3. 收入和支出必须选择有效的一级、二级分类，且二级分类必须属于所选一级分类，
   分类方向必须与收支类型一致；
4. 转账不能填写收支分类，必须选择不同的转出账户和转入账户，两个账户都必须是启用状态；
5. 停用账户不能新增流水，但历史流水和余额仍然保留。

留痕设计：
- 修改流水不覆盖原金额，而是把旧流水状态改为“已删除”，再追加一条新的更正流水，
  新流水的 related_record_id 指向旧流水号；
- 删除流水只做软删除，只修改状态和 updated_at，不物理删除原记录；
- 每次写入后都会调用 refresh_account_balances 重算并回写账户余额，再追加审计日志。

重复记账检测：
find_duplicates 按同日期、同金额、同分类查找有效流水，转账按同日期、同金额、
同转出转入账户查找，供界面层在保存前提醒用户确认，不直接阻止保存。

流水号规则：
T + 流水日期（YYYYMMDD）+ 当日三到四位顺序号，例如 T20261220001。

本类通过继承复用 CategoryService 和 AccountService 的主数据能力，
对外提供统一的记账服务入口，所有金额和分类校验都在本层完成。
"""

from datetime import date, datetime
from decimal import Decimal

from balances import refresh_account_balances
from entities import (
    ACCOUNT_ENABLED,
    ACTIVE,
    EXPENSE,
    INCOME,
    TRANSFER,
    Account,
    Record,
    ZERO,
)
from errors import BusinessError, ValidationError
from master_data import AccountService, CategoryService
from storage import DataStore
from validators import clean_text, next_identifier


class LedgerService(CategoryService, AccountService):
    """继承分类和账户服务，在此专注流水的记账规则。"""

    def __init__(self, store: DataStore) -> None:
        self.store = store

    def add_record(
        self,
        record_type: str,
        record_date: date,
        amount: Decimal,
        category1_id: str = "",
        category2_id: str = "",
        account_id: str = "",
        to_account_id: str = "",
        note: str = "",
        merchant: str = "",
    ) -> Record:
        """新增一笔收入、支出或转账，流水号按日期自动生成。

        流程：校验字段 → 按日期生成流水号 → 追加写入 → 重算账户余额 → 写审计。
        先校验再写入，校验失败不修改文件；余额重算保证账户与流水一致。
        """
        self._validate_record(
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_account_id,
        )
        records = self.store.load_records()
        record = Record(
            record_id=self._new_transaction_id(record_date, records),
            record_date=record_date,
            record_type=record_type,
            amount=amount,
            category1_id=category1_id,
            category2_id=category2_id,
            account_id=account_id,
            to_account_id=to_account_id,
            merchant=clean_text(merchant, "商户或对方", 50),
            note=clean_text(note, "备注", 50),
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        self.store.append_record(record)
        refresh_account_balances(self.store)
        return record

    def edit_record(
        self,
        old_id: str,
        record_type: str,
        record_date: date,
        amount: Decimal,
        category1_id: str = "",
        category2_id: str = "",
        account_id: str = "",
        to_account_id: str = "",
        note: str = "",
        merchant: str = "",
    ) -> Record:
        """修改流水：原流水作废，追加关联更正流水并重算余额。
        先校验原记录有效，再校验新字段并生成关联新流水，旧流水标为已删除。
        """
        old = self.get_record(old_id)
        if old.status != ACTIVE:
            raise BusinessError(f"流水 {old_id} 已经作废，不能修改")
        self._validate_record(
            record_type,
            record_date,
            amount,
            category1_id,
            category2_id,
            account_id,
            to_account_id,
        )
        records = self.store.load_records()
        new_record = Record(
            record_id=self._new_transaction_id(record_date, records),
            record_date=record_date,
            record_type=record_type,
            amount=amount,
            category1_id=category1_id,
            category2_id=category2_id,
            account_id=account_id,
            to_account_id=to_account_id,
            merchant=clean_text(merchant, "商户或对方", 50),
            note=clean_text(note, "备注", 50),
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            related_record_id=old_id,
        )
        self.store.replace_record(old_id, new_record)
        refresh_account_balances(self.store)
        return new_record

    def delete_record(self, record_id: str) -> None:
        """软删除流水，保留原始数据，报表不再统计该流水。

        只修改状态为已删除并记录 updated_at，不删除 CSV 行；
        删除后立即重算账户余额。已作废的流水不能重复删除。
        """
        record = self.get_record(record_id)
        if record.status != ACTIVE:
            raise BusinessError(f"流水 {record_id} 已经作废")
        self.store.mark_record_deleted(record_id)
        refresh_account_balances(self.store)

    def get_record(self, record_id: str) -> Record:
        """按流水号取得记录，包含已删除流水。"""
        for record in self.store.load_records():
            if record.record_id == record_id:
                return record
        raise BusinessError(f"流水不存在：{record_id}")

    def find_duplicates(
        self,
        record_type: str,
        record_date: date,
        amount: Decimal,
        category1_id: str = "",
        category2_id: str = "",
        account_id: str = "",
        to_account_id: str = "",
        exclude_id: str = "",
    ) -> list[Record]:
        """查找同日期、同金额、同分类（转账比账户）的有效流水。

        用于重复记账检测：收入和支出比较日期、金额、一级分类和二级分类；
        转账比较日期、金额、转出账户和转入账户，因为转账没有收支分类。
        已删除流水不参与比对，exclude_id 用于修改时排除当前记录自身。
        返回匹配到的有效流水列表，由界面层决定是否继续保存。
        """
        matches = []
        for item in self.store.load_records():
            if item.status != ACTIVE or item.record_id == exclude_id:
                continue
            if (
                item.record_type != record_type
                or item.record_date != record_date
                or item.amount != amount
            ):
                continue
            if record_type == TRANSFER:
                same_route = (
                    item.account_id == account_id
                    and item.to_account_id == to_account_id
                )
                if same_route:
                    matches.append(item)
            elif (
                item.category1_id == category1_id
                and item.category2_id == category2_id
            ):
                matches.append(item)
        return matches

    @staticmethod
    def _new_transaction_id(record_date: date, records: list[Record]) -> str:
        """流水号示例 T20261220001：日期加当日顺序号。"""
        prefix = "T" + record_date.strftime("%Y%m%d")
        return next_identifier(
            prefix, [item.record_id for item in records], 3
        )

    def _validate_record(
        self,
        record_type: str,
        record_date: date,
        amount: Decimal,
        category1_id: str,
        category2_id: str,
        account_id: str,
        to_account_id: str,
    ) -> None:
        """集中校验金额、日期、分类、账户等核心业务规则。

        校验顺序：类型合法、日期不晚于今天、金额为正且最多两位小数、
        账户存在且启用；转账额外校验收支分类为空、转入账户不同且启用；
        收入支出额外校验两级分类必填、归属关系正确、方向与类型一致且有效。
        所有校验失败均抛出 ValidationError 或 BusinessError 中文错误。
        """
        if record_type not in (INCOME, EXPENSE, TRANSFER):
            raise ValidationError("记录类型只能是收入、支出或转账")
        if record_date > date.today():
            raise ValidationError("流水日期不能晚于今天")
        if amount <= ZERO:
            raise ValidationError("金额必须大于 0")
        if amount != amount.quantize(Decimal("0.01")):
            raise ValidationError("金额最多保留两位小数")
        accounts = self.store.load_accounts()
        account = self._find_account(accounts, account_id)
        if account.status != ACCOUNT_ENABLED:
            raise BusinessError(f"账户已停用：{account_id}")
        if record_type == TRANSFER:
            self._validate_transfer(
                account_id, to_account_id, category1_id, category2_id, accounts
            )
            return
        self._validate_income_expense(
            record_type, category1_id, category2_id, to_account_id
        )

    def _validate_transfer(
        self,
        account_id: str,
        to_account_id: str,
        category1_id: str,
        category2_id: str,
        accounts: list[Account],
    ) -> None:
        """校验转账规则：不能带收支分类，转入转出账户必须不同且启用。"""
        if category1_id or category2_id:
            raise ValidationError("转账不能填写收支分类")
        if not to_account_id:
            raise ValidationError("转账必须填写转入账户")
        target = self._find_account(accounts, to_account_id)
        if target.status != ACCOUNT_ENABLED:
            raise BusinessError(f"转入账户已停用：{to_account_id}")
        if account_id == to_account_id:
            raise ValidationError("转出账户和转入账户不能相同")

    def _validate_income_expense(
        self,
        record_type: str,
        category1_id: str,
        category2_id: str,
        to_account_id: str,
    ) -> None:
        """校验收入支出规则：必须选两级分类，分类归属与方向必须匹配。"""
        if to_account_id:
            raise ValidationError("收入和支出不能填写转入账户")
        if not category1_id or not category2_id:
            raise ValidationError("收入和支出必须选择一级、二级分类")
        categories = self.store.load_categories()
        child = self._find_category(categories, category2_id)
        parent = self._find_category(categories, category1_id)
        if child.parent_id != parent.category_id or parent.parent_id:
            raise ValidationError("二级分类不属于所选一级分类")
        if child.category_type != record_type or parent.category_type != record_type:
            raise ValidationError("分类方向与记录类型不一致")
        if child.status != ACTIVE or parent.status != ACTIVE:
            raise BusinessError("不能使用已停用的分类")
