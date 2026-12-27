# -*- coding: utf-8 -*-
"""打包一份干净、完整的云端部署包 kaoyan-cloud.zip（含全部数据与图片）。"""
import sqlite3
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
APP = BASE / "app"
DATA = BASE / "data"
OUT = BASE / "kaoyan-cloud.zip"


def main():
    db_path = DATA / "kaoyan.db"
    if not db_path.exists():
        raise FileNotFoundError(f"找不到数据库: {db_path}")

    # 确保 deploy_linux.sh 以 LF 换行写入 zip，避免 Linux 报 \r 错误
    deploy_sh = (BASE / "deploy_linux.sh").read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")

    # 收集数据库里引用的所有真实图片（包括外部 media/inbound 的）
    photo_paths = {}
    conn = sqlite3.connect(str(db_path))
    try:
        for pid, raw_file in conn.execute("SELECT photo_id, file FROM photos"):
            if not raw_file:
                continue
            p = Path(raw_file)
            if p.exists() and p.is_file():
                photo_paths[p.name] = p
    finally:
        conn.close()

    # 也把 app/photos 下已有的所有照片一并收进包里
    photos_dir = APP / "photos"
    if photos_dir.exists():
        for p in photos_dir.iterdir():
            if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
                photo_paths[p.name] = p

    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(BASE / "server.py", "kaoyan/server.py")
        zf.writestr("kaoyan/deploy_linux.sh", deploy_sh)
        for name in ("index.html", "manifest.json", "kaoyan.ico", "icon-192.png", "icon-512.png"):
            fp = APP / name
            if fp.exists():
                zf.write(fp, f"kaoyan/app/{name}")
        zf.write(db_path, "kaoyan/data/kaoyan.db")
        for fname, fp in sorted(photo_paths.items()):
            zf.write(fp, f"kaoyan/app/photos/{fname}")

    print(f"WROTE {OUT} ({OUT.stat().st_size / 1024:.1f} KB), photos={len(photo_paths)}")


if __name__ == "__main__":
    main()
