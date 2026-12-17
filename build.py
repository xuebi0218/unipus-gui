"""一键打包成单文件 exe（需要先 pip install pyinstaller customtkinter）。"""

from __future__ import annotations

import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from unipus import APP_NAME, APP_VERSION  # noqa: E402

DIST = ROOT / "dist"
BUILD = ROOT / "build"


def main() -> None:
    # 不清理整个 dist：保留之前打好的版本，新版本按新文件名写进去
    DIST.mkdir(parents=True, exist_ok=True)
    PyInstaller.__main__.run(
        [
            str(ROOT / "app.py"),
            "--name",
            f"{APP_NAME}-v{APP_VERSION}",
            "--onefile",
            "--noconsole",
            "--clean",
            "--noconfirm",
            "--collect-all",
            "customtkinter",
            "--add-data",
            f"{ROOT / 'assets'};assets",
            "--distpath",
            str(DIST),
            "--workpath",
            str(BUILD),
            "--specpath",
            str(BUILD),
        ]
    )
    print(f"\n输出：{DIST}")


if __name__ == "__main__":
    main()
