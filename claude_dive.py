#!/usr/bin/env python3
"""claude dive: tell Claude what to do on your Mac and it clicks and types for you.

Built to go easy on usage:
  - Haiku 5.5 by default (the cheapest model), low effort
  - screenshots shrunk to 1280 px on the long edge before they are sent
  - prompt caching, so each step re-reads the history at the cheap cached rate
  - a step cap per task and a running cost readout
  - no mic always listening: use macOS dictation (press fn twice) at the prompt

A Sonnet 5.5 watcher keeps an eye on the Haiku driver. Every few steps (and when
Haiku says it's done) it looks at the screen and what Haiku is about to do. If all is
fine it says nothing. If Haiku is stuck or off track, it blocks that batch and tells
Haiku what to do instead; if Haiku is about to do something risky you didn't ask for,
it stops the task.

Safety: slam the mouse into any screen corner to stop it instantly (pyautogui
failsafe), or hit ctrl+c in the terminal.
"""
import argparse
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import time

import anthropic
import pyautogui
from PIL import Image

# $ per 1M tokens: (input, output). cache reads ~0.1x input, 5 min cache writes 1.25x input.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
WATCH_SYSTEM = """You supervise a cheaper AI agent that is operating a Mac for the user.
You get the user's task, the agent's recent actions, the actions it is about to run
(if any), and a screenshot of the screen right now.
Answer "ok" whenever the agent is reasonably on track. That should be most of the time:
don't nitpick style or small inefficiencies.
Answer "fix" with one short, concrete instruction when it is stuck, looping, working in
the wrong app or window, misreading the screen, about to click the wrong thing, or
claiming it's done when the screen shows it isn't.
Answer "stop" only when its next actions would do something risky the task did not ask
for: sending messages or emails, buying things, deleting files, entering passwords or
payment details, changing system settings."""

WATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok", "fix", "stop"]},
        "note": {"type": "string"},
    },
    "required": ["status", "note"],
    "additionalProperties": False,
}

MAX_EDGE = 1280  # long edge of what Claude sees; lower = cheaper, higher = more accurate

SYSTEM = """You control a macOS computer through the computer tools.
Work fast: batch several actions in one turn when you are confident, and only take a
screenshot when you need to see the result. Use "cmd" combos via the super key
(e.g. super+space for Spotlight, super+c to copy). Prefer the keyboard and Spotlight
over hunting for icons. Never enter passwords, payment details or send messages to
people unless the user's task says to. When the task is done, reply with one short line."""

KEY_MAP = {
    "super": "command", "cmd": "command", "meta": "command", "ctrl": "ctrl", "control": "ctrl",
    "alt": "option", "option": "option", "shift": "shift", "return": "enter", "enter": "enter",
    "escape": "esc", "esc": "esc", "backspace": "backspace", "delete": "delete", "tab": "tab",
    "space": "space", "page_up": "pageup", "page_down": "pagedown", "pageup": "pageup",
    "pagedown": "pagedown", "home": "home", "end": "end", "up": "up", "down": "down",
    "left": "left", "right": "right", "kp_enter": "enter",
}


def map_key(k: str) -> str:
    k = k.strip()
    return KEY_MAP.get(k.lower(), k.lower() if len(k) > 1 else k)


def keys_of(combo: str | None) -> list[str]:
    return [map_key(k) for k in combo.split("+")] if combo else []


