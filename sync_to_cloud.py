# -*- coding: utf-8 -*-
"""
一键将电脑本地 kaoyan.db 的最新学习记录、笔记、总结、试卷与照片，
增量无损同步到阿里云端考研工作台（不会覆盖手机端新记录）。
"""
import base64
import http.cookiejar
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
APP_DIR = BASE_DIR / "app"
PHOTOS_DIR = APP_DIR / "photos"
DB_PATH = Path(os.environ.get("KAOYAN_DB") or (DATA_DIR / "kaoyan.db"))
CFG_PATH = Path(os.environ.get("KAOYAN_SYNC_CFG") or (BASE_DIR / ".cloud_sync.json"))
DEFAULT_URL = os.environ.get("KAOYAN_CLOUD_URL") or "http://YOUR_SERVER_IP:8765"

EXT_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def parse_json_safe(raw, fallback):
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def load_cfg() -> dict:
    if CFG_PATH.exists():
        try:
            return json.loads(CFG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"url": DEFAULT_URL, "password": "", "photoMap": {}}


def save_cfg(cfg: dict):
    CFG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def locate_local_photo(raw_file: str):
    if not raw_file:
        return None
    p = Path(raw_file)
    if p.exists() and p.is_file():
        return p
    name = raw_file.replace("\\", "/").rsplit("/", 1)[-1]
    if name:
        alt = PHOTOS_DIR / name
        if alt.exists() and alt.is_file():
            return alt
    return None


def make_client():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def req_json(url: str, method: str = "GET", payload=None, timeout: int = 30):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="ignore")
            try:
                body = json.loads(raw)
            except Exception:
                body = {"error": raw or f"HTTP {e.code}"}
            return e.code, body

    return req_json


def read_local_state() -> tuple:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"找不到本地数据库：{DB_PATH}")
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        photos = {r["photo_id"]: r["file"] for r in conn.execute("SELECT photo_id, file FROM photos")}

        status = {}
        for r in conn.execute("SELECT point_id, state, count, round, error_tags, updated_at FROM status"):
            status[r["point_id"]] = {
                "state": r["state"] or "todo",
                "count": r["count"] or 0,
                "round": r["round"] or 1,
                "errorTags": parse_json_safe(r["error_tags"], []),
                "updatedAt": r["updated_at"] or 0,
            }

        notes = {}
        for r in conn.execute("SELECT point_id, text, updated_at FROM notes"):
            notes[r["point_id"]] = {
                "text": r["text"] or "",
                "updatedAt": r["updated_at"] or 0,
            }

        records = []
        for r in conn.execute(
            "SELECT id, point_id, state, round, error_tags, note, photo_id, created_at FROM records ORDER BY created_at ASC"
        ):
            records.append(
                {
                    "id": r["id"],
                    "pointId": r["point_id"],
                    "state": r["state"] or "learning",
                    "round": r["round"] or 1,
                    "errorTags": parse_json_safe(r["error_tags"], []),
                    "note": r["note"] or "",
                    "photoId": r["photo_id"],
                    "createdAt": r["created_at"] or 0,
                }
            )

        days = {}
        for r in conn.execute(
            "SELECT date, quote, note, photo_id, reply, reply_at, updated_at FROM days ORDER BY date ASC"
        ):
            days[r["date"]] = {
                "date": r["date"],
                "quote": r["quote"] or "",
                "note": r["note"] or "",
                "photoId": r["photo_id"],
                "reply": r["reply"] or "",
                "replyAt": r["reply_at"] or 0,
                "updatedAt": r["updated_at"] or 0,
            }

        sessions = []
        for r in conn.execute(
            "SELECT id, date, subject, minutes, source, note, created_at FROM study_sessions ORDER BY created_at ASC"
        ):
            sessions.append(
                {
                    "id": r["id"],
                    "date": r["date"],
                    "subject": r["subject"],
                    "minutes": r["minutes"],
                    "source": r["source"] or "timer",
                    "note": r["note"] or "",
                    "createdAt": r["created_at"] or 0,
                }
            )

        exams = []
        for r in conn.execute(
            "SELECT id, week, title, date_from, date_to, scope_text, paper_json, answers_json, score, total_score, status, created_at, submitted_at FROM exams ORDER BY created_at ASC"
        ):
            exams.append(
                {
                    "id": r["id"],
                    "week": r["week"] or 1,
                    "title": r["title"] or "周测卷",
                    "dateFrom": r["date_from"] or "",
                    "dateTo": r["date_to"] or "",
                    "scopeText": r["scope_text"] or "",
                    "paper": parse_json_safe(r["paper_json"], {"questions": []}),
                    "answers": parse_json_safe(r["answers_json"], {}),
                    "score": r["score"] if r["score"] is not None else -1,
                    "totalScore": r["total_score"] or 100,
                    "status": r["status"] or "ready",
                    "createdAt": r["created_at"] or 0,
                    "submittedAt": r["submitted_at"] or 0,
                }
            )

        return (
            {
                "status": status,
                "notes": notes,
                "records": records,
                "days": days,
                "sessions": sessions,
                "exams": exams,
            },
            photos,
        )
    finally:
        conn.close()


