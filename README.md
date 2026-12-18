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

## the watcher
Haiku does the driving and Sonnet 5.5 supervises it. Every 4 steps, before a batch of actions runs, and after any action fails, Sonnet looks at a fresh screenshot and at what Haiku is about to do:
- **ok**: it says nothing and Haiku keeps going (this is most checks)
- **fix**: it blocks that batch and tells Haiku what to do instead
- **stop**: it ends the task if Haiku is about to send a message, buy something, delete files, enter a password or change settings when you didn't ask for that

When Haiku says it's done, Sonnet checks the screen too and sends it back to work if the task isn't finished. That can happen up to twice per task.

Each check is one call with no history, roughly a third of a cent. Flags: `--watch-every 1` checks every step (safest), `--no-watch` turns it off, `--watcher claude-opus-5-5` uses a stronger supervisor.

## stopping it
Move the mouse into any corner of the screen, or press ctrl+c.

## how it saves usage
- Haiku 5.5 at low effort is the default
- screenshots are shrunk to 1280 px and sent as JPEG
- prompt caching is on, so each step's history is billed at the cached rate
- the watcher only checks every few steps, not on every action
- 25-step cap per task, with the cost printed after each task
- nothing listens in the background: press fn twice for macOS dictation at the prompt

API usage is billed to your Anthropic Console account, separately from a claude.ai plan.
