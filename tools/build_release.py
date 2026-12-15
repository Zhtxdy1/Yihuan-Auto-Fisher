"""一键打包：PyInstaller 目录模式 -> 模板外置 -> 压缩成 Release 包。

用法：
    python tools/build_release.py              # 完整流程
    python tools/build_release.py --skip-build  # 只重做外置与压缩

产物：
    dist/异环自动钓鱼/          可直接运行
    dist/异环自动钓鱼.zip       上传 GitHub Releases 用
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "Yihuan-Auto-Fisher"
_APP_DIR = os.path.join(_ROOT, "dist", APP_NAME)


def build():
    """调用 PyInstaller 打包（目录模式，配置见 .spec）"""
    spec = os.path.join(_ROOT, APP_NAME + ".spec")
    if not os.path.exists(spec):
        raise SystemExit("找不到 %s" % spec)

    command = [sys.executable, "-m", "PyInstaller", spec, "--noconfirm"]
    print(">>> 打包中，约 20 秒…")
    result = subprocess.run(command, cwd=_ROOT)
    if result.returncode != 0:
        raise SystemExit("打包失败，退出码 %d" % result.returncode)


def export_templates():
    """把模板复制到 exe 同级，方便用户直接替换"""
    source = os.path.join(_ROOT, "yihuan", "templates")
    target = os.path.join(_APP_DIR, "templates")

    if not os.path.isdir(_APP_DIR):
        raise SystemExit("产物目录不存在：%s" % _APP_DIR)

    if os.path.isdir(target):
        shutil.rmtree(target)
    shutil.copytree(source, target)
    print(">>> 模板已外置到 %s" % os.path.relpath(target, _ROOT))


def pack():
    """压缩整个产物目录，用于 GitHub Releases"""
    zip_path = os.path.join(_ROOT, "dist", APP_NAME + ".zip")
    if os.path.exists(zip_path):
        os.remove(zip_path)

    print(">>> 压缩中，约 1 分钟…")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for current, _, files in os.walk(_APP_DIR):
            for name in files:
                full = os.path.join(current, name)
                relative = os.path.relpath(full, _APP_DIR)
                archive.write(full, os.path.join(APP_NAME, relative))

    size = os.path.getsize(zip_path) / 1024 / 1024
    print(">>> 已生成 %s（%.1f MB）" % (os.path.relpath(zip_path, _ROOT), size))
    return zip_path


def main():
    parser = argparse.ArgumentParser(description="打包并生成 Release 压缩包")
    parser.add_argument("--skip-build", action="store_true", help="跳过 PyInstaller，只重做外置与压缩")
    args = parser.parse_args()

    if not args.skip_build:
        build()

    export_templates()
    pack()

    print("\n完成。发布步骤：")
    print("  1. 把 dist/%s.zip 上传到 GitHub Releases" % APP_NAME)
    print("  2. 用户解压后运行 %s/%s.exe" % (APP_NAME, APP_NAME))


if __name__ == "__main__":
    main()
