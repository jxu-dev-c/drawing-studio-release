# Cloudflare 与家用 Mac 部署

工作台使用一个新的一级子域名。浏览器始终请求同一个 HTTPS 主机。Workers 只提供构建后的网页文件，具名 Tunnel 把动态请求送至 Mac 上唯一的 Uvicorn 进程。系统服务独立于桌面登录。保留原有 Docker、本机开发与 Android 启动方式。

## 1. 准备工作台

1. 在已启用 Zero Trust 的免费区域内准备一个未使用的主机名。先配置下文的 Access 应用，再创建代理 DNS 记录。使用单独的远程管理 Tunnel，保管好连接令牌。只为工作台创建指向该 Tunnel 的代理 CNAME。另一个供程序使用的域名留到 #3 开放。
2. 配置 Tunnel 的第一个 ingress 为工作台主机，服务为 `http://127.0.0.1:8790`，保留原始 Host，开启 **Protect with Access**，填入团队名和工作台应用的 AUD。末条规则返回 `http_status:404`。禁止局域网监听和路由器端口映射。只在本机防火墙上允许必要的出站连接。
3. 在该主机启用 HTTPS、WebSockets，动态路径设置为绕过缓存。不要设置 Cache Everything。用无痕窗口验证媒体在退出后无法读取。避免在 URL、日志和截图中暴露令牌、邮箱、真实域名或 OAuth 授权码。
4. 将 Google Web 客户端登记的隐私页设为 `https://<host>/privacy`，回调为同一主机下的 `/api/oauth/colab/callback` 和 `/api/oauth/drive/callback`。发布 OAuth 应用以免使用测试期短效授权。凭据单独传输。

在开发机的干净工作树中构建。把 `DRAWING_HOST` 设置为真实主机名，不带协议和路径。命令使用已登录的 Cloudflare CLI，建议在公网部署前先检查 dry run 中的路径。

```sh
npm --prefix web ci
npm --prefix web run build
cd ops/cloudflare
export DRAWING_HOST=studio.example.org
npx --yes cf@1.4.0 deploy ../../web/dist --dry-run
npx --yes cf@1.4.0 deploy ../../web/dist
```

