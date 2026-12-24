# GCP OAuth 手把手配置指南（从零到跑通）

> 已通过 Cloudflare Access 部署时请使用 [家用 Mac 的 Web 应用与 HTTPS 回调配置](./HOME_MAC.md)。以下桌面客户端流程适用于本地开发。

本指南帮助你在无需公网域名或第三方代理的前提下，使用自己的 Google Cloud（GCP）免费项目创建 OAuth 桌面应用凭证，并在 Drawing Studio 中独立绑定 **Google Colab 算力账号** 与 **Google Drive 模型/图库存储账号**。

> **重要提示**：GCP 项目只需要创建**一次**（即使有多个 Colab 备用号与单独的 Drive 存储号，也全都可以共用同一个 `client_secret_*.json`）。

---

## 第一步：创建或选择 Google Cloud 项目

1. 打开 Google Cloud 新建项目页面（直跳链接）：
   - 👉 [创建 Google Cloud 项目](https://console.cloud.google.com/projectcreate)
2. 项目名称可填例如 `drawing-studio-oauth`，组织保持默认 **无组织 (No organization)** 即可，点击 **创建 (Create)**。
3. 创建完成后确认页面左上角已选中你新建的项目。

---

## 第二步：启用 Google Drive API

不开启此 API 的话，后续扫描模型与归档原图会报 `Access Not Configured / 403`：

1. 打开 Drive API 页面（直跳链接）：
   - 👉 [启用 Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com)
2. 确认左上角仍为你刚创建的项目，点击蓝色 **启用 (Enable)** 按钮。

---

## 第三步：配置 OAuth 同意屏幕并添加「测试用户」（关键避坑！）

GCP 新项目在 **外部（External）+ 测试中（Testing）** 模式下，**只有明确加入「测试用户」列表的 Gmail 才能完成授权登录**。

1. 打开 Google Auth Platform「目标对象 / Audience」页面（直跳链接）：
   - 👉 [OAuth 目标对象 / 测试用户](https://console.cloud.google.com/auth/audience)
   - （经典控制台入口：[OAuth consent screen](https://console.cloud.google.com/apis/credentials/consent)）
2. 若尚未配置同意屏幕（首次进入会跳转到 Branding / Overview）：
   - 应用名称填写 `Drawing Studio`；
   - 用户支持邮箱 & 开发者联系邮箱填写你自己的 Gmail；
   - 目标对象（Audience / User Type）选择 **外部 (External)**。
3. 回到 **目标对象 (Audience)** 页面，在 **测试用户 (Test users)** 下方点击 **+ Add users（添加用户）**：
   - **把你要用于 Colab 的所有 Gmail 邮箱（主号、备用号）和用于 Google Drive 存储的 Gmail 邮箱全部添加进去并保存！**
   - 否则登录授权时会遇到 **`403: access_denied`（「应用未完成 Google 验证」）**。

> **关于 Testing 模式 7 天过期说明**：GCP 未发布验证的「Testing」应用下，签发的 `refresh_token` 默认有效期约为 **7 天**。到期前或过期后只需在 Drawing Studio 点击对应账号的「重新授权」即可无感续期（约 10 秒），不影响 Drive 里的任何模型或作品文件。如果仅个人自用且希望降低重新授权频率，也可按需了解 GCP 发布状态。

---

## 第四步：创建「桌面应用（Desktop app）」OAuth 客户端并下载 JSON

Drawing Studio 默认使用带 `S256` PKCE 的「手动复制授权码」流程，不需要公网域名，也不用配置 HTTPS 回调：

1. 打开创建客户端页面（直跳链接）：
   - 👉 [创建 OAuth 客户端 ID](https://console.cloud.google.com/auth/clients/create)
   - （查看已有凭证列表：[API 与服务 → 凭据](https://console.cloud.google.com/apis/credentials)）
2. **应用类型 (Application type)** 选择：**桌面应用 (Desktop app)**。
   - *注：仅当你打算在带有 HTTPS 域名的 VPS 上使用「同源弹窗回调 (Web)」时，才改选「Web 应用」并填写界面提示的 `/api/oauth/colab/callback` 与 `/api/oauth/drive/callback`。大多数本地 Windows / Mac / Linux / 手机 / Termux / Docker 用户直接使用 **桌面应用** 即可。*
3. 名称保持默认或填 `Drawing Studio Desktop`，点击 **创建 (Create)**。
4. 在弹出窗口点击 **下载 JSON (Download JSON)**，保存文件（文件名通常类似 `client_secret_123456-xxxx.apps.googleusercontent.com.json`）。

---

## 第五步：回到 Drawing Studio 完成授权并初始化 Drive 目录

1. 登录 Drawing Studio 网页端，点击右上角 **设置（齿轮） → Google 账号授权**。
2. （可选，如在本机终端需要代理访问 Google）确认运行环境已设置代理，或在设置内配置代理（详见下方或启动脚本 `-Proxy` 参数）。
3. 分别展开 **Google Colab（GPU 算力）** 与 **Google Drive（模型与图库资产）** 卡片中的 **手动复制授权码 (PKCE)**：
   - 点击 **读取 `client_secret.json`**，选中刚下载的 `client_secret_*.json`（两个账号可用同一个文件）；
   - 点击 **生成授权链接** → 在新标签页打开链接 → 登录对应的 Google 账号并点击「继续 / 允许」；
   - Google 最后会跳转到一个 `http://127.0.0.1:...` 地址并提示浏览器无法访问此网站——**这是完全正常的 PKCE 回环拦截！**
   - 直接复制浏览器地址栏里的完整 URL（包含 `?code=...`）或 `code` 参数，粘贴回面板第 2 步框内并点击 **完成绑定**；
   - 点击 **测试连通性**，确认能看到你的邮箱、可用 GPU 列表 / CU 额度以及 Drive 状态即可。
4. 切换到顶部 **模型** 页面，点击右上角 **扫描新模型**：
   - 首次扫描会自动在你的 Google Drive 根目录创建完整结构：
     `DrawingStudio/models/{checkpoints,loras,vae,diffusion_models,text_encoders,seedvr2,vfi_models,...}`、`workflows/`、`outputs/projects/`。
   - 之后只需要把下载好的公开模型上传到对应的 Drive 子目录，再点一次 **扫描新模型** 即可在工作台选中生图！

---

## 常见报错速查表

| 报错现象 | 原因 | 解决方法 |
| :--- | :--- | :--- |
| `403: access_denied` / 应用未完成验证 | 当前登录的 Gmail 没加进 GCP「测试用户」 | 打开 [OAuth 目标对象页](https://console.cloud.google.com/auth/audience)，把该 Gmail（Colab 号 & Drive 号都要）加入 Test users 后重试 |
| `127.0.0.1` 拒绝连接 / 网页打不开 | OAuth 桌面应用 PKCE 授权成功后的正常本地回环跳转 | 不要关页面，直接全选复制浏览器地址栏整串 URL 贴回 Drawing Studio 第 2 步输入框 |
| `redirect_uri_mismatch` | Client 类型错选成了配置了固定 URI 的「Web 应用」 | 新建一个 **桌面应用 (Desktop app)** 客户端并重新下载 `client_secret_*.json` |
| `invalid_grant` / `Token has been expired or revoked` | Testing 模式下 `refresh_token` 满 7 天过期或手动撤销了权限 | 在 Drawing Studio **设置 → Google 账号授权** 用同一方式重新完成一次授权即可 |
| 生成链接/换取 Token 超时 | 本机访问 `oauth2.googleapis.com` 需要代理 | 在终端/启动脚本配置 `HTTP_PROXY` / `HTTPS_PROXY`（Windows 见 `ops\start-windows.bat` 说明） |