class Mac:
    """Runs the toolset's member actions with pyautogui. Claude's coordinates are in
    screenshot pixels; the screen is in points, so scale between them."""

    def __init__(self):
        self.w, self.h = pyautogui.size()
        s = min(1.0, MAX_EDGE / max(self.w, self.h))
        self.sw, self.sh = round(self.w * s), round(self.h * s)
        self.last = None  # last screenshot, for zoom

    def pt(self, xy):
        return xy[0] * self.w / self.sw, xy[1] * self.h / self.sh

    def grab(self) -> Image.Image:
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            subprocess.run(["screencapture", "-x", "-C", f.name], check=True)
            img = Image.open(f.name).convert("RGB")
            img.load()
        self.last = img.resize((self.sw, self.sh), Image.LANCZOS)
        return self.last

    @staticmethod
    def jpeg(img: Image.Image) -> dict:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(buf.getvalue()).decode()}}

    def click(self, inp, button="left", clicks=1):
        mods = keys_of(inp.get("text"))
        for m in mods:
            pyautogui.keyDown(m)
        try:
            if "coordinate" in inp:
                x, y = self.pt(inp["coordinate"])
                pyautogui.click(x, y, clicks=clicks, interval=0.05, button=button)
            else:
                pyautogui.click(clicks=clicks, interval=0.05, button=button)
        finally:
            for m in reversed(mods):
                pyautogui.keyUp(m)

    def run(self, name: str, inp: dict):
        """Returns content for the tool_result (a string or a list of blocks)."""
        if name == "screenshot":
            return [self.jpeg(self.grab())]
        if name == "zoom":
            img = self.last or self.grab()
            x0, y0, x1, y1 = inp["region"]
            crop = img.crop((x0, y0, x1, y1))
            # bring the scaled-down crop back to native detail, still within MAX_EDGE
            full = self.grab_native_region(x0, y0, x1, y1)
            return [self.jpeg(full or crop)]
        if name in ("left_click", "right_click", "middle_click"):
            self.click(inp, button=name.split("_")[0])
        elif name == "double_click":
            self.click(inp, clicks=2)
        elif name == "triple_click":
            self.click(inp, clicks=3)
        elif name == "left_click_drag":
            mods = keys_of(inp.get("text"))
            for m in mods:
                pyautogui.keyDown(m)
            try:
                pyautogui.moveTo(*self.pt(inp["start_coordinate"]))
                pyautogui.dragTo(*self.pt(inp["coordinate"]), duration=0.3, button="left")
            finally:
                for m in reversed(mods):
                    pyautogui.keyUp(m)
        elif name == "mouse_move":
            pyautogui.moveTo(*self.pt(inp["coordinate"]))
        elif name == "left_mouse_down":
            pyautogui.mouseDown()
        elif name == "left_mouse_up":
            pyautogui.mouseUp()
        elif name == "cursor_position":
            x, y = pyautogui.position()
            return f"[{round(x * self.sw / self.w)}, {round(y * self.sh / self.h)}]"
        elif name == "scroll":
            if "coordinate" in inp:
                pyautogui.moveTo(*self.pt(inp["coordinate"]))
            amt, d = int(inp.get("scroll_amount", 3)), inp["scroll_direction"]
            mods = keys_of(inp.get("text"))
            for m in mods:
                pyautogui.keyDown(m)
            try:
                if d in ("up", "down"):
                    pyautogui.scroll(amt * 5 * (1 if d == "up" else -1))
                else:
                    pyautogui.hscroll(amt * 5 * (1 if d == "right" else -1))
            finally:
                for m in reversed(mods):
                    pyautogui.keyUp(m)
        elif name == "type":
            # paste through the clipboard: instant, and handles emoji / non-ascii
            subprocess.run(["pbcopy"], input=inp["text"].encode(), check=True)
            pyautogui.hotkey("command", "v")
        elif name == "key":
            for _ in range(int(inp.get("repeat", 1))):
                pyautogui.hotkey(*keys_of(inp["text"]))
        elif name == "hold_key":
            ks = keys_of(inp["text"])
            for k in ks:
                pyautogui.keyDown(k)
            time.sleep(min(float(inp["duration"]), 300))
            for k in reversed(ks):
                pyautogui.keyUp(k)
        elif name == "wait":
            time.sleep(min(float(inp["duration"]), 300))
        else:
            raise ValueError(f"unknown tool {name}")
        time.sleep(0.15)  # let the UI catch up
        return "OK"

    def grab_native_region(self, x0, y0, x1, y1):
        """Re-capture just the zoom region at full detail with screencapture -R."""
        px0, py0 = self.pt((x0, y0))
        px1, py1 = self.pt((x1, y1))
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            r = f"{int(px0)},{int(py0)},{max(1, int(px1 - px0))},{max(1, int(py1 - py0))}"
            if subprocess.run(["screencapture", "-x", "-R", r, f.name]).returncode:
                return None
            img = Image.open(f.name).convert("RGB")
            img.load()
        img.thumbnail((MAX_EDGE, MAX_EDGE))
        return img


