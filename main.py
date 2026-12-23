"""个人记账本与月度报表生成的控制台入口。

运行方式：
    python main.py

启动流程：
1. 统一把标准输入、标准输出、标准错误设置为 UTF-8，避免 Windows 默认 GBK
   终端下出现中文乱码或输入异常；
2. 创建 ConsoleApp 并进入主菜单循环，界面层会负责首次运行示例数据初始化；
3. 如果遇到 LedgerError（数据文件损坏、缺失等可预期错误），输出中文原因和
   恢复建议，并返回退出码 1，不显示 traceback；
4. 用户按下 Ctrl+C 时输出“已退出。”并正常返回 0；
5. 其他未预期异常也转换为中文提示并返回 1，同时由界面层写入 error.log。

本项目仅依赖 Python 标准库，入口文件不包含任何业务逻辑，
所有业务规则由业务层服务实现，便于分层测试和后续维护。
"""

import sys

from errors import LedgerError
from ui import ConsoleApp


def configure_stdio() -> None:
    """统一终端编码，避免 Windows 默认 GBK 下中文显示乱码。

    个别终端或测试环境可能把标准流替换成不支持 reconfigure 的对象，
    这里逐个尝试并忽略不支持的异常，保证程序仍然可以正常启动。
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8")
        except (AttributeError, OSError, ValueError):
            continue


configure_stdio()


def main() -> int:
    """程序入口：初始化失败时给出中文提示，不显示 traceback。"""
    try:
        ConsoleApp().run()
    except LedgerError as exc:
        print(f"程序无法启动：{exc}")
        print("请检查 data 目录中的数据文件，或从备份恢复后重试。")
        return 1
    except KeyboardInterrupt:
        print("\n已退出。")
        return 0
    except Exception as exc:  # 兜底，保证用户看到中文说明
        print(f"程序遇到未预期错误：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
