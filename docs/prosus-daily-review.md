# Prosus 跟踪 → 每日复盘

在 `bvcagent` 上由**一个命令**依次采集、校验、保存 Markdown、推送 BBS。不用在 BBS 服务器上跑 Python，不用共享文件夹、上传 HTML 或连接数据库。复制程序不会自动开启任务。

交给本机助手安装时，可直接使用[配置提示词](prosus-bvcagent-prompt.md)。

## 1. 安装与预览

适用于 Linux / macOS，Python 3.9+，仅使用标准库，可选系统 `curl`。把 `prosus-bbs.zip` 放到运行账户的家目录：

```bash
cd "$HOME"
unzip prosus-bbs.zip
python3 "$HOME/prosus-bbs/prosus_daily_review.py" --offline
```

`--offline` 只用 Rocky 提供的历史快照，结果写在 `~/prosus-data/preview/`，禁止同时指定 `--push`。快照未含 USD 时显示“待核实”，这不是实时结果。

首次联网运行，先不上传：

```bash
python3 "$HOME/prosus-bbs/prosus_daily_review.py" --weekly
```

打开命令输出的 `~/prosus-data/reports/YYYY-MM-DD.md`，核对公告、交易期间和估值日期。`~/prosus-data/` 还保留原脚本的 `history.json`、`nav_sources/`、`nav_history.csv`、`index.html`。**更新程序时只替换 `~/prosus-bbs/`，保留数据目录。** 若使用 `--output` 自定义持久目录，所有任务和重推要用同一路径。

## 2. 连接 BBS

1. 先部署支持 `prosus` 的 BBS 后端和前端。无需建表。给专用同步账户授予 `dashboard.dailyReview.ingest`，人工登录一次获取用户 token。
2. 设置 `BBS_BASE_URL=https://bvcportal.com`，将 token 作为 `BBSGO_USER_TOKEN` 注入。只使用 `X-User-Token`，不要把凭据写入脚本、命令参数、Markdown、仓库、日志或 crontab。不要使用 `set -x`。
3. 执行下列命令，**带 `--push` 才会写入 BBS**：

```bash
export BBS_BASE_URL='https://bvcportal.com'
# 若没有密钥管理服务，可在 Bash 中临时输入（无回显）：
read -rs -p 'BBS token: ' BBSGO_USER_TOKEN; printf '\n'
export BBSGO_USER_TOKEN
python3 "$HOME/prosus-bbs/prosus_daily_review.py" --weekly --push
unset BBSGO_USER_TOKEN
```

接口：`POST /api/daily-review/ingest/prosus?date=YYYY-MM-DD`，JSON 为 `{"markdown":"…"}`。程序会检查 `success` 和 `data.result`，不能仅看 HTTP 200。成功后登录 `/daily-review?date=YYYY-MM-DD#prosus`，日期替换为实际文件名中的日期。`created` 表示新建，`unchanged` 表示内容相同，`updated` 表示已更新并保留旧版；不会新增论坛帖子。

## 3. 定时运行（北京时间）

- **每天 08:30**：采集 NAV 与 PRX 收盘价，使用已保存的周公告；首次无历史会一并采集公告。
- **每周三 09:00**：再查上周公告，更新同一复盘日的两项指标。公告延迟时后续日任务会补查。

建议优先在现有任务管理器中配置 `Asia/Shanghai`，为两条命令安全注入上述两个环境变量。普通 cron 不会继承交互终端中的 `export`。以下为**主机 cron 使用北京时间**、Python 位于 `/usr/bin/python3` 的示例；若主机调度使用 UTC，时间分别为每天 00:30 和周三 01:00。安装前先确认 `date`、`command -v python3` 和已有任务，勿重复添加。

若调度器不支持注入密钥，下例从账户私有的 `$HOME/.config/prosus-bbs/token` 读取单行 token（父目录权限 `700`，文件 `600`，不在代码目录内）。该文件由管理员在本机安全配置，**包内没有凭据**。先手动执行一次不带 `--push` 的联网运行，建立数据目录。

```cron
BBS_BASE_URL=https://bvcportal.com
30 8 * * * BBSGO_USER_TOKEN="$(cat "$HOME/.config/prosus-bbs/token")" /usr/bin/python3 "$HOME/prosus-bbs/prosus_daily_review.py" --push >> "$HOME/prosus-data/sync.log" 2>&1
0 9 * * 3 BBSGO_USER_TOKEN="$(cat "$HOME/.config/prosus-bbs/token")" /usr/bin/python3 "$HOME/prosus-bbs/prosus_daily_review.py" --weekly --push >> "$HOME/prosus-data/sync.log" 2>&1
```

## 4. 复盘日期和失败处理

- 默认复盘日是北京时间昨天，与 BBS 页面一致。要为指定历史日重新生成，可传 `--date YYYY-MM-DD`。重算只使用本机跟踪记录中截至该复盘日已公布的公告和不晚于该日的估值数据，不能恢复未采集的历史 NAV。
- “上周”按**复盘日的上一自然周**计算。回购金额只读 Prosus 对 PRX 披露的美元总对价；缺 USD 显示“待核实”。未刷新公告时显示“待更新”，已核对但未披露时显示“待披露”。
- BBS 显示“上周回购（USD）”及公告的实际交易期间。上周待披露或待更新时，若报告内有更早的有效公告，卡片切换为“最近已披露回购（USD）”，标注对应期间；否则只显示原状态，不填入其他金额。NAV Discount 卡片标注配对日期。
- 提示条按跟踪脚本 `sources.trading_days` 的规则显示上周首末交易日，而非周一至周日。例如，2026-12-28 的复盘提示区间为 12月21日–24日。此处仅指待披露的交易周，不代表公司已确认的回购期间。BBS 读取时转换显示，不改原 Markdown，无需更新采集任务或重传历史文件。
- `NAV Discount = 1 − PRX 收盘价 / 每股 NAV`。只用同一日期、同为欧元的最近一对，注明实际日期；没有同日数据时显示“待配对”。Markdown 中的 `## 核心指标` 两行表格会转换为页面指标卡，正文保留日期和来源链接。
- 每次运行对同一数据目录加锁。采集报错不推送旧文件；新 Markdown 写完后原子替换。上传遇到网络错误或 HTTP 5xx 最多尝试三次，失败返回非零并保留文件。登录失效或无权限请先修复凭据或权限，不要绕过验证码。
- 只重推已保存的正式文件，**不会重新采集**。用文件的原日期替换下方 `YYYY-MM-DD`，并确保已注入两个环境变量：

```bash
python3 "$HOME/prosus-bbs/prosus_daily_review.py" --resend YYYY-MM-DD --push
```

## 5. 从仓库复制程序

如未使用压缩包，将仓库中的 `scripts/prosus_daily_review.py`、`scripts/push_daily_review.py` 和 `scripts/prosus_tracker/` 一起复制到 `~/prosus-bbs/`。`prosus_tracker` 来自 Rocky 的 `prosus-tracker.zip`，保留原采集器、快照、证据与网页模板，增加美元字段和供 BBS 调用的采集入口。不需要复制原包中的任务提示词。请勿混用旧版上传客户端，它不认识 `prosus`。
