# -*- coding: utf-8 -*-
"""
2027 考研工作台 · 本地服务（直连 data/kaoyan.db）

用法：
    cd kaoyan-workbench
    python server.py

特性：
  - 零第三方依赖（仅 Python 标准库 http.server + sqlite3）
  - 电脑和同一 Wi-Fi 下的手机共用同一份 SQLite 数据库与图片目录，实时同步、永不丢数据
  - 支持可选密码登录锁（KAOYAN_PASS）与手机 PWA 添加到桌面
"""
import base64
import hashlib
import hmac
import http.cookies
import http.server
import json
import mimetypes
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
APP_DIR = BASE / "app"
DATA_DIR = BASE / "data"
PHOTOS_DIR = Path(os.environ.get("KAOYAN_PHOTOS", str(APP_DIR / "photos")))
DB_PATH = Path(os.environ.get("KAOYAN_DB", str(DATA_DIR / "kaoyan.db")))
PORT = int(os.environ.get("KAOYAN_PORT", "8765"))
AUTH_PASS = os.environ.get("KAOYAN_PASS", "").strip()
AUTH_TOKEN = ""

DB_LOCK = threading.Lock()

PUBLIC_PATHS = {"/login", "/api/login", "/kaoyan.ico", "/manifest.json", "/icon-192.png", "/icon-512.png"}

LOGIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0B0D13">
<title>登录 · 2027 考研工作台</title>
<link rel="icon" href="/kaoyan.ico">
<link rel="manifest" href="/manifest.json">
<style>
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#0B0D13;color:#F4F5F8;font:15px/1.5 -apple-system,"SF Pro Text","PingFang SC","Microsoft YaHei",sans-serif;display:flex;align-items:center;justify-content:center;padding:20px;overflow:hidden}
body::before{content:"";position:fixed;inset:0;background:radial-gradient(600px circle at 80% 15%,rgba(99,135,255,.22),transparent 60%),radial-gradient(520px circle at 20% 85%,rgba(16,185,129,.16),transparent 60%);pointer-events:none}
.card{position:relative;width:100%;max-width:360px;background:rgba(22,26,36,.86);backdrop-filter:blur(20px);border:1px solid rgba(255,255,255,.12);border-radius:24px;padding:28px 24px;box-shadow:0 24px 60px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,255,255,.08);text-align:center}
.mark{width:50px;height:50px;margin:0 auto 14px;border-radius:15px;background:linear-gradient(135deg,#315EFB,#6366F1);display:flex;align-items:center;justify-content:center;font-size:22px;font-weight:800;color:#fff;box-shadow:0 10px 26px -6px rgba(49,94,251,.6)}
h1{margin:0;font-size:19px;letter-spacing:-.02em}
p{margin:6px 0 22px;font-size:13px;color:#8E95A8}
input{width:100%;padding:12px 14px;border-radius:13px;border:1px solid rgba(255,255,255,.16);background:rgba(11,13,19,.8);color:#fff;font:inherit;outline:none;text-align:center;letter-spacing:.12em}
input:focus{border-color:#6387FF;box-shadow:0 0 0 3.5px rgba(99,135,255,.2)}
button{margin-top:12px;width:100%;padding:12px;border:0;border-radius:13px;background:linear-gradient(135deg,#315EFB,#6366F1);color:#fff;font:600 15px/1 inherit;cursor:pointer;box-shadow:0 8px 22px -6px rgba(49,94,251,.55)}
button:active{transform:scale(.98)}
.err{margin-top:10px;min-height:20px;font-size:13px;color:#FB7185}
</style>
</head>
<body>
<form class="card" onsubmit="go(event)">
  <div class="mark">研</div>
  <h1>2027 考研工作台</h1>
  <p>11408 计算机考研工作台 · 请输入访问密码</p>
  <input id="pw" type="password" placeholder="输入密码" autocomplete="current-password" autofocus required>
  <button id="btn" type="submit">进入工作台</button>
  <div class="err" id="err"></div>
</form>
<script>
async function go(e){
  e.preventDefault();
  const btn=document.getElementById('btn'), err=document.getElementById('err');
  btn.disabled=true; btn.textContent='验证中…'; err.textContent='';
  try{
    const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.getElementById('pw').value})});
    const j=await r.json().catch(()=>({}));
    if(!r.ok) throw new Error(j.error||'密码不正确');
    location.replace('/');
  }catch(ex){ err.textContent=ex.message; btn.disabled=false; btn.textContent='进入工作台'; }
}
</script>
</body>
</html>"""


def locate_photo_file(raw_file: str):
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

MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


def now_ms() -> int:
    return int(time.time() * 1000)


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    with DB_LOCK:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
                CREATE TABLE IF NOT EXISTS topics (
                  id TEXT PRIMARY KEY,
                  subject TEXT, chapter TEXT, title TEXT,
                  weight TEXT, deps TEXT, seq INTEGER
                );
                CREATE TABLE IF NOT EXISTS plan (
                  week INTEGER PRIMARY KEY, start TEXT, theme TEXT, h TEXT
                );
                CREATE TABLE IF NOT EXISTS plan_progress (
                  week INTEGER PRIMARY KEY, done INTEGER DEFAULT 0, note TEXT DEFAULT '', updated_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS status (
                  point_id TEXT PRIMARY KEY,
                  state TEXT, count INTEGER, round INTEGER,
                  error_tags TEXT, updated_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS notes (
                  point_id TEXT PRIMARY KEY,
                  text TEXT, updated_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS records (
                  id TEXT PRIMARY KEY, point_id TEXT, state TEXT, round INTEGER,
                  error_tags TEXT, note TEXT, photo_id TEXT, masks TEXT, created_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS days (
                  date TEXT PRIMARY KEY, quote TEXT, note TEXT, photo_id TEXT,
                  reply TEXT, reply_at INTEGER, updated_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                  month TEXT PRIMARY KEY, todo INTEGER, learning INTEGER, weak INTEGER, mastered INTEGER
                );
                CREATE TABLE IF NOT EXISTS photos (
                  photo_id TEXT PRIMARY KEY, file TEXT, bytes INTEGER, sha1 TEXT
                );
                CREATE TABLE IF NOT EXISTS study_sessions (
                  id TEXT PRIMARY KEY, date TEXT, subject TEXT,
                  minutes INTEGER, source TEXT DEFAULT 'timer',
                  note TEXT DEFAULT '', created_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS exams (
                  id TEXT PRIMARY KEY, week INTEGER, title TEXT,
                  date_from TEXT, date_to TEXT, scope_text TEXT,
                  paper_json TEXT, answers_json TEXT,
                  score REAL DEFAULT -1, total_score REAL DEFAULT 100,
                  status TEXT DEFAULT 'ready',
                  created_at INTEGER, submitted_at INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS log (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, t INTEGER, action TEXT, detail TEXT
                );
                """
            )
            # 若数据库尚未导入 293 考点/53 周计划，自动从 datamap.json 补齐（不覆盖已有数据）
            n_topics = conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0]
            dm_path = DATA_DIR / "datamap.json"
            if n_topics == 0 and dm_path.exists():
                dm = json.loads(dm_path.read_text(encoding="utf-8"))
                seq = 0
                for subj in dm.get("subjects", []):
                    for ch in subj.get("chapters", []):
                        for tp in ch.get("topics", []):
                            seq += 1
                            conn.execute(
                                "INSERT OR IGNORE INTO topics(id,subject,chapter,title,weight,deps,seq) VALUES(?,?,?,?,?,?,?)",
                                (tp["id"], subj["name"], ch["name"], tp["name"], str(tp.get("weight", 2)), "[]", seq),
                            )
                for w in dm.get("plan", []):
                    conn.execute(
                        "INSERT OR IGNORE INTO plan(week,start,theme,h) VALUES(?,?,?,?)",
                        (w["week"], w["start"], w.get("theme", ""), json.dumps(w.get("h", {}), ensure_ascii=False)),
                    )
            # 确保基础 meta 存在
            conn.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('exam_date', '2027-12-25')")
            conn.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('stage', 'basic')")
            conn.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('target_score', '380')")
            conn.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('auth_salt', ?)", (secrets.token_hex(16),))
            conn.commit()
            if AUTH_PASS:
                salt_row = conn.execute("SELECT v FROM meta WHERE k='auth_salt'").fetchone()
                salt = (salt_row["v"] if salt_row else "kaoyan").encode("utf-8")
                global AUTH_TOKEN
                AUTH_TOKEN = hmac.new(salt, AUTH_PASS.encode("utf-8"), hashlib.sha256).hexdigest()
        finally:
            conn.close()


def sync_month_snapshot(conn: sqlite3.Connection) -> None:
    month = datetime.now().strftime("%Y-%m")
    total = conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0]
    counts = {"learning": 0, "weak": 0, "mastered": 0}
    for row in conn.execute("SELECT state, COUNT(*) AS c FROM status GROUP BY state"):
        st = row["state"]
        if st in counts:
            counts[st] = row["c"]
    todo = max(0, total - counts["learning"] - counts["weak"] - counts["mastered"])
    conn.execute(
        "INSERT OR REPLACE INTO snapshots(month,todo,learning,weak,mastered) VALUES(?,?,?,?,?)",
        (month, todo, counts["learning"], counts["weak"], counts["mastered"]),
    )


def parse_json_safe(raw, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def resolve_photo_url(photo_id, valid_photos: set):
    if photo_id and photo_id in valid_photos:
        return f"/api/photos/{urllib.parse.quote(photo_id)}"
    return None


def build_bootstrap(host_header: str = "") -> dict:
    with DB_LOCK:
        conn = get_conn()
        try:
            meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM meta")}
            topics = [
                {
                    "id": r["id"],
                    "subject": r["subject"],
                    "chapter": r["chapter"],
                    "title": r["title"],
                    "weight": str(r["weight"]),
                    "seq": r["seq"],
                }
                for r in conn.execute("SELECT id, subject, chapter, title, weight, seq FROM topics ORDER BY seq ASC")
            ]

            prog_map = {
                r["week"]: {"done": bool(r["done"]), "note": r["note"] or ""}
                for r in conn.execute("SELECT week, done, note FROM plan_progress")
            }
            plan = []
            for r in conn.execute("SELECT week, start, theme, h FROM plan ORDER BY week ASC"):
                p = prog_map.get(r["week"], {"done": False, "note": ""})
                plan.append(
                    {
                        "week": r["week"],
                        "start": r["start"],
                        "theme": r["theme"] or "",
                        "h": parse_json_safe(r["h"], {}),
                        "done": p["done"],
                        "note": p["note"],
                    }
                )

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

            valid_photos = set()
            for r in conn.execute("SELECT photo_id, file FROM photos"):
                if locate_photo_file(r["file"]):
                    valid_photos.add(r["photo_id"])

            records = []
            for r in conn.execute(
                "SELECT id, point_id, state, round, error_tags, note, photo_id, created_at FROM records ORDER BY created_at DESC"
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
                        "photoUrl": resolve_photo_url(r["photo_id"], valid_photos),
                        "createdAt": r["created_at"] or 0,
                    }
                )

            days = {}
            for r in conn.execute(
                "SELECT date, quote, note, photo_id, reply, reply_at, updated_at FROM days ORDER BY date DESC"
            ):
                days[r["date"]] = {
                    "date": r["date"],
                    "quote": r["quote"] or "",
                    "note": r["note"] or "",
                    "photoId": r["photo_id"],
                    "photoUrl": resolve_photo_url(r["photo_id"], valid_photos),
                    "reply": r["reply"] or "",
                    "replyAt": r["reply_at"] or 0,
                    "updatedAt": r["updated_at"] or 0,
                }

            sessions = [
                {
                    "id": r["id"],
                    "date": r["date"],
                    "subject": r["subject"],
                    "minutes": r["minutes"],
                    "source": r["source"] or "timer",
                    "note": r["note"] or "",
                    "createdAt": r["created_at"] or 0,
                }
                for r in conn.execute(
                    "SELECT id, date, subject, minutes, source, note, created_at FROM study_sessions ORDER BY created_at DESC"
                )
            ]

            exams = []
            for r in conn.execute(
                "SELECT id, week, title, date_from, date_to, scope_text, paper_json, answers_json, score, total_score, status, created_at, submitted_at FROM exams ORDER BY created_at DESC"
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
                        "score": r["score"],
                        "totalScore": r["total_score"] or 100,
                        "status": r["status"] or "ready",
                        "createdAt": r["created_at"] or 0,
                        "submittedAt": r["submitted_at"] or 0,
                    }
                )

            ai_cfg = {
                "baseUrl": meta.get("ai_base_url", ""),
                "model": meta.get("ai_model", ""),
                "configured": bool(meta.get("ai_api_key", "").strip() and meta.get("ai_base_url", "").strip()),
            }
            safe_meta = {k: v for k, v in meta.items() if k not in ("ai_api_key", "auth_salt")}

            ip = lan_ip()
            return {
                "meta": safe_meta,
                "ai": ai_cfg,
                "server": {
                    "localUrl": f"http://127.0.0.1:{PORT}/",
                    "lanUrl": f"http://{ip}:{PORT}/",
                    "dbPath": str(DB_PATH),
                },
                "topics": topics,
                "plan": plan,
                "status": status,
                "notes": notes,
                "records": records,
                "days": days,
                "sessions": sessions,
                "exams": exams,
            }
        finally:
            conn.close()


