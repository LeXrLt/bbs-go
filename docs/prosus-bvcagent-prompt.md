# 在 bvcagent 上安装并启用 Prosus 每日复盘同步

请在当前这台 bvcagent 上实际完成安装、验证和定时配置，不只是给出命令。使用我提供的 `prosus-bbs.zip`，目标是将 PRX 上周美元回购金额和 NAV Discount 同步到 `https://bvcportal.com` 的「每日复盘 → Prosus 跟踪」。只配置本机；不操作 BBS 服务器、数据库或 GitHub，不改动其他定时任务。

## 1. 安装并检查采集结果

- 确认当前用户、系统（Linux 或 macOS）、时区、Python 3.9+ 的绝对路径和已有 Prosus 任务。使用普通用户执行。若找不到压缩包，请问我路径。先解压到临时目录，查看包内 README.md 和程序，确认后安装到 `~/prosus-bbs/`。若已有安装，先备份程序并保留原有数据、配置及其他任务；不要重复创建任务。
- 持久数据放 `~/prosus-data/`，不要把运行目录放在解压临时目录或程序目录内。设置私有文件权限。先运行 `python3 "$HOME/prosus-bbs/prosus_daily_review.py" --offline` 验证环境，`preview/` 中仅为历史快照，绝不上传。
- 再运行 `python3 "$HOME/prosus-bbs/prosus_daily_review.py" --weekly` 联网采集，先不上传。检查正式文件 `~/prosus-data/reports/YYYY-MM-DD.md`。默认复盘日是北京时间昨天。核对公告期间、公告日、美元金额和 NAV/收盘价的同日配对日期。缺数据保留待披露、待核实或待配对，不得自行估算，不要把旧数据冒充新数据。采集失败时停止，不上传已有文件。

## 2. 安全认证与首次同步

- 固定使用 `BBS_BASE_URL=https://bvcportal.com`。优先复用本机已有、经授权的每日复盘同步账户的安全凭据注入方式，确保定时任务也能取得 `BBSGO_USER_TOKEN`。只用 `X-User-Token`，不混用 Cookie 等认证。不要输出凭据、请求头或完整环境变量，不把 token 写入对话、代码、命令参数、定时配置或日志，不绕过验证码。
- 如果没有凭据，暂停并指导我在本机通过无回显方式配置具有 `dashboard.dailyReview.ingest` 权限的同步账号 token。可用系统密钥管理器，或私有单行文件 `~/.config/prosus-bbs/token`（目录 700、文件 600），在运行时读取并注入环境变量。不要让我把 token 发到聊天里。
- 用上述认证只读请求 `GET /api/daily-review/dashboard?date=YYYY-MM-DD`，替换为实际复盘日期。必须确认 `success=true` 且 `data.sections` 包含 `kind=prosus`。若服务尚未部署、认证失败或数据校验失败，停止并说明阻塞点，不进行正式推送、不启用新任务。
- 前置检查通过后，用本次联网采集的实际文件日期执行 `python3 "$HOME/prosus-bbs/prosus_daily_review.py" --resend YYYY-MM-DD --push`，只提交这份已核对的正式文件。仅 `created`、`updated`、`unchanged` 算成功，不能只看 HTTP 200。再读 `GET /api/daily-review/report/prosus?date=YYYY-MM-DD`，核对日期、板块和两项指标。推送或回读失败时保留文件并报告，暂不启用新任务。

## 3. 启用并验收定时任务

首次同步验证通过后，使用本机现有持久调度器；没有现成方案时，Linux 可用用户级 cron 或 systemd timer，macOS 可用 LaunchAgent。使用 Python、脚本和数据目录的绝对路径，运行时安全注入上面两个环境变量。以下时间按 `Asia/Shanghai`，核对调度器时区，不能只设置脚本进程的 TZ。

- 每天 08:30（包括周末）：`python3 "$HOME/prosus-bbs/prosus_daily_review.py" --push`
- 每周三 09:00：`python3 "$HOME/prosus-bbs/prosus_daily_review.py" --weekly --push`

两条任务共享同一历史目录。周三第二次运行是更新同一复盘日，不能再额外安排扫描 MD 的上传任务。记录日期、结果和错误到私有日志，若已有通知渠道仅在失败时提醒。不要自动上传预览或随便选取最新文件。跨日重推必须使用原文件日期。

最后请回读调度器配置，列出安装路径、正式 MD 路径、首次同步与回读结果、两条任务是否启用、各自的下次运行时间（北京时间）、日志位置和暂停方式。没有实际验证的项明确标注，勿展示任何凭据。