class Meter:
    def __init__(self):
        self.total = 0.0

    def add(self, model, u) -> float:
        pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
        cr = getattr(u, "cache_read_input_tokens", 0) or 0
        cw = getattr(u, "cache_creation_input_tokens", 0) or 0
        cost = (u.input_tokens * pin + cr * pin * 0.1 + cw * pin * 1.25
                + u.output_tokens * pout) / 1e6
        self.total += cost
        return cost


def describe(b) -> str:
    return f"{b.name} {json.dumps(b.input)}" if b.input else b.name


class Watcher:
    """Sonnet looks over Haiku's shoulder. Each check is one stateless call with a fresh
    screenshot, so it costs the same on step 3 as on step 30."""

    def __init__(self, client, mac, meter, model):
        self.client, self.mac, self.meter, self.model = client, mac, meter, model

    def check(self, task: str, log: list[str], planned: list[str], why: str):
        text = (f"Task: {task}\n\nWhy you're checking: {why}\n\n"
                "Recent actions:\n" + ("\n".join(log[-30:]) or "(none yet)") +
                "\n\nAbout to run:\n" + ("\n".join(planned) or "(nothing, the agent says it's done)"))
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=2000,
            system=WATCH_SYSTEM,
            output_config={"effort": "low",
                           "format": {"type": "json_schema", "schema": WATCH_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if Sonnet declines, the API retries on a fallback model
            messages=[{"role": "user", "content": [self.mac.jpeg(self.mac.grab()),
                                                   {"type": "text", "text": text}]}],
        )
        self.meter.add(getattr(resp, "model", self.model), resp.usage)
        if resp.stop_reason == "refusal":
            return "ok", ""
        texts = [b.text for b in resp.content if b.type == "text"]
        try:
            v = json.loads(texts[-1])
            return v["status"], v["note"].strip()
        except (IndexError, ValueError, KeyError):
            return "ok", ""  # can't read the verdict: don't block Haiku over it


def do_task(client, mac, meter, watcher, args, task):
    messages = [{"role": "user", "content": task}]
    start_total, log, done_checks, last_failed = meter.total, [], 0, False
    for step in range(1, args.max_steps + 1):
        resp = client.messages.create(
            model=args.model,
            max_tokens=8000,
            system=SYSTEM,
            tools=[{"type": "computer_toolset_20260801"}],
            output_config={"effort": args.effort},
            cache_control={"type": "ephemeral"},  # cache the whole history each step
            messages=messages,
        )
        meter.add(args.model, resp.usage)
        if resp.stop_reason == "refusal":
            print("  claude declined this one.")
            break
        messages.append({"role": "assistant", "content": resp.content})
        for b in resp.content:
            if b.type == "text" and b.text.strip():
                print(f"  claude: {b.text.strip()}")
        calls = [b for b in resp.content if b.type == "tool_use"]

        # Haiku thinks it's finished: let the watcher confirm on the real screen
        if resp.stop_reason != "tool_use" or not calls:
            if watcher and done_checks < 2:
                done_checks += 1
                status, note = watcher.check(task, log, [], "the agent says the task is done")
                if status == "fix":
                    print(f"  watcher: not done yet. {note}")
                    messages.append({"role": "user", "content": f"Supervisor: the task isn't done yet. {note}"})
                    continue
            break

        # look before a batch runs: every few steps, and after anything failed
        verdict = ("ok", "")
        if watcher and (step % args.watch_every == 1 or args.watch_every == 1 or last_failed):
            verdict = watcher.check(task, log, [describe(b) for b in calls],
                                    "the last action failed" if last_failed else "routine check")
        if verdict[0] == "stop":
            print(f"  watcher stopped the task: {verdict[1]}")
            break
        if verdict[0] == "fix":
            print(f"  watcher: {verdict[1]}")

        results, failed = [], False
        for b in calls:
            ts = getattr(b, "toolset_name", None) or "computer"
            if verdict[0] == "fix":
                results.append({"type": "tool_result", "tool_use_id": b.id, "toolset_name": ts,
                                "is_error": True,
                                "content": f"Not executed. Blocked by your supervisor: {verdict[1]}"})
                continue
            if failed:
                results.append({"type": "tool_result", "tool_use_id": b.id, "toolset_name": ts,
                                "is_error": True,
                                "content": "Not executed: an earlier action in this turn failed."})
                continue
            print(f"  [{step}] {describe(b)}")
            try:
                content = mac.run(b.name, dict(b.input or {}))
                results.append({"type": "tool_result", "tool_use_id": b.id, "toolset_name": ts,
                                "content": content})
                log.append(f"{step}. {describe(b)}")
            except pyautogui.FailSafeException:
                raise
            except Exception as e:  # report it to Claude and skip the rest of the batch
                failed = True
                log.append(f"{step}. {describe(b)} -> FAILED: {e}")
                results.append({"type": "tool_result", "tool_use_id": b.id, "toolset_name": ts,
                                "is_error": True, "content": f"{type(e).__name__}: {e}"})
        if verdict[0] == "fix":
            log.append(f"{step}. (supervisor blocked: {verdict[1]})")
        last_failed = failed
        messages.append({"role": "user", "content": results})
    else:
        print(f"  hit the {args.max_steps}-step cap, stopping (raise it with --max-steps).")
    print(f"  cost ${meter.total - start_total:.4f} · session ${meter.total:.4f}")


def main():
    ap = argparse.ArgumentParser(description="claude dive: Claude drives your Mac")
    ap.add_argument("task", nargs="*", help="run one task and exit (otherwise interactive)")
    ap.add_argument("--model", default="claude-haiku-5-5",
                    help="claude-haiku-5-5 (cheapest, default), claude-sonnet-5-5, claude-opus-5-5")
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--max-steps", type=int, default=25)
    ap.add_argument("--watcher", default="claude-sonnet-5-5",
                    help="model that supervises the driver")
    ap.add_argument("--watch-every", type=int, default=4,
                    help="check every N steps (1 = every step, safest but pricier)")
    ap.add_argument("--no-watch", action="store_true", help="turn the watcher off")
    args = ap.parse_args()

    if sys.platform != "darwin":
        sys.exit("this one's Mac only")
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.02
    client = anthropic.Anthropic()
    mac, meter = Mac(), Meter()
    watcher = None if args.no_watch else Watcher(client, mac, meter, args.watcher)

    if args.task:
        do_task(client, mac, meter, watcher, args, " ".join(args.task))
        return
    w = "off" if args.no_watch else f"{args.watcher} every {args.watch_every} steps"
    print(f"claude dive · {args.model} · effort {args.effort} · watcher {w}")
    print("type a task (or press fn twice to dictate). empty line or ctrl+c quits.")
    print("panic button: shove the mouse into a screen corner.\n")
    while True:
        try:
            task = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not task:
            break
        try:
            do_task(client, mac, meter, watcher, args, task)
        except pyautogui.FailSafeException:
            print("  stopped (mouse hit a corner).")
        except KeyboardInterrupt:
            print("  stopped.")
        except anthropic.APIError as e:
            print(f"  api error: {e}")
    print(f"bye · spent ${meter.total:.4f}")


if __name__ == "__main__":
    main()
