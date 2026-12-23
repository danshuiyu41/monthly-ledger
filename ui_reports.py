"""界面层：月度汇总、预算控制、月度报表、趋势和热力图菜单。

菜单与入口：
- run_summary：月度汇总，显示收入、支出、结余、分类构成和预算提示；
- run_budget：预算控制，支持设置/修改/取消总预算和分类预算，
  每次操作后重新显示当月预算执行情况；
- run_report：月度报表，默认上月，包含八项指标并保存到 reports/YYYY-MM.txt；
  无流水的月份只提示“该月无记账数据”，不生成空文件；
- run_trend：近几个月趋势，保存到 reports/trend_YYYY-MM.txt；
- run_heatmap：日历热力图，展示当月每日支出强度并保存到
  reports/heatmap_YYYY-MM.txt。

所有报表数据的聚合由 ReportService 完成，文本排版由 views.py 完成，
保存文件由 DataStore.write_report_text 完成，界面层只负责输入月份和显示结果。
"""

from datetime import date

from entities import EXPENSE
from ui_base import BaseMenu
from validators import previous_month
from views import (
    format_calendar_heatmap,
    format_monthly_report,
    format_summary,
    format_trend,
)


def _last_month() -> str:
    """题目要求月度报表默认显示上个月。"""
    return previous_month(date.today().strftime("%Y-%m"))


class ReportMenu(BaseMenu):
    """报表类菜单，月报、趋势和热力图文本由程序保存到 reports 目录。

    本菜单承接主菜单的月度汇总、预算控制、月度报表、趋势对比和
    日历热力图五个入口。所有月份默认使用上个月，用户可直接回车；
    月份输入统一经过 parse_month 校验后才交给 ReportService。
    """

    def run_summary(self) -> None:
        """显示月度汇总：收入、支出、结余、分类构成和预算状态。"""
        month = self.ask_month(_last_month())
        report = self.reporting.monthly_report(month)
        print()
        print(format_summary(report))
        self.pause()

    def run_report(self) -> None:
        """生成完整月度报表，打印并保存到 reports/YYYY-MM.txt。

        无流水的月份只提示“该月无记账数据”并返回，不创建空文件；
        有数据时由 views 排版后写入 UTF-8 文本。
        """
        month = self.ask_month(_last_month())
        report = self.reporting.monthly_report(month)
        if report.active_count == 0:
            print("\n该月无记账数据")
            self.pause()
            return
        text = format_monthly_report(report)
        print()
        print(text)
        path = self.store.write_report_text(f"{month}.txt", text + "\n")
        print(f"\n月报已保存：{path}")
        self.pause()

    def run_trend(self) -> None:
        """生成近几个月收入、支出、结余趋势并保存到 reports 目录。"""
        month = self.ask_month(_last_month())
        points = self.reporting.trend(month)
        text = format_trend(points)
        print()
        print(text)
        path = self.store.write_report_text(f"trend_{month}.txt", text + "\n")
        print(f"\n趋势图已保存：{path}")
        self.pause()

    def run_heatmap(self) -> None:
        """生成指定月份每日支出热力图，直观看出高消费日。"""
        month = self.ask_month(_last_month())
        points = self.reporting.calendar_heatmap(month)
        text = format_calendar_heatmap(points, month)
        print()
        print(text)
        path = self.store.write_report_text(
            f"heatmap_{month}.txt", text + "\n"
        )
        print(f"\n热力图已保存：{path}")
        self.pause()

    def run_budget(self) -> None:
        """预算控制子菜单：设置、修改或取消总预算和分类预算。

        每次操作后重新生成当月月报并显示预算执行情况，
        用户可以直接看到超支标记和剩余额度变化。
        """
        month = self.ask_month()
        while True:
            report = self.reporting.monthly_report(month)
            print()
            print(format_summary(report))
            print("\n【预算控制】")
            print("1. 设置或修改总预算")
            print("2. 设置或修改一级支出分类预算")
            print("3. 取消总预算")
            print("4. 取消分类预算")
            print("0. 返回主菜单")
            choice = input("请选择：").strip()
            if choice == "0":
                self.pause()
                return
            if choice == "1":
                self._set_total_budget(month)
            elif choice == "2":
                self._set_category_budget(month)
            elif choice == "3":
                self.budgeting.clear_total_budget(month)
                print(f"已取消 {month} 总预算。")
            elif choice == "4":
                self._clear_category_budget(month)
            else:
                print("请输入 0 到 4 之间的菜单编号。")

    def _set_total_budget(self, month: str) -> None:
        """设置或覆盖指定月份的总预算。"""
        amount = self.ask_money(f"{month} 总预算（元）")
        budget = self.budgeting.set_total_budget(month, amount)
        print(f"已设置 {month} 总预算：{budget.total_budget:.2f} 元")

    def _set_category_budget(self, month: str) -> None:
        """为选定的一级支出分类设置或覆盖预算。"""
        category_id = self.choose_top(EXPENSE)
        if category_id is None:
            print("已取消。")
            return
        amount = self.ask_money("该分类预算（元）")
        budget = self.budgeting.set_category_budget(
            month, category_id, amount
        )
        print(
            f"已设置 {month} 分类预算：{category_id} "
            f"{budget.category_budgets[category_id]:.2f} 元"
        )

    def _clear_category_budget(self, month: str) -> None:
        """取消指定一级支出分类的预算，保留总预算。"""
        category_id = self.choose_top(EXPENSE)
        if category_id is None:
            print("已取消。")
            return
        self.budgeting.clear_category_budget(month, category_id)
        print(f"已取消 {month} 分类预算：{category_id}")
