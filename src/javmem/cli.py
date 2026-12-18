"""兼容已有脚本的模块入口，实际命令在 javmem.interfaces.commands.cli。"""

from javmem.interfaces.commands.cli import main as main

if __name__ == "__main__":
    raise SystemExit(main())
