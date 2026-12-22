"""兼容既有计划任务的导入路径，执行逻辑归属分层模块。"""

import sys

import javmem.application.operations.schedule.windows as implementation

sys.modules[__name__] = implementation
