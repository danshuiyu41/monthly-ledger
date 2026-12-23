"""界面层入口：主菜单和统一异常处理。

ConsoleApp 负责组装全部业务服务并驱动主菜单循环：
1. 创建 DataStore、LedgerService、ReportService、BudgetService、
   QueryService 和 MaintenanceService；
2. 通过关键字参数字典把服务交给各个子菜单，避免位置参数顺序错误；
3. 启动时检查是否首次运行，首次运行自动生成示例数据；
4. 显示 0 到 9 的主菜单，把编号分发到记账、分类与账户、查询筛选、
   月度汇总、预算控制、月度报表、趋势对比、数据维护和日历热力图子菜单；
5. 统一捕获 LedgerError 并显示中文提示，捕获 KeyboardInterrupt 和
   EOFError 时正常退出，其他未预期异常写入 data/error.log 后继续运行；
6. 所有菜单输入都是字符串，非法菜单编号只提示不退出。

主菜单项：
1. 收支记账（含修改、删除和重复记账确认）；
2. 分类与账户（分类增删改、账户启停、资产简表）；
3. 查询筛选（本月、上月、自定义区间、组合条件、分页）；
4. 月度汇总；5. 预算控制；6. 月度报表；7. 趋势对比；
8. 数据维护；9. 日历热力图；0. 退出。

本模块不包含业务计算，所有校验和聚合都由业务层服务完成。
"""

import traceback
from datetime import datetime

from budgeting import BudgetService
from errors import LedgerError
from ledger import LedgerService
from maintenance import MaintenanceService
from query_service import QueryService
from reporting import ReportService
from storage import DataStore
from ui_admin import CategoryAccountMenu
from ui_maintenance import MaintenanceMenu
from ui_query import QueryMenu
from ui_records import RecordMenu
from ui_reports import ReportMenu


class ConsoleApp:
    """控制台主程序，负责组装服务、显示菜单和兜底异常。"""

    def __init__(self, store: DataStore | None = None) -> None:
        self.store = store or DataStore()
        self.ledger = LedgerService(self.store)
        self.reporting = ReportService(self.store)
        self.budgeting = BudgetService(self.store, self.ledger)
        self.query = QueryService(self.store)
        self.maintenance = MaintenanceService(
            self.store, self.ledger, self.reporting
        )
        services = {
            "store": self.store,
            "ledger": self.ledger,
            "reporting": self.reporting,
            "maintenance": self.maintenance,
            "budgeting": self.budgeting,
            "query": self.query,
        }
        self.record_menu = RecordMenu(**services)
        self.category_menu = CategoryAccountMenu(**services)
        self.query_menu = QueryMenu(**services)
        self.report_menu = ReportMenu(**services)
        self.maintenance_menu = MaintenanceMenu(**services)

    def run(self) -> None:
        """显示主菜单，直到用户选择退出。"""
        self._prepare_data()
        while True:
            self._show_main_menu()
            try:
                choice = input("请选择 [0-9]：").strip()
                if choice == "0":
                    print("感谢使用，数据已保存。")
                    return
                self._dispatch(choice)
            except (EOFError, KeyboardInterrupt):
                print("\n检测到退出信号，程序结束。")
                return
            except LedgerError as exc:
                print(f"\n操作失败：{exc}")
                self._pause()
            except Exception as exc:  # 兜底异常，避免 traceback 直接显示
                self._log_error(exc)
                print(f"\n程序遇到未预期错误：{exc}")
                print("详细信息已写入 data/error.log，程序不会退出。")
                self._pause()

    def _prepare_data(self) -> None:
        """首次运行写入示例数据；数据损坏时给出中文提示并结束。

        首次运行判定条件是分类和账户同时为空，此时生成示例数据并提示用户；
        已有数据时不做任何写入，保证用户数据不会被意外覆盖。
        如果初始化过程中出现 DataFileError 等 LedgerError，提示后交给入口返回 1。
        """
        try:
            if self.maintenance.is_first_run():
                self.maintenance.create_sample_data()
                print(
                    "首次运行：已生成跨年月份和连续月份的示例流水，"
                    "可直接查看报表。"
                )
        except LedgerError as exc:
            print(f"数据初始化失败：{exc}")
            raise

    @staticmethod
    def _show_main_menu() -> None:
        print("\n" + "=" * 42)
        print("        个人记账本与月度报表")
        print("=" * 42)
        print("1. 收支记账")
        print("2. 分类与账户")
        print("3. 查询筛选")
        print("4. 月度汇总")
        print("5. 预算控制")
        print("6. 月度报表")
        print("7. 趋势对比")
        print("8. 数据维护")
        print("9. 日历热力图")
        print("=" * 42)

    def _dispatch(self, choice: str) -> None:
        """把主菜单编号分发到对应子菜单。

        使用字典把菜单编号映射到具体方法，非法编号只提示并返回，
        不抛出异常；新增菜单项时只需修改菜单显示、字典和提示范围。
        """
        actions = {
            "1": self.record_menu.run,
            "2": self.category_menu.run,
            "3": self.query_menu.run,
            "4": self.report_menu.run_summary,
            "5": self.report_menu.run_budget,
            "6": self.report_menu.run_report,
            "7": self.report_menu.run_trend,
            "8": self.maintenance_menu.run,
            "9": self.report_menu.run_heatmap,
        }
        action = actions.get(choice)
        if action is None:
            print("输入无效：请输入 0 到 9 之间的菜单编号。")
            return
        action()

    def _log_error(self, error: Exception) -> None:
        """把未预期异常写入日志，终端只显示简洁中文提示。

        日志追加写入 data/error.log，包含时间、异常消息和完整 traceback，
        便于开发排查；写日志本身失败时静默忽略，不影响用户继续使用程序。
        """
        try:
            path = self.store.data_dir / "error.log"
            with path.open("a", encoding="utf-8") as file:
                file.write(
                    f"[{datetime.now():%Y-%m-%d %H:%M:%S}] "
                    f"{error}\n{traceback.format_exc()}\n"
                )
        except OSError:
            pass

    @staticmethod
    def _pause() -> None:
        try:
            input("\n按回车继续...")
        except (EOFError, KeyboardInterrupt):
            print()
