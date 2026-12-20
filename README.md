# intent-image-pipeline

A [Codex](https://github.com/openai/codex) skill that turns plain-language image intent into runnable AI generation jobs.

## What it does

- Generates images directly from one or more natural-language prompts
- Edits images from natural-language instructions
- Supports batch image-to-image workflows
- Handles retries, resume, and logging automatically
- Works with any OpenAI-compatible image API (defaults to `api.qijixing.fun/v1`)

## Install

```bash
npx codex skills install https://github.com/somethingforheheda/intent-image-pipeline
```

## Setup

Install dependencies in a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Create a config file at `~/.config/qijixing-image/config.json`:

```json
{
  "api_key": "sk-...",
  "base_url": "https://api.qijixing.fun/v1",
  "default_model": "gpt-image-2.5-sunburst",
  "default_quality": "auto",
  "default_format": "png"
}
```

## Multiple image groups

Use a separate configuration file per group and select it explicitly with
`--user-config /absolute/path/group.json` on either script. Add `group_name` as a
human-readable label and use a dedicated API key bound to that group. The label
itself does not select or verify the server group. CLI and dedicated environment
variables override the file, so check those variables when switching groups.
Existing single-config setups still work.

For example, run `python scripts/text_to_image.py --user-config
/absolute/path/adobe-token.json --prompt "a cat" --output-dir /path/to/output
--plan-only` to inspect the selected label, model and cost warning without making
an API request. Remove `--plan-only` to generate. A token profile can contain
`"group_name": "Adobe token"`, `"billing": "token"`, and
`"default_model": "gpt-image-2.6-sunburst-t"`, alongside its dedicated
`api_key` and `base_url`.

The Adobe native token group and its `-t` models are usage-based and relatively
expensive. Set `"billing": "token"` in that profile: the script prints a cost
warning for this setting or a `-t` model. Tell users about the higher cost before
running; actual rates are set by the service. Never switch groups automatically.

## Gemini via Qijixing

Copy `references/gemini-image.example.json` to `~/.config/qijixing-image/gemini-image.json`
and supply a dedicated key for the `gemini-image` group. Select that file on
either script with `--user-config`. The GPT profile stays separate.

Both scripts send Gemini models only to the Qijixing HTTPS endpoint
`/v1beta/models/{model}:generateContent`. Redirects are disabled. Use
`--image-size 2K --aspect-ratio 16:9` with automatic size, or use the job
fields `image_size` and `aspect_ratio`. The Gemini profile uses automatic
output format so JPEG, PNG and WebP files keep their native encoding.
Only embedded image bytes are accepted. See SKILL.md for the supported options.

## Image models

The default is `gpt-image-2.5-sunburst`. Select
`gpt-image-2.5-sunburst`, `gpt-image-2.5-flare`, or `gpt-image-2`; both generation
and editing pass the selected model ID through unchanged. Use the exact ID:
`image2.5` and `gpt-image-2.5` are not aliases supplied by this skill.

Select a model with `--model`, a job's `model`, or config `default_model`.
Precedence is CLI > job (editing only) > config > built-in default. Other model
IDs are also accepted when your configured OpenAI-compatible image API supports
them. Existing configurations that explicitly select `gpt-image-2` keep using it.

Size and quality default to `auto`. Explicit sizes and quality settings are
preserved. `auto` does not guarantee a particular resolution or maximum quality;
verify exact dimensions from the output image.

GPT Image 2.6 Flare and Sunburst can be selected by their complete model IDs.
The official API supports SVG for generation and animated GIF for generation
and edits with still reference images; availability on a proxy or group must be
verified separately. SVG and GIF do not accept output compression. The scripts
check the returned format before saving and report raster dimensions. GIF frame
settings use API defaults. See the [official image generation guide](https://developers.openai.com/api/docs/guides/image-generation).

## Usage

Just describe what you want in plain language:

- "把这 20 张产品图换成白色背景电商主图"
- "Generate a social media cover for my blog post about AI"
- "Restyle these photos to look like watercolor paintings"

Codex will create a job file and run it via `scripts/image_pipeline.py`.

For direct text-to-image generation, Codex runs:

```bash
python3 scripts/text_to_image.py \
  --prompt "赛博朋克风格的城市夜景" \
  --output-dir /path/to/output \
  --model gpt-image-2.5-sunburst \
  --size auto \
  --quality auto
```

For OpenAI-compatible models, the script calls `POST /images/generations` with `response_format=b64_json`, waits at least 120 seconds per
request, retries transient failures (a timeout retry may incur additional charges), and decodes `data[0].b64_json` to an image.
Both scripts ignore response `url` fields and save only decoded image data to
local files. URL-only responses fail without returning or downloading the link.
Errors and logs omit remote addresses and raw response bodies.

## Job JSON example

```json
{
  "input_dir": "/path/to/input",
  "output_dir": "/path/to/output",
  "prompts": ["Keep the product unchanged. Create a clean bright ecommerce main image."],
  "size": "auto",
  "quality": "auto",
  "model": "gpt-image-2.5-sunburst",
  "max_retries": 2
}
```

## References

- `references/workflow-patterns.md` — job shape patterns
- `references/prompt-recipes.md` — domain-specific prompt templates
- `references/troubleshooting.md` — common errors and fixes
