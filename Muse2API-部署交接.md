# Muse2API 部署交接

## 当前状态（2026 年 12 月 28 日 20:04，北京时间）

**域名和 HTTPS 已由 1Panel 的 OpenResty 管理。域名打开的是 1Panel 默认静态首页。** 服务器上可见运行中的 muse2api 容器，尚未通过域名验收业务功能。

- 用户电脑和内蒙古服务器均解析到 45.205.27.33，HTTP 返回 301 并跳转到 HTTPS，最终返回 200，证书校验通过。
- 1Panel 显示站点类型为静态网站，状态为运行中。Let’s Encrypt 证书有效至 2027 年 3 月 28 日，自动续签已启用，实际续签待到期前验证。
- Docker、1Panel 服务已设置开机启动，OpenResty 配置检查通过。数据盘 /data 已挂载，约 65 GB 可用。
- 1Panel 管理入口使用 HTTP。面板内未查到定时备份任务或备份记录，云平台快照和其他备份途径尚未核实。

---

## 历史记录（18:47）

以下保留切换前的排查记录。Caddy、503、旧地址和当时的待办均以顶部最新复核结果为准。

复核时间为 2026 年 12 月 28 日 18:47（北京时间）。

**新机已经能通过域名提供 HTTPS，Muse2API 还没上线。** 当前新机只运行 Caddy。访问新机时看到的 `503 Service unavailable` 是 Caddy 配置里写定的维护响应。用户电脑直连超时是另一个问题，该电脑复测时仍将域名解析到了旧 IP。

## 用户要求与版本

用户希望个人使用原版 Muse2API，由新购的美国云服务器独立运行，通过现有域名访问。保留上游原有功能和运行方式。用户明确要求使用这台新机，保留原项目，暂缓 CDN。香港和内蒙古服务器只用作外部访问测试。

