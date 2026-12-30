# Muse2API 开发者接入指南

适用站点为 [museapi.lovie.me](https://museapi.lovie.me/console)，核对日期为 2026 年 12 月 30 日（北京时间）。所有路径从站点根地址开始。使用任意 HTTP 客户端都可以完成下列流程。

| 你要完成的操作 | 从这里开始 |
|---|---|
| 配置第三方软件，验证密钥 | [地址、模型与连通性](#config) |
| 提交第一条视频，拿到可播放文件 | [视频快速开始](#video) |
| 从本机上传图片、视频或音频 | [文件上传与多参考](#upload) |
| 调整时长、画幅，编辑或续拍 | [视频参数](#params) |
| 生成多条分镜，中断后从原进度继续 | [批量续交与补拍](#batch) |
| 提交没拿到 ID、进度停住、下载中断 | [断线找回](#retry) · [状态与质量](#status) · [取片与续传](#download) |
| 复制完整客户端示例 | [Python](#python) · [Node.js](#node) |
| 接入生图、对话、流式返回 | [图片](#image) · [对话](#chat) |
| 处理异常、上线前自测 | [错误码与验收](#troubleshooting) |

**首次联调可以只查已有记录。** 先查模型，再拿已有任务 ID 查询详情，最后用 `Range` 读取成片的前 32 字节。批量接口的 `dry_run: true` 也可以单独测试。创建视频、补拍、实际续交、生图和对话示例会向服务发起生成请求，按需执行。

<a id="config"></a>

## 1. 配置客户端

| 客户端字段 | 填写内容 |
|---|---|
| 站点根地址 / Origin | `https://museapi.lovie.me` |
| API Base URL，客户端自行追加 `/videos` 等路径 | `https://museapi.lovie.me/v1` |
| 视频创建完整地址 | `https://museapi.lovie.me/v1/videos` |
| 对话完整地址 | `https://museapi.lovie.me/v1/chat/completions` |
| API Key | 在[控制台](https://museapi.lovie.me/console)的密钥管理中取得，交给调用端的密钥配置或环境变量 |
| 请求头 | `Authorization: Bearer <API_KEY>`，也可用 `x-api-key: <API_KEY>`，二选一 |
| JSON 请求 | `Content-Type: application/json`，UTF-8 编码 |
| 视频 / 图片 / 对话模型 | `muse-video` / `muse-image` / `muse-spark` |

部分软件自动添加 `/v1`，这种情况下地址填站点根地址。检查实际发出的 URL，确保路径只包含一次 `/v1`。只支持聊天的客户端需要额外实现视频创建、任务查询、二进制下载三个步骤。

密钥只交给可信的调用端。下文的 `{id}` 指完整任务编号，`task_…` 和素材地址均为示意。建议将密钥保存在环境变量或服务端密钥配置中，日志只保留任务编号与脱敏状态。

### 1.1 Windows PowerShell

在当前终端设置环境变量。下面的命令通过输入框读取密钥，便于后续的 Python 和 Node.js 子进程复用。

```powershell
$secureKey = Read-Host 'Muse2API Key' -AsSecureString
$env:MUSE2API_KEY = [System.Net.NetworkCredential]::new('', $secureKey).Password
$origin = 'https://museapi.lovie.me'
$headers = @{ Authorization = "Bearer $env:MUSE2API_KEY" }
(Invoke-RestMethod -Uri "$origin/v1/models" -Headers $headers).data.id
```

### 1.2 Bash / curl

后续所有 `bash` 代码块都在同一个 Bash 会话里执行。Windows 可使用 Git Bash 或 WSL。

```bash
export ORIGIN='https://museapi.lovie.me'
read -rsp 'Muse2API Key: ' MUSE2API_KEY
echo
export MUSE2API_KEY
curl -fsS "$ORIGIN/v1/models" -H "Authorization: Bearer $MUSE2API_KEY"
```

成功返回 HTTP 200，读取 `data[].id`。线上核对到以下五个模型名。

| 模型 ID | 主要用途 |
|---|---|
| `muse-video`、`muse-video-2.0` | 文生视频、图生视频、视频编辑和续拍，两种名称共用视频生成入口 |
| `muse-image`、`muse-image-2.0` | 文生图、多图参考和图片编辑，两种名称共用图片生成入口 |
| `muse-spark` | 对话、问答、代码和文本处理 |

<a id="video"></a>

## 2. 第一条视频，从提交到取片

视频生成是异步任务。在业务库里先保存一个由调用方生成的 **提交编号**，收到回执后再保存服务端的 **任务 ID**。前者用于提交断线时找回任务，后者用于查进度和下载。已有任务 ID 可以从第 2.2 节开始。

### 2.1 只提交一次

下面用 Bash、curl 和 Python 3 生成一条 6 秒横屏视频。请先执行第 1.2 节的环境配置。每条新作品使用新的编号，同一次提交的网络重试沿用原编号。

```bash
REQUEST_ID="$(python -c 'import uuid; print(uuid.uuid4())')"
printf '保存这个提交编号：%s\n' "$REQUEST_ID"
```

```bash
curl -sS --max-time 90 -X POST "$ORIGIN/v1/videos" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Idempotency-Key: $REQUEST_ID" \
  -H "Content-Type: application/json" \
  --data '{"model":"muse-video","prompt":"清晨的湖面，一艘木船缓慢靠岸，镜头平稳推进","duration":6,"size":"16:9"}'
```

典型回执，字段已精简。

```json
{
  "id": "task_0123456789abcdef0123",
  "task_id": "task_0123456789abcdef0123",
  "object": "video.task",
  "status": "queued",
  "progress": 10,
  "duration": 6,
  "size": "16:9",
  "next_action": "poll",
  "poll_after": 5
}
```

将 `id` 和 `REQUEST_ID` 分列保存。`id` 与 `task_id` 指向同一个服务端任务。再次提交命中原任务时，回执可能已经是终态。**即使回执显示完成，也要再取一次任务详情**，片长校验、文件状态和阶段耗时在详情中返回。

### 2.2 查询同一个任务直到结束

把下面的任务号替换成实际返回值。

```bash
TASK_ID='task_0123456789abcdef0123'
curl -sS --max-time 35 "$ORIGIN/v1/videos/$TASK_ID?wait=20" \
  -H "Authorization: Bearer $MUSE2API_KEY"
```

`wait` 接受 0–25 的整数，单位秒，默认为 0。任务结束时会唤醒等待请求。等待到期仍处于 `queued` 或 `processing` 时，继续查同一个任务号。建议 HTTP 读取超时比 `wait` 多留 10–15 秒。代理不支持长连接时可省略 `wait`，按 `poll_after` 或 `Retry-After` 的秒数查询。一个任务同一时间保留一个查询即可。

正常完成的详情节选如下。第一条请求中的 6 秒为示例，这条回包来自另一条已完成的 11 秒视频。

```json
{
  "id": "task_1123456789abcdef0123",
  "status": "completed",
  "progress": 100,
  "next_action": "download",
  "content_url": "/v1/videos/task_1123456789abcdef0123/content",
  "quality": {
    "requested_seconds": 11,
    "actual_seconds": 11.0,
    "difference_seconds": 0.0,
    "status": "match"
  }
}
```

### 2.3 取片

`next_action=download` 且 `quality.status=match` 时，可以下载并检查画面。若返回 `review_duration`，先把成片交给复核流程。若返回 `verify_result`，保留原 ID 并按[第 6 节](#retry)找回。

```bash
curl -fsSI "$ORIGIN/v1/videos/$TASK_ID/content" \
  -H "Authorization: Bearer $MUSE2API_KEY"

curl -fsS -D - -o /dev/null --range 0-31 \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  "$ORIGIN/v1/videos/$TASK_ID/content"
```

第一条检查文件类型和长度，第二条应返回 206 和 `Content-Range: bytes 0-31/文件总长度`。确认类型为 MP4 后，可直接下载。需要断点续传时用[第 8 节](#download)的命令。

```bash
curl -fS -H "Authorization: Bearer $MUSE2API_KEY" \
  "$ORIGIN/v1/videos/$TASK_ID/content" -o "$TASK_ID.mp4"
```

### 2.4 视频接口速查

| 方法和路径 | 用途 | 典型成功响应 |
|---|---|---|
| `POST /v1/videos` | JSON 或 multipart 表单提交单条视频 | 200，任务回执 |
| `POST /v1/videos/batch/resume` | JSON 清单，预览或续交 | 200，逐镜头动作 |
| `GET /v1/videos/submission` | 用原提交编号找回任务 ID | 200，任务回执 |
| `GET /v1/videos/{id}` | 查询一次 | 200，任务详情 |
| `GET /v1/videos/{id}?wait=20` | 最多等 20 秒，任务结束时提前返回 | 200，任务详情 |
| `HEAD /v1/videos/{id}/content` | 校验成片是否可取、获取类型和长度 | 200，响应头 |
| `GET /v1/videos/{id}/content` | 下载完整成片或一个字节区间 | 200 或 206，媒体字节 |

兼容路径还包括 `POST /v1/videos/generations`、`GET /v1/videos/generations/{id}`，以及 `GET` 或 `HEAD /v1/videos/generations/{id}/content`。项目中可以统一使用短路径。

<a id="upload"></a>

## 3. 直接上传文件与多参考

| 你手上的素材 | 请求方式 | 如何传 |
|---|---|---|
| 电脑、手机或应用服务器上的文件 | `multipart/form-data` | 将文件本身放进对应的文件字段 |
| 可读的远程文件 | `application/json` | 把完整 HTTPS 地址放入数组 |
| 已编码的内存数据 | `application/json` | 使用包含类型和编码标记的 Data URL，例如 `data:image/png;base64,…` |
| 一批分镜各有参考素材 | 批量接口使用 JSON | 在各项中填写素材数组。需要逐条上传文件时用单条视频接口加 `batch` 与 `shot` |

### 3.1 上传本地图片

将 `lake.png` 换成自己的文件。curl、浏览器 FormData 和 Python requests 都会生成 multipart 边界，使用文件参数时由客户端库设置 Content-Type。Windows 用户也可在第 1.1 节设置环境变量后执行下方 PowerShell 示例。两段命令任选一段。

```bash
UPLOAD_KEY="$(python -c 'import uuid; print(uuid.uuid4())')"
printf '保存上传编号：%s\n' "$UPLOAD_KEY"
curl -sS "$ORIGIN/v1/videos" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Idempotency-Key: $UPLOAD_KEY" \
  -F 'model=muse-video' -F 'duration=6' -F 'size=16:9' \
  -F 'prompt=从这张湖面照片开始，镜头缓慢推进，水面出现涟漪' \
  -F 'input_reference=@./lake.png;type=image/png'
```

```powershell
$uploadKey = [guid]::NewGuid().ToString()
Write-Host "保存上传编号 $uploadKey"
curl.exe -sS "$origin/v1/videos" `
  -H "Authorization: Bearer $env:MUSE2API_KEY" `
  -H "Idempotency-Key: $uploadKey" `
  -F "prompt=从这张湖面照片开始，镜头缓慢推进" `
  -F "duration=6" -F "size=16:9" `
  -F "input_reference=@./lake.png;type=image/png"
```

拿到 `id` 后继续第 2.2 节。提交中断时用上面的上传编号调用 `GET /v1/videos/submission`。文件名和 multipart 边界不参与防重。重发要保持文件字节、MIME、素材顺序和生成参数一致。

### 3.2 字段名、顺序与上限

| 素材 | multipart 文件字段 | JSON 数组字段 | 支持的格式 |
|---|---|---|---|
| 图片 | `input_reference`、`reference_image`、`image`、`images` | `images` | JPEG、PNG、GIF、WebP、HEIC、HEIF、AVIF |
| 视频 | `video`、`videos` | `videos` | MP4、MOV、WebM、3GP |
| 音频 | `audio`、`audios` | `audios` | MP3、WAV、M4A、OGG、FLAC、AAC、Opus |
| 文档 | `file`、`files` | `files` | PDF、DOC、DOCX |

- 每条视频合计最多 **10 份**，每份最多 **40 MiB**，解码后合计最多 **100 MiB**。每份参考视频最长 **120 秒**，服务需要能读出片长。网关也可能限制请求体体积。
- 多张图片重复填写 `images` 即可，也接受 `images[]`。普通文本字段如 `prompt`、`duration` 只填一次。JSON 参考图用 `images`，表单专用的 `input_reference` 请用于文件上传。
- 默认合并顺序为图片组、视频组、音频组、文档组。组内保留顺序。编辑模式把视频提前。提示词里的编号按类型独立计算，例如第 2 张图用 `@Image2`，第 1 个视频仍用 `@Video1`，首个音频用 `@Audio1`。
- 上传文件时优先声明实际 MIME，例如 `image/png`、`video/mp4`、`audio/mpeg`。服务对通用二进制类型尝试识别文件头。JSON 素材地址需允许服务器直接读取，临时地址需留足校验时间。

### 3.3 编辑原视频或从结尾续拍

下面的表单把视频作为底片，用图片指定配色。多张图片时继续追加 `-F 'images=@…'`。

```bash
EDIT_KEY="$(python -c 'import uuid; print(uuid.uuid4())')"
printf '保存编辑编号：%s\n' "$EDIT_KEY"
curl -sS "$ORIGIN/v1/videos" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Idempotency-Key: $EDIT_KEY" \
  -F 'video_mode=edit' -F 'duration=6' \
  -F 'videos=@./source.mp4;type=video/mp4' \
  -F 'images=@./palette.jpg;type=image/jpeg' \
  -F 'prompt=编辑 @Video1，保留动作与构图，色调参考 @Image1，改为傍晚暖光。'
```

远程素材可以直接提交 JSON。以下请求体都发到 `POST /v1/videos`，把示例域名替换成真实可访问的地址。

单图作为起始画面。

```json
{
  "model": "muse-video",
  "prompt": "以参考图为第一帧，保持构图，镜头缓慢向前，树叶随风摆动",
  "images": ["https://assets.example.com/start.jpg"],
  "duration": 8,
  "size": "9:16"
}
```

多参考图按顺序指定用途，避免把人物设定图误当首帧。

```json
{
  "prompt": "@Image1 用于场景构图，@Image2 用于服装配色。人物从左侧走入场景，镜头固定。",
  "images": ["https://assets.example.com/scene.jpg", "https://assets.example.com/outfit.png"],
  "duration": 10,
  "aspect_ratio": "16:9"
}
```

续拍视频。编辑已有内容时将 `video_mode` 改为 `edit`，同时明确希望修改和保留的内容。

```json
{
  "prompt": "承接参考视频的最后一个镜头，继续跟拍小船穿过石桥。",
  "videos": ["https://assets.example.com/previous.mp4"],
  "video_mode": "extend",
  "duration": 6,
  "size": "16:9"
}
```

<a id="params"></a>

## 4. 视频参数与等待时间

| 字段 | 类型 | 规则 |
|---|---|---|
| `prompt` | 字符串，必填 | 去除首尾空格后需有内容。描述主体、动作、镜头、风格、声音及素材用途 |
| `model` | 字符串 | 默认 `muse-video`，也可填 `muse-video-2.0` |
| `duration` | 整数秒 | 推荐 4–30。视频 API 省略时默认 6 秒。显式传 0 按默认处理，其他越界整数会收紧到边界 |
| `seconds` | 整数秒 | 时长兼容字段。与 `duration` 同传时必须一致 |
| `size` | 字符串 | 推荐直接传 `16:9`、`9:16`、`21:9`、`4:3`、`3:4`、`1:1` 之一。`1280x720` 等宽高值会映射至最接近的支持比例 |
| `aspect_ratio` | 字符串 | 优先解析此字段，再尝试 `size`。两者择一传入，读取回执 `size` 核对归一化结果 |
| `resolution` | 字符串 | 画质描述，精确像素需以成片属性为准 |
| `video_mode` | 字符串 | 视频编辑用 `edit`，续拍用 `extend`，省略时按实际素材和描述处理 |
| `images`、`videos`、`audios`、`files` | 数组 | 每项使用可访问的素材 URL 或完整 Data URL，见第 3 节 |
| `reference_image`、`image_url`、`image` | 单个素材 | 兼容旧客户端。单图选一个字段，与非空 `images` 同传会报 400 |
| `batch` | 字符串 | 最多 60 字符。指定批次可按镜头管理 |
| `shot` | 整数 | 1–99999，指定时必须有批次。只传批次则按现有最大镜头号顺排 |
| `retake_of` | 字符串 | 原任务 ID，最长 64 字符。需要匹配原批次和镜头号 |
| `request_id` | 字符串 | 防重复提交编号的 JSON 写法，最长 256 字符，推荐使用请求头 |
| `timeout` | 整数秒 | 服务端生成时限，建议省略。显式传入会关闭默认的延迟成片附加核对，负数报 400 |
| `extra` | 字符串 | 补充创作要求，关键约束优先写在 `prompt` |

`duration` 控制期望片长，`timeout` 控制服务端等待，`wait` 控制单次查询。默认生成时限按片长和服务配置决定，4–12 秒、13–20 秒、21–30 秒分别至少为 420、600、840 秒。排队另计，默认策略还可能核对延迟出现的附件。客户端达到自己的等待上限后，保存任务号以便稍后继续查询。

| 在哪里设时间 | 示例 | 到期后该做什么 |
|---|---|---|
| 想生成的视频长度 | 请求体 `duration: 10` | 结束后读 `quality.actual_seconds` 核实片长 |
| 服务端执行时限 | 通常省略 `timeout` | 读服务端的终态和 `next_action`。确实要自定义时传正整数 |
| 单次长轮询时长 | 查询参数 `wait=20` | 仍在排队或执行就继续 GET |
| 客户端读取超时 | 为上述查询设置 35 秒 | 网络超时后恢复查询原 ID |
| 业务等待上限 | 例如 30 分钟 | 退出当前等待，持久化 ID，稍后续查 |

<a id="batch"></a>

## 5. 分镜批量提交、中断续交与补拍

先区分三个容易混淆的操作。

| 目的 | 路径 | 识别依据 |
|---|---|---|
| 找回同一次提交 | `GET /v1/videos/submission` | 原提交编号 |
| 一批镜头只补空位 | `POST /v1/videos/batch/resume` | 原批次名与镜头号 |
| 已占用的镜头再拍一版 | `POST /v1/videos`，带 `retake_of` | 原批次、镜头号、原任务 ID、新提交编号 |

### 5.1 用控制台恢复分镜

打开[创作控制台](https://museapi.lovie.me/console)，进入视频创作，展开“批量导入分镜”。换设备后按下面的顺序操作。

1. 填写原批次名、时长、画幅和**原起始镜头号**。留空会从该批次最大镜头号后追加。
2. 粘贴原清单，每行一个镜头，顺序与最初提交时一致。假设原来从第 5 镜开始，则第一行仍对应第 5 镜。删除中间一行会使后面的镜头号前移。
3. 点击“预览分镜”，核对已有镜头状态和待提交数量。确认后仅提交空缺项。要处理失败、缺文件或偏短成片，去[任务中心](https://museapi.lovie.me/console#tasks)核对原任务。
4. 镜头编号不连续或每镜头参数不同，直接使用下面的 JSON 清单，逐条指定 `shot`。

### 5.2 第一次调用只预览

将下面的内容保存为 UTF-8 文件 `shots.json`。实际项目请换成自己的批次与提交编号。每个批次请求接受 1–30 项，`shot` 必填且同一清单内互不重复。示例刻意保留了已完成的镜头，以便演示续交。

```json
{
  "batch": "湖边短片-第一集",
  "dry_run": true,
  "shots": [
    {"shot": 1, "request_id": "lake-e01-s01-v1", "prompt": "清晨湖面远景", "duration": 6},
    {"shot": 2, "request_id": "lake-e01-s02-v1", "prompt": "木船划入画面", "duration": 8},
    {"shot": 3, "request_id": "lake-e01-s03-v1", "prompt": "桨尖激起水花", "duration": 4},
    {"shot": 4, "request_id": "lake-e01-s04-v1", "prompt": "小船靠岸", "duration": 6}
  ]
}
```

```bash
curl -sS "$ORIGIN/v1/videos/batch/resume" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Content-Type: application/json" \
  --data-binary @shots.json
```

`dry_run` 默认为 `true`，只接受 JSON 布尔值。预览会校验清单结构、提示词、镜头号及部分参数，实际受理时才完整处理素材。各项沿用单条视频的 JSON 参数，`batch` 统一写在外层。按镜头保存独立 `request_id`，批量路由从每一项读取该编号。

假设前三条依次已完成、正在生成、失败待核实，第四条从未提交，预览会得到这样的结果。全新批次通常每项都是 `submit`。

```json
{
  "batch": "湖边短片-第一集",
  "dry_run": true,
  "shots": [
    {"shot": 1, "id": "task_example01", "status": "completed", "action": "skip"},
    {"shot": 2, "id": "task_example02", "status": "processing", "action": "skip"},
    {"shot": 3, "id": "task_example03", "status": "failed", "action": "review"},
    {"shot": 4, "status": "missing_shot", "action": "submit"}
  ]
}
```

### 5.3 确认空位后提交

把 `shots.json` 中的 `"dry_run": true` 改为 `"dry_run": false`，再次执行相同命令。**这一步会生成视频并使用额度。** 服务会重新读取当前任务，按清单顺序受理。上例中只有第 4 镜会新建任务。受理顺序与实际完成顺序可能不同。

| `action` | 常见 `status` | 应用需要做的事 |
|---|---|---|
| `submit` | `missing_shot` | 预览发现空位，等待用户确认 |
| `accepted` | `queued` 等 | 立即保存该镜头的 `id`，进入单条查询流程 |
| `skip` | `queued`、`processing` | 已在运行，恢复查询原 ID |
| `skip` | `completed` | 已有成片，取详情检查片长和文件。历史任务清除后需到媒体库核对存档 |
| `review` | `failed`、`missing` | 有记录但失败或缺文件，先复核再决定补拍 |
| `review` | `error` | 读取这一项的 `code` 和 `message`，定位参数错误、冲突或拥堵 |
| `deferred` | `not_submitted` | 前面的空位遇到 429 或 503，后续空位暂缓。等待后用原清单重新预览 |

**批量返回 HTTP 200 也要遍历全部 `shots`。** 例如第 4 镜返回 `review/error` 且 `code=429` 时，第 5 镜可能返回 `deferred`，前 3 镜的已有任务仍可查询。中途网络断开时，先恢复 `dry_run: true` 重查整份清单，保留已受理编号。

服务按批次和镜头号判断占位，修改提示词也会沿用已有记录。存在多个版本时，执行中的版本优先显示。其余情况优先采用已选版本，再找有文件的成功版本。任务记录清除后，媒体库里保留的镜头仍可占位。两类记录都清除后，调用方应先核对自己的交付清单，避免把已交付的镜头当成空位。

### 5.4 单独补拍一版

假设已经核实第 3 镜确实需要重拍。向 `POST /v1/videos` 发送下面的 JSON，替换示例任务 ID，使用新的提交编号，完整提供这次需要的素材和参数。补拍会额外使用生成额度。

```json
{
  "batch": "湖边短片-第一集",
  "shot": 3,
  "retake_of": "task_example03",
  "request_id": "lake-e01-s03-v2",
  "prompt": "特写桨尖入水，保留水花，画面稳定",
  "duration": 4,
  "size": "16:9"
}
```

若同一镜头正在生成、原任务归属不符，或直接占用已有编号且未指定补拍，单条接口返回 409。批量清单内填写 `retake_of` 会被拒绝。可在[任务中心](https://museapi.lovie.me/console#tasks)比对版本、选择成片并按镜头顺序下载。

<a id="retry"></a>

## 6. 请求中断后从哪里继续

| 最后保存的信息 | 恢复动作 |
|---|---|
| 只有提交编号 | 用原编号查 `/v1/videos/submission` |
| 已经拿到任务 ID | 查 `/v1/videos/{id}`，包括查询连接曾经超时的情况 |
| 有批次名和原始清单 | 按[批次预览](#batch)核对每一项 |
| 已下载部分文件 | 对原任务 `/content` 发起[断点续传](#download) |
| 只有失败状态和 `verify_result` | 有限次复查详情，核对媒体库和已有文件回执 |

### 6.1 提交后没收到任务 ID

将 `REQUEST_ID` 设为该次提交的原编号。若用第 3.1 节的 Bash 示例上传，先执行 `REQUEST_ID="$UPLOAD_KEY"`。即使创建时使用 JSON 字段 `request_id`，找回时也把相同值放进请求头。

```bash
curl -sS -i "$ORIGIN/v1/videos/submission" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Idempotency-Key: $REQUEST_ID"
```

1. 返回 200 时保存 `id`，继续查询 `GET /v1/videos/{id}`。
2. 返回 404 时可能仍在校验素材。短暂退避后再查，例如间隔 2、5、10 秒。核对原记录是否被清除。
3. 确认是刚提交的同一笔业务、历史记录未清理且确需重发时，沿用原编号和原请求体。若原任务已清除，先查业务存档和媒体库。
4. 已有任务 ID 时直接查 ID。断网、查询超时、下载失败均先重试对应的 GET。

### 6.2 业务端如何保存编号

- 视频支持 `Idempotency-Key`、`X-Idempotency-Key` 或 JSON `request_id`。同传时值要一致。推荐随机 UUID，每个新任务唯一，最长 256 字符。
- 首次 POST 前持久化业务单号、提交编号和原请求参数。收到回执后补写任务 ID。重启后优先恢复查询。
- 参数比较包含素材地址、时长、批次等。把 `duration` 改成 `seconds` 或更换签名 URL 也可能触发 409。重试时沿用同一份请求体。
- 同编号、同参数在任务记录存在时返回原任务，包括已经失败的任务。若要有意重新创作，需要新编号。未传编号时，服务按独立提交处理。
- 批量业务维护一个待提交队列。收到 429 时先读取 `Retry-After`，暂停新增请求，已有 ID 继续查询。应用只重试受影响的一项，避免整批重发。

<a id="status"></a>

## 7. 判断能否交付

先检查 HTTP 状态码，成功时看 `status`，最后检查 `next_action`、`quality` 和文件可用性。HTTP 200 也可能返回一条失败任务。

| `status` | 含义 | 调用方动作 |
|---|---|---|
| `queued` | 已受理，等待执行 | 保存任务 ID，等待查询 |
| `processing` | 正在处理 | 查询原任务。`progress` 表示观测到的阶段，40 表示已观察到回复，无法据此推算剩余百分比 |
| `completed` | 任务已生成结果 | 检查片长及文件，再决定交付 |
| `failed` | 本次处理已结束并记录异常 | 读取 `error_code`、`next_action`，保留任务 ID |

| `next_action` | 可能伴随的字段 | 处理建议 |
|---|---|---|
| `poll` | `poll_after` | 继续查原 ID |
| `download` | `content_url` | 下载，严格片长业务仍要检查 `quality.status` |
| `review_duration` | `warning_code=duration_mismatch` | 成片可取，先放入待复核区 |
| `check_file` | `error_code=file_missing` | 检查文件清理、原下载记录和媒体库 |
| `verify_result` | `error_code=result_unconfirmed` | 先复查同一个任务及媒体库。有唯一有效回执且文件校验通过时，查询可恢复结果 |
| `retry_later` | `error_code=queue_timeout` | 服务记录排队超时。确认旧任务已终止且未开始，决定重新生成时使用新编号 |
| `check_input` | `error_code=request_rejected` | 复核提示词、素材及参数 |
| `inspect_error` | `error_code=generation_failed` | 记录任务 ID 和脱敏错误信息，转人工排查 |

### 7.1 实际片长异常示例

下例摘自部署上的真实查询，ID 和 URL 已替换，字段已精简。

```json
{
  "id": "task_0123456789abcdef0123",
  "status": "completed",
  "progress": 100,
  "next_action": "review_duration",
  "warning_code": "duration_mismatch",
  "content_url": "/v1/videos/task_0123456789abcdef0123/content",
  "quality": {
    "requested_seconds": 22,
    "actual_seconds": 13.0,
    "difference_seconds": -9.0,
    "status": "short"
  }
}
```

`difference_seconds = actual_seconds - requested_seconds`。偏差绝对值 **大于 0.5 秒** 触发 `short` 或 `long`，其余可比较结果为 `match`。`unknown` 表示缺少可用的请求时长或片长信息。需要精确交付时，只有 `match` 且文件可下载的任务自动通过，其他状态留给复核。片长符合要求仅说明时长达标，画面、声音和分辨率需另行验收。

### 7.2 结果待核实示例

```json
{
  "status": "failed",
  "progress": 40,
  "next_action": "verify_result",
  "error_code": "result_unconfirmed"
}
```

这时停止常规高频查询，保留任务 ID，稍后有限次复查。查详情、用原提交编号找回以及直接取片时，服务可根据唯一且归属正确的文件回执核对大小和哈希。恢复成功的详情可见 `recovered: true`。若已生成文件但服务暂时未取回，立即新建任务可能重复消耗额度。

### 7.3 怎么读时间

| 字段 | 含义，单位秒 |
|---|---|
| `queue_elapsed` | 等待执行资源的时间 |
| `elapsed` | 处理时间 |
| `total_elapsed` | 从任务创建到结束的总耗时 |
| `phase_seconds.prepare` | 本次尝试开始至进入附件等待 |
| `phase_seconds.first_reply` | 开始等待至首次观察到回复 |
| `phase_seconds.await_media` | 首次回复至发现视频卡片、打开预览或发现可取文件 |
| `phase_seconds.preview_to_source` | 发现预览至找到可读取的视频源 |
| `phase_seconds.save` | 找到视频源至文件写入发布 |

阶段字段按实际记录返回。缺失值显示为「未知」。多次尝试时阶段数据取成功的一次或最后一次，阶段和不一定等于总耗时。`await_media` 同时可能包含上游排队、渲染和附件发布延迟。诊断中的 `stalled` 表示连续约 180 秒未观察到新进展，仍应以任务状态决定是否结束。可对照[视频耗时看板](https://museapi.lovie.me/console#video-latency)。

下面是第 2 节那条 11 秒成片的阶段记录，数值单位为秒。这次首次回复只花了 3.234 秒，随后等到媒体出现花了 91.435 秒。客户端可以据此显示“已收到回复，正在等待成片”。

```json
{
  "phase_seconds": {
    "prepare": 7.468,
    "first_reply": 3.234,
    "await_media": 91.435,
    "preview_to_source": 6.0,
    "save": 0.172
  }
}
```

<a id="download"></a>

## 8. 大文件下载与断点续传

先检查 `status`、`next_action` 和 `quality`。正常完成时，优先用鉴权的 `/content` 下载。以下示例以 MP4 为例，WebM、MOV 按响应的 `Content-Type` 选择文件扩展名。

```bash
curl -fsSI "$ORIGIN/v1/videos/$TASK_ID/content" \
  -H "Authorization: Bearer $MUSE2API_KEY"

curl -fS --retry 2 -C - "$ORIGIN/v1/videos/$TASK_ID/content" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -o "$TASK_ID.mp4.part" && mv "$TASK_ID.mp4.part" "$TASK_ID.mp4"
```

`-C -` 从已有临时文件的长度继续读取。每个任务使用独立文件名。若自行实现分段读取，发送 `Range: bytes=0-127`，正常返回 206 和 `Content-Range`。服务端返回 200 时从头覆盖临时文件，避免把整片追加两遍。416 时核对文件长度和请求区间。

详情中的 `content_url` 通常是 `/v1/videos/…/content`，相对站点根地址解析。其他兼容字段包括 `url`、`video.url`、`result.url`。只对本服务的鉴权地址发送密钥。下载后检查文件大小及播放器可读性。

服务会定期清理历史媒体。交付后尽早保存到业务自己的存储。清除任务记录会使基于原任务 ID 的查询、取片和提交编号找回失效。已有文件可到[媒体库](https://museapi.lovie.me/console#media)核对。

<a id="python"></a>

## 9. Python 可运行示例

保存为 `muse_video.py`。使用 Python 3 和 `requests`。脚本提供五个独立命令。`submit` 使用文字描述生成视频，`upload` 同时上传本地素材，两者均先打印提交编号，`find` 找回 ID，`watch` 查询到终态，`download` 显式下载。查询期间遇到短暂网络异常时只重试查询。示例将待核实文件保存到带 `review` 的文件名。

```python
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote
import requests

ROOT = "https://museapi.lovie.me/v1/videos"
AUTH = {"Authorization": "Bearer " + os.environ["MUSE2API_KEY"]}

def decode(response):
    if not response.ok:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = "请检查网关和接口地址"
        raise SystemExit(f"HTTP {response.status_code} {message}")
    return response.json()

def task_url(task_id):
    return ROOT + "/" + quote(task_id, safe="")

def watch(task_id):
    deadline = time.monotonic() + 1800
    failures = 0
    while time.monotonic() < deadline:
        retry_after = ""
        try:
            r = requests.get(task_url(task_id), headers=AUTH,
                             params={"wait": 20}, timeout=(10, 35))
            if r.status_code in {429, 500, 502, 503, 504}:
                retry_after = r.headers.get("Retry-After", "")
                raise requests.Timeout("临时查询错误")
            row = decode(r)
        except (requests.Timeout, requests.ConnectionError):
            failures += 1
            if failures >= 5:
                raise SystemExit(f"查询中断，稍后运行 watch {task_id}")
            delay = int(retry_after) if retry_after.isdecimal() else min(2 ** failures, 20)
            if time.monotonic() + delay >= deadline:
                break
            time.sleep(max(1, delay))
            continue
        failures = 0
        print(row["status"], row.get("next_action"), row.get("quality"), flush=True)
        if row["status"] not in ("queued", "processing"):
            return row
        time.sleep(1)
    raise SystemExit(f"本次等待结束，可继续运行 watch {task_id}")

def download(task_id):
    row = decode(requests.get(task_url(task_id), headers=AUTH, timeout=20))
    if row.get("status") != "completed" or row.get("next_action") not in ("download", "review_duration"):
        raise SystemExit(str(row.get("next_action") or row["status"]))
    quality = row.get("quality") or {}
    review = row["next_action"] == "review_duration" or quality.get("status") != "match"
    with requests.get(task_url(task_id) + "/content", headers=AUTH,
                      stream=True, timeout=(10, 90)) as r:
        r.raise_for_status()
        mime = r.headers.get("Content-Type", "").split(";")[0]
        ext = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov"}.get(mime)
        if not ext or r.status_code != 200:
            raise SystemExit("未取得完整视频响应")
        target = Path(Path(task_id).name + (".review" if review else "") + ext)
        part = target.with_suffix(ext + ".part")
        with part.open("wb") as out:
            for block in r.iter_content(256 * 1024):
                out.write(block)
        length = r.headers.get("Content-Length")
        if not part.stat().st_size or (length and part.stat().st_size != int(length)):
            raise SystemExit("文件长度异常，可重新执行 download")
        part.replace(target)
        print("已保存", target, quality)

def main():
    if len(sys.argv) < 3 or (sys.argv[1] == "upload" and len(sys.argv) != 4):
        raise SystemExit("用法: submit 提示词 | upload 提示词 文件路径 | find 提交编号 | watch 任务ID | download 任务ID")
    cmd, value = sys.argv[1:3]
    if cmd in ("submit", "upload"):
        key = str(uuid.uuid4())
        print("请保存提交编号", key, flush=True)
        body = {"model": "muse-video", "prompt": value, "duration": 6, "size": "16:9"}
        try:
            headers = {**AUTH, "Idempotency-Key": key}
            if cmd == "upload":
                import mimetypes
                path = Path(sys.argv[3])
                mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                with path.open("rb") as file:
                    files = {"input_reference": (path.name, file, mime)}
                    r = requests.post(ROOT, headers=headers, data=body, files=files, timeout=(10, 120))
            else:
                r = requests.post(ROOT, headers=headers, json=body, timeout=(10, 90))
        except requests.RequestException:
            raise SystemExit(f"提交结果待确认，请运行 find {key}")
        if r.status_code >= 500:
            raise SystemExit(f"网关异常，请运行 find {key}")
        print("任务 ID", decode(r)["id"])
    elif cmd == "find":
        r = requests.get(ROOT + "/submission", headers={**AUTH, "Idempotency-Key": value},
                         timeout=20)
        print("任务 ID", decode(r)["id"])
    elif cmd == "watch":
        row = watch(value)
        print("下一步", row.get("next_action"), row.get("error_code"), row.get("phase_seconds"))
    elif cmd == "download":
        download(value)
    else:
        raise SystemExit("命令应为 submit、upload、find、watch 或 download")

if __name__ == "__main__":
    main()
```

先执行 `python -m pip install requests`。前两行是不同的生成操作，按需选择。缺少任务 ID 时使用 `find`，已有 ID 时直接运行 `watch` 或 `download`。

```text
python muse_video.py submit "湖面上白帆缓缓驶过"
python muse_video.py upload "镜头推近湖边的小船" ./lake.png
python muse_video.py find 原提交编号
python muse_video.py watch 完整任务ID
python muse_video.py download 完整任务ID
```

<a id="node"></a>

## 10. Node.js 可运行示例

保存为 `muse.mjs`，使用支持内置 `fetch` 和 `AbortSignal.timeout` 的 Node.js 环境。`node muse.mjs watch 任务ID` 可独立运行。`node muse.mjs submit "镜头描述"` 会创建新任务并等待结果。请求中断时可用 `node muse.mjs find 原提交编号` 找回，命令成功后对同一 ID 继续 `watch`。

```javascript
import { randomUUID } from "node:crypto";

const base = "https://museapi.lovie.me/v1/videos";
const [, , command, value] = process.argv;
const key = process.env.MUSE2API_KEY;
if (!key || !value || !["submit", "find", "watch"].includes(command)) {
  throw new Error("配置 MUSE2API_KEY 并指定 submit、find 或 watch 及对应参数");
}

async function request(path, options = {}) {
  const response = await fetch(base + path, {
    method: options.body ? "POST" : "GET",
    headers: {
      Authorization: "Bearer " + key,
      ...(options.id ? { "Idempotency-Key": options.id } : {}),
      ...(options.body ? { "Content-Type": "application/json" } : {})
    },
    body: options.body ? JSON.stringify(options.body) : undefined,
    signal: AbortSignal.timeout(options.body ? 90000 : 35000)
  });
  if (!response.ok) {
    const retry = response.headers.get("retry-after");
    throw new Error("HTTP " + response.status + (retry ? "，建议等待 " + retry + " 秒" : ""));
  }
  return response.json();
}

let taskId = value;
if (command === "submit") {
  const id = randomUUID();
  console.log("请保存提交编号", id);
  const ack = await request("", {
    id,
    body: { model: "muse-video", prompt: value, duration: 6, size: "16:9" }
  });
  taskId = ack.id;
} else if (command === "find") {
  taskId = (await request("/submission", { id: value })).id;
}

console.log("任务 ID", taskId);
const end = Date.now() + 1800000;
while (true) {
  if (Date.now() >= end) throw new Error("稍后继续 watch " + taskId);
  const t = await request("/" + encodeURIComponent(taskId) + "?wait=20");
  console.log(t.status, t.next_action, t.quality, t.error_code);
  if (["queued", "processing"].includes(t.status)) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    continue;
  }
  if (t.status === "completed" && t.content_url && t.next_action !== "check_file") {
    const ready = t.next_action === "download" && t.quality?.status === "match";
    console.log(ready ? "可交付" : "需复核", new URL(t.content_url, base).href);
  }
  break;
}
```

脚本打印的下载地址需要附带鉴权。保存文件可以直接使用第 8 节的命令。后端处理大文件时采用流式写盘，避免一次性将完整视频读入内存。

<a id="image"></a>

## 11. 图片生成与编辑

| 方法与路径 | 输入与输出 |
|---|---|
| `POST /v1/images/tasks` | 推荐异步入口，接受 `Idempotency-Key`，正常受理返回 202 与 `id` |
| `GET /v1/images/tasks/{id}` | 读取任务状态，完成后读取 `data[0]` |
| `POST /v1/images/generations` | 默认同步返回图片，JSON 中加入 `"async": true` 可获取异步任务 |
| `POST /v1/images/edits` | 参考图编辑，支持 multipart 表单及 JSON，支持异步模式 |

`prompt` 必填。模型默认 `muse-image`。建议每次请求一张图，`n` 传 1。`response_format` 支持 `url`（默认）和 `b64_json`。`size` 或 `aspect_ratio` 用于指定比例。图片 `timeout` 若显式提供，范围为 1–600 秒。

### 11.1 异步生图

```bash
IMAGE_REQUEST_ID="$(python -c 'import uuid; print(uuid.uuid4())')"
curl -sS "$ORIGIN/v1/images/tasks" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Idempotency-Key: $IMAGE_REQUEST_ID" \
  -H "Content-Type: application/json" \
  --data '{"model":"muse-image","prompt":"白瓷茶杯，窗边自然光，产品摄影","size":"1:1","n":1,"response_format":"url"}'
```

```bash
IMAGE_ID='替换为图片任务ID'
curl -sS "$ORIGIN/v1/images/tasks/$IMAGE_ID" \
  -H "Authorization: Bearer $MUSE2API_KEY"
```

仍在处理中时隔几秒再查。完成后 URL 模式读取 `data[0].url`，Base64 模式读取 `data[0].b64_json`。图片防重通过 `/v1/images/tasks` 路径传提交编号。`/v1/videos/submission` 仅用于视频。

### 11.2 同步生图与上传参考图

```bash
curl -sS "$ORIGIN/v1/images/generations" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Content-Type: application/json" \
  --data '{"model":"muse-image","prompt":"月光下的灯塔，水彩插画","size":"3:4"}'
```

```bash
curl -sS "$ORIGIN/v1/images/edits" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -F 'model=muse-image' \
  -F 'image=@reference.png' \
  -F 'prompt=保留主体轮廓，把背景改为清晨森林' \
  -F 'size=1:1' \
  -F 'async=true'
```

上传前将 `reference.png` 换成本地文件。由 curl 生成 multipart 边界。多图重复提供 `image` 字段，或使用 JSON 的 `images` 数组。同步调用若被网关中断，先去任务中心和媒体库核对结果，后续长任务优先使用异步入口。

<a id="chat"></a>

## 12. 文本对话与流式响应

### 12.1 Chat Completions

```bash
curl -sS "$ORIGIN/v1/chat/completions" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Content-Type: application/json" \
  --data '{"model":"muse-spark","messages":[{"role":"system","content":"用简洁中文回答。"},{"role":"user","content":"写一条湖边日出的镜头描述。"}],"stream":false}'
```

普通响应读取 `choices[0].message.content`。多轮对话将需要的历史消息加入 `messages`，按顺序传入。需要逐段显示时使用下例。

```bash
curl -N -sS "$ORIGIN/v1/chat/completions" \
  -H "Authorization: Bearer $MUSE2API_KEY" \
  -H "Content-Type: application/json" \
  --data '{"model":"muse-spark","messages":[{"role":"user","content":"写三句镜头描述。"}],"stream":true}'
```

流式响应按 SSE 事件读取 `data:`，将 `choices[0].delta.content` 追加到输出。跳过没有正文的片段和空 `choices`，遇到 `[DONE]` 结束。网络分块与 SSE 事件边界可能不同，先缓冲至完整事件再解析。

### 12.2 其他消息格式

下表列出两个兼容入口的最小 JSON 请求。沿用相同的鉴权和 `Content-Type`，按各自协议解析响应。

| 接口 | 最小请求体 |
|---|---|
| `POST /v1/responses` | `{"model":"muse-spark","input":"用一句话介绍分镜","stream":false}` |
| `POST /v1/messages` | `{"model":"muse-spark","max_tokens":512,"messages":[{"role":"user","content":"你好"}],"stream":false}` |

| 接口 | 非流式取文本 | SSE 增量 | SSE 结束 |
|---|---|---|---|
| Chat Completions | `choices[0].message.content` | `choices[0].delta.content` | `[DONE]` |
| Responses | 遍历 `output[].content[]` 中 `type=output_text` 的 `text` | `response.output_text.delta` 的 `delta` | `response.completed` |
| Messages | 遍历 `content[]` 中 `type=text` 的 `text` | `content_block_delta` 的 `delta.text` | `message_stop` |

Responses 和 Messages 以文本输出为主。需要结构化工具调用的客户端应先验证协议能力。若流在结束事件前断开，请保留已收到的内容并标为未完整接收。

<a id="troubleshooting"></a>

## 13. HTTP 错误、重试与验收

`/v1` 的应用层 HTTP 错误通常包含 `error.message`、`error.type` 和 `error.code`。代理层也可能返回文本或 HTML，先检查状态及 `Content-Type`。任务查询成功时的 `error` 可能是字符串，按任务状态和顶层 `error_code` 处理。

| HTTP 状态 | 常见场景 | 下一步 |
|---|---|---|
| 200 / 202 | 请求已处理或任务已受理 | 读取具体业务状态 |
| 206 | 成功返回部分文件 | 验证 `Content-Range` 后写入正确位置 |
| 400 / 422 | 素材冲突、参数类型错误、时长字段不一致、`wait` 越界 | 修正参数，确认是否已有任务 ID |
| 401 / 403 | 鉴权问题、网关限制 | 查密钥、服务地址、请求头与权限 |
| 404 | 编号尚未找到、任务清除、文件未就绪或已清理 | 区分查提交、查任务、查文件三个路径 |
| 405 | 请求方法错误，如对 `/v1/videos` 使用 GET | 创建用 POST，查询时在路径追加任务 ID |
| 409 | 提交编号复用且参数变化、镜头号冲突、补拍冲突 | 核对原请求体、批次和镜头号 |
| 413 | 请求体过大 | 减少内联素材体积，检查代理限制 |
| 415 | 视频请求的 Content-Type 不支持 | 按 JSON 或 multipart 发送，表单边界由客户端库生成 |
| 429 | 提交拥堵或队列已满 | 遵守 `Retry-After`，控制并发，保留编号 |
| 500 / 502 / 503 / 504 | 应用异常、网关超时、服务暂不可用 | GET 可限次退避重试。POST 结果不确定时先找回原任务 |

### 13.1 接入验收

| 检查项 | 通过条件 |
|---|---|
| 连通性 | `GET /v1/models` 返回 200 和模型 ID，未带密钥时返回 401 |
| 已有成片 | 查详情能识别 `download`，HEAD 返回文件类型，Range 返回 206 和正确区间 |
| 片长偏差 | `completed + review_duration` 进入待复核，业务端保留原文件 |
| 失败待核实 | `verify_result` 停止常规轮询并保存原 ID |
| 批量预览 | `dry_run: true` 仅返回镜头动作，原记录数量保持一致 |
| 中断恢复 | 对同一份清单再次预览，已受理任务保留原 ID，只有空位允许续交 |
| 带文件提交 | 有生成额度时，使用有效素材提交一次。相同编号、文件和参数再次提交应返回相同任务 ID，修改内容后应返回 409 |

排查时请提供脱敏的业务编号、任务 ID、请求时间、HTTP 状态、`status`、`next_action`、错误码、请求与实测时长、阶段耗时。批量调用再附上镜头号和 `action`。日志中请移除密钥、带签名的素材地址、完整提示词和文件内容。

### 13.2 本版核对范围

正式站点已核对模型列表、已有视频成功和失败详情、分段读取及批量预览。文件上传参数校验与 HEAD 取片在部署验收中通过。偏短成片案例取自历史查询。批量混合状态、相同文件换名后的防重和重复续交使用隔离测试验证。新建视频、实际续交、图片和对话的请求格式依据当前服务端实现，本次文档核对未发起付费生成。
