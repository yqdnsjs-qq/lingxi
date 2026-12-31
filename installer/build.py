"""在脱敏仓库中，用指定的提交生成 Windows 安装程序和压缩包。"""
import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = subprocess.check_output(["git", "-c", "safe.directory=" + root.as_posix(),
                                    "archive", "--format=zip", args.ref], cwd=root)
    with tempfile.TemporaryDirectory() as work:
        stage = Path(work)
        with ZipFile(BytesIO(data)) as archive:
            archive.extractall(stage)
        version = next(s.split('"')[1] for s in (stage / "app/version.py").read_text("utf8").splitlines()
                       if s.startswith("VERSION = "))
        name = "lingxi-v" + version + "-setup"
        setup = stage / "installer"
        with ZipFile(setup / "payload.zip", "w", ZIP_DEFLATED) as z:
            window = stage / "app/desktop_window.py"
            if window.exists():
                cached = root / ".cache/window-host/webview.nupkg"
                if cached.is_file():
                    dest = stage / ".cache/window-host/webview.nupkg"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(cached.read_bytes())
                subprocess.run([sys.executable, "-B", str(window), "--sdk"], cwd=stage, check=True)
                z.write(stage / ".cache/window-host/webview.nupkg", "app/webview.nupkg")
            for d in ("app", "run", "docs"):
                for f in sorted((stage / d).rglob("*")):
                    if f.is_file() and f.name not in ("git_publish.py", "git_update.bat"):
                        z.write(f, f.relative_to(stage).as_posix())
            for f in ["config.example.ini", "README.md", "requirements.txt", "clean_text.py",
                      "启动灵犀.vbs", "setup.bat", "start.bat", "stop.bat", "status.bat", "search.bat",
                      "restart.bat", "backup.bat", "restore.bat", "install_ocr.bat", "selftest.bat"]:
                z.write(stage / f, f)
            z.writestr("VERSION", version + "\n")
        subprocess.run([sys.executable, "-m", "PyInstaller", "--onefile", "--noupx", "--noconfirm",
                        "--log-level", "WARN", "--name", name, "--distpath", str(out),
                        "--add-data", "installer/payload.zip:.", "--icon", "app/static/logo.ico",
                        "installer/launcher.py"], cwd=stage, check=True)
        exe = out / (name + ".exe")
        portable = out / (name + ".zip")
        with ZipFile(portable, "w", ZIP_DEFLATED) as z:
            for f in ["launcher.py", "payload.zip", "upgrade.ps1"]:
                z.write(setup / f, "installer/" + f)
            for f in ["安装说明.txt", "安装升级.bat"]:
                z.write(setup / f, f)
        (out / "SHA256SUMS.txt").write_text("".join(
            hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name + "\n"
            for f in (exe, portable)), "ascii")


if __name__ == "__main__":
    main()
