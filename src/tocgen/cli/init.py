"""toc-init —— 扫描 books-todo/(与 books-done/) 登记新书到 Excel，并生成 split_config.xlsx。

新书入库后重跑即可（幂等，不动既有行）。
"""

import argparse
from pathlib import Path

from .. import bookconfig, paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=None, help="数据根目录")
    args = parser.parse_args()
    if args.data_dir is not None:
        paths.set_data_dir(args.data_dir)
    bookconfig.run_init()


if __name__ == "__main__":
    main()
