"""账户余额重算：初始余额加全部有效流水，转账只移动资金不改变合计。

设计说明：
1. 当前余额不采用“每次直接加减存储值”的增量写法，而是以账户初始余额为起点，
   重新扫描全部有效流水得到结果，保证余额永远能从原始数据复算出来。
2. 收入使账户余额增加，支出使账户余额减少；转账同时减少转出账户、增加转入账户，
   资金只在账户之间移动，因此所有账户的资产合计不会因为转账而变化。
3. 已删除（作废）的流水不参与余额计算，但原记录仍保留在 transactions.csv 中。
4. 每次新增、修改或删除流水后，业务层都会调用 refresh_account_balances，
   把重算结果整体写回 accounts.csv，使界面显示的余额与流水保持一致。
5. balance_mismatches 用于一致性校验：比较存储余额与重算余额，
   不一致时返回带账户编号和金额的中文说明，提醒用户数据存在异常。

本模块不涉及任何文件格式判断和界面输出，只依赖 Account、Record 实体对象。
"""

from decimal import Decimal

from entities import ACTIVE, EXPENSE, INCOME, TRANSFER, ZERO, Account, Record
from storage import DataStore


def calculate_account_balances(
    accounts: list[Account], records: list[Record]
) -> dict[str, Decimal]:
    """按全部有效流水重算每个账户的当前余额。

    参数：
        accounts: 全部账户列表，以其初始余额作为起点；
        records: 全部流水（包括已删除），函数内部会跳过已删除流水。

    返回：账户编号到当前余额的字典。收入加、支出减；转账从转出账户
    减去金额并给转入账户加上金额；未知账户编号按零余额参与计算，
    最终由调用方回写已知账户，不会凭空创建新账户。
    """
    balances = {item.account_id: item.opening_balance for item in accounts}
    for record in records:
        if record.status != ACTIVE:
            continue
        if record.record_type == INCOME:
            balances[record.account_id] = (
                balances.get(record.account_id, ZERO) + record.amount
            )
        elif record.record_type == EXPENSE:
            balances[record.account_id] = (
                balances.get(record.account_id, ZERO) - record.amount
            )
        elif record.record_type == TRANSFER:
            balances[record.account_id] = (
                balances.get(record.account_id, ZERO) - record.amount
            )
            balances[record.to_account_id] = (
                balances.get(record.to_account_id, ZERO) + record.amount
            )
    return balances


def refresh_account_balances(store: DataStore) -> list[Account]:
    """重算余额并回写 accounts.csv，保证记账后余额立即同步。

    流程：读取账户与流水 → 调用 calculate_account_balances 重算 →
    把结果赋值给每个 Account.current_balance → 调用 save_accounts 整表回写。
    该函数在每次新增、修改或删除流水后调用，不在报表计算中调用。
    """
    accounts = store.load_accounts()
    records = store.load_records()
    balances = calculate_account_balances(accounts, records)
    for account in accounts:
        account.current_balance = balances.get(
            account.account_id, account.opening_balance
        )
    store.save_accounts(accounts)
    return accounts


def balance_mismatches(accounts: list[Account], records: list[Record]) -> list[str]:
    """返回存储余额与重算余额不一致的账户说明。

    用于数据维护菜单的一致性校验：逐个账户比较 accounts.csv 中保存的
    当前余额与由初始余额和全部有效流水重算出的余额，发现不一致时
    生成带账户编号、存储值和重算值的中文说明，供用户定位数据异常。
    """
    expected = calculate_account_balances(accounts, records)
    issues = []
    for account in accounts:
        stored = account.current_balance or ZERO
        actual = expected.get(account.account_id, account.opening_balance)
        if stored != actual:
            issues.append(
                f"账户 {account.account_id} 存储余额 {stored:.2f} "
                f"与重算余额 {actual:.2f} 不一致"
            )
    return issues