def save_photo_data_url(data_url: str, prefix: str = "img") -> dict:
    m = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", data_url.strip(), re.S)
    if not m:
        raise ValueError("无效的图片数据格式")
    fmt = m.group(1).lower()
    ext = ".jpg" if fmt in ("jpeg", "jpg") else (".png" if fmt == "png" else (".webp" if fmt == "webp" else ".jpg"))
    raw = base64.b64decode(m.group(2))
    if len(raw) > 15 * 1024 * 1024:
        raise ValueError("图片超过 15MB 限制")

    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rand = secrets.token_hex(3)
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]", "", prefix) or "img"
    photo_id = f"{safe_prefix}-{ts}-{rand}"
    out_path = PHOTOS_DIR / f"{photo_id}{ext}"
    out_path.write_bytes(raw)
    sha1 = hashlib.sha1(raw).hexdigest()

    with DB_LOCK:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO photos(photo_id, file, bytes, sha1) VALUES(?,?,?,?)",
                (photo_id, str(out_path), len(raw), sha1),
            )
            conn.commit()
        finally:
            conn.close()

    return {"photoId": photo_id, "photoUrl": f"/api/photos/{photo_id}", "bytes": len(raw)}


def build_exam_context(days_back: int = 7, count: int = 12, scope: str = "recent") -> dict:
    days_back = max(1, min(60, int(days_back or 7)))
    count = max(5, min(25, int(count or 12)))
    today_dt = datetime.now()
    date_to = today_dt.strftime("%Y-%m-%d")
    date_from = (today_dt - timedelta(days=days_back - 1)).strftime("%Y-%m-%d")
    cutoff_ms = int((today_dt - timedelta(days=days_back)).timestamp() * 1000)

    with DB_LOCK:
        conn = get_conn()
        try:
            topic_map = {
                r["id"]: {"id": r["id"], "subject": r["subject"], "chapter": r["chapter"], "title": r["title"]}
                for r in conn.execute("SELECT id, subject, chapter, title FROM topics")
            }
            cur_week_row = conn.execute(
                "SELECT week, start, theme, h FROM plan WHERE start <= ? ORDER BY week DESC LIMIT 1", (date_to,)
            ).fetchone()
            cur_week = cur_week_row["week"] if cur_week_row else 1
            week_theme = cur_week_row["theme"] if cur_week_row else ""

            day_rows = conn.execute(
                "SELECT date, quote, note FROM days WHERE date >= ? AND date <= ? ORDER BY date ASC",
                (date_from, date_to),
            ).fetchall()
            rec_rows = conn.execute(
                "SELECT point_id, state, note, created_at FROM records WHERE created_at >= ? ORDER BY created_at ASC",
                (cutoff_ms,),
            ).fetchall()
            weak_rows = conn.execute(
                "SELECT point_id, state, round, error_tags, updated_at FROM status WHERE state IN ('weak', 'learning') ORDER BY updated_at DESC"
            ).fetchall()
            notes_map = {r["point_id"]: r["text"] for r in conn.execute("SELECT point_id, text FROM notes") if (r["text"] or "").strip()}
            ts_row = conn.execute("SELECT v FROM meta WHERE k='target_score'").fetchone()
            target_score = (ts_row["v"] if ts_row else "380") or "380"
        finally:
            conn.close()

    lines = [
        f"考生目标：计算机考研 11408（数学一、408、英语一、政治），目标总分 {target_score}。",
        f"当前第 {cur_week} 周（{date_from} 至 {date_to}），本周计划主题：{week_theme}。",
        "",
        "【近阶段每日总结】",
    ]
    if day_rows:
        for d in day_rows:
            lines.append(f"- {d['date']}：{d['quote']} | {d['note']}")
    else:
        lines.append("- （暂无每日总结）")

    lines.append("\n【近阶段打卡记录】")
    if rec_rows:
        for r in rec_rows:
            tp = topic_map.get(r["point_id"], {"subject": "", "title": r["point_id"]})
            lines.append(f"- [{tp['subject']}] {tp['title']} (id={r['point_id']}, 状态={r['state']})：{r['note']}")
    else:
        lines.append("- （暂无打卡记录）")

    lines.append("\n【当前薄弱与在学考点（附笔记）】")
    shown = 0
    for s in weak_rows:
        if scope == "weak" and s["state"] != "weak":
            continue
        tp = topic_map.get(s["point_id"])
        if not tp:
            continue
        tags = parse_json_safe(s["error_tags"], [])
        nt = notes_map.get(s["point_id"], "")
        lines.append(
            f"- [{tp['subject']}] {tp['title']} (id={tp['id']}, 状态={s['state']}, 第{s['round']}刷"
            + (f", 错因={'、'.join(tags)}" if tags else "")
            + ")"
            + (f" 笔记：{nt[:180]}" if nt else "")
        )
        shown += 1
        if shown >= 20:
            break
    if shown == 0:
        lines.append("- （暂无标记薄弱/在学考点，请结合本周计划主题出摸底题）")

    study_summary = "\n".join(lines)
    choice_n = max(3, int(round(count * 0.75)))
    subj_n = max(1, count - choice_n)

    prompt = (
        f"你是 2027 考研（数学一、408、英语一、政治）资深命题教研员兼名师。请严格根据以下考生最近学习的真实内容，"
        f"出一份高质量的「第 {cur_week} 周专属周测卷」（总分 100 分，共 {count} 题：约 {choice_n} 道单选题 + {subj_n} 道主观实战题）。\n\n"
        f"命题与保姆级解析要求：\n"
        f"1. 紧扣考生实际学过的内容（例如打卡中出现的具体英语易混词、语法规则、数学公式/计算、408 核心概念），绝不空泛出题；"
        f"若某科本周未打卡但本周计划里有安排，可配 1–2 道基础摸底热身题。\n"
        f"2. 英语题要有真题质感（形近词/同根词微语境辨析、长难句找谓语/改错/精译）；数学和 408 要考易错陷阱、计算与手写思路。\n"
        f"3. 【解析必须极其详细、能直接拿来当讲义复盘】每道题的 analysis 字段必须使用 \\n 分段，按固定小标题展开（单题不少于 120 字）：\n"
        f"   - 单选题必须包含：\n"
        f"     【考点与思路】核心考点、题干句意翻译（英语题必填）或公式/定理推导步骤，明确为什么选正确答案；\n"
        f"     【逐项排错】必须把 A、B、C、D 四个选项逐一拆解（写清词性+词义+搭配，或每个错误选项错在哪一步）；\n"
        f"     【避坑与记忆】形近词拼写对比/词根助记、高频真题搭配或最容易踩的坑。\n"
        f"   - 主观题必须包含：\n"
        f"     【逐问精讲】分小题写清病因定位、完整推导/修改过程与标准译文；\n"
        f"     【评分细则】明确每小问几分、踩分点与常见扣分项；\n"
        f"     【延伸巩固】举出 1–2 个同类高频考研易错例句/公式或记忆口诀。\n"
        f"4. 严格只输出一个合法 JSON 对象（不要任何前后解释文字），格式如下：\n"
        f'{{"title":"第 {cur_week} 周专属周测卷（简短副标题）","durationMin":35,"summary":"一句话概括本卷考察范围",'
        f'"questions":['
        f'{{"id":"q1","type":"choice","subject":"英语一|数学一|408|政治","pointId":"对应考点id或空串","pointTitle":"考点名称","points":6,'
        f'"stem":"完整题干","options":["A. 选项1","B. 选项2","C. 选项3","D. 选项4"],"answer":"B",'
        f'"analysis":"【考点与思路】...\\n【逐项排错】\\n- A. ...\\n- B. ...\\n- C. ...\\n- D. ...\\n【避坑与记忆】..."}},'
        f'{{"id":"q{count}","type":"subjective","subject":"英语一|数学一|408|政治","pointId":"对应考点id或空串","pointTitle":"考点名称","points":20,'
        f'"stem":"完整主观题干（改错/翻译/计算/简答）","answer":"分条标准参考答案",'
        f'"analysis":"【逐问精讲】\\n...\\n【评分细则】...\\n【延伸巩固】..."}}'
        f"]}}\n\n"
        f"以下是考生学习数据：\n{study_summary}"
    )

    return {
        "week": cur_week,
        "weekTheme": week_theme,
        "dateFrom": date_from,
        "dateTo": date_to,
        "counts": {"days": len(day_rows), "records": len(rec_rows), "activeTopics": shown},
        "studySummary": study_summary,
        "prompt": prompt,
    }


