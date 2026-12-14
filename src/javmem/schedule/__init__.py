"""按时跑（D248）：`javmem schedule` 把一轮（`javmem cycle`）和提醒、巡检、备份、查版本、登录时起主图注册成这台电脑的
计划任务，看状态，计划任务里实际跑的那一层（`schedule run`）。规矩全文在 `javmem.schedule.cli` 开头。"""

from javmem import extend

extend(__path__, __name__)  # 额外那一份里的 javmem/schedule（换目录、Linux 的 crontab，D314 ③）接在后面；没接上就什么都不做