[路由](https://developers.cloudflare.com/workers/configuration/routing/routes/)只匹配首页、图标、manifest、隐私页与前端资源。访问首页请使用 `/`，避免为首页附加查询参数。两个 workers.dev 入口均禁用。不要把整个域名绑定成 Worker 自定义域。这样 `/api/*`、`/comfy/*` 和 `/v1/*` 均经 Tunnel，无 Worker 函数调用。[纯静态请求免费](https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/)。

## 2. 配置私有备份

在独立保管恢复密钥的可信设备上执行一次 `age-keygen -o backup.agekey`，再执行 `age-keygen -y backup.agekey > recipient`。离线保存私钥和副本。**只有公钥文件 recipient 上传到 Mac。** 丢失私钥将无法恢复备份。

使用全新、私有的 R2 Standard 存储桶，禁用公开域名。为它单独创建仅限本桶的 [Object Read & Write 令牌](https://developers.cloudflare.com/r2/api/tokens/)。将桶名单独写入 `bucket`，按 [R2 的 rclone 配置](https://developers.cloudflare.com/r2/examples/rclone/)生成名为 `r2` 的远端，保存为 `rclone.conf`，开启 `no_check_bucket = true`。

在仓库根目录执行以下命令。生命周期替换命令覆盖整个桶的规则，仅用于新建的专用桶。

```sh
npx --yes cf@1.4.0 r2 buckets create --name "$BUCKET" --storage-class Standard
npx --yes cf@1.4.0 r2 buckets lifecycle replace "$BUCKET" --body "$(cat ops/cloudflare/lifecycle.json)"
npx --yes cf@1.4.0 r2 buckets lifecycle get "$BUCKET"
```

每日当地时间 03:15 使用 SQLite 在线备份，校验完整性并流式压缩加密，按 UTC 日期写入 `daily/`。仅包含数据库、工作流、运行状态、计费记录、服务配置和 Google OAuth 配置。原始媒体、上传素材、缩略图、加密私钥、Tunnel 与 R2 凭据均需另行处理。数据库中的提示词等敏感内容受 age 加密保护。库中尚未归档的文件无法凭这份备份恢复。

[生命周期](https://developers.cloudflare.com/r2/buckets/object-lifecycles/)设为 7 天，未完成的分段上传 1 天后清理。单个密文超过 500 MB 或预计桶总量超过 8 GB 会中止上传。删除可能延后。[免费额度](https://developers.cloudflare.com/r2/pricing/)按整个账号共享，其他桶和操作也计入。启用前检查当前用量，维持余量，禁止使用 Infrequent Access 或付费附加服务。预算检查不能替代账号用量监控。

## 3. 安装 macOS 系统服务

在目标 Apple Silicon Mac 上使用原生 Homebrew 的 Python 3.12、uv、cloudflared、age、rclone 和带 libx264 的 ffmpeg 与 ffprobe。新机器可运行 `brew install python@3.12 uv cloudflared age rclone ffmpeg`。已有环境先用 `brew install --dry-run` 检查依赖变更。也可在暂存目录的 `app/bin/` 提供独立的 ffmpeg 与 ffprobe 及其运行库。普通 Homebrew 版可用，缩略图由 Pillow 将单帧 PNG 编码为 WebP。

将经过审核的源码放在目标 Mac 可读取的目录。先以普通用户准备环境，在系统权限下仅执行安装。不要把私密配置放入源码目录。

```sh
umask 077
stage="$(mktemp -d)/release"
bash ops/macos/stage.sh "$stage"
# 从私有目录将下表中的文件复制到 "$stage/config/"，权限为 0600。
sudo bash ops/macos/install.sh "$stage"
sudo launchctl print system/org.drawingstudio.backend
sudo launchctl print system/org.drawingstudio.tunnel
sudo launchctl print system/org.drawingstudio.backup
sudo lsof -nP -iTCP:8790 -sTCP:LISTEN
```

| 文件 | 内容 |
| --- | --- |
| `service.json` | 工作台主机、Access 团队域、AUD、白名单及管理员邮箱 |
| `google-oauth-client.json` | 下载的 Google Web OAuth 客户端 JSON，两项授权共用 |
| `tunnel.token` | 专用 Tunnel 令牌，单行纯文本 |
| `bucket`、`rclone.conf`、`recipient` | 备份三件套，缺少任何一项将跳过备份任务 |

首次安装脚本拒绝覆盖已有目录、用户或服务。检查暂存的 plist 与程序后再安装。安装结束后安全清除该次暂存目录。正式目录为 `/Library/DrawingStudio`。代码及配置由 root 持有，只有专用普通账号 `_drawingstudio` 可以写 `data/` 和 `config/private/`。该账号无交互 shell，不应加入 admin 组或获得完全磁盘访问权限。核对它不能读取个人文档。没有磁盘加密时，文件权限无法防御物理读盘或 root。

## 4. 校验与恢复

- 以普通用户在独立测试目录运行 `uv venv --python 3.12`、`uv pip install -r requirements-test.txt`、`.venv/bin/python -m pytest -q backend`、`node --test web/src/*.test.js`。执行 `.venv/bin/python ops/macos/smoke_test.py` 可用三段静音 1080p 素材检查 200 MB 空闲和 1 GB 拼接 RSS 上限、Range、WebP、SSE 和进程重启。测试不会请求 GPU。
- 线上核验访问控制、[SSE](https://developers.cloudflare.com/cloudflare-one/troubleshooting/tunnel/) 的首条注释和每 20 秒心跳、原生 ComfyUI WebSocket、授权媒体的 HTTP 206 与 `Content-Range`。免费套餐[请求体限制为 100 MB](https://developers.cloudflare.com/workers/platform/limits/)，包含表单开销。超时后先查任务或图库，避免重复提交。不要把免费 CDN 用作视频分发服务。[Cloudflare 视频与大文件限制](https://www.cloudflare.com/service-specific-terms-application-services/)不会因禁用缓存而自动豁免。大规模媒体使用前另行确认适用条款。
- 服务每 5 分钟清理可再下载的原图和预览缓存（分别为 256 MiB 与 512 MiB）。闲置上传文件保留 24 小时，超过 256 MiB 时先清理最旧的文件。最近 5 分钟和排队或运行中使用的文件除外。待归档原件保留到 Drive 成功写入。系统运行时应监控本地可用磁盘。
- 用 `sudo launchctl kickstart -k system/org.drawingstudio.tunnel` 测试单个连接重启。确认首页仍可加载并在恢复时自动刷新。仅在维护窗口重启后端或整台 Mac，确认登录桌面前服务即已恢复。核对 OAuth、任务和图库。断网时重连已知实例，已有 prompt ID 继续跟踪。已回收的实例、未确认提交的请求需管理员处理，避免重复申请 GPU 或生图。
- 管理员在设置中分别授权 Drive 和 Colab，运行连通性测试。授权后重启服务并在令牌过期后复测刷新。使用免费且已获准的 GPU 及测试素材完成开机、生图、查看和关机。#4 完成前请勿存放正式作品。
- 用 `sudo launchctl kickstart system/org.drawingstudio.backup` 触发备份。检查日志、退出码与 R2 密文大小。在可信恢复机下载一个对象，然后执行 `python3.12 ops/macos/backup.py restore snapshot.tar.gz.age ./recovered -i /secure/backup.agekey`。目标必须不存在。程序会检查加密完整性、文件白名单和 SQLite 完整性。
- 恢复到新机器时，先停止本应用的后台服务，保留一份原目录副本。把恢复的 `data/`、`config/private/` 和配置放回相同绝对路径并恢复专用账号权限。重新提供 Tunnel 和 R2 凭据、公钥及另存的媒体密钥。确认旧实例不再运行，核对 Colab 句柄和 Drive 归档后再启动服务。不要并行运行两份队列。