def normalize_exam_paper(raw_paper: dict) -> dict:
    if not isinstance(raw_paper, dict):
        raise ValueError("试卷 JSON 必须是对象")
    qs = raw_paper.get("questions")
    if not isinstance(qs, list) or not qs:
        raise ValueError("试卷 JSON 缺少 questions 题目列表")
    norm_qs = []
    total = 0.0
    for idx, q in enumerate(qs, 1):
        if not isinstance(q, dict):
            continue
        qtype = "choice" if str(q.get("type", "choice")).lower() in ("choice", "single", "mcq") else "subjective"
        pts = float(q.get("points") or (6 if qtype == "choice" else 15))
        total += pts
        opts = q.get("options") or []
        if qtype == "choice" and not isinstance(opts, list):
            opts = []
        norm_qs.append(
            {
                "id": str(q.get("id") or f"q{idx}"),
                "type": qtype,
                "subject": str(q.get("subject") or "综合"),
                "pointId": str(q.get("pointId") or ""),
                "pointTitle": str(q.get("pointTitle") or ""),
                "points": pts,
                "stem": str(q.get("stem") or "").strip(),
                "options": [str(o) for o in opts],
                "answer": str(q.get("answer") or "").strip(),
                "analysis": str(q.get("analysis") or "").strip(),
            }
        )
    if not norm_qs:
        raise ValueError("题目列表为空")
    return {
        "title": str(raw_paper.get("title") or "考研周测卷").strip(),
        "durationMin": int(raw_paper.get("durationMin") or 35),
        "summary": str(raw_paper.get("summary") or "").strip(),
        "totalScore": round(total, 1),
        "questions": norm_qs,
    }


def extract_json_object(text: str) -> dict:
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    else:
        a, b = s.find("{"), s.rfind("}")
        if a >= 0 and b > a:
            s = s[a : b + 1]
    return json.loads(s)


