"""The real card in a real browser, on the states the lives produced.

Run by ``python -m tests_sim card``. Needs ``requirements_sim.txt``: Playwright,
and Roboto, the font Home Assistant draws the card with.
"""

from __future__ import annotations

import base64
import importlib.util
import itertools
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .fleet import integration_at, run_lives

CARD = "custom_components/eveus/frontend/eveus-card.js"
PAGE = Path(__file__).with_name("card_page.js")
SECTIONS = [
    "status", "actions", "advanced_info", "advanced_controls", "basic_info", "current",
    "adaptive", "session", "limits", "schedules", "time", "history", "safety",
]
# The widths a phone or a dashboard column gives a card, in both languages.
LAYOUTS = [
    {"width": width, "language": language, "fold": False}
    for width, language in itertools.product((396, 344, 360, 480, 320, 376, 412), ("uk", "en"))
]
LAYOUTS += [{**layout, "fold": True} for layout in LAYOUTS]
# One settled state in this many is shown in every layout.
EVERY = 6
NONSENSE = re.compile(r"NaN|undefined|null|Infinity|\[object")


def font_css() -> str:
    folder = Path(importlib.util.find_spec("font_roboto").origin).parent / "files"
    faces = []
    for name, weight in (("Regular", 400), ("Medium", 500), ("Bold", 700)):
        data = base64.b64encode((folder / f"Roboto-{name}.ttf").read_bytes()).decode()
        faces.append(
            f"@font-face{{font-family:Roboto;font-weight:{weight};src:url(data:font/ttf;base64,{data})}}"
        )
    return "".join(faces) + "body{margin:0;font:14px Roboto,sans-serif}"


def which_browser() -> dict[str, str]:
    """Playwright's own Chromium, or what CARD_BROWSER names: a path or "chrome"."""
    wanted = os.environ.get("CARD_BROWSER", "")
    if not wanted:
        return {}
    return {"executable_path" if "/" in wanted else "channel": wanted}


def contradictions(seen: dict[str, Any], truth: dict[str, Any], names: dict[str, str]) -> list[str]:
    """Where the card and the charger tell different stories."""
    wrong = []
    if truth["silent"] and seen["status"] != "offline":
        wrong.append(f"a silent charger is shown as {seen['status']}")
    if not truth["settled"]:
        return wrong
    if seen["status"] == "offline":
        wrong.append("a working charger is shown as offline")
    elif (seen["status"] == "charging") != truth["charging"]:
        wrong.append(f"charging is {truth['charging']}, the status is {seen['status']}")
    elif not truth["fault"] and (seen["status"] == "paused") != (truth["stop"] and not truth["charging"]):
        wrong.append(f"stop is {truth['stop']}, the status is {seen['status']}")
    if seen["stop"] is not None and seen["stop"] != truth["stop"]:
        wrong.append(f"stop is {truth['stop']}, the button says {seen['stop']}")
    if seen["current"] is not None and abs(seen["current"] - truth["current"]) > 0.05:
        wrong.append(f"the current is {truth['current']}, the slider says {seen['current']}")
    if truth["charging"] and truth["soc"] is not None and "soc_percent" in names:
        if seen["soc"] is None or abs(seen["soc"] - truth["soc"]) > 2.1:
            wrong.append(f"the battery is at {truth['soc']:.0f} %, the card says {seen['soc']}")
    return wrong


def look(page: Any, frame: dict[str, Any], layout: dict[str, Any], *, fresh: bool) -> dict[str, Any]:
    page.set_viewport_size({"width": layout["width"], "height": 1400})
    config = {
        "type": "custom:eveus-card", "language": layout["language"], "fold": layout["fold"],
        "sections": SECTIONS,
    }
    shown = {key: value for key, value in frame.items() if key != "truth"}
    return page.evaluate(
        "(given) => window.show(given)",
        {**shown, "config": config, "language": layout["language"], "fresh": fresh},
    )


def problems(seen: dict[str, Any], frame: dict[str, Any]) -> list[str]:
    found = [f"text: {word}" for word in NONSENSE.findall(seen["text"])]
    found += [f"cut off: {name}" for name in seen["cut"]]
    found += [f"overlap: {pair}" for pair in seen["overlaps"]]
    names = frame["card"]["entities"]
    return found + [f"contradiction: {text}" for text in contradictions(seen, frame["truth"], names)]


def check_cards(
    plans: list[dict[str, Any]], revision: str | None = None, *,
    jobs: int | None = None, pictures: str | None = None,
) -> int:
    """Show every state of the lives and report each kind of problem once."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415 - only this command needs it

    results = run_lives([{**plan, "frames": True} for plan in plans], revision, jobs=jobs)
    found: dict[str, list[str]] = defaultdict(list)
    shown = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**which_browser())
        page = browser.new_page(reduced_motion="reduce")
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        # A real address, so that the card can keep its open sections in localStorage.
        body = f"<!doctype html><style>{font_css()}</style>"
        page.route("**/*", lambda route: route.fulfill(body=body, content_type="text/html"))
        page.goto("http://card.test/")
        page.add_script_tag(content=PAGE.read_text(encoding="utf-8"))
        page.evaluate("window.ready()")
        page.add_script_tag(content=(integration_at(revision) / CARD).read_text(encoding="utf-8"))

        def show(plan: dict[str, Any], frame: dict[str, Any], layout: dict[str, Any], *, fresh: bool):
            nonlocal shown
            shown += 1
            where = (
                f"{plan['family']} seed {plan.get('seed')} step {frame['step']} "
                f"{layout['width']} px {layout['language']}"
            )
            seen = look(page, frame, layout, fresh=fresh)
            for problem in problems(seen, frame):
                report(problem, where)
            if errors:
                report(f"script error: {errors[0][:200]}", where)
                errors.clear()
            return seen, where

        def report(kind: str, where: str) -> None:
            if kind not in found and pictures:
                folder = Path(pictures)
                folder.mkdir(parents=True, exist_ok=True)
                name = re.sub(r"\W+", "-", kind)[:70].strip("-")
                page.locator("eveus-card").screenshot(path=folder / f"{name}.png")
            found[kind].append(where)

        for number, (plan, result) in enumerate(zip(plans, results, strict=True)):
            layout = LAYOUTS[number % len(LAYOUTS)]
            for index, frame in enumerate(result["frames"]):
                seen, where = show(plan, frame, layout, fresh=index == 0)
            # A card opened now must look like the one that lived through it all.
            again = look(page, frame, layout, fresh=True)
            for old, new in zip(seen["text"].split("\n"), again["text"].split("\n"), strict=False):
                if old != new:
                    report("a card opened now differs", f"{where}: {old!r}, new {new!r}")
                    break
            for frame in [frame for frame in result["frames"] if frame["truth"]["settled"]][::EVERY]:
                for other in LAYOUTS:
                    show(plan, frame, other, fresh=True)
        browser.close()
    print(f"{len(plans)} lives, {shown} cards, {len(found)} kinds of problems")
    for kind, places in sorted(found.items(), key=lambda item: -len(item[1])):
        print(f"{kind} ({len(places)} times, first: {places[0]})")
    return 1 if found else 0


__all__ = ["check_cards", "contradictions"]
