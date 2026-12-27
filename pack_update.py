# -*- coding: utf-8 -*-
"""
打包纯代码升级包 kaoyan-update.zip（绝不包含 data/kaoyan.db 和 app/photos/），
用于无损升级阿里云服务器，100% 保留云端数据库与照片。
"""
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
APP = BASE / "app"
OUT = BASE / "kaoyan-update.zip"


def main():
    deploy_sh = (BASE / "deploy_linux.sh").read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(BASE / "server.py", "kaoyan/server.py")
        zf.writestr("kaoyan/deploy_linux.sh", deploy_sh)
        for name in ("index.html", "manifest.json", "kaoyan.ico", "icon-192.png", "icon-512.png"):
            fp = APP / name
            if fp.exists():
                zf.write(fp, f"kaoyan/app/{name}")
    print(f"WROTE {OUT} ({OUT.stat().st_size / 1024:.1f} KB) [CODE-ONLY, NO DB/PHOTOS]")


if __name__ == "__main__":
    main()
