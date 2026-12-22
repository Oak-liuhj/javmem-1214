"""让 `python -m javmem` 和 `javmem` 命令一样用。

`python -m javmem query-service` 起常驻查询程序（javmem.application.query.service，F2）：计划任务都是 `python -m javmem <命令>` 起的，它不进
命令行那一层（javmem.interfaces.commands.cli）、不载那一整套。
"""

import sys

if sys.argv[1:2] == ["query-service"]:
    from javmem.application.query.service import main as service_main

    sys.exit(service_main(sys.argv[2:]))

from javmem.interfaces.commands.cli import main  # noqa: E402

sys.exit(main())
