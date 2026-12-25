# Cloudflare 与家用 Mac 部署

工作台使用一个新的一级子域名。浏览器始终请求同一个 HTTPS 主机。Workers 只提供构建后的网页文件，具名 Tunnel 把动态请求送至 Mac 上唯一的 Uvicorn 进程。系统服务独立于桌面登录。保留原有 Docker、本机开发与 Android 启动方式。

## 1. 准备工作台

1. 在已启用 Zero Trust 的免费区域内准备一个未使用的主机名。先配置下文的 Access 应用，再创建代理 DNS 记录。使用单独的远程管理 Tunnel，保管好连接令牌。只为工作台创建指向该 Tunnel 的代理 CNAME。供程序使用的 API 域名见[第 7 节](#7-api-域名)。
2. 配置 Tunnel 的第一个 ingress 为工作台主机，路径正则为 `^/(api|comfy|v1)(/.*)?$`，服务为 `http://127.0.0.1:8790`，保留原始 Host，开启 **Protect with Access**，填入团队名和工作台应用的 AUD。末条规则返回 `http_status:404`。禁止局域网监听和路由器端口映射。只在本机防火墙上允许必要的出站连接。
3. 在该主机启用 HTTPS、WebSockets，动态路径设置为绕过缓存。不要设置 Cache Everything。用无痕窗口验证媒体在退出后无法读取。避免在 URL、日志和截图中暴露令牌、邮箱、真实域名或 OAuth 授权码。
4. 将 Google Web 客户端登记的隐私页设为 `https://<host>/privacy`，回调为同一主机下的 `/api/oauth/colab/callback` 和 `/api/oauth/drive/callback`。发布 OAuth 应用以免使用测试期短效授权。凭据单独传输。

启用[自动更新](#6-自动更新)后，合并到 `main` 会自动部署网页，以下命令只用于首次部署或手动处理。在开发机的干净工作树中构建。把 `DRAWING_HOST` 设置为真实主机名，不带协议和路径。命令使用已登录的 Cloudflare CLI，建议在公网部署前先检查 dry run 中的路径。

```sh
npm --prefix web ci
npm --prefix web run build
cd ops/cloudflare
npm ci --ignore-scripts
export DRAWING_HOST=studio.example.org
npx cf deploy ../../web/dist --dry-run
npx cf deploy ../../web/dist
```

[路由](https://developers.cloudflare.com/workers/configuration/routing/routes/)只匹配首页、图标、manifest、隐私页与前端资源。访问首页请使用 `/`，避免为首页附加查询参数。两个 workers.dev 入口均禁用。不要把整个域名绑定成 Worker 自定义域。这样 `/api/*`、`/comfy/*` 和 `/v1/*` 均经 Tunnel，无 Worker 函数调用。[纯静态请求免费](https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/)。

### 登录与权限

在 Zero Trust 创建自托管应用，范围覆盖工作台整个主机。选择邮箱一次性验证码（One-time PIN），设置适当的会话时长（例如 8 小时）和 HttpOnly Cookie。只加一条 Allow 策略，Include 按完整邮箱列出成员。不要按整个邮箱域放行。移除临时调试策略和服务令牌。为同一主机的 `/privacy` 单独创建应用，设置 Bypass / Everyone。[更具体的应用路径](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths/)优先匹配，因此该路径下不要放任何其他资源。静态资源配置没有 SPA 回退，隐私页使用内联样式，缺失的子路径只返回 404。

从工作台应用复制 Application Audience (AUD)，从 Zero Trust 复制团队域名。仅在私有暂存目录创建 `config/service.json`，下例全部为示例值。

```json
{
  "host": "studio.example.org",
  "team_domain": "example-team.cloudflareaccess.com",
  "audience": "replace-with-workbench-audience",
  "allowed_emails": ["owner@example.org", "artist@example.org"],
  "admin_emails": ["owner@example.org"]
}
```

`allowed_emails` 与 Access 的 Allow 清单保持一致，`admin_emails` 必须为其中的子集。管理员列表为空时，没有人能管理工作台。生产服务同时配置 `DRAWING_AUTH_MODE=access` 和指向此文件的 `DRAWING_SERVICE_CONFIG`。配置不完整会阻止启动。Mac 从固定团队域获取签名公钥，独立[验证应用 JWT](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)，检查签名、颁发者、受众、有效期、主体和邮箱。纯文本邮箱头、开发密码、旧会话和 API Key 均不能代替 Access 登录。

| 操作 | admin | user |
| --- | --- | --- |
| 浏览模型、工作流，提交任务 | 可以 | 可以 |
| 查看、取消任务，读取素材、作品、项目及实时进度 | 全部 | 仅本人 |
| 设置、创建 Key、Google 授权、控制 GPU、管理模型和工作流、打开 ComfyUI | 可以 | 禁止 |

新增接口默认仅供管理员访问。用户身份由签名中的颁发者和主体标识确定。旧数据或重新从 Drive 导入后没有明确归属的记录仅管理员可见。不要按提示词、文件名或项目猜测归属。改变团队或身份来源前先核对主体是否会改变。

修改名单时，先在 Access 删除不再允许的账号并[撤销会话](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/)。在维护窗口更新 Mac 的配置，保持 `root:_drawingstudio` 和 0640 权限，重启本应用后端。新增成员最后才加入 Access。退出时后端禁用本次凭证，再跳转到 Cloudflare 的退出页。共享设备上也要关闭工作台和 ComfyUI 标签页。

本地开发使用独立数据目录，取消设置上述两个环境变量，沿用密码登录。开发环境的 API Key 仅能以普通成员身份使用允许的接口，每个 Key 的任务和作品独立。生产环境的 API Key 只能用于 [API 域名](#7-api-域名)，工作台域名不接受 API Key。

## 2. 配置私有备份

在独立保管恢复密钥的可信设备上执行一次 `age-keygen -o backup.agekey`，再执行 `age-keygen -y backup.agekey > recipient`。离线保存私钥和副本。**只有公钥文件 recipient 上传到 Mac。** 丢失私钥将无法恢复备份。

使用全新、私有的 R2 Standard 存储桶，禁用公开域名。为它单独创建仅限本桶的 [Object Read & Write 令牌](https://developers.cloudflare.com/r2/api/tokens/)。将桶名单独写入 `bucket`，按 [R2 的 rclone 配置](https://developers.cloudflare.com/r2/examples/rclone/)生成名为 `r2` 的远端，保存为 `rclone.conf`，开启 `no_check_bucket = true`。

在仓库根目录执行以下命令。生命周期替换命令覆盖整个桶的规则，仅用于新建的专用桶。

```sh
npx --yes cf@1.4.0 r2 buckets create --name "$BUCKET" --storage-class Standard
npx --yes cf@1.4.0 r2 buckets lifecycle replace "$BUCKET" --body "$(cat ops/cloudflare/lifecycle.json)"
npx --yes cf@1.4.0 r2 buckets lifecycle get "$BUCKET"
```

每日当地时间 03:15 使用 SQLite 在线备份，校验完整性并流式压缩加密，按 UTC 日期写入 `daily/`。仅包含数据库、工作流、运行状态、计费记录、服务配置和 Google OAuth 配置。原始媒体、上传素材、缩略图、作品加密密钥、备份私钥、Tunnel 与 R2 凭据均需另行处理。数据库中的提示词等敏感内容受 age 加密保护。库中尚未归档的文件无法凭这份备份恢复。

[生命周期](https://developers.cloudflare.com/r2/buckets/object-lifecycles/)设为 7 天，未完成的分段上传 1 天后清理。单个密文超过 500 MB 或预计桶总量超过 8 GB 会中止上传。删除可能延后。[免费额度](https://developers.cloudflare.com/r2/pricing/)按整个账号共享，其他桶和操作也计入。启用前检查当前用量，维持余量，禁止使用 Infrequent Access 或付费附加服务。预算检查不能替代账号用量监控。

## 3. 安装 macOS 系统服务

先检查端口 8790 未被占用，且没有同名系统任务、目录、用户或组。在目标 Apple Silicon Mac 上使用原生 Homebrew 的 Python 3.12、uv、cloudflared、age、rclone、gh 和带 libx264 的 ffmpeg 与 ffprobe。新机器可运行 `brew install python@3.12 uv cloudflared age rclone gh ffmpeg`。已有环境先用 `brew install --dry-run` 检查依赖变更。也可在安装后的 `/Library/DrawingStudio/bin/` 提供独立的 ffmpeg 与 ffprobe 及其运行库。普通 Homebrew 版可用，缩略图由 Pillow 将单帧 PNG 编码为 WebP。

将经过审核的源码放在目标 Mac 可读取的目录。先以普通用户准备环境，在系统权限下仅执行安装。不要把私密配置放入源码目录。

```sh
umask 077
stage="$(mktemp -d)/release"
bash ops/macos/stage.sh "$stage"
# 从私有目录将下表中的文件复制到 "$stage/config/"，权限为 0600。
sudo bash "$stage/ops/install.sh" "$stage"
sudo launchctl print system/org.drawingstudio.backend
sudo launchctl print system/org.drawingstudio.tunnel
sudo launchctl print system/org.drawingstudio.backup
sudo launchctl print system/org.drawingstudio.updater
sudo lsof -nP -iTCP:8790 -sTCP:LISTEN
```

| 文件 | 内容 |
| --- | --- |
| `service.json` | 工作台主机、Access 团队域、AUD、白名单及管理员邮箱 |
| `google-oauth-client.json` | 下载的 Google Web OAuth 客户端 JSON，两项授权共用 |
| `tunnel.token` | 专用 Tunnel 令牌，单行纯文本 |
| `bucket`、`rclone.conf`、`recipient` | 备份三件套，缺少任何一项将跳过备份任务 |

首次安装脚本拒绝覆盖已有目录、用户或服务。检查暂存的 plist 与程序后再安装。安装结束后安全清除该次暂存目录。正式目录为 `/Library/DrawingStudio`。代码及配置由 root 持有，只有专用普通账号 `_drawingstudio` 可以写 `data/` 和 `config/private/`。该账号无交互 shell，不应加入 admin 组或获得完全磁盘访问权限。后端、Tunnel 和备份三个任务都通过目标 Mac 自带的 `/usr/bin/sandbox-exec` 禁止读写 `/Users`。该工具是旧版系统接口，换机时核对可用性和限制效果。若个人文件位于其他卷，还须将相应目录加入限制。不要将运行依赖软链接到个人主目录。没有磁盘加密时，文件权限无法防御物理读盘或 root。

## 4. 作品加密

新作品在 Mac 上加密后才上传。Google Drive 中只有密文，看不到画面、提示词、参数、原文件名和项目名，仍能看到文件数量、大小、时间，以及哪些作品放在同一个随机名称的文件夹里。模型文件不加密，Colab 在生成时能看到明文。

**第一次使用**：管理员在「设置 → 作品加密」生成密钥，下载备份文件并离线保存，勾选确认后启用。确认之前服务器不保存密钥。启用后，等待中的作品会自动归档。没有密钥时，作品只保存在本机，图库顶部会显示提示，不会改用明文上传。

> **密钥丢失后，Drive 中的加密作品无法恢复。** 任何接口都不会再次显示密钥。请至少保存两份离线副本，不要放在 Google Drive、代码仓库或长期留在浏览器的下载目录。

| 事项 | 说明 |
| --- | --- |
| 存放位置 | `config/private/media-keys.txt`，与 Drive 授权文件同目录，权限 0600，仅 `_drawingstudio` 可读。不进入每日备份、日志和发布包 |
| 格式 | 标准 [age](https://age-encryption.org/v1) 文件。没有工作台时，也可用 `age -d -i 备份.agekey 文件.data.age > 作品` 解密 |
| 文件名 | `ds1.<密钥标识>.<随机 ID>.<data、meta 或 project>.age` |
| 更换密钥 | 生成或导入另一个密钥即可。新作品使用新密钥，旧作品仍需旧密钥，因此每一份备份都要保留。怀疑旧密钥泄露时，更换密钥不会重新加密已有作品 |
| 传输 | 生成和导入时，密钥会经过 Cloudflare 的 HTTPS 连接。若不接受，可在 Mac 上用 `age-keygen` 生成，将 `AGE-SECRET-KEY-1` 开头的一行追加到上述文件末尾，并保持文件归属和权限 |

**迁移旧作品（可选）**：旧的明文作品可以继续查看。点击「加密旧作品」后，服务会先同步图库，再逐项下载、加密、上传，记录新文件后才把明文移入回收站。中断或失败时，再次点击即可继续。

- 明文会在 Drive 回收站中最多保留 30 天。确认作品正常后，在 Drive 清空回收站。永久删除会一并移除该文件的历史版本。
- Drive 的活动记录可能仍显示旧文件名和旧项目名。Google 自身的备份保留期不受工作台控制。
- 旧项目文件夹中如有工作台不认识的文件，文件夹会保留原名，需要手动处理。

**恢复图库**：数据库备份可用时优先恢复数据库，再导入密钥。没有数据库时，重新授权 Drive，在设置中导入全部密钥备份，然后在图库点击「同步 Drive」。作品、参数、项目和归属会恢复。归档之后才修改的标签和收藏只存在于数据库备份中。缺少密钥时，同步会列出所需的密钥标识，不会改动 Drive 或已有数据。

## 5. 校验与恢复

- 以普通用户在独立测试目录运行 `uv venv --python 3.12`、`uv pip install -r requirements-test.txt`、`.venv/bin/python -m pytest -q backend`、`node --test web/src/*.test.js`。执行 `.venv/bin/python ops/macos/smoke_test.py` 可用三段静音 1080p 素材检查 200 MB 空闲和 1 GB 拼接 RSS 上限、Range、WebP、SSE 和进程重启。测试不会请求 GPU。
- 线上核验访问控制、[SSE](https://developers.cloudflare.com/cloudflare-one/troubleshooting/tunnel/) 的首条注释和每 20 秒心跳、原生 ComfyUI WebSocket、授权媒体的 HTTP 206 与 `Content-Range`。免费套餐[请求体限制为 100 MB](https://developers.cloudflare.com/workers/platform/limits/)，包含表单开销。超时后先查任务或图库，避免重复提交。不要把免费 CDN 用作视频分发服务。[Cloudflare 视频与大文件限制](https://www.cloudflare.com/service-specific-terms-application-services/)不会因禁用缓存而自动豁免。大规模媒体使用前另行确认适用条款。
- 服务每 5 分钟清理可再下载的原图和预览缓存（分别为 256 MiB 与 512 MiB）。闲置上传文件保留 24 小时，超过 256 MiB 时先清理最旧的文件。最近 5 分钟和排队或运行中使用的文件除外。待归档原件保留到 Drive 成功写入。系统运行时应监控本地可用磁盘。
- 用 `sudo launchctl kickstart -k system/org.drawingstudio.tunnel` 测试单个连接重启。确认首页仍可加载并在恢复时自动刷新。仅在维护窗口重启后端或整台 Mac，确认登录桌面前服务即已恢复。核对 OAuth、任务和图库。断网时重连已知实例，已有 prompt ID 继续跟踪。已回收的实例、未确认提交的请求需管理员处理，避免重复申请 GPU 或生图。
- 管理员在设置中分别为 Drive 和 Colab 选择「同源弹窗回调 (Web)」，点击「弹窗打开 Google 授权」。在 Google 页面确认账号和权限后，返回工作台运行连通性测试。授权后重启服务并在令牌过期后复测刷新。使用免费且已获准的 GPU 及测试素材完成开机、生图、查看和关机。启用作品加密并保存好密钥备份后，再存放正式作品。
- 用 `sudo launchctl kickstart system/org.drawingstudio.backup` 触发备份。检查日志、退出码与 R2 密文大小。在可信恢复机下载一个对象，然后执行 `python3.12 ops/macos/backup.py restore snapshot.tar.gz.age ./recovered -i /secure/backup.agekey`。目标必须不存在。程序会检查加密完整性、文件白名单和 SQLite 完整性。
- 恢复到新机器时，先停止本应用的后台服务，保留一份原目录副本。把恢复的 `data/`、`config/private/` 和配置放回相同绝对路径并恢复专用账号权限。重新提供 Tunnel 和 R2 凭据、公钥，并导入另存的作品加密密钥。确认旧实例不再运行，核对 Colab 句柄和 Drive 归档后再启动服务。不要并行运行两份队列。

## 6. 自动更新

合并到 `main` 后，GitHub Actions 先运行全部测试，再发布网页和后端。GitHub 不连接 Mac，也没有 Mac 的登录凭证。

| 步骤 | 说明 |
| --- | --- |
| 测试 | 全部在 Linux 上运行，必须通过才会发布。更新、回滚和断电恢复使用真实的 `update.sh` 测试，其中 launchd 等系统接口是模拟的 |
| 后端 | 在 Linux 上用锁定的依赖为 Apple Silicon 打包为 `deploy-<编号>` Release，并[签名证明来源](https://docs.github.com/actions/security-for-github-actions/using-artifact-attestations)。编号是 `main` 的提交总数。保留最近 10 个 |
| 网页 | 部署到 Cloudflare Workers，然后核对线上 `/privacy` 与构建文件一致 |
| Mac | 每 2 分钟检查一次，只安装由本仓库 `main` 的 `deploy.yml` 签名、且比当前更新的版本 |

Mac 先下载并校验，等后端空闲后才切换。模型传输、GPU 开关、任务提交、视频处理和未完成的请求都会推迟更新。排队和已提交的任务会在重启后继续。只改网页或文档时不重启后端。

新版本 90 秒内没有正常启动时，自动退回上一个版本，并等待下一次合并。数据库保持不变。只有旧版本也读不了新数据库时，才恢复切换前的副本。Mac 离线不影响 GitHub 上的部署结果，联网后直接更新到最新版本。

CI 不使用 Mac。修改 `ops/macos/` 后，合并前请在 Mac 上运行 `.venv/bin/python -m pytest backend/test_release.py backend/test_mac_deployment.py`。这会用 macOS 自带的命令再测一遍，不会改动已安装的服务。

管理员可在「设置 → 版本」查看网页和后端的 commit、落后多少个提交及原因。

### 首次启用

1. 在 Cloudflare 创建只用于部署的 API 令牌。权限只需要该账号的 **Workers Scripts: Edit**，以及工作台所在区域的 **Workers Routes: Edit** 和 **Zone: Read**。
2. 在 GitHub 仓库创建 `production` 环境，部署分支只允许 `main`，添加三个环境机密。不要添加为仓库机密。

   ```sh
   gh secret set DRAWING_HOST --env production
   gh secret set CLOUDFLARE_ACCOUNT_ID --env production
   gh secret set CLOUDFLARE_API_TOKEN --env production
   ```

3. 在 Mac 上用普通用户从最新的 `main` 准备暂存目录，再启用更新。后端会重启一次，现有数据、配置和独立的 ffmpeg 都会保留。

   ```sh
   umask 077
   stage="$(mktemp -d)/release"
   bash ops/macos/stage.sh "$stage"
   sudo bash "$stage/ops/enable-updates.sh" "$stage"
   sudo tail -f /Library/DrawingStudio/deploy/update.log
   ```

全新安装时，`install.sh` 已包含这一步。

### 维护

- `update.sh` 以 root 运行，只使用 macOS 自带的程序，不执行仓库代码。校验来源的 `gh` 以 `nobody` 运行，不需要登录 GitHub。自动更新不会修改它和 LaunchDaemon。这些文件有改动时，在 Mac 上重新执行第 3 步。
- 网页通常先于后端上线。网页开始依赖新接口时，同时提高 `backend/release.py` 的 `API_LEVEL` 和 `web/src/release.js` 的 `REQUIRED_API_LEVEL`，用户会看到等待页面。已有接口要兼容仍在使用的旧网页。
- 立即检查：`sudo launchctl kickstart system/org.drawingstudio.updater`。暂停更新：`sudo launchctl bootout system/org.drawingstudio.updater`，恢复时对同名 plist 执行 `sudo launchctl bootstrap system <plist>`。
- 撤销改动时，在 `main` 上提交 revert。Mac 不会安装编号更小的旧版本。改写 `main` 历史会让编号变小，更新会停止，直到编号重新超过当前版本。
- 依赖版本固定在 `requirements.lock`。修改 `requirements.txt` 后，用文件开头的命令重新生成。

## 7. API 域名

程序和大模型使用另一个一级子域名，不经过 Access 登录页，由后端校验 API Key。调用方法见 [API 调用说明](./API.md)。

1. 在同一个 Tunnel 的末条 404 规则之前添加 ingress：主机为 API 域名，路径正则为 `^/(api|v1)(/.*)?$`，服务为 `http://127.0.0.1:8790`，保留原始 Host。**不要**开启 Protect with Access。
2. 在 `/Library/DrawingStudio/config/service.json` 中添加 `"api_host": "api.example.org"`，保持 `root:_drawingstudio` 和 0640 权限，重启后端。
3. 最后创建指向该 Tunnel 的代理 CNAME。为该主机设置绕过缓存。不要为它创建 Access 应用或 Worker 路由。
4. 如果区域启用了 Bot Fight Mode 或浏览器完整性检查，它们可能拦截脚本。用下面的命令在外部网络验证。

```sh
curl -sS -o /dev/null -w '%{http_code}\n' https://api.example.org/api/tasks                    # 401
curl -sS -o /dev/null -w '%{http_code}\n' https://api.example.org/                             # 404
curl -sS -H "Authorization: Bearer $DRAWING_API_KEY" https://api.example.org/api/availability
curl -sS -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $DRAWING_API_KEY" https://api.example.org/api/settings  # 403
```

两个域名互不通用：API 域名只接受 API Key，忽略 Access 身份和 Cookie；工作台域名只接受 Access 身份。没有配置 `api_host` 时，密钥无法从公网使用。

### 边缘防护

后端自己会校验密钥和限流。下面的规则让 Cloudflare 先挡住明文请求、没有密钥的请求和单个地址的洪水攻击，不占用家里的带宽。全部在免费套餐内。

创建一个只限该区域的临时 API Token，权限为 Zone Read、Zone WAF Write、Zone Settings Write，用完后删除。先查看差异，确认后再加 `--apply`：

```sh
export CLOUDFLARE_API_TOKEN=...
node ops/cloudflare/protect.mjs --zone example.org --api-host api.example.org
node ops/cloudflare/protect.mjs --zone example.org --api-host api.example.org --apply
```

- 脚本只管理名称以 `Drawing Studio:` 开头的规则，可以重复运行。要撤销时，在 Cloudflare 控制台停用对应规则。
- 最低 TLS 1.2 和 HSTS 作用于该区域所有经过代理的主机。浏览器会记住 HSTS 六个月，应用前先确认这些主机都支持 HTTPS。
- 免费套餐只有一条限流规则，按地址每 10 秒计数，因此只用来挡洪水攻击。每个密钥的精确限制在后端。
- 不要开启 Bot Fight Mode。它会拦截程序，而且不能为 API 域名单独关闭。

应用后，上面第一条命令应返回 403，`http://` 请求也应返回 403。

### 费用上限

| 项目 | 最坏情况 |
| --- | --- |
| Cloudflare 流量、WAF、Tunnel、Access | 免费套餐，不按请求收费。API 域名不经过 Worker |
| R2 | 只存加密备份，不对外公开。API 请求不会读写 R2，备份脚本在 8 GB 时停止上传 |
| Colab 计算单元 | API 不能开机。已经开机时，受「API 单独使用 GPU 的上限」约束。持久模式不受此限制 |
| 家里 Mac 的磁盘 | 每个密钥每天有任务和上传限额。剩余空间低于 5 GB 时拒绝 API 上传 |

密钥泄露时，在「设置 → API 密钥」中撤销。它的未完成任务会一起取消。