def main():
    cfg = load_cfg()
    base_url = (os.environ.get("KAOYAN_CLOUD_URL") or cfg.get("url") or DEFAULT_URL).rstrip("/")
    if "YOUR_SERVER_IP" in base_url:
        base_url = input("请输入云端工作台地址（例如 http://1.2.3.4:8765）：").strip().rstrip("/")
    password = os.environ.get("KAOYAN_CLOUD_PASS") or cfg.get("password") or ""
    photo_map = cfg.get("photoMap") if isinstance(cfg.get("photoMap"), dict) else {}

    print("========================================================")
    print("  2027 考研工作台 · 本地 → 云端 增量同步工具")
    print(f"  目标云端： {base_url}")
    print("========================================================")

    req_json = make_client()

    # 1. 登录云端（自动记住密码在本机 .cloud_sync.json）
    for attempt in range(3):
        if not password:
            password = input("请输入云端工作台访问密码（输完回车，之后自动记住）：").strip()
        code, res = req_json(f"{base_url}/api/login", "POST", {"password": password})
        if code == 200 and res.get("ok"):
            break
        print(f"登录失败（HTTP {code}）：{res.get('error', '密码错误')}")
        password = ""
        if os.environ.get("KAOYAN_CLOUD_PASS"):
            sys.exit(1)
    else:
        print("连续 3 次登录失败，已退出。")
        sys.exit(1)

    # 2. 拉取云端当前状态做精准差量对比
    code, cloud = req_json(f"{base_url}/api/bootstrap", "GET")
    if code != 200:
        print(f"拉取云端数据失败（HTTP {code}）：{cloud}")
        sys.exit(1)

    local, local_photos = read_local_state()

    cloud_status = cloud.get("status") or {}
    cloud_notes = cloud.get("notes") or {}
    cloud_rec_ids = {r.get("id") for r in (cloud.get("records") or []) if r.get("id")}
    cloud_days = cloud.get("days") or {}
    cloud_sess_ids = {s.get("id") for s in (cloud.get("sessions") or []) if s.get("id")}
    cloud_exam_ids = {e.get("id") for e in (cloud.get("exams") or []) if e.get("id")}

    diff_status = {
        k: v
        for k, v in local["status"].items()
        if k not in cloud_status or (v.get("updatedAt") or 0) > (cloud_status[k].get("updatedAt") or 0)
    }
    diff_notes = {
        k: v
        for k, v in local["notes"].items()
        if k not in cloud_notes or (v.get("updatedAt") or 0) > (cloud_notes[k].get("updatedAt") or 0)
    }
    diff_records = [dict(r) for r in local["records"] if r["id"] not in cloud_rec_ids]
    diff_days = {
        dt: dict(d)
        for dt, d in local["days"].items()
        if dt not in cloud_days or (d.get("updatedAt") or 0) > (cloud_days[dt].get("updatedAt") or 0)
    }
    diff_sessions = [dict(s) for s in local["sessions"] if s["id"] not in cloud_sess_ids]
    diff_exams = [dict(e) for e in local["exams"] if e["id"] not in cloud_exam_ids]

    total_changes = (
        len(diff_status)
        + len(diff_notes)
        + len(diff_records)
        + len(diff_days)
        + len(diff_sessions)
        + len(diff_exams)
    )
    if total_changes == 0:
        cfg["url"] = base_url
        cfg["password"] = password
        cfg["photoMap"] = photo_map
        save_cfg(cfg)
        print("云端已经是最新状态，无需同步！")
        return

    # 3. 上传本次新增/更新记录所需的本地照片（并映射为云端 photoId）
    needed_pids = []
    for r in diff_records:
        if r.get("photoId"):
            needed_pids.append(r["photoId"])
    for d in diff_days.values():
        if d.get("photoId"):
            needed_pids.append(d["photoId"])

    uploaded_photos = 0
    for pid in dict.fromkeys(needed_pids):
        if pid in photo_map:
            continue
        fp = locate_local_photo(local_photos.get(pid, ""))
        if not fp:
            print(f"  [跳过] 找不到本地照片文件：{pid}")
            continue
        raw = fp.read_bytes()
        mime = EXT_MIME.get(fp.suffix.lower(), "image/jpeg")
        data_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        pcode, pres = req_json(
            f"{base_url}/api/photos",
            "POST",
            {"dataUrl": data_url, "prefix": "sync"},
            timeout=60,
        )
        if pcode == 200 and pres.get("photoId"):
            photo_map[pid] = pres["photoId"]
            uploaded_photos += 1
            print(f"  [照片已上传] {fp.name} ({len(raw) // 1024} KB) -> {pres['photoId']}")
        else:
            print(f"  [照片上传失败] {fp.name}: {pres}")

    for r in diff_records:
        if r.get("photoId") and r["photoId"] in photo_map:
            r["photoId"] = photo_map[r["photoId"]]
    for d in diff_days.values():
        if d.get("photoId") and d["photoId"] in photo_map:
            d["photoId"] = photo_map[d["photoId"]]

    # 4. 增量合并推送到云端（严格不覆盖手机端更新的数据）
    payload = {
        "status": diff_status,
        "notes": diff_notes,
        "records": diff_records,
        "days": diff_days,
        "sessions": diff_sessions,
        "exams": diff_exams,
    }
    code, res = req_json(f"{base_url}/api/import", "POST", payload, timeout=60)
    if code != 200 or not res.get("ok"):
        print(f"同步失败（HTTP {code}）：{res}")
        sys.exit(1)

    cfg["url"] = base_url
    cfg["password"] = password
    cfg["photoMap"] = photo_map
    cfg["lastSyncAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_cfg(cfg)

    m = res.get("merged") or {}
    print("--------------------------------------------------------")
    print("  同步成功！手机和电脑刷新网页即可看到最新记录：")
    print(
        f"  照片 +{uploaded_photos} · 打卡 +{m.get('records', 0)} · 每日总结 +{m.get('days', 0)}"
        f" · 考点状态 +{m.get('status', 0)} · 笔记 +{m.get('notes', 0)}"
        f" · 专注时长 +{m.get('sessions', 0)} · 试卷 +{m.get('exams', 0)}"
    )
    print(f"  云端地址： {base_url}/")
    print("========================================================")


if __name__ == "__main__":
    main()
