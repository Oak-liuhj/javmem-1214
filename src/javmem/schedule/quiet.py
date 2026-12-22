"""兼容已有脚本的模块入口，实际命令在 javmem.interfaces.operations.quiet。"""

from javmem.interfaces.operations.quiet import main as main

if __name__ == "__main__":
    raise SystemExit(main())