- 目标机器为欢欢云美国常用规格 4H8G 60M，公网 IPv4 为 `45.205.27.33`，主机名为 `ser997995014515`。
- 目标入口为 [https://museapi.lovie.me/](https://museapi.lovie.me/)，域名在 [LovieMe 控制台](https://www.lovie.me/dashboard) 管理。
- Windows 工作区为 `E:\muse2api`。本地 `main` 的 `version.json` 标注 `1.6.20`，HEAD 为 `05343edb9cc556b00d2018c1ad539d434cac4ec6`。这是本地源码版本，服务器上尚无已运行的应用版本。
- 写文档前，Git 未显示已跟踪文件的修改。工作区已有未跟踪的 Windows 启停脚本、看门狗脚本和 DNS 临时脚本，另有本地环境配置。交接范围仅为本文档。

## 新机实况

| 项目 | 已核实状态 |
| --- | --- |
| 系统 | Debian 12，4 核，约 7.8 GiB 内存 |
| 运行环境 | Docker 29.10.2、Compose v5.8.1，Docker 和 1Panel Core 服务均处于 active 状态 |
| 系统盘 | `/dev/vda1` 挂载于 `/`，30 GB，剩余约 27 GB |
| 数据盘 | 70 GB 的 `/dev/vdb1` 已读写挂载于 `/data`，ext4，可用约 65 GB，临时文件读写测试通过 |
| 开机挂载 | 已按 UUID 写入 `/etc/fstab`，校验通过，`data.mount` 已激活并列入开机挂载依赖。尚未通过整机重启验证。变更前备份为 `/etc/fstab.before-data.XZ9T4F` |
| Web 服务 | 仅有 `museapi-web-caddy-1` 容器，发布 TCP 80 和 443，重启策略为 `unless-stopped` |
| 配置位置 | `/opt/museapi-web/compose.yaml` 和 `/opt/museapi-web/conf/Caddyfile`。Caddy 的证书和状态数据存放在 `/opt/museapi-web/data/`，与独立数据盘 `/data` 是两个目录 |
| HTTPS | Caddy 自动管理 Let's Encrypt 证书。此次证书的域名为 `museapi.lovie.me`，到期时间为 2027-03-28 08:54:09 UTC。实际续签尚未发生 |

## 访问问题如何区分

| 测试位置 | 结果 | 说明 |
| --- | --- | --- |
| 香港，交接时复测 | 解析到 `45.205.27.33`，HTTP 返回 308，跳转 HTTPS 后返回 503，证书校验通过 | 请求已到达新机。Caddy 当前配置为 `respond "Service unavailable" 503`，没有应用后端接收请求 |
| 用户 Windows 电脑，交接时复测 | 系统解析仍为 `192.220.15.128`，直连 HTTP、HTTPS 均超时 | 这是旧住宅服务器的地址。此前清理系统 DNS 缓存后仍出现过旧结果，原因尚未定位 |
| 用户电脑，此前指定新 IP 并校验域名 | TLS 1.3 握手成功，证书匹配，收到 503 | 本机能连接新机。默认解析路径仍需独立复验 |
| 两台权威 DNS、阿里和腾讯公共 DNS，此前查询 | 均返回 `45.205.27.33`，记录 TTL 为 3600 秒 | LovieMe 保存时页面曾报错，随后查询确认记录已更新。旧地址仅用于辨认过期解析 |

判断本地解析是否恢复时，以用户电脑默认网络下实际解析的地址和浏览器访问结果为准。指定 IP 成功只能证明直连可用。即使解析恢复，当前 Caddy 配置也会继续返回 503。

## 未完成与验收缺口

- [ ] **本地访问**。用户电脑在默认网络下能将域名解析到新 IP，并正常通过 HTTPS 证书校验。
- [ ] **应用与管理后台**。新机尚无 Muse2API 容器，管理后台尚未上线。原版涉及第三方浏览器登录凭据复用和自动续期，上一阶段的工作止于基础设施，未进行应用部署。
- [ ] **应用数据持久化**。数据盘已就绪。尚未验证应用数据的实际存放位置、重启后的持久性和恢复能力。
- [ ] **域名与应用联通**。当前域名仅有维护响应。尚无应用路由、访问控制或管理权限的验收结果。
- [ ] **实际使用**。尚无来自这台新机的真实业务调用结果，也没有并发实测。项目默认并发上限 8 是配置值，无法据此推算服务器容量。

交付时请记录验证时间、使用的网络、实际连接 IP、运行版本和业务结果。将基础设施检查与真实应用测试分别标明，便于用户确认哪些功能已经可用。
## 2026-12-28 22:20 更新：Caddy → 1Panel OpenResty，前后台分离，Key 生命周期修复

### 架构
- Web 层统一为 1Panel 原生 OpenResty（容器 `1Panel-openresty-pplG`），Caddy 容器与 `/opt/museapi-web` 已停用。
- 站点 `museapi.lovie.me`，面板原始模板 + 原生反代片段：`/opt/1panel/www/sites/museapi.lovie.me/proxy/{api,console}.conf`。
- 前台门户 `/`（静态页）与后台控制台 `/console` + `/admin/*` 分离，后台由管理员登录页 `/login` 把守。

### 后台鉴权
- 登录：账号 `sunwenshan` / 密码见 `.env` 的 `MUSE2API_ADMIN_PASSWORD`（不入库）（用户要求固定，未改动 1Panel 面板密码）。
- Cookie `m2a_admin`，HMAC(md5+SECRET) 签名，TTL 12h，`HttpOnly; Secure; SameSite=Lax`。
- `gate.lua` 在 access 阶段校验；通过后再由服务端注入 `Authorization: Bearer <当前Key>`，浏览器里残留的旧 Key 不再影响后台操作。
- 认证脚本目录 `/opt/1panel/www/sites/museapi.lovie.me/log/auth/` 已 `chattr +i`，http 路径 404。

### API Key 生命周期（本次修复）
- 原因一：`/console` 的 Key 输入框 `id="inKey"` 是只读展示框，只有 `id="key"` 可输入，用户误以为坏了。
- 原因二：`compose.yaml` 把 `MUSE2API_KEY` 注入环境变量，后端 `API_KEY_FROM_ENV=True` 直接返回 409，因此“重新生成”永远失败。
- 修复：compose 移除 `MUSE2API_KEY`；Key 由应用持久化到 `/data/muse2api/data/muse2api.key`（挂载进 OpenResty 为只读 `/m2a-data`）；`.env` 中该行已注释保留。
- 页面注入改为 `body_filter_by_lua`（`page.lua`），**仅在 200 + text/html 响应**写入 `m2a_boot`，302/401 一律不注入。原 `sub_filter` 会在 302 body 里泄露明文 Key，已移除。
- `inKey` 被前端补丁改为可编辑，可直接粘贴新 Key 回车校验并存入 localStorage。

### 实测结果
- `/` 200；`/login` 200；`/console` 未登录 302 且 body 无 Key；`/v1/models` 无 Key 401。
- 登录后 `/admin/*` 无需额外请求头即可 200。
- 「重新生成」按钮实点成功，界面回显新 Key，新 Key `/v1/models` 200，旧 Key 401。
- `docker restart muse2api` 后 Key 文件不变，接口继续 200。
- 一键更新：`local_sha=remote_sha=05343ed`，`up_to_date=true`，`local_dirty=false`。
- 门户页原“服务密钥前缀 26c0d3…”已改为文字提示，不再暴露任何 Key 片段。

### 仍未完成
- Muse 账号 `johngarcia395998@fexpost.com` 会话被上游吊销（`/api/session` 401，One-Tap invalidNonce），需在 muse.ai 重新登录后用扩展或粘贴 cookie 重新导入。
- 因此对话 / 生图 / 生视频三条真实业务链路仍未做端到端验收。
## 2026-12-28 22:35 更新：多 Key 系统 + 更新隔离验证

### 一键更新不会被覆盖（已实测）
两次真实触发 `/admin/update/upgrade`，对比 MD5：
- `api.conf`、`page.lua`、`http.d/m2a_keys.conf` 更新前后完全一致
- `/opt/1panel/www/m2a-custom/` 全部文件、`keys/keys.json` 未变
- 更新后 `newkey=200 masterkey=200 keysapi=200 keysjs=200`，`repo_dirty=0`
原因：更新器只做 `git checkout -f` + `git reset --mixed`，作用域限定在 `/opt/muse2api` 跟踪文件；自定义层全在仓库外。

### 自定义层位置与结构
根目录 `/opt/1panel/www/m2a-custom/`（容器内为 `/www/m2a-custom`，只读挂载来源已存在）
| 文件 | 作用 |
| --- | --- |
| `keysdb.lua` | 多 Key 存储，数据 `/opt/1panel/www/m2a-custom/keys/keys.json`（600），共享字典 `m2a_keys` 缓存 |
| `keysapi.lua` | `/admin/keys` 接口：list / create / rename / revoke / enable / delete / reveal / import |
| `v1auth.lua` | `/v1` 多 Key 鉴权，命中子 Key 后换成主控 Key 转发，应用侧零改动 |
| `usage.lua` | log 阶段按 Key ID 累计调用次数与最近使用时间 |
| `ui/keys.js` | 控制台「多密钥管理」面板 |
| `restore.sh` | 站点重建 / 覆盖后一键恢复 |
| `README.md` | 设计说明 |
| `gate.lua` `page.lua` `login.lua` `login.html` `hdr.lua` `api.conf` `console.conf` | 上阶段加固源文件备份 |

附加配置：
- `/opt/1panel/apps/openresty/openresty/conf/http.d/m2a_keys.conf`（`lua_shared_dict m2a_keys 8m;`）
- `console.conf` 新增 `location = /m2a-ui/keys.js`（gate 保护，404 不可匿名取）
- `console.conf` 新增 `location = /admin/keys`（gate + `keysapi.lua`）
- OpenResty `docker-compose.yml` 增加 `/data/muse2api/data:/m2a-data:ro`

### 实测结果
| 项 | 结果 |
| --- | --- |
| 登录后 `/admin/keys` 列表 | 200，返回主控 + 子 Key |
| 新建 Key | 弹出完整新 Key，仅显示一次 |
| 新 Key 调 `/v1/models` | 200（Bearer 与 x-api-key 均通） |
| 停用 Key 后调用 | 401「该 API Key 已被停用」 |
| 重新启用 | 200 |
| 删除 Key | 从列表移除，立即失效 |
| 批量导入 3 行（含指定 key） | `added=3 skipped=0`，导入的 key 实测 200 |
| 调用计数 | 连打 5 次后列表显示「调用 7 次 · 最近 2026-12-28 22:31」 |
| 未登录 `/console` `/admin/keys` `/m2a-ui/keys.js` | 302，响应体 `m2a_` 匹配 0 |
| 主控 Key 仍可用 | 200 |
| 无效 Key | 401，标准 OpenAI 错误结构 |
| `/v1/media/*` | 免鉴权（404 表示文件不存在） |

### 备份
`/root/m2a-custom-20261228-2231.tar.gz`

### 仍未完成
Muse 账号 `johngarcia395998@fexpost.com` 会话仍被上游吊销，对话/生图/生视频业务链路未验收。
## 2026-12-28 22:50 服务器目录迁移完成

### 新目录结构（全部在数据盘 /dev/vdb1，69G）
| 内容 | 路径 |
| --- | --- |
| 程序本体 | `/www/muse2api` |
| 运行数据 | `/data/muse2api/data` |
| 图片视频 | `/data/muse2api/data/media` |
| 下载文件 | `/data/muse2api/data/downloads` |
| 浏览器配置 | `/data/muse2api/chrome-profiles` |
| 自定义层 | `/opt/1panel/www/m2a-custom`（容器内 `/www/m2a-custom`） |

旧 `/opt/muse2api` 已删除。

### 挂载
- `/data`：fstab UUID 挂载，`nofail`
- `/www/muse2api`：bind mount `/data/apps/muse2api`，unit `www-muse2api.mount`，已 enabled，`Before=docker.service` + `RequiresMountsFor=/data/apps/muse2api`，开机顺序正确
- 系统盘 `/` 30G 余 23G；数据盘 65G 可用

### 迁移后实测
- 一键更新：把 `version.json` 改成 `0.0.1-migtest` → 触发 `/admin/update/upgrade` → 文件被真实还原回 1.6.20，`version.json` 与 `app.py` 的 md5 前后完全一致
- 多 Key：主控 200 / 子 Key 200 / `/admin/keys` 200 / `keys.js` 200
- 门禁：未登录 `/console` `/admin/keys` 均 302，响应体泄露检查 0
- `/admin/update/check`：`local=remote=05343ed`，`up_to_date=true`，`dirty=false`
- `git status` 干净

### 安全核查（重要）
`/www` 在宿主机是项目根，但 OpenResty 容器内的 `/www` 挂载的是 `/opt/1panel/www`，两者不是同一目录。
实测 `/muse2api/app.py`、`/muse2api/.env`、`/www/muse2api/app.py`、`/../muse2api/app.py` 全部 404，
默认站 root 为 `/usr/share/nginx/html`，代码与密钥不可被外网下载。

### 执行目录约定（已切换）
后续所有运维命令以 `/www/muse2api` 为项目根，容器内为 `/app`。
更新器在容器内执行，`/app/.git` 正常，`git status` 干净。
## 2026-12-28 22:52 data 目录归位修正

### 问题
迁移后 `/www/muse2api/data` 是空壳，真实数据仍在 `/data/muse2api/data`，靠容器额外挂载映射。
用户要求数据直接归位到 `/www/muse2api/data`。

### 根因
`Dockerfile:45` 有 `VOLUME ["/app/data"]`。
当 compose 不显式挂载 `/app/data` 时，Docker 会创建匿名卷覆盖该路径，
`/www/muse2api/data` 的内容不会进入容器。必须显式绑定。

另：`docker-compose.yml` 与 `compose.yaml` 同时存在会触发选择歧义，
实际生效的挂载可能与预期不符。

### 处理
1. 停容器，备份真实数据到 `/data/backup-data-20261228-224402`
2. 数据复制到 `/www/muse2api/data`
3. `docker-compose.yml` 改名为 `docker-compose.yml.disabled.<ts>`，消除歧义
4. 重写 `compose.yaml`，显式绑定：
   - `/www/muse2api:/app`
   - `/www/muse2api/data:/app/data`
   - `/data/muse2api/chrome-profiles:/root/muse2api-profiles`
5. 删除容器重建（不重建镜像，`--no-build`）
6. OpenResty 的 `/m2a-data` 挂载同步改为 `/www/muse2api/data`
7. 删除旧 `/data/muse2api/data`，`docker volume prune` 清掉匿名卷
8. `.git/info/exclude` 增补 `compose.yaml*`、`docker-compose.yml*`、`.env*`、`build.log`、`data/`

### 验证（全部实测）
| 项 | 结果 |
| --- | --- |
| 容器挂载 | `/www/muse2api`→`/app`，`/www/muse2api/data`→`/app/data` |
| 容器内 key | `m2a_***`（见 `.env` 的 `MUSE2API_KEY`，不入库） |
| 容器内账号 | `johngarcia395998@fexpost.com`，n=1 |
| 重启容器后 | 数据、Key、账号全部保留 |
| 一键更新 | 改版本号后触发，文件还原回 1.6.20，data 未被触碰 |
| 全链路 | 门户 200 / 登录 200 / 未登录 console 302 / 主控 200 / 子 Key 200 / keys 200 |
| `dirty` | false |
| 旧目录 | `/data/muse2api/data` 已删除 |
| 匿名卷 | 已 prune，`docker volume ls` 为空 |

### 权威路径
- 程序本体：`/www/muse2api`
- 运行数据：`/www/muse2api/data`（唯一权威位置）
- 浏览器配置：`/data/muse2api/chrome-profiles`
- 备份：`/data/backup-data-20261228-224402`
