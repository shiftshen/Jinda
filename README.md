# ComfyUI Sora2 Yijia API 插件（简化版，无验证阻断）

最便宜的 Sora2 文生视频 / 图生视频 ComfyUI 插件。此版本已经彻底移除了 `timeout_seconds` 的范围验证（无 min/max），并删除了容易混淆的 `size` 字段，确保你可以立刻运行而不被 UI 校验拦截。

- 支持模型：`sora-2`、`sora-2-yijia`、`sora-2-hd`、`sora-2-landscape`、`sora-2-landscape-15s`、`sora-2-portrait`、`sora-2-portrait-15s`、`sora-2-15s-yijia`。
- 两个核心节点：`Sora2TextToVideo`（文生视频）、`Sora2ImageToVideo`（图生视频）。
- 自动轮询任务状态，自动解析返回的视频链接（含有/无水印），并可直接下载到 ComfyUI 输出目录。
- 下载时使用无 `Content-Type` 的 headers，避免部分网关的 415 错误。

## 安装方式

你可以用 GitHub 安装，也可以手动安装。

### 方式一：GitHub 克隆（推荐）
1. 打开终端，进入你的 ComfyUI `custom_nodes` 目录：
   - macOS: `cd ~/ComfyUI/custom_nodes`
   - Windows PowerShell: `cd $env:USERPROFILE\ComfyUI\custom_nodes`
   - Linux: `cd ~/ComfyUI/custom_nodes`
2. 克隆仓库：
   ```bash
   git clone https://github.com/shiftshen/comfyui_Sora2_yijia_API.git
   ```
3. 重启 ComfyUI。

> 注意：你要求“不要自动上传 GitHub”，所以上述命令仅作为说明，具体执行请你手动进行。

### 方式二：手动安装（不使用 Git）
1. 在你的 ComfyUI `custom_nodes` 下手动创建文件夹 `comfyui_jinda_apifox`。
2. 将本项目中的 `comfyui_jinda_apifox/__init__.py` 复制到你创建的文件夹里。
3. （可选）复制本 README 到该文件夹中。
4. 重启 ComfyUI。

## 使用教程

### Sora2TextToVideo（文生视频）
- 必填：`prompt`（文本提示）、`model`（选择一个 Sora2 模型）、`api_key`（你的 API Key）、`filename_prefix`（保存前缀）。
- 可选：`status_url`（如果服务返回专用查询地址，优先使用）、`timeout_seconds`（任意整数）、`poll_interval_seconds`（默认 5.0）。
- 步骤：
  1. 在 ComfyUI 中拖入 `Sora2TextToVideo` 节点并填写上述参数。
  2. 连接到任意 `Empty Latent/Image` 输出节点也可直接运行（此节点自身会进行网络请求）。
  3. 运行后会显示轮询日志；完成时返回 `video_url_with_watermark`、`video_url_no_watermark` 和 `saved_path`（本地保存路径）。

### Sora2ImageToVideo（图生视频）
- 必填：`image`（输入图片）、`prompt`、`model`、`api_key`、`filename_prefix`。
- 可选：`status_url`、`timeout_seconds`、`poll_interval_seconds`。
- 实现细节：优先使用 `multipart/form-data` 上传图片；如果未拿到 `id`，回退为 `JSON + data-url/base64`。
- 步骤：
  1. 将图片输入连接到节点的 `image` 端口。
  2. 设置参数后运行；完成时同样返回两个链接和本地保存路径。

## 参数说明

- `prompt`: 文本提示，不能为空。
- `model`: Sora2 模型枚举，默认 `sora-2-yijia`。
- `api_key`: 你的服务端 API Key，按服务提供的规则填写。
- `filename_prefix`: 保存的文件名前缀，方便区分不同任务。
- `status_url`: 某些服务在创建任务时会返回专用轮询地址，填写该值可避免 404。
- `timeout_seconds`: 轮询总时长（秒）。本插件不限制范围，你可填 `1`、`5`、`300` 等任意整数。
- `poll_interval_seconds`: 轮询间隔，默认 5.0，允许 0.5–30.0。

## 环境变量配置

- `SORA2_VIDEOS_URL`: 覆盖默认视频端点，默认 `https://ai.yijiarj.cn/v1/videos`。
- `COMFYUI_PORT`: ComfyUI 本地端口，默认 `8188`（用于生成本地预览链接）。
- `APIFOX_T2I_URL`、`APIFOX_I2I_URL`: （可选）Apifox 文生图/图生图接口地址，供扩展节点使用。

## 常见问题（FAQ）

- Q: 运行时弹窗提示 `Value X smaller than min of 30: timeout_seconds`？
  - A: 这是旧版/其他插件的校验。当前插件已移除该校验，请完整重启 ComfyUI，并确保使用的节点来自本插件（删除旧节点重新拖入）。

- Q: 为什么有时候没有 `raw_url`？
  - A: 服务端字段不一致时，插件会解析多个可能的字段并兜底。如果仍未获取到链接，会在日志中打印响应体片段，便于排查。

- Q: 下载失败 415？
  - A: 我们在下载时不带 `Content-Type`，并同时使用 `Authorization` 与 `X-API-Key` 以兼容多网关鉴权。仍失败请检查你的 API Key 与签名链接时效。

- Q: 仍提示 401/403？
  - A: 通常是 API Key 或权限问题。插件在轮询中遇到鉴权相关错误会立即失败并打印原因，避免不必要的超时等待。

## 注意事项

- 请勿将 API Key 等敏感信息提交到仓库。建议通过 ComfyUI 界面填写或使用环境变量注入。
- 该插件不会自动上传到 GitHub；所有发布/推送步骤由你手动执行。
- 若你在本地同时存在其他类似 Sora2 插件，可能产生类名/校验冲突。建议移除重复插件后再加载本插件。

## 手动提交到 GitHub（你手动执行）

以下步骤仅提供完整流程，你需要亲自执行：

```bash
# 进入你的项目目录（这里以 ComfyUI/custom_nodes 为例）
cd ~/ComfyUI/custom_nodes

# 初始化 Git 仓库（若已存在可跳过）
git init

git remote add origin https://github.com/shiftshen/comfyui_Sora2_yijia_API.git

# 添加并提交文件
git add .
git commit -m "feat: Sora2 Yijia API plugin (no validation limits, no size)"

# 推送到远端（首次推送使用 -u）
git branch -M main
git push -u origin main
```

> 若你不想用 GitHub，也可以将该文件夹打包后手动分发给其他用户，他们只需解压到 `ComfyUI/custom_nodes/` 即可使用。

## 目录结构

```
comfyui_Sora2_yijia_API/
└── comfyui_jinda_apifox/
    ├── __init__.py
    └── README.md (可选)
```

---

如需我替你在本地执行某一步（比如复制到 ComfyUI 路径或生成 zip 包），告诉我即可。我在任何提交前都会征求你的确认。