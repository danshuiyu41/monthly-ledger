"""项目统一的异常类型。

异常层次：
LedgerError 是所有可预期错误的基类，界面层只需要捕获它即可统一给出中文提示，
避免把 Python traceback 直接暴露给用户。

- ValidationError：输入校验或业务规则校验失败，例如金额非法、日期格式错误、
  分类方向不一致、预算不是正数等；
- DataFileError：数据文件缺失、为空、缺表头、字段数量不符、金额不是数字或
  文件编码异常等数据层问题；
- BusinessError：业务操作无法完成，例如流水不存在、记录已作废、账户重复、
  分类已被引用、模板不存在等。

使用约定：
1. 业务层负责把可预期错误转换为上述异常，不直接打印提示；
2. 界面层在主循环统一捕获 LedgerError 并显示“操作失败：原因”，随后暂停；
3. 数据层读取文件时逐行包装错误信息，保留文件名和行号便于排查；
4. 程序入口捕获 LedgerError 时给出启动失败提示并返回非零退出码；
5. 未预期异常由界面层记录到 data/error.log，只向终端显示简洁中文说明。
"""


class LedgerError(Exception):
    """所有可预期错误的基类。"""


class ValidationError(LedgerError):
    """用户输入或业务规则校验失败。"""


class DataFileError(LedgerError):
    """数据文件缺失、损坏或格式不正确。"""


class BusinessError(LedgerError):
    """业务操作无法完成，例如记录不存在、账户重复等。"""
