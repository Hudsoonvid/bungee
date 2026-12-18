# claude dive

Claude drives your Mac: type (or dictate) a task and it clicks and types for you. It's a Claude take on ChatGPT Skydive, built to use as little as possible.

## setup (Mac only)

```bash
pip3 install -r requirements.txt
```

```bash
ant auth login   # or: export ANTHROPIC_API_KEY=...
```

Give your terminal app permission in **System Settings → Privacy & Security**, under both **Accessibility** and **Screen Recording**.

## run

```bash
python3 claude_dive.py
```

```bash
python3 claude_dive.py "open safari and search for weather tomorrow"
```

Options: `--model claude-sonnet-5-5` (smarter but pricier), `--effort medium`, `--max-steps 40`.

## stopping it
Move the mouse into any corner of the screen, or press ctrl+c.

## how it saves usage
- Haiku 5.5 at low effort is the default
- screenshots are shrunk to 1280 px and sent as JPEG
- prompt caching is on, so each step's history is billed at the cached rate
- 25-step cap per task, with the cost printed after each task
- nothing listens in the background: press fn twice for macOS dictation at the prompt

API usage is billed to your Anthropic Console account, separately from a claude.ai plan.
