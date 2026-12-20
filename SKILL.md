---
name: intent-image-pipeline
description: 自然语言图像生成与编辑工作流自动化。当用户要求文生图、创建图片、编辑图片、批量生成或转换图片时使用，适用场景包括：从文字生成插画/海报/封面/产品场景图、产品图、电商主图、头像、背景替换、批量图生图、提示词扩展、可重试生成流水线、图像工作流配置等。
---

# Intent Image Pipeline

## 概述

将用户的自然语言图像意图转换为可运行的生成任务。纯文字生成图片时使用 `scripts/text_to_image.py`；批量图生图或图片编辑时使用 `scripts/image_pipeline.py`。

## 强制停止规则

- `size` 使用 `auto` 或 `宽x高` 格式。未指定时使用 `auto`；不得自行静默修改用户指定的分辨率。
- 如果 AI 图像 API 因以下原因无法运行：密钥缺失/无效、base URL 不可达、配额/限流、网络故障、超时或服务错误，分析日志后停止工作流。
- 不得静默地将 AI 图像生成或编辑任务替换为本地 PIL/OpenCV 滤镜、截图、占位图、模拟输出、非 AI 图像处理或任何近似替代方案。
- 只有在明确告知用户"这不是 AI 生成"并得到用户明确同意后，才可以提供非 AI 降级方案。
- 遇到阻塞时，说明阻塞原因、下一步具体操作，以及同一任务是否可以安全重跑。不得为了"推进进度"而生成替代图片。

## 工作流程

1. 只询问阻塞性细节：输入路径、期望的输出风格/用途、每张源图的输出数量，以及主体是否必须保持不变。用户意图足够清晰时，使用保守的默认值。
2. 需求宽泛或模糊时，读取 `references/workflow-patterns.md` 选择合适的任务形状。
3. 需要特定领域的提示词约束、风格变体或主体保留语言时，读取 `references/prompt-recipes.md`。
4. 如果任务不包含输入图片，执行“文生图”；如果包含输入图片，继续执行“图生图/图片编辑”。

## 奇迹星 Gemini 生图

用户指定 Gemini 生图或 Nano Banana 时，使用专属配置 `--user-config ~/.config/qijixing-image/gemini-image.json`。Windows 使用同名文件，放在默认生图配置目录。示例见 `references/gemini-image.example.json`。需要绑定 `gemini-image` 分组的专用密钥。保留 GPT 默认配置。运行前检查专用环境变量是否覆盖了配置。缺密钥时只可使用 `--plan-only`。不要从其他分组或对话配置借用密钥。

两个脚本按完整模型 ID 选择接口。Gemini 只向奇迹星发送 `POST https://api.qijixing.fun/v1beta/models/{model}:generateContent`，不跟随重定向。配置地址可用站点根地址、`/v1` 或 `/v1beta`。生成和编辑共用此接口，参考图使用内嵌数据。支持 `gemini-nano-banana-3`、`gemini-nano-banana-2.1`、`gemini-3.1-flash-image-preview`、`gemini-3-pro-image-preview`。保留用户指定的模型。示例配置默认 Nano Banana 3。实际扣费由服务器决定。

```bash
python3 scripts/text_to_image.py \
  --user-config ~/.config/qijixing-image/gemini-image.json \
  --prompt "海边的白色灯塔，水彩画" --output-dir /absolute/path/to/output \
  --model gemini-nano-banana-3 --image-size 2K --aspect-ratio 16:9 --plan-only
```

- 未指定尺寸时沿用 `size=auto`。用户指定分辨率档位或比例时，用 `--image-size 1K|2K|4K` 和 `--aspect-ratio`。编辑 job 对应 `image_size`、`aspect_ratio`。比例可选 1:1、3:2、2:3、4:3、3:4、4:5、5:4、16:9、9:16、21:9。
- 指定固定像素时，只支持单独传 `1024x1024`、`2048x2048`、`4096x4096`。其他固定尺寸会在发请求前报错。分辨率档位无法保证精确像素，核对实际输出尺寸。
- 质量只支持 `auto`。不传压缩参数。输出格式推荐 `auto`，按实际数据保存为 JPG、PNG 或 WebP。显式格式用于校验，格式不符时停止，不做本地转码。
- 只取首张非思考过程图片。优先读取 `inlineData` 或 `inline_data`，也接受 Markdown 文本中内嵌的 Base64 图片。禁止下载远端图片或输出原始响应。编辑先用 `--smoke-test`，再用同一配置执行完整任务。

