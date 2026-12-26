# Simulated lives

The real integration in a real Home Assistant, a charger that keeps its own
truth, and a clock that jumps. A day takes about a second, so hundreds of days
of plugging, stopping, power cuts, restarts and lost replies run on every push.
After each step Home Assistant must show what the charger knows.

```bash
python -m tests_sim gate                    # what every push must pass
python -m tests_sim run --lives 200         # random lives, 200 per charger family
python -m tests_sim run --start 5000 --shrink   # other lives, failures shortened
python -m tests_sim run --plan life.json    # one life, step by step
python -m tests_sim run --revision v4.33.0  # the same lives on a release
python -m tests_sim compare                 # what changed since the last release
python -m tests_sim card --output pictures  # the dashboard card in a browser
python -m tests_sim run --remix --lives 200 # two past bugs in one life, varied
python -m tests_sim score                   # known bugs the random lives find
```

A stored life may name entities to print as they change: `"follow": ["soc_percent"]`.

`gate`, `compare`, `verify` and `score` need the release tags. `card` needs
`requirements_sim.txt` and Chromium (`playwright install chromium`).

## What the lives are made of

Every second life is written by chance. The others are scenes, because most bugs
users met had one shape: something happened (`EVENTS`) while something was wrong
(`TROUBLES`) and the charge stood in a certain way (`STATES`). The scenes go
through every pair of trouble and event in turn; the state and the timing are
drawn. A new line in one of the three tables of `plans.py` meets all the others
by itself, so when a whole kind of situation is missing, add the line there.

## When a life fails

`--shrink` cuts it to the few steps that matter. Then decide which of the two is
wrong: the integration, or a belief of the simulator. The simulator may be
changed only with a recording, a field report or a documented limit that says so. Where nothing
is recorded but the integration claims to cope (a paused state, impossible schedule
hours), some lives try it.

A rare failure usually lives in the second around a poll. The steps `before_poll`
and `mid_poll` aim there; a longer run of random waits does not.

## How good it is

`known_bugs.json` lists the bugs users met since 4.27. One with a `life` is
noticed by the rules, and `verify` replays it on the release that had it. One
without is a known gap. One caught before a release has `broken: null`. `score` counts how many the random lives find with no
hint. Raise these two numbers, not coverage or killed mutants.

A run of 100 lives meets under a third of the pairs of trouble and event, the
nightly 600 meet all of them. So a rare bug may pass a push and fail at night.

## When a user reports a bug

1. Run the lives on the release that has it. If they find it, the shortened life
   is the failing test.
2. If they do not, something is missing: an event in `plans.py`, a trait of the
   charger in `chargers.py`, or a check in `life.py`. Add that, never a test of
   this one bug, until the old release fails.
3. Fix the integration and add the bug with its life to `known_bugs.json`.

Only a pure calculation gets a unit test of its own.

## When the gate reports a difference

The same life gives another result than on the last release. If that is wanted,
add the entities and the reason to `intended.json` under that release; the entry
expires with the next release. When only a few lives differ, look through them
and name them in `lives` instead (`"reve 73"`), so every other life stays
strict. Otherwise it is a regression.

## Files

| File | Holds |
|---|---|
| `chargers.py` | Three charger families: Eveus, Eveus 1.x and REVE |
| `recordings/` | What real chargers did; `test_recordings.py` holds the simulated ones to it |
| `life.py` | The steps of a life and the rules that must hold |
| `plans.py` | The author of random lives |
| `known_bugs.json` | Bugs of past releases, each with the shortest life that shows it |
| `intended.json` | Wanted differences from the last release |
| `card.py`, `card_page.js` | The card in a browser on the states of the lives |
| `world.py`, `fleet.py`, `worker.py` | Virtual time, and many lives at once |
