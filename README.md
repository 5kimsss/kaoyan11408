# 2027 计算机考研工作台（11408 · Kaoyan Workbench）

一款面向计算机考研 **11408（数学一 / 408 / 英语一 / 政治）** 的轻量级、零依赖、全栈自托管个人备考工作台。支持电脑本地秒启、局域网手机直连，以及 1 条命令部署到 Linux 云服务器实现 **PC + 手机（PWA）24 小时实时同步**。

> **零第三方依赖**：后端仅使用 Python 标准库（`http.server` + `sqlite3` WAL 模式），前端单页响应式设计（原生 HTML/CSS/JS），无需 `pip install`、无需 Node.js、无需 Docker，开箱即用。

---

## 核心功能

### 1. 今日作战中心（Today）
- **初试倒计时 & 目标分看板**：自定义考试日期与目标总分，动态呈现总进度与连续打卡天数。
- **防休眠专注计时器（Pomodoro）**：基于真实系统时钟 `Date.now()` 与 `localStorage` 断点恢复，切全屏看网课、切后台或手机锁屏均精准计时不丢秒；完成后自动写入科目学时并计入周目标进度。
- **可点击 14 天热力图 & 历史月历**：点击任意一天查看当日学习记录与总结，支持补录历史记录。
- **艾宾浩斯遗忘提醒**：自动扫描超期未复习的 `在学` / `薄弱` 考点并一键直达复盘。
- **图文打卡 & 剪贴板粘贴**：支持 `Ctrl+V` 直接粘贴截图，点击缩略图全屏放大预览。

### 2. 11408 完整考点清单（293 个高频考点）
- 预置覆盖 **数学一（102）+ 408（153）+ 英语一（25）+ 政治（13）** 共 **293 个结构化考点**（首次运行由 `data/datamap.json` 自动建库初始化）。
- 4 档状态管理（`未学 / 在学 / 薄弱 / 掌握`）、刷题轮次计数、错因标签（概念模糊/思路卡壳/计算失误/审题遗漏/耗时过长）、独立 Markdown/多行考点笔记。
- 支持 `/` 或 `Ctrl+K` 全局快捷键秒搜考点，以及一键生成 **A4 薄弱/错题复盘单**（支持打印或另存 PDF）。

### 3. 每周专属测验（Weekly Exam）
- **双模式出卷**：
  - **AI 一键出卷**：兼容任意 OpenAI 格式接口（如 DeepSeek、通义千问、ModelScope 等），自动汇总近 7/14/30 天的真实学习记录、笔记与薄弱点定向命题，强制输出三段式详细解析（`【考点与思路】`、`【逐项排错】`、`【避坑与记忆】`）。
  - **免 Key 提示词导入**：一键复制打包好近期学习数据的命题 Prompt 发给任意网页版 AI，将返回 JSON 粘贴导入即可生成交互试卷。
- **在线作答 & 自动判分**：客观题自动判分并高亮错因对比，主观题支持分档/自填分数自评、一键将错题对应考点标为 `薄弱`，以及打印 **A4 空白测试卷 / 含解析教师卷**。

### 4. 53 周进度规划与多端同步
- 内置 53 周 380 分冲刺节奏规划时间轴（实时对照各科本周已学时长 vs 计划时长）。
- 支持 **JSON 一键导出备份与无损合并导入**（按时间戳与 ID 增量合并，不丢数据）。
- 支持 **浅色 / 深色模式** + **3 套主题强调色（宝石蓝 / 森林绿 / 暮光紫）**。
- 支持 **HMAC-SHA256 签名 Cookie 登录保护**（通过环境变量 `KAOYAN_PASS` 一键开启）与 **PWA 手机桌面图标**。

---

## 快速开始（本地运行，30 秒启动）

### 前置条件
- Python 3.8+（无任何第三方依赖包）

### 启动方式
```bash
git clone https://github.com/5kimsss/kaoyan11408.git
cd kaoyan11408
python server.py
```
- **Windows 用户**：也可以直接双击根目录下的 `启动考研工作台.bat`。
- 首次启动会自动根据 `data/datamap.json` 初始化空白 SQLite 数据库 `data/kaoyan.db`。
- 浏览器打开 `http://127.0.0.1:8765/` 即可使用；手机连接同一 Wi-Fi 打开终端显示的局域网地址即可同步访问。

---

## 部署到 Linux 云服务器（手机 + 电脑 24 小时同步）

支持任意 Ubuntu / Debian / CentOS 轻量应用服务器或 ECS（最低 1C1G 即可流畅运行，常驻内存约 25 MB）：

1. 在云服务器安全组 / 防火墙中放行 **TCP `8765`** 端口。
2. 在本机执行 `python pack_cloud.py` 生成完整部署包 `kaoyan-cloud.zip`，上传至服务器 `/root/` 目录。
3. 在服务器终端执行：
   ```bash
   python3 -m zipfile -e /root/kaoyan-cloud.zip /opt
   cd /opt/kaoyan && bash deploy_linux.sh
   ```
   按提示设置网页访问密码，脚本将自动配置 `systemd` 后台常驻与开机自启。
4. 手机浏览器访问 `http://<你的服务器IP>:8765/`，登录一次（30 天免登录）后点浏览器菜单 **「添加到桌面」** 即可全屏当原生 App 使用。

### 后续无损升级云端代码（不覆盖云端数据）
```bash
# 本地打包纯代码更新包（严格排除 data/kaoyan.db 与 app/photos/）
python pack_update.py

# 上传 kaoyan-update.zip 到服务器 /root 后执行：
python3 -m zipfile -e /root/kaoyan-update.zip /opt && systemctl restart kaoyan
```

### 本地 → 云端增量同步（可选）
如果你习惯先在本地记录笔记/照片，再同步到云服务器，可直接运行 `python sync_to_cloud.py`（或 Windows 双击 `同步到云端.bat`），脚本仅增量上传新增照片与更新记录，不会覆盖手机端已写入的云端数据。

---

## 环境变量配置

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `KAOYAN_PORT` | `8765` | HTTP 监听端口 |
| `KAOYAN_PASS` | *(空，免密)* | 设置后自动开启密码登录页与 30 天 `HttpOnly` 签名 Cookie |
| `KAOYAN_DB` | `data/kaoyan.db` | 自定义 SQLite 数据库路径 |
| `KAOYAN_PHOTOS` | `app/photos` | 自定义图片存储目录 |

---

## 目录结构

```text
kaoyan11408/
├── server.py           # 零依赖 Python 后端（HTTP API + SQLite WAL + 认证 + AI 命题）
├── app/
│   ├── index.html      # 单页响应式前端（4 大视图 + 计时器 + 周测考场 + A4 打印）
│   ├── manifest.json   # 手机 PWA 清单
│   ├── kaoyan.ico      # Windows 快捷方式图标
│   ├── icon-192.png    # PWA 桌面图标 (192x192)
│   ├── icon-512.png    # PWA 桌面图标 (512x512)
│   └── photos/         # 运行时上传的图片目录（已加入 .gitignore）
├── data/
│   └── datamap.json    # 293 个 11408 考点与 53 周计划种子数据（纯配置，不含个人数据）
├── deploy_linux.sh     # Linux systemd 一键常驻部署脚本
├── pack_cloud.py       # 首次全量云端部署打包脚本
├── pack_update.py      # 后续纯代码无损升级打包脚本
├── sync_to_cloud.py    # 本地 → 云端增量同步工具
├── 启动考研工作台.bat   # Windows 本地一键启动器
├── 同步到云端.bat       # Windows 一键增量同步脚本
├── .gitignore          # 严格忽略个人数据库、照片、密码配置与压缩包
└── LICENSE             # MIT License
```

---

## 隐私与安全说明
- 本仓库 `.gitignore` 已默认排除 `data/*.db*`、`app/photos/*`、`.cloud_sync.json` 与 `*.zip`，防止误提交个人学习记录、截图或 API Key。
- 后端导出的 JSON 备份与 `/api/bootstrap` 接口会自动脱敏，永不泄露 `ai_api_key` 与 `auth_salt`。

## License

[MIT License](./LICENSE)