## 文生图

调用脚本时至少提供一条 `--prompt` 和输出目录。每重复一次 `--prompt` 发起一次 `n=1` 请求，生成一张图片。

```bash
python3 /path/to/intent-image-pipeline/scripts/text_to_image.py \
  --prompt "一只橘猫坐在窗台上看夕阳，水彩画风格" \
  --output-dir /absolute/path/to/output \
  --model gpt-image-2.5-sunburst \
  --size auto \
  --quality auto
```

可选参数：

- `--model`：默认 `gpt-image-2.5-sunburst`，也可选择 `gpt-image-2.5-flare`、`gpt-image-2` 或所配置接口支持的其他完整模型 ID。
- `--size`：默认 `auto`，也可用常用尺寸或自定义 `宽x高`。
- `--quality`：`auto`、`low`、`medium`、`high`、`xhigh`、`max`，默认 `auto`；高档位能否使用取决于模型和渠道。
- `--output-format`：GPT 支持 `png`、`jpeg`、`webp`、`svg`、`gif`。Gemini 见上文。
- `--output-compression`：0-100，仅 `jpeg`/`webp` 有效。
- `--request-timeout`：默认且最小 120 秒。
- `--max-retries`：默认 2；临时故障时指数退避重试，不重试不可恢复的客户端错误。
- `--filename-prefix`：输出文件名前缀，默认 `generated`。
- `--plan-only`：只校验并打印计划，不调用 API。

GPT 等 OpenAI 兼容模型向 `POST /images/generations` 发送 JSON，将选择的完整模型 ID 原样发送，显式请求 `response_format=b64_json`，并将响应中的 `data[0].b64_json` 解码为图片文件。这类模型的图片编辑也显式请求相同返回格式。输出默认命名为 `generated_01.png`；重复运行时跳过已存在文件。

## 模型与参数

默认使用 `gpt-image-2.5-sunburst`，可显式选择 `gpt-image-2.6-flare`、`gpt-image-2.6-sunburst` 或其他渠道支持的完整模型 ID。脚本不提供 `image2.5` 或 `gpt-image-2.5` 别名。用户只说“image2.5”时使用默认 sunburst 并说明选择；明确指定 flare 或其他模型时保留用户选择，不自动切换模型。

文生图和图片编辑均默认 `size=auto`、`quality=auto`。用户要求固定尺寸或质量时原样发送参数，失败后参考故障排查，不静默改成 `auto`。`auto` 不保证 4K 或最高质量；确认精确尺寸时以输出图片的实际像素为准。

已有配置或 job 中明确指定的旧模型、高质量、固定尺寸继续生效；更换模型时使用新的输出目录或文件名前缀，避免断点续跑跳过旧模型的已有图片。

## 图生图 / 图片编辑

1. 在用户的工作文件附近或临时工作目录中创建 job JSON 文件。不得在 job 文件中写入 API 密钥。
2. 首次运行或高风险批量任务，在执行完整任务前先跑冒烟测试：

```bash
python3 /path/to/intent-image-pipeline/scripts/image_pipeline.py --job /path/to/job.json --smoke-test
```

3. 冒烟测试通过后执行完整任务。失败则停止并说明诊断结果，不得切换工具或生成方式。

```bash
python3 /path/to/intent-image-pipeline/scripts/image_pipeline.py --job /path/to/job.json
```

4. 汇报输出目录、目标总数、已完成数量以及任何失败/缺失的任务。
5. 如果脚本失败或输出数量少于预期，自行读取 `run.log` 并将可能原因翻译成用户能理解的语言。不要让新手用户自己去看日志。

## 2.6 输出格式

官方 2.6 Sunburst 和 Flare 支持 SVG 与动图 GIF。SVG 仅用于文生图；GIF 可用于文生图和使用静态参考图的图片编辑。两者不传压缩参数；SVG 每次生成一张。本工具使用 API 默认帧数和帧时长。实际分组、上游和模型权限是否支持，以接口验证为准。参考 https://developers.openai.com/api/docs/guides/image-generation 。

脚本检查响应实际格式，格式不符时报错而不保存为错误扩展名。输出 SVG 是可执行内容风险较高的 XML，打开不可信的 SVG 时应使用安全预览方式。

## 用户配置