def call_llm_for_exam(base_url: str, api_key: str, model: str, prompt: str) -> dict:
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.4,
        "messages": [
            {"role": "system", "content": "你是严谨的 2027 考研命题老师，严格只输出合法 JSON 对象，不输出多余说明。"},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_txt = e.read().decode("utf-8", errors="ignore")[:240]
        raise ValueError(f"AI 接口返回 {e.code}：{err_txt}")
    except Exception as e:
        raise ValueError(f"连接 AI 接口失败：{e}")
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("AI 未返回内容")
    content = choices[0].get("message", {}).get("content", "")
    return extract_json_object(content)


class KaoyanHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(APP_DIR), **kwargs)

    def guess_type(self, path):
        p = Path(path)
        if p.suffix.lower() in MIME_MAP:
            return MIME_MAP[p.suffix.lower()]
        return super().guess_type(path)

    def end_headers(self):
        if not self.path.startswith("/api/photos/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > 25 * 1024 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _is_authed(self) -> bool:
        if not AUTH_PASS:
            return True
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return False
        c = http.cookies.SimpleCookie()
        try:
            c.load(raw_cookie)
        except Exception:
            return False
        morsel = c.get("ky_auth")
        return bool(morsel and AUTH_TOKEN and hmac.compare_digest(morsel.value, AUTH_TOKEN))

    def _require_auth(self, path: str, is_get: bool = False) -> bool:
        if not AUTH_PASS or path in PUBLIC_PATHS or self._is_authed():
            return True
        if is_get and not path.startswith("/api/"):
            self.send_response(302)
            self.send_header("Location", "/login")
            self.end_headers()
            return False
        self._send_json({"error": "请先登录"}, 401)
        return False

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/login":
            if self._is_authed():
                self.send_response(302)
                self.send_header("Location", "/")
                self.end_headers()
                return
            body = LOGIN_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if not self._require_auth(path, is_get=True):
            return

        if path == "/api/bootstrap":
            self._send_json(build_bootstrap(self.headers.get("Host", "")))
            return

        if path == "/api/exams/context":
            qs = urllib.parse.parse_qs(parsed.query)
            days_back = int((qs.get("days") or ["7"])[0])
            count = int((qs.get("count") or ["12"])[0])
            scope = (qs.get("scope") or ["recent"])[0]
            self._send_json(build_exam_context(days_back, count, scope))
            return

        if path == "/api/export":
            data = build_bootstrap()
            export_obj = {
                "schemaVersion": 5,
                "exportedAt": datetime.now().isoformat(timespec="seconds"),
                "meta": data["meta"],
                "status": data["status"],
                "notes": data["notes"],
                "records": data["records"],
                "days": data["days"],
                "sessions": data["sessions"],
                "exams": data["exams"],
                "planProgress": {str(w["week"]): {"done": w["done"], "note": w["note"]} for w in data["plan"] if w["done"] or w["note"]},
            }
            body = json.dumps(export_obj, ensure_ascii=False, indent=2).encode("utf-8")
            fname = f"kaoyan-backup-{datetime.now().strftime('%Y-%m-%d')}.json"
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/api/photos/"):
            photo_id = urllib.parse.unquote(path[len("/api/photos/"):])
            self._serve_photo(photo_id)
            return

        if path == "/" or path == "":
            self.path = "/index.html"
        return super().do_GET()

    def _serve_photo(self, photo_id: str):
        with DB_LOCK:
            conn = get_conn()
            try:
                row = conn.execute("SELECT file FROM photos WHERE photo_id=?", (photo_id,)).fetchone()
            finally:
                conn.close()
        if not row or not row["file"]:
            self.send_error(404, "Photo not found")
            return
        fp = locate_photo_file(row["file"])
        if not fp:
            self.send_error(404, "Photo file missing")
            return
        raw = fp.read_bytes()
        ctype = MIME_MAP.get(fp.suffix.lower()) or mimetypes.guess_type(str(fp))[0] or "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json()

            if path == "/api/login":
                if not AUTH_PASS or hmac.compare_digest(str(body.get("password") or ""), AUTH_PASS):
                    resp = json.dumps({"ok": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    if AUTH_PASS:
                        self.send_header("Set-Cookie", f"ky_auth={AUTH_TOKEN}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                    return
                self._send_json({"error": "密码不对，请重试"}, 401)
                return

            if not self._require_auth(path):
                return

            if path == "/api/photos":
                res = save_photo_data_url(body.get("dataUrl", ""), body.get("prefix", "img"))
                self._send_json(res)
                return

            if path.startswith("/api/topic/"):
                point_id = urllib.parse.unquote(path[len("/api/topic/"):])
                self._handle_update_topic(point_id, body)
                return

            if path == "/api/records":
                self._handle_create_record(body)
                return

            if path == "/api/sessions":
                self._handle_create_session(body)
                return

            if path == "/api/exams/generate":
                self._handle_generate_exam(body)
                return

            if path == "/api/exams":
                self._handle_create_exam(body)
                return

            if path.startswith("/api/exams/") and path.endswith("/submit"):
                eid = urllib.parse.unquote(path[len("/api/exams/") : -len("/submit")])
                self._handle_submit_exam(eid, body)
                return

            if path.startswith("/api/exams/") and path.endswith("/reset"):
                eid = urllib.parse.unquote(path[len("/api/exams/") : -len("/reset")])
                self._handle_reset_exam(eid)
                return

            if path.startswith("/api/days/"):
                date_str = urllib.parse.unquote(path[len("/api/days/"):])
                self._handle_upsert_day(date_str, body)
                return

            if path.startswith("/api/plan/"):
                week = int(urllib.parse.unquote(path[len("/api/plan/"):]))
                self._handle_update_plan(week, body)
                return

            if path == "/api/meta":
                self._handle_update_meta(body)
                return

            if path == "/api/import":
                self._handle_import(body)
                return

            self._send_json({"error": "Not found"}, 404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, 400)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self._require_auth(path):
            return
        try:
            if path.startswith("/api/records/"):
                rec_id = urllib.parse.unquote(path[len("/api/records/"):])
                with DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute("DELETE FROM records WHERE id=?", (rec_id,))
                        conn.execute("INSERT INTO log(t,action,detail) VALUES(?,?,?)", (now_ms(), "delete_record", rec_id))
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json({"ok": True})
                return

            if path.startswith("/api/days/"):
                date_str = urllib.parse.unquote(path[len("/api/days/"):])
                with DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute("DELETE FROM days WHERE date=?", (date_str,))
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json({"ok": True})
                return

            if path.startswith("/api/sessions/"):
                sid = urllib.parse.unquote(path[len("/api/sessions/"):])
                with DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute("DELETE FROM study_sessions WHERE id=?", (sid,))
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json({"ok": True})
                return

            if path.startswith("/api/exams/"):
                eid = urllib.parse.unquote(path[len("/api/exams/"):])
                with DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute("DELETE FROM exams WHERE id=?", (eid,))
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json({"ok": True})
                return

            self._send_json({"error": "Not found"}, 404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, 400)

    def _handle_update_topic(self, point_id: str, body: dict):
        ts = now_ms()
        with DB_LOCK:
            conn = get_conn()
            try:
                cur_row = conn.execute(
                    "SELECT state, count, round, error_tags FROM status WHERE point_id=?", (point_id,)
                ).fetchone()
                prev_state = cur_row["state"] if cur_row else "todo"
                prev_count = cur_row["count"] if cur_row else 0
                prev_round = cur_row["round"] if cur_row else 1
                prev_tags = parse_json_safe(cur_row["error_tags"], []) if cur_row else []

                if any(k in body for k in ("state", "round", "errorTags")):
                    new_state = body.get("state", prev_state)
                    if new_state not in ("todo", "learning", "weak", "mastered"):
                        raise ValueError("非法状态值")
                    new_round = int(body.get("round", prev_round) or 1)
                    new_tags = body.get("errorTags", prev_tags)
                    if not isinstance(new_tags, list):
                        new_tags = prev_tags
                    new_count = prev_count + (1 if new_state != prev_state else 0)
                    conn.execute(
                        "INSERT OR REPLACE INTO status(point_id,state,count,round,error_tags,updated_at) VALUES(?,?,?,?,?,?)",
                        (point_id, new_state, new_count, new_round, json.dumps(new_tags, ensure_ascii=False), ts),
                    )
                    sync_month_snapshot(conn)
                    status_out = {
                        "state": new_state,
                        "count": new_count,
                        "round": new_round,
                        "errorTags": new_tags,
                        "updatedAt": ts,
                    }
                else:
                    status_out = {
                        "state": prev_state,
                        "count": prev_count,
                        "round": prev_round,
                        "errorTags": prev_tags,
                        "updatedAt": cur_row["updated_at"] if cur_row and "updated_at" in cur_row.keys() else 0,
                    }

                note_out = None
                if "note" in body:
                    text = str(body.get("note") or "")
                    conn.execute(
                        "INSERT OR REPLACE INTO notes(point_id,text,updated_at) VALUES(?,?,?)",
                        (point_id, text, ts),
                    )
                    note_out = {"text": text, "updatedAt": ts}

                conn.commit()
            finally:
                conn.close()
        self._send_json({"ok": True, "status": status_out, "note": note_out})

    def _handle_create_record(self, body: dict):
        point_id = str(body.get("pointId") or "").strip()
        if not point_id:
            raise ValueError("请选择考点")
        state = body.get("state", "learning")
        if state not in ("todo", "learning", "weak", "mastered"):
            state = "learning"
        note = str(body.get("note") or "").strip()
        photo_id = body.get("photoId") or None
        error_tags = body.get("errorTags")
        ts = now_ms()
        rec_id = f"rec-{datetime.now().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}"

        with DB_LOCK:
            conn = get_conn()
            try:
                cur_row = conn.execute(
                    "SELECT state, count, round, error_tags FROM status WHERE point_id=?", (point_id,)
                ).fetchone()
                prev_count = cur_row["count"] if cur_row else 0
                round_num = int(body.get("round") or (cur_row["round"] if cur_row else 1) or 1)
                if not isinstance(error_tags, list):
                    error_tags = parse_json_safe(cur_row["error_tags"], []) if cur_row else []
                tags_json = json.dumps(error_tags, ensure_ascii=False)

                conn.execute(
                    "INSERT INTO records(id,point_id,state,round,error_tags,note,photo_id,masks,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (rec_id, point_id, state, round_num, tags_json, note, photo_id, "[]", ts),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO status(point_id,state,count,round,error_tags,updated_at) VALUES(?,?,?,?,?,?)",
                    (point_id, state, prev_count + 1, round_num, tags_json, ts),
                )
                sync_month_snapshot(conn)
                conn.execute(
                    "INSERT INTO log(t,action,detail) VALUES(?,?,?)",
                    (ts, "add_record", f"{point_id} -> {state}"),
                )
                photo_url = None
                if photo_id:
                    prow = conn.execute("SELECT file FROM photos WHERE photo_id=?", (photo_id,)).fetchone()
                    if prow and locate_photo_file(prow["file"]):
                        photo_url = f"/api/photos/{urllib.parse.quote(photo_id)}"
                conn.commit()
            finally:
                conn.close()

        self._send_json(
            {
                "ok": True,
                "record": {
                    "id": rec_id,
                    "pointId": point_id,
                    "state": state,
                    "round": round_num,
                    "errorTags": error_tags,
                    "note": note,
                    "photoId": photo_id,
                    "photoUrl": photo_url,
                    "createdAt": ts,
                },
                "status": {
                    "state": state,
                    "count": prev_count + 1,
                    "round": round_num,
                    "errorTags": error_tags,
                    "updatedAt": ts,
                },
            }
        )

    def _handle_create_session(self, body: dict):
        subject = str(body.get("subject") or "").strip()
        if not subject:
            raise ValueError("请选择科目")
        minutes = int(body.get("minutes") or 0)
        if minutes < 1 or minutes > 720:
            raise ValueError("学习时长需在 1–720 分钟之间")
        date_str = str(body.get("date") or datetime.now().strftime("%Y-%m-%d")).strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
            raise ValueError("日期格式需为 YYYY-MM-DD")
        source = str(body.get("source") or "timer").strip()[:20]
        note = str(body.get("note") or "").strip()
        ts = now_ms()
        sid = f"ses-{datetime.now().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}"
        with DB_LOCK:
            conn = get_conn()
            try:
                conn.execute(
                    "INSERT INTO study_sessions(id,date,subject,minutes,source,note,created_at) VALUES(?,?,?,?,?,?,?)",
                    (sid, date_str, subject, minutes, source, note, ts),
                )
                conn.execute(
                    "INSERT INTO log(t,action,detail) VALUES(?,?,?)",
                    (ts, "add_session", f"{date_str} {subject} {minutes}m"),
                )
                conn.commit()
            finally:
                conn.close()
        self._send_json(
            {
                "ok": True,
                "session": {
                    "id": sid,
                    "date": date_str,
                    "subject": subject,
                    "minutes": minutes,
                    "source": source,
                    "note": note,
                    "createdAt": ts,
                },
            }
        )

    def _handle_upsert_day(self, date_str: str, body: dict):
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
            raise ValueError("日期格式需为 YYYY-MM-DD")
        ts = now_ms()
        with DB_LOCK:
            conn = get_conn()
            try:
                ex = conn.execute(
                    "SELECT quote, note, photo_id, reply, reply_at FROM days WHERE date=?", (date_str,)
                ).fetchone()
                quote = str(body.get("quote") if "quote" in body else (ex["quote"] if ex else "")).strip() or "坚持打卡！"
                note = str(body.get("note") if "note" in body else (ex["note"] if ex else "")).strip()
                if body.get("clearPhoto"):
                    photo_id = None
                elif "photoId" in body:
                    photo_id = body.get("photoId") or None
                else:
                    photo_id = ex["photo_id"] if ex else None
                reply = body.get("reply") if "reply" in body else (ex["reply"] if ex else "")
                reply_at = ts if "reply" in body else (ex["reply_at"] if ex else 0)

                conn.execute(
                    "INSERT OR REPLACE INTO days(date,quote,note,photo_id,reply,reply_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (date_str, quote, note, photo_id, reply, reply_at, ts),
                )
                photo_url = None
                if photo_id:
                    prow = conn.execute("SELECT file FROM photos WHERE photo_id=?", (photo_id,)).fetchone()
                    if prow and locate_photo_file(prow["file"]):
                        photo_url = f"/api/photos/{urllib.parse.quote(photo_id)}"
                conn.commit()
            finally:
                conn.close()
        self._send_json(
            {
                "ok": True,
                "day": {
                    "date": date_str,
                    "quote": quote,
                    "note": note,
                    "photoId": photo_id,
                    "photoUrl": photo_url,
                    "reply": reply or "",
                    "replyAt": reply_at or 0,
                    "updatedAt": ts,
                },
            }
        )

    def _handle_update_plan(self, week: int, body: dict):
        ts = now_ms()
        with DB_LOCK:
            conn = get_conn()
            try:
                ex = conn.execute("SELECT done, note FROM plan_progress WHERE week=?", (week,)).fetchone()
                done = int(bool(body["done"])) if "done" in body else (ex["done"] if ex else 0)
                note = str(body["note"]) if "note" in body else (ex["note"] if ex else "")
                conn.execute(
                    "INSERT OR REPLACE INTO plan_progress(week,done,note,updated_at) VALUES(?,?,?,?)",
                    (week, done, note, ts),
                )
                conn.commit()
            finally:
                conn.close()
        self._send_json({"ok": True, "week": week, "done": bool(done), "note": note})

    def _save_exam_record(self, paper: dict, week: int, date_from: str, date_to: str, scope_text: str) -> dict:
        norm = normalize_exam_paper(paper)
        ts = now_ms()
        eid = f"exam-w{week}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}"
        with DB_LOCK:
            conn = get_conn()
            try:
                conn.execute(
                    "INSERT INTO exams(id,week,title,date_from,date_to,scope_text,paper_json,answers_json,score,total_score,status,created_at,submitted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        eid,
                        week,
                        norm["title"],
                        date_from,
                        date_to,
                        scope_text or norm["summary"],
                        json.dumps(norm, ensure_ascii=False),
                        "{}",
                        -1,
                        norm["totalScore"],
                        "ready",
                        ts,
                        0,
                    ),
                )
                conn.execute("INSERT INTO log(t,action,detail) VALUES(?,?,?)", (ts, "create_exam", norm["title"]))
                conn.commit()
            finally:
                conn.close()
        return {
            "id": eid,
            "week": week,
            "title": norm["title"],
            "dateFrom": date_from,
            "dateTo": date_to,
            "scopeText": scope_text or norm["summary"],
            "paper": norm,
            "answers": {},
            "score": -1,
            "totalScore": norm["totalScore"],
            "status": "ready",
            "createdAt": ts,
            "submittedAt": 0,
        }

    def _handle_generate_exam(self, body: dict):
        days_back = int(body.get("days") or 7)
        count = int(body.get("count") or 12)
        scope = str(body.get("scope") or "recent")
        with DB_LOCK:
            conn = get_conn()
            try:
                meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM meta")}
            finally:
                conn.close()
        base_url = (body.get("baseUrl") or meta.get("ai_base_url") or "").strip()
        api_key = (body.get("apiKey") or meta.get("ai_api_key") or "").strip()
        model = (body.get("model") or meta.get("ai_model") or "").strip()
        if not (base_url and api_key and model):
            raise ValueError("尚未配置 AI 出题接口（请在弹窗中填写 API Key 或改用免配置提示词导入）")
        ctx = build_exam_context(days_back, count, scope)
        raw_paper = call_llm_for_exam(base_url, api_key, model, ctx["prompt"])
        exam = self._save_exam_record(raw_paper, ctx["week"], ctx["dateFrom"], ctx["dateTo"], raw_paper.get("summary", ""))
        self._send_json({"ok": True, "exam": exam})

    def _handle_create_exam(self, body: dict):
        raw_paper = body.get("paper") if isinstance(body.get("paper"), dict) else body
        ctx = build_exam_context(int(body.get("days") or 7), 12, "recent")
        week = int(body.get("week") or ctx["week"])
        date_from = str(body.get("dateFrom") or ctx["dateFrom"])
        date_to = str(body.get("dateTo") or ctx["dateTo"])
        exam = self._save_exam_record(raw_paper, week, date_from, date_to, str(body.get("scopeText") or ""))
        self._send_json({"ok": True, "exam": exam})

    def _handle_submit_exam(self, eid: str, body: dict):
        ts = now_ms()
        user_ans = body.get("answers") or {}
        subj_scores = body.get("subjScores") or {}
        with DB_LOCK:
            conn = get_conn()
            try:
                row = conn.execute("SELECT paper_json, answers_json FROM exams WHERE id=?", (eid,)).fetchone()
                if not row:
                    raise ValueError("试卷不存在")
                paper = parse_json_safe(row["paper_json"], {"questions": []})
                prev = parse_json_safe(row["answers_json"], {})
                merged_ans = {**(prev.get("user") or {}), **(user_ans if isinstance(user_ans, dict) else {})}
                merged_subj = {**(prev.get("subjScores") or {}), **(subj_scores if isinstance(subj_scores, dict) else {})}

                score = 0.0
                total = 0.0
                for q in paper.get("questions") or []:
                    qid = q["id"]
                    pts = float(q.get("points") or 0)
                    total += pts
                    if q.get("type") == "choice":
                        ua = str(merged_ans.get(qid) or "").strip().upper()[:1]
                        ca = str(q.get("answer") or "").strip().upper()[:1]
                        if ua and ca and ua == ca:
                            score += pts
                    else:
                        if qid in merged_subj and merged_subj[qid] is not None:
                            score += max(0.0, min(pts, float(merged_subj[qid])))

                stored = {"user": merged_ans, "subjScores": merged_subj}
                score = round(score, 1)
                total = round(total, 1)
                conn.execute(
                    "UPDATE exams SET answers_json=?, score=?, total_score=?, status='graded', submitted_at=? WHERE id=?",
                    (json.dumps(stored, ensure_ascii=False), score, total, ts, eid),
                )
                conn.commit()
            finally:
                conn.close()
        self._send_json({"ok": True, "score": score, "totalScore": total, "answers": stored, "status": "graded", "submittedAt": ts})

    def _handle_reset_exam(self, eid: str):
        with DB_LOCK:
            conn = get_conn()
            try:
                conn.execute("UPDATE exams SET answers_json='{}', score=-1, status='ready', submitted_at=0 WHERE id=?", (eid,))
                conn.commit()
            finally:
                conn.close()
        self._send_json({"ok": True})

    def _handle_update_meta(self, body: dict):
        allowed = {"exam_date", "stage", "target_score", "ai_base_url", "ai_api_key", "ai_model"}
        with DB_LOCK:
            conn = get_conn()
            try:
                for k, v in body.items():
                    if k in allowed:
                        if k == "ai_api_key" and str(v) == "":
                            continue
                        conn.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, str(v).strip()))
                conn.commit()
            finally:
                conn.close()
        self._send_json({"ok": True})

    def _handle_import(self, body: dict):
        src = body.get("state") if isinstance(body.get("state"), dict) else body
        stats = {"status": 0, "notes": 0, "records": 0, "days": 0, "sessions": 0, "exams": 0}
        with DB_LOCK:
            conn = get_conn()
            try:
                for k, v in (src.get("status") or {}).items():
                    if not isinstance(v, dict):
                        continue
                    ex = conn.execute("SELECT updated_at FROM status WHERE point_id=?", (k,)).fetchone()
                    upd = int(v.get("updatedAt") or 0)
                    if not ex or upd > (ex["updated_at"] or 0):
                        conn.execute(
                            "INSERT OR REPLACE INTO status(point_id,state,count,round,error_tags,updated_at) VALUES(?,?,?,?,?,?)",
                            (
                                k,
                                v.get("state", "todo"),
                                int(v.get("count") or 0),
                                int(v.get("round") or 1),
                                json.dumps(v.get("errorTags") or [], ensure_ascii=False),
                                upd,
                            ),
                        )
                        stats["status"] += 1

                for k, v in (src.get("notes") or {}).items():
                    if isinstance(v, str):
                        text, upd = v, now_ms()
                    elif isinstance(v, dict):
                        text, upd = str(v.get("text") or ""), int(v.get("updatedAt") or now_ms())
                    else:
                        continue
                    ex = conn.execute("SELECT updated_at FROM notes WHERE point_id=?", (k,)).fetchone()
                    if not ex or upd > (ex["updated_at"] or 0):
                        conn.execute(
                            "INSERT OR REPLACE INTO notes(point_id,text,updated_at) VALUES(?,?,?)",
                            (k, text, upd),
                        )
                        stats["notes"] += 1

                for r in src.get("records") or []:
                    if not isinstance(r, dict) or not r.get("id"):
                        continue
                    ex = conn.execute("SELECT 1 FROM records WHERE id=?", (r["id"],)).fetchone()
                    if not ex:
                        conn.execute(
                            "INSERT INTO records(id,point_id,state,round,error_tags,note,photo_id,masks,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                            (
                                r["id"],
                                r.get("pointId") or r.get("point_id") or "",
                                r.get("state", "learning"),
                                int(r.get("round") or 1),
                                json.dumps(r.get("errorTags") or [], ensure_ascii=False),
                                r.get("note") or "",
                                r.get("photoId") or r.get("photo_id"),
                                "[]",
                                int(r.get("createdAt") or r.get("created_at") or now_ms()),
                            ),
                        )
                        stats["records"] += 1

                days_src = src.get("days") or {}
                if isinstance(days_src, dict):
                    for date_k, d in days_src.items():
                        if not isinstance(d, dict):
                            continue
                        ex = conn.execute("SELECT updated_at FROM days WHERE date=?", (date_k,)).fetchone()
                        upd = int(d.get("updatedAt") or 0)
                        if not ex or upd > (ex["updated_at"] or 0):
                            conn.execute(
                                "INSERT OR REPLACE INTO days(date,quote,note,photo_id,reply,reply_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                                (
                                    date_k,
                                    d.get("quote") or "",
                                    d.get("note") or "",
                                    d.get("photoId"),
                                    d.get("reply") or "",
                                    int(d.get("replyAt") or 0),
                                    upd,
                                ),
                            )
                            stats["days"] += 1

                for s in src.get("sessions") or []:
                    if not isinstance(s, dict) or not s.get("id"):
                        continue
                    ex = conn.execute("SELECT 1 FROM study_sessions WHERE id=?", (s["id"],)).fetchone()
                    if not ex:
                        conn.execute(
                            "INSERT INTO study_sessions(id,date,subject,minutes,source,note,created_at) VALUES(?,?,?,?,?,?,?)",
                            (
                                s["id"],
                                s.get("date") or datetime.now().strftime("%Y-%m-%d"),
                                s.get("subject") or "数学一",
                                int(s.get("minutes") or 0),
                                s.get("source") or "import",
                                s.get("note") or "",
                                int(s.get("createdAt") or now_ms()),
                            ),
                        )
                        stats["sessions"] += 1

                for exm in src.get("exams") or []:
                    if not isinstance(exm, dict) or not exm.get("id"):
                        continue
                    ex = conn.execute("SELECT 1 FROM exams WHERE id=?", (exm["id"],)).fetchone()
                    if not ex:
                        conn.execute(
                            "INSERT INTO exams(id,week,title,date_from,date_to,scope_text,paper_json,answers_json,score,total_score,status,created_at,submitted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                exm["id"],
                                int(exm.get("week") or 1),
                                exm.get("title") or "周测卷",
                                exm.get("dateFrom") or "",
                                exm.get("dateTo") or "",
                                exm.get("scopeText") or "",
                                json.dumps(exm.get("paper") or {}, ensure_ascii=False),
                                json.dumps(exm.get("answers") or {}, ensure_ascii=False),
                                float(exm.get("score") if exm.get("score") is not None else -1),
                                float(exm.get("totalScore") or 100),
                                exm.get("status") or "ready",
                                int(exm.get("createdAt") or now_ms()),
                                int(exm.get("submittedAt") or 0),
                            ),
                        )
                        stats["exams"] += 1

                sync_month_snapshot(conn)
                conn.commit()
            finally:
                conn.close()
        self._send_json({"ok": True, "merged": stats})


def main():
    init_db()
    ip = lan_ip()
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    with http.server.ThreadingHTTPServer(("0.0.0.0", PORT), KaoyanHandler) as httpd:
        print("=" * 56, flush=True)
        print("  2027 考研工作台（SQLite 直连版）已启动", flush=True)
        print(f"  电脑访问：  http://127.0.0.1:{PORT}/", flush=True)
        print(f"  手机访问：  http://{ip}:{PORT}/", flush=True)
        print(f"  数据库：    {DB_PATH}", flush=True)
        print(f"  访问保护：  {'已开启密码锁' if AUTH_PASS else '本地免密模式'}", flush=True)
        print("  手机与电脑连同一 Wi-Fi 即可实时同步，关闭此窗口停止", flush=True)
        print("=" * 56, flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n服务已停止", flush=True)


if __name__ == "__main__":
    main()
