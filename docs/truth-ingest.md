# Truth Social 采集端与 BBS 对接

`/truth` 展示 `@realDonaldTrump` 的公开帖子。采集机从 Trump’s Truth RSS 获取内容，在本地队列中完成翻译与解读。BBS 只保存可立即展示的版本。采集端无须访问论坛数据库。页面沿用 BBS 登录和导航，搜索、每日简报、标签及统计的范围为当前 14 个北京时间自然日。书签和常用过滤选项按用户保存在当前浏览器。

## 部署与授权

1. 备份数据库，按现有流程构建前后端。PostgreSQL Compose 部署可在仓库根目录执行 `docker compose -f docker-compose.postgresql.yml up -d --build`。已安装站点启动时自动迁移模型、执行第 26 号迁移并同步权限。检查 `TruthPost` 表及导航中的 `/truth`。导航已有此链接时保留原配置，否则优先插到 `/kalshi` 后面。
2. 在 `/dashboard/roles` 给同步账号的角色授予 `dashboard.truth.ingest`。建议给单独的采集账号只授这一项。登录用户可读取。每日复盘或 Kalshi 的同步权限不包含 Truth 写入权限。
3. 参考 [脚本认证流程](script-api.md#4-登录与-token)，人工登录、完成验证码，安全保存登录返回的 `data.token`。脚本单独发送 `X-User-Token`，不要混用 Cookie、Bearer 或 URL 参数。生产使用 HTTPS。令牌有效期以服务端配置为准，失效后重新登录。严禁将凭据写入代码、日志或模型提示词。
4. 在采集机按 [truth-social-bbs 安装说明](../scripts/truth-social-bbs/references/installation.md) 配置。定时频率独立于 RSS 上游更新时间，建议先在测试站点执行 `run --limit 1` 再启用定时任务。一个站点使用一份持久化队列。

## 推送 `POST /api/truth/ingest`

一次请求提交一个 UTF-8 JSON 对象，`Content-Type: application/json`，请求体最大 256 KiB，不接受额外字段或多个 JSON 对象。字段约定如下。

| 字段 | 格式和用途 |
| --- | --- |
| `id` | 字符串，1 至 24 位十进制数字，避免 JavaScript 大整数精度损失。 |
| `url` | 必须等于 `https://truthsocial.com/@realDonaldTrump/` 加 `id`。 |
| `created_at` | 原帖的 RFC 3339 时间，带时区。要求晚于 Unix 纪元且不得超过服务器时间 10 分钟。 |
| `version` | 1 到 9007199254740991 的整数。采集端使用单调递增的版本号，同一请求重试保留原版本。 |
| `post_type` | `original`、`quote` 或 `repost`。 |
| `content` | 纯文本原文，无正文时传空字符串。 |
| `media` | 可选，HTTPS 附件地址数组。只保留允许的主机，最多 16 条。 |
| `archive_url`、`reference_url`、`reference_text` | 可选，分别为归档地址、引用或转发来源地址、来源纯文本。缺失或不受信任的链接不影响发布。 |
| `analysis` | 有实质正文时必填，完整结构见下文。仅有链接、转发标记或媒体时可省略。 |

`analysis` 包含非空字符串 `title`（至多 160 字）、`summary`（兼容旧接口，必填，可复用 `title`，新版页面不展示）、`translation`（正文完整中文翻译）、`meaning`（解读及局限）。可选 `stance`、`context`、布尔值 `important`、字符串数组 `tags` 和 `entities`，每个数组最多 20 项，每项 1 到 80 字。不要把来源帖的意见视为转发人的观点。附件或引用无法取得时，仍可根据已取得的正文完成解读。无实质正文的来源卡保留原帖入口，不编造解读。

`TruthDelivery.normalize` 校验账号、时间和内容，并按允许的主机过滤可选链接。服务端不下载媒体。浏览器展示可用的媒体及原帖入口，外链不可用时可从原帖查看。实际发送前采集机要校验解读，校验失败留在本机重试。勿先推送不完整正文再追加解读。

### 全文与背景资料

本次不修改 BBS 读写接口或数据库结构。`/truth` 的列表和每日简报只列标题等信息，打开帖子直接显示 `translation` 全文，下方是指向 `url` 的「查看 Truth Social 原帖」按钮。`archive_url` 仍可传入，不在页面展示。站点需部署新版前端，既有译文直接使用，不必重发。增强解读要在采集机更新 Skill 并按需启用 [背景来源](../scripts/truth-social-bbs/references/installation.md#选择背景资料)，不会改写已送达的解读。

`analysis.context` 仍是可选字符串。旧版背景文字按纯文本展示。新版 Skill 校验引用编号和连续原文后，仅把实际使用的出处写入此字段，每条占两行，多条连续排列。两种格式如下（尖括号为占位符）：

```text
<来源> · YYYY-MM-DD HH:mm 北京时间 · <标题>
<HTTPS 原始资料地址>
美国联邦公报 · YYYY-MM-DD 刊登 · <文件标题>
<HTTPS 公报文件地址>
```

普通来源使用北京时间，公报只标刊登日。只有来源名称与允许的 HTTPS 主机、路径及时间格式匹配时，前端才生成「相关资料」链接。其他内容保留为文本。写稿任务的 `sources`、`evidence`、核稿记录及本机缓存不作为 BBS 新字段发送。

### 回执、重复和故障

- 成功需同时核对 HTTP 响应、`success === true`、`data.id`、`data.version` 和 `data.result`。未登录和无权限时可能收到 HTTP 200 与 `success: false`。
- `created` 为首次写入，`updated` 为同一 ID 的较新版本，`unchanged` 为同版本且规范化后的内容相同。数据库用唯一键和条件更新防止并发重复。旧版本或相同版本内容冲突返回 HTTP 409，不要在未核对前改大版本强制覆盖。
- HTTP 400 表示字段或解读不完整，413 为超限，415 为媒体类型错误，500 为存储错误。网络故障或丢失回执时重发已保存的请求体及版本。采集机发现正文、原帖时间或帖子类型变化会更新指纹并重新处理。只补齐可选附件或关联帖不触发第二次发布。

## 读取 `GET /api/truth/posts`

仅登录可见。可传 `end=YYYY-MM-DD`，按北京时间包含当天和之前 13 个自然日。省略 `end` 时取数据库中最新一条的发帖日。响应 `data` 包含 `items`、`end` 和 `next`。每页最多 100 条，按发帖毫秒时间和字符串 ID 倒序。若 `next` 非空，保持响应的 `end` 不变，将 `next` 作为下页 `cursor` 并按 URL 参数编码。空库返回空数组。无效日期或游标返回 400。

## 验证

```sh
go test -count=1 ./...
(cd scripts/truth-social-bbs && python3 -B -m unittest discover -s tests -v)
cd web
node scripts/test-truth-reading.mjs
corepack pnpm typecheck
corepack pnpm lint
corepack pnpm build:spa
corepack pnpm build:ssr
```

在隔离环境用专用角色提交一条含解读的正文和一条缺少附件的来源卡，核对 `/truth` 和源链接，重发相同请求确认 `unchanged` 和列表条目数不变。验证缺解读的正文被拒绝，普通用户只能读取。手机详情能返回列表，桌面可切换主题、每日简报和过滤规则。
