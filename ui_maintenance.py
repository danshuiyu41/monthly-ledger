"""界面层：数据文件、备份恢复、导出和一致性校验菜单。

菜单功能：
1. 查看数据文件概览（分类、账户、明细、预算、规则和目录路径）；
2. 查看 rules.json 中的分页条数和趋势月份数；
3. 运行一致性校验并逐条输出问题，无问题时给出通过提示；
4. 导出明细 CSV，可选择是否同时导出已删除流水；
5. 一键备份 data 目录到 backups/ 下的时间戳目录；
6. 从备份恢复，支持输入备份序号或目录名，恢复前会再次自动备份当前数据；
7. 重置为示例数据，重置前自动保留当前数据的安全备份。

所有文件操作都委托给 MaintenanceService，界面层只负责显示路径、
读取确认输入并处理 LedgerError 错误提示，不直接复制或删除文件。
"""

from ui_base import BaseMenu
from views_common import format_rule_summary


class MaintenanceMenu(BaseMenu):
    """数据维护子菜单，所有操作都只针对项目 data/backups/exports。

    菜单项对应数据层的安全操作：查看文件概览、查看规则、一致性校验、
    导出 CSV、备份、恢复备份和重置示例数据。所有破坏性操作（恢复和重置）
    都会先二次确认，恢复和重置前还会自动生成当前数据的安全备份。
    备份目录名由时间戳生成，恢复时既可以输入序号也可以输入目录名。
    """

    def run(self) -> None:
        while True:
            print("\n【数据维护】")
            print("1. 查看数据文件概览")
            print("2. 查看规则参数")
            print("3. 一致性校验")
            print("4. 导出明细 CSV")
            print("5. 备份数据")
            print("6. 恢复备份")
            print("7. 重置为示例数据")
            print("0. 返回主菜单")
            choice = input("请选择：").strip()
            if choice == "0":
                return
            if choice == "1":
                self._show_files()
            elif choice == "2":
                print()
                print(format_rule_summary(self.store.load_rules()))
            elif choice == "3":
                self._check_consistency()
            elif choice == "4":
                self._export_csv()
            elif choice == "5":
                self._backup()
            elif choice == "6":
                self._restore()
            elif choice == "7":
                self._reset_sample()
            else:
                print("请输入 0 到 7 之间的菜单编号。")
                continue
            self.pause()

    def _show_files(self) -> None:
        """显示数据文件概览和各类目录路径。"""
        print("\n项目数据目录：", self.store.data_dir)
        for label, value in self.maintenance.file_overview():
            print(f"  {label}：{value}")
        print(f"  报表目录：{self.store.reports_dir}")
        print(f"  导出目录：{self.store.exports_dir}")
        print(f"  备份目录：{self.store.backups_dir}")

    def _check_consistency(self) -> None:
        """运行一致性校验，逐条显示问题或通过提示。"""
        result = self.maintenance.consistency_check()
        print()
        print(f"共检查 {result.checked_items} 项。")
        print(
            f"明细 {result.record_count} 条，其中有效 "
            f"{result.active_count} 条。"
        )
        if not result.issues:
            print("一致性校验通过，未发现编号、引用、预算和报表口径问题。")
            return
        print(f"发现 {len(result.issues)} 个问题：")
        for issue in result.issues:
            print(f"  - {issue}")

    def _export_csv(self) -> None:
        """导出全部明细为 CSV，询问是否同时包含已删除流水。"""
        include_deleted = self.ask_yes_no(
            "是否同时导出已删除记录？", default=False
        )
        path = self.maintenance.export_records(include_deleted)
        print(f"CSV 已导出：{path}")

    def _backup(self) -> None:
        """一键备份 data 目录到 backups/ 下的时间戳目录。"""
        path = self.maintenance.backup()
        print(f"备份成功：{path}")

    def _restore(self) -> None:
        """从备份恢复数据，支持输入序号或目录名并二次确认。"""
        backups = self.maintenance.list_backups()
        if not backups:
            print("还没有可用备份。")
            return
        print("可用备份：")
        for index, path in enumerate(backups, start=1):
            print(f"  {index}. {path.name}")
        choice = input("输入备份序号或目录名（0 取消）：").strip()
        if choice == "0":
            print("已取消。")
            return
        if choice.isdigit():
            index = int(choice)
            if not 1 <= index <= len(backups):
                print("输入无效：备份序号超出范围。")
                return
            name = backups[index - 1].name
        else:
            name = choice
        if not self.ask_yes_no(f"确认用 {name} 覆盖当前数据吗？"):
            print("已取消恢复。")
            return
        safety = self.maintenance.restore_backup(name)
        print(f"恢复成功。恢复前的数据已备份到：{safety}")

    def _reset_sample(self) -> None:
        """重置为示例数据，重置前自动备份当前数据。"""
        if not self.ask_yes_no("确认重置为示例数据吗？当前数据会先自动备份。"):
            print("已取消。")
            return
        safety = self.maintenance.reset_to_sample()
        print("已重置为示例数据（含跨年与连续月份）。")
        if safety is not None:
            print(f"重置前的数据已备份到：{safety}")