脚本从专用生图配置文件或专用生图环境变量中读取凭据。不得读取或复用通用的 Codex/OpenAI 对话密钥（如 `OPENAI_API_KEY`）。不得将密钥硬编码到 skill、job JSON 或脚本中。

默认配置路径：

- macOS/Linux：`~/.config/qijixing-image/config.json`
- Windows：`%APPDATA%\qijixing-image\config.json`

可选配置路径覆盖：

- `QIJIXING_IMAGE_CONFIG`

支持的配置字段：

```json
{
  "group_name": "my-image-group",
  "api_key": "sk-...",
  "base_url": "https://api.qijixing.fun/v1",
  "default_model": "gpt-image-2.5-sunburst",
  "default_quality": "auto",
  "default_format": "png"
}
```

解析优先级：

模型、质量和格式：CLI 参数 > job 字段（仅编辑任务）> 用户配置 > 默认值。

凭据和 base URL：CLI 参数 > 专用环境变量（`QIJIXING_IMAGE_API_KEY`、`QIJIXING_IMAGE_BASE_URL`）> 用户配置 > 默认值（`base_url` 默认为 `https://api.qijixing.fun/v1`）。尺寸使用文生图 `--size` 或编辑 job 的 `size`，未指定时为 `auto`。

不同生图分组分别使用配置文件，通过两个脚本的 `--user-config /绝对路径/配置.json` 显式选择；配置里的 `group_name` 仅是用户填写的标签，不会切换服务器分组。确保每个文件里的专用 key 绑定正确分组。旧配置继续可用。CLI 和专用环境变量优先于文件；使用多配置时检查环境变量没有覆盖所选 key 或地址。计划中显示标签、模型和格式，标签并非服务端身份验证。

`gpt-image-adobe-原生-token` 等 `-t` 分组按 token 按量付费，价格较高。配置中设置 `"billing": "token"`，或选择以 `-t` 结尾的模型时，脚本会打印费用提示；助手还应在运行前明确告知用户并让用户了解费用。不要未经用户选择自动切换分组或将普通模型改成 `-t`。价格以服务端当前配置为准，不把官方价格当作该服务实际收费。

安装依赖：`python3 -m pip install -r /path/to/intent-image-pipeline/requirements.txt`。400 等不可重试客户端错误和无效响应会停止任务；限流、网络故障、超时及服务器错误可能重试，超时重试可能产生额外费用。

配置文件不存在时，告知用户应在哪里创建。如果用户在对话中粘贴密钥并要求配置，立即将其写入专用配置文件，然后提醒该密钥已在对话中暴露，建议重新生成并替换配置文件中的值。

## Job JSON 格式

生成任务时使用以下结构：

```json
{
  "input_dir": "/绝对路径/输入图片目录",
  "output_dir": "/绝对路径/输出图片目录",
  "prompts": [
    "Keep the product unchanged. Create a clean bright ecommerce main image."
  ],
  "size": "auto",
  "quality": "auto",
  "output_format": "png",
  "model": "gpt-image-2.5-sunburst",
  "request_timeout": 300,
  "max_retries": 2,
  "max_rounds": 5,
  "request_interval": 1,
  "recursive": false
}
```

尽量使用绝对路径。`prompts` 可根据用户意图生成，每个输出变体对应一条提示词。

## 输出规则

- OpenAI 兼容接口只解码 `data[0].b64_json`，Gemini 按上文读取内嵌图片。保存为本地图片；忽略响应中的 `url` 字段，不返回、展示或下载该链接。缺少有效 Base64 数据时任务失败。
- 不输出原始响应正文或异常中的远端地址。仅汇报 HTTP 状态、失败类别、安全诊断和本地文件路径。
- 请求固定尺寸时核对图片的实际像素；尺寸不符须明确报告未满足尺寸要求，不自动缩放或把出图成功当作尺寸验证通过。脚本会记录 PNG、JPEG、WebP、GIF 实际尺寸及不匹配警告；SVG 或无法识别尺寸时需单独检查。
- 保留原始源文件，不得修改。
- 批量图生图时，输出放在 `output_dir/<源文件名>/prompt_XX.<格式>` 下。
- 脚本跳过已存在的输出文件，支持断点续跑。
- 出现失败时，检查 `run.log`、脚本的 `failure_summary`，并参考 `references/troubleshooting.md` 的常见修复方法。
- 用用户能理解的语言汇报结果，包含最可能的原因和下一步操作。
