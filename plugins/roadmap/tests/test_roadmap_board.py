"""Tests for the read-only roadmap board (roadmap_board.py)."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

BOARD = Path(__file__).resolve().parents[1] / "scripts" / "roadmap_board.py"
sys.path.insert(0, str(BOARD.parent))

import roadmap_board as bd  # noqa: E402
import roadmap_state as rs  # noqa: E402


def item(**over: Any) -> dict[str, Any]:
    """A status item as gather_status returns it, built from a blank slice row."""
    row: dict[str, Any] = {c: "" for c in rs.SLICE_COLUMNS}
    row.update(lane="repo", wave="1", relaunches="0", contract="no", lead="agent", size="M")
    row.update(status="triaged", flags=[], age_min=None, pr_number=None, pr_url=None, wiki_notes=0)
    row.update(over)
    return row


# --------------------------------------------------------------------------
# slice cards and columns
# --------------------------------------------------------------------------


@pytest.mark.parametrize("over, column", [
    ({"status": "triaged"}, "planning"), ({"status": "planned"}, "planned"), ({"status": "queued"}, "planned"),
    ({"status": "building"}, "building"), ({"status": "pr-open", "pr_number": 7}, "pr-open"),
    ({"status": "merged"}, "merged"), ({"status": "parked"}, None),
    ({"status": "blocked", "pr_number": 7}, "pr-open"),
    ({"status": "blocked", "lead-id": "lead-x", "worktree": "/w"}, "building"),
    ({"status": "blocked", "plan": "docs/plans/x.md"}, "planned"), ({"status": "blocked"}, "planning"),
])
def test_column_of(over: dict[str, Any], column: str | None) -> None:
    assert bd.column_of(item(**over)) == column


@pytest.mark.parametrize("over, led", [
    ({"status": "merged"}, "ok"), ({"status": "pr-open"}, "pr"), ({"status": "blocked"}, "bad"),
    ({"status": "building", "flags": ["stale"]}, "bad"), ({"status": "building", "flags": ["gone"]}, "bad"),
    ({"status": "building"}, "on"), ({"status": "queued"}, "off"),
    ({"status": "triaged", "lead-id": "plan-x"}, "on"), ({"status": "triaged"}, "off"),
])
def test_led_of(over: dict[str, Any], led: str) -> None:
    assert bd.led_of(item(**over)) == led


def test_read_checklist(tmp_path: Path) -> None:
    f = tmp_path / "tasks" / "roadmap" / "api.md"
    f.parent.mkdir(parents=True)
    f.write_text("# api\n- [x] one\n- [ ] two\nnote\n* [X] three\n", encoding="utf-8")
    assert bd.read_checklist(str(tmp_path), "api") == [
        {"text": "one", "done": True}, {"text": "two", "done": False}, {"text": "three", "done": True}]
    assert bd.read_checklist(str(tmp_path / "gone"), "api") == []
    assert bd.read_checklist("", "api") == []


def test_slice_card_stale_building_with_plan_a_fields() -> None:
    by_id = {"mrg": item(id="mrg", status="merged"),
             "bld": item(id="bld", status="building", **{"depends-on": "mrg", "lead-id": "lead-bld"},
                         flags=["stale"], age_min=52, heartbeat=[1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
                         tasks={"done": 4, "total": 13}, port="5283", relaunches="1", contract="yes"),
             "que": item(id="que", status="queued", **{"depends-on": "bld"})}
    card = bd.slice_card(by_id["bld"], by_id, ["22:12 commit bld: loader", "22:13 merged bldx"], 45)
    assert card["column"] == "building" and card["led"] == "bad"
    assert card["heartbeat"] == [1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    assert card["tasks"] == {"done": 4, "total": 13}
    assert card["deps_up"] == [{"id": "mrg", "status": "merged"}]
    assert card["deps_down"] == [{"id": "que", "status": "queued"}]
    assert card["why"] == "No commit or checklist change for 52m (stale after 45m)."
    assert card["log"] == ["22:12 commit bld: loader"]
    assert card["contract"] is True and card["relaunches"] == 1 and card["lead_id"] == "lead-bld"


def test_slice_card_without_plan_a_fields_counts_checklist(tmp_path: Path) -> None:
    f = tmp_path / "tasks" / "roadmap" / "bld.md"
    f.parent.mkdir(parents=True)
    f.write_text("- [x] a\n- [ ] b\n- [ ] c\n", encoding="utf-8")
    it = item(id="bld", status="building", worktree=str(tmp_path), age_min=3, **{"lead-id": "lead-bld"})
    card = bd.slice_card(it, {"bld": it}, [], 45)
    assert card["heartbeat"] == [] and card["tasks"] == {"done": 1, "total": 3}
    assert [c["done"] for c in card["checklist"]] == [True, False, False]
    assert card["why"] == "Lead lead-bld building; last beat 3m ago."


def test_slice_card_blocked_carries_action() -> None:
    it = item(id="blk", status="blocked", blocked="CI red after rerun: lint; yours: fix then /roadmap:run")
    card = bd.slice_card(it, {"blk": it}, [], 45)
    assert card["action"] == "CI red after rerun: lint; yours: fix then /roadmap:run"
    assert card["why"].startswith("Blocked: CI red")


CUT_RESOLVING = rs.cut_resolving_text("feature/dep-a")
CUT_QUESTION = rs.cut_question_text("feature/dep-a", "Keep the old <b>route</b> or the new one?", "keep the new one")
CUT_QUESTION_DICT = {
    "state": "question", "branch": "feature/dep-a", "question": "Keep the old <b>route</b> or the new one?",
    "recommended": "keep the new one",
}
CUT_RESOLVING_DICT = {"state": "resolving", "branch": "feature/dep-a", "question": "", "recommended": ""}


@pytest.mark.parametrize("with_key", [True, False])  # False: an older payload, the card asks the state script
def test_slice_card_cut_question_needs_the_owner(with_key: bool) -> None:
    over = {"cut": CUT_QUESTION_DICT} if with_key else {}
    it = item(id="api", status="blocked", blocked=CUT_QUESTION, **over)
    card = bd.slice_card(it, {"api": it}, [], 45)
    assert card["why"] == "Needs your answer: Keep the old <b>route</b> or the new one? Recommended: keep the new one"
    assert card["led"] == "bad" and card["cut"] == CUT_QUESTION_DICT
    assert card["action"].splitlines() == [
        "Reply `cut api yes` to do what is recommended,",
        "`cut api <what to do instead>` for another way,",
        "or resolve it yourself in the worktree and reply `cut api done`.",
    ]


@pytest.mark.parametrize("with_key", [True, False])
def test_slice_card_cut_resolving_is_with_the_run(with_key: bool) -> None:
    over = {"cut": CUT_RESOLVING_DICT} if with_key else {}
    it = item(id="api", status="blocked", blocked=CUT_RESOLVING, **over)
    card = bd.slice_card(it, {"api": it}, [], 45)
    assert card["why"] == "A merge conflict at the cut is with an agent; the run handles it."
    assert card["led"] != "bad" and card["action"] == "" and card["cut"] == CUT_RESOLVING_DICT


def test_slice_card_ordinary_block_has_no_cut() -> None:
    # even a person's block that starts with `cut:` stays an ordinary block
    it = item(id="api", status="blocked", blocked="cut: resolving by hand; yours: finish it", cut=None)
    card = bd.slice_card(it, {"api": it}, [], 45)
    assert card["cut"] is None and card["led"] == "bad" and card["why"].startswith("Blocked: cut: resolving by hand")
    assert card["action"] == "cut: resolving by hand; yours: finish it"
    older = item(id="api", status="blocked", blocked="cut: resolving by hand; yours: finish it")
    assert bd.slice_card(older, {"api": older}, [], 45)["cut"] is None


def test_board_js_pills_and_escaping_of_cut_states() -> None:
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    assert '["p-queued", "resolving"]' in js and '["p-stale", "needs you"]' in js
    assert "innerHTML" not in js, "a slice's text is rendered as text, never as HTML"


def test_attention_counts_a_cut_question_but_not_a_resolving_cut(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    over = {**EVERY, "pla": {"status": "blocked", "blocked": CUT_RESOLVING},
            "que": {"status": "blocked", "blocked": CUT_QUESTION}}
    for key in (True, False):  # with the payload's `cut`, and an older payload without it
        status = fake_status(state, over)
        if key:
            for s in status["slices"]:
                s["cut"] = rs.cut_of(s["blocked"]) if s["status"] == "blocked" else None
        view = bd.roadmap_view(state, status)
        assert view["attention"]["blocked"] == 2, view["attention"]  # blk (ordinary) and que (question)
        cards = {c["id"]: c for col in view["columns"] for c in col["cards"]}
        assert cards["que"]["led"] == "bad" and cards["pla"]["led"] != "bad"


@pytest.mark.parametrize("over, why", [
    ({"status": "triaged"}, "Not planned yet."),
    ({"status": "triaged", "lead-id": "plan-x"}, "Planner plan-x writing the spec and plan."),
    ({"status": "planned"}, "Planned; dispatches when a lead slot is free."),
    ({"status": "queued", "depends-on": "a, b"}, "Waits on a, b."),
    ({"status": "queued"}, "Waits for a later wave."),
    ({"status": "building", "flags": ["gone"], "worktree": "/w/x"}, "Worktree /w/x is gone."),
    ({"status": "pr-open", "pr_number": 9}, "PR #9 open; waiting on checks or the integration branch."),
    ({"status": "merged"}, "Merged into the trunk."),
])
def test_slice_card_why_sentences(over: dict[str, Any], why: str) -> None:
    it = item(id="x", **over)
    assert bd.slice_card(it, {"x": it}, [], 45)["why"] == why


# --------------------------------------------------------------------------
# roadmap view and board_payload
# --------------------------------------------------------------------------

BOARD_TRIAGE: dict[str, Any] = {
    "concurrency": 2,
    "slices": [
        {"id": "tri", "title": "Triaged", "size": "S"},
        {"id": "pla", "title": "Planned", "size": "M"},
        {"id": "que", "title": "Queued", "size": "M", "depends_on": ["bld"]},
        {"id": "bld", "title": "Building", "size": "L", "depends_on": ["mrg"]},
        {"id": "stl", "title": "Stale <b>html</b>", "size": "M"},
        {"id": "pro", "title": "PR open", "size": "S"},
        {"id": "mrg", "title": "Merged", "size": "M"},
        {"id": "blk", "title": "Blocked", "size": "S"},
        {"id": "prk", "title": "Parked", "size": "S", "lane": "parked"},
    ],
    "gates": [
        {"id": "env", "title": "API key", "owner": "user", "kind": "slice", "blocks": ["pla"], "done_when": "KEY in .env"},
        {"id": "rel", "title": "Release check", "owner": "user", "blocks": [], "done_when": "views match"},
    ],
}

EVERY: dict[str, dict[str, Any]] = {
    "pla": {"status": "planned"}, "que": {"status": "queued"},
    "bld": {"status": "building", "lead-id": "lead-bld"},
    "stl": {"status": "building", "flags": ["stale"], "age_min": 50},
    "pro": {"status": "pr-open", "pr_number": 69}, "mrg": {"status": "merged"},
    "blk": {"status": "blocked", "blocked": "x", "pr_number": 70}, "prk": {"status": "parked"},
}


def board_state(tmp_path: Path, home_name: str = "shop", home: Path | None = None) -> rs.State:
    """BOARD_TRIAGE saved at `<tmp_path>/docs/roadmap/demo.md`; home is `<tmp_path>/<home_name>`
    unless `home` is given."""
    state = rs.init_state("demo", home or tmp_path / home_name, BOARD_TRIAGE)
    state.path = tmp_path / rs.STATE_DIR / "demo.md"
    rs.save_state(state)
    return state


def fake_status(state: rs.State, over: dict[str, dict[str, Any]], **top: Any) -> dict[str, Any]:
    """An older gather_status payload: one item per row, gates plus `open`, then `top`."""
    slices = []
    for row in state.slices:
        entry: dict[str, Any] = {**row, "status": "triaged", "flags": [], "age_min": None, "pr_number": None,
                                 "pr_url": None, "wiki_notes": 0}
        entry.update({k: (list(v) if isinstance(v, list) else v) for k, v in over.get(row["id"], {}).items()})
        slices.append(entry)
    status: dict[str, Any] = {
        "slug": state.slug, "status": state.header["status"], "trunk": "dev", "wave": 1, "stale_after": 45,
        "merge_policy": "per-slice", "next_command": "/roadmap:run", "slices": slices,
        "gates": [{**g, "open": g["ticked"] != "yes"} for g in state.gates],
    }
    status.update(top)
    return status


def ids(view: dict[str, Any], column: str) -> list[str]:
    return [c["id"] for c in next(col for col in view["columns"] if col["id"] == column)["cards"]]


def test_board_payload_places_every_state(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    payload = bd.board_payload([state], tmp_path, statuses=[fake_status(state, EVERY)], now=0)
    view = payload["roadmaps"][0]
    assert [c["id"] for c in view["columns"]] == ["planning", "planned", "building", "pr-open", "merged"]
    assert ids(view, "planning") == ["tri"]
    assert ids(view, "planned") == ["pla", "que", "env"]          # gate after the slice it blocks
    assert ids(view, "building") == ["bld", "stl"]
    assert ids(view, "pr-open") == ["pro", "blk"]
    assert ids(view, "merged") == ["mrg", "rel"]                  # a gate blocking nothing sits in merged
    assert view["parked"] == ["prk"] and view["repo"] == "shop" and view["key"] == "shop/demo"
    assert view["leads"] == {"live": 2, "cap": 2}


def test_attention_fallback_and_passthrough(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    status = fake_status(state, EVERY)
    for gate in status["gates"]:
        gate.pop("kind", None)                                     # an older payload: no kind column
    assert bd.roadmap_view(state, status)["attention"] == {"stale": 1, "blocked": 1, "gates": 1}  # env blocks pla
    status["gates"][0]["kind"] = "advisory"
    assert bd.roadmap_view(state, status)["attention"]["gates"] == 0
    status["gates"][1]["kind"] = "release"
    assert bd.roadmap_view(state, status)["attention"]["gates"] == 1
    given = bd.roadmap_view(state, fake_status(state, EVERY, attention={"stale": 0, "blocked": 0, "gates": 5}))
    assert given["attention"] == {"stale": 0, "blocked": 0, "gates": 5}


def test_payload_tolerates_status_without_plan_a_fields(tmp_path: Path) -> None:
    # an older payload: no heartbeat, tasks, attention, board_url, log_tail, gate kind, new header keys
    state = board_state(tmp_path)
    rs.append_log(state, "merged mrg PR #71")
    view = bd.roadmap_view(state, fake_status(state, EVERY))
    bld = next(c for col in view["columns"] for c in col["cards"] if c["id"] == "bld")
    assert bld["heartbeat"] == [] and bld["tasks"] == {"done": 0, "total": 0}
    assert view["board_url"] == "" and view["preview_url"] == ""
    assert view["log_tail"][-1].endswith("merged mrg PR #71") and view["last_event"] == view["log_tail"][-1]


def test_payload_tolerates_landed_status_nulls(tmp_path: Path) -> None:
    # landed gather_status: board_url / preview_url are None when unset, concurrency is an int
    state = board_state(tmp_path)
    view = bd.roadmap_view(state, fake_status(state, EVERY, board_url=None, preview_url=None, concurrency=3,
                                              log_tail=["- 2026-10-31 10:00 bld started"]))
    assert view["board_url"] == "" and view["preview_url"] == "" and view["leads"]["cap"] == 3
    assert view["last_event"] == "- 2026-10-31 10:00 bld started"
    bld = next(c for col in view["columns"] for c in col["cards"] if c["id"] == "bld")
    assert bld["log"] == ["- 2026-10-31 10:00 bld started"]


def test_gate_card_line_and_kind(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    view = bd.roadmap_view(state, fake_status(state, EVERY, board_url="http://127.0.0.1:5301/"))
    env = next(c for col in view["columns"] for c in col["cards"] if c["id"] == "env")
    assert env["kind"] == "gate" and env["gate_kind"] == "slice" and env["line"] == "/roadmap:status tick env"
    assert env["blocks"] == ["pla"] and env["owner"] == "user" and env["done_when"] == "KEY in .env"
    assert view["board_url"] == "http://127.0.0.1:5301/"


def test_board_url_shown_only_when_it_counts(tmp_path: Path) -> None:
    """The header is a committed file: the page shows no board address that `rs.board_header` would not use."""
    state = board_state(tmp_path)
    for url, pid in (("http://example.invalid:5301/", "4242"), ("http://127.0.0.1:5301/", "0")):
        state.header["board-url"], state.header["board-pid"] = url, pid
        assert bd.roadmap_view(state, fake_status(state, EVERY))["board_url"] == "", (url, pid)
        assert bd.roadmap_view(state, fake_status(state, EVERY, board_url=None))["board_url"] == "", (url, pid)
    assert bd.roadmap_view(state, fake_status(state, EVERY, board_url="http://example.invalid:5301/"))["board_url"] == ""
    state.header["board-url"], state.header["board-pid"] = "http://127.0.0.1:5301/", "4242"
    assert bd.roadmap_view(state, fake_status(state, EVERY, board_url=None))["board_url"] == "http://127.0.0.1:5301/"


def test_gate_card_blocks_union_with_handoff_blocks() -> None:
    by_id = {"a": item(id="a", status="building"), "b": item(id="b", status="queued")}
    gate = {"id": "g", "title": "G", "owner": "user", "kind": "slice", "blocks": "a",
            "handoff-blocks": "a, b", "done-when": "x", "ticked": "", "kickoff": "", "open": True}
    card = bd.gate_card(gate, by_id, "http://127.0.0.1:5173/")
    assert card["blocks"] == ["a", "b"] and card["column"] == "planned" and card["gate_kind"] == "slice"
    assert card["preview_url"] == "http://127.0.0.1:5173/"
    assert bd.gate_card({**gate, "ticked": "yes", "open": False}, by_id, "") is None


def test_a_release_check_is_never_ticked_by_hand() -> None:
    """A `release` check's card says `/roadmap:done` asks about it, at every status; any other task keeps its tick
    line until the roadmap is closed, and then has none."""
    gate = {"id": "look", "title": "Look", "owner": "user", "kind": "release", "blocks": "", "done-when": "it looks",
            "ticked": "", "ready-when": "status:merged", "state": "ready", "open": True}
    for status in ("running", "merged", "released"):
        card = bd.gate_card(gate, {}, "", "/r/x.you.md", status, "demo")
        assert card is not None and card["line"] == "", status
        assert card["note"] == card["detail"] == bd.GATE_RELEASE_NOTE == "`/roadmap:done` asks about it.", status
    task = {**gate, "kind": "advisory", "ready-when": ""}
    card = bd.gate_card(task, {}, "", "/r/x.you.md", "merged", "demo")
    assert card is not None and card["line"] == "/roadmap:status tick look" and card["you_path"] == "/r/x.you.md"
    closed = bd.gate_card(task, {}, "", "", "released", "demo")
    assert closed is not None and (closed["line"], closed["note"], closed["detail"]) == ("", "", "")
    assert "you_path" not in closed


def test_a_closed_roadmap_names_no_look_at_path_under_home() -> None:
    """At `released` a look-at path under home is left out of the card (the close may remove home); a URL, a
    sentence, or a path elsewhere stays. Before the release every look-at stays."""
    home = "C:/w/shop" if sys.platform == "win32" else "/w/shop"
    gate = {"id": "look", "title": "Look", "owner": "user", "kind": "advisory", "blocks": "", "done-when": "x",
            "ticked": "", "ready-when": "", "state": "ready", "open": True}
    under = [home + "/out/report.html", home, home.upper() + "/out/a.png" if sys.platform == "win32" else home + "/a"]
    if sys.platform == "win32":
        under.append(home.replace("/", "\\") + "\\out\\b.png")
    stays = ["https://dev.example.test/", "the link names " + home + "/x, which is not there yet; ask in the run's session.",
             home + "-other/x.png", "/elsewhere/x.png"]
    for value in under:
        card = bd.gate_card({**gate, "look_at": value}, {}, "", "", "released", "demo", home)
        assert card is not None and "look_at" not in card, value
        before = bd.gate_card({**gate, "look_at": value}, {}, "", "", "merged", "demo", home)
        assert before is not None and before["look_at"] == value, value
    for value in stays:
        card = bd.gate_card({**gate, "look_at": value}, {}, "", "", "released", "demo", home)
        assert card is not None and card["look_at"] == value, value


def test_ticked_gate_is_hidden(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    status = fake_status(state, EVERY)
    status["gates"][0].update(ticked="yes", open=False)
    assert "env" not in ids(bd.roadmap_view(state, status), "planned")


def _gate(view: dict[str, Any], gid: str) -> tuple[str, dict[str, Any]]:
    """(column id, card) of one gate card."""
    return next((col["id"], c) for col in view["columns"] for c in col["cards"] if c["id"] == gid)


def _stated(state: rs.State, readiness: dict[str, tuple[str, str]], **top: Any) -> dict[str, Any]:
    """fake_status with gather_status's derived gate fields: `state`, `waits_for`, `ready-when`."""
    status = fake_status(state, EVERY, **top)
    for gate in status["gates"]:
        gate_state, waits_for = readiness[gate["id"]]
        gate.update(state=gate_state, waits_for=waits_for, open=gate_state != "done",
                    ticked="yes" if gate_state == "done" else "")
        gate.setdefault("ready-when", "")
    return status


def test_waiting_gate_sits_in_planning_with_what_it_waits_for(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    status = _stated(state, {"env": ("waiting", "Building, PR open"), "rel": ("waiting", "the merge")})
    status["gates"][0]["ready-when"] = "merged:bld,pro"
    view = bd.roadmap_view(state, status)
    column, env = _gate(view, "env")
    assert column == "planning", "not the Planned column of the slice it blocks"
    assert env["state"] == "waiting" and env["waits_for"] == "Building, PR open" and env["ready_when"] == "merged:bld,pro"
    assert _gate(view, "rel")[0] == "planning" and _gate(view, "rel")[1]["waits_for"] == "the merge"


def test_ready_gate_sits_in_building(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    status = _stated(state, {"env": ("ready", "x"), "rel": ("waiting", "the merge")}, gates_ready=["env"])
    view = bd.roadmap_view(state, status)
    column, env = _gate(view, "env")
    assert column == "building" and env["state"] == "ready" and env["owner"] == "user"
    assert env["waits_for"] == "", "only a waiting gate says what it waits for"
    assert ids(view, "building") == ["bld", "stl", "env"], "after the slices"


def test_done_gate_sits_in_merged(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    view = bd.roadmap_view(state, _stated(state, {"env": ("done", ""), "rel": ("done", "")}))
    assert _gate(view, "env")[0] == "merged" and _gate(view, "env")[1]["state"] == "done", "a ticked gate stays visible"
    assert ids(view, "merged") == ["mrg", "env", "rel"]


def test_gate_without_state_keeps_the_legacy_placement(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    view = bd.roadmap_view(state, fake_status(state, EVERY))
    assert _gate(view, "env")[0] == "planned" and _gate(view, "rel")[0] == "merged"
    assert _gate(view, "env")[1]["state"] == "" and _gate(view, "env")[1]["waits_for"] == ""
    by_id = {"a": item(id="a", status="building")}
    legacy = {"id": "g", "title": "G", "owner": "user", "blocks": "a", "ticked": "yes", "open": False}
    assert bd.gate_card(legacy, by_id, "") is None, "a ticked gate is still hidden without state"
    assert bd.gate_card({**legacy, "state": "bogus"}, by_id, "") is None, "an unknown state reads as legacy"


def test_strip_counts_the_users_ready_gates(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    status = _stated(state, {"env": ("ready", ""), "rel": ("ready", "")}, gates_ready=["env", "rel"])
    assert bd.roadmap_view(state, status)["gates_ready"] == ["env", "rel"]
    assert bd.roadmap_view(state, fake_status(state, EVERY))["gates_ready"] == [], "older payload: none"
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    assert '" yours now"' in js and "view.gates_ready" in js
    for token in ('"yours · act now"', '"waits for "', 'card.state === "done"'):
        assert token in js, token
    css = (BOARD_DIR / "board.css").read_text(encoding="utf-8")
    assert ".sc.gate.now { border-color: #F97316;" in css and ".gate.done:not(.faded)" in css


def test_banner_when_all_merged(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    merged = {sid: {"status": "merged"} for sid in ("tri", "pla", "que", "bld", "stl", "pro", "mrg", "blk")}
    status = fake_status(state, {**merged, "prk": {"status": "parked"}})
    status["gates"][1].update(kind="release", **{"done-when": "views match the PNGs"})
    banner = bd.roadmap_view(state, status)["banner"]
    assert banner.startswith("Roadmap demo is on ")
    assert "8 slices merged." in banner and "Release gate: rel — views match the PNGs." in banner
    assert banner.endswith("Next: /roadmap:done")
    assert bd.roadmap_view(state, fake_status(state, EVERY))["banner"] == ""
    # a closed roadmap, or a task that holds the close: the line names no command
    for top in ({"status": "released"}, {"status": "merged", "close_holds": ["env"]}):
        quiet = bd.roadmap_view(state, {**status, **top})["banner"]
        assert quiet.startswith("Roadmap demo is on ") and "Next:" not in quiet, top


def test_slice_card_carries_repo() -> None:
    card = bd.slice_card(item(id="reader", lane="other:oth", repo="oth"), {}, [], 45)
    assert card["repo"] == "oth"
    assert bd.slice_card(item(id="api"), {}, [], 45)["repo"] == ""
    assert bd.slice_card(item(id="old", lane="other:oth"), {}, [], 45)["repo"] == "oth", "the lane alone names it"


def test_view_lists_repos_and_banner_waits_for_other_repo_work(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.slices.append(rs._blank_slice(id="reader", title="Reader", lane="other:oth"))
    merged = {sid: {"status": "merged"} for sid in ("tri", "pla", "que", "bld", "stl", "pro", "mrg", "blk")}
    repos = [{"name": "oth", "trunk": "dev", "home": "/h", "path": "/p", "trunk_ref": "origin/dev", "home_ok": True, "gh": "ok"}]
    status = fake_status(state, {**merged, "prk": {"status": "parked"}, "reader": {"status": "building", "repo": "oth"}},
                         repos=repos)
    view = bd.roadmap_view(state, status)
    assert view["repos"] == [{"name": "oth", "trunk": "dev", "home": "/h"}]
    assert bd._banner(state, status) == ""
    status["slices"][-1]["status"] = "merged"
    assert "9 slices merged." in bd._banner(state, status)
    assert bd.roadmap_view(state, fake_status(state, {}))["repos"] == [], "no Repos rows, no strip item"


def test_state_repo(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    assert bd.state_repo(state, Path("/elsewhere")) == tmp_path.resolve()
    state.path = tmp_path / "loose.md"
    with pytest.raises(rs.RoadmapError):
        bd.state_repo(state, tmp_path)
    state.path = None
    assert bd.state_repo(state, tmp_path) == tmp_path


def test_two_roadmaps_two_views(tmp_path: Path) -> None:
    a, b = board_state(tmp_path / "a", home_name="a"), board_state(tmp_path / "b", home_name="b")
    payload = bd.board_payload([a, b], tmp_path, statuses=[fake_status(a, {}), fake_status(b, {})], now=0)
    assert len(payload["roadmaps"]) == 2 and payload["generated_at"]
    assert [v["key"] for v in payload["roadmaps"]] == ["a/demo", "b/demo"]


# --------------------------------------------------------------------------
# poller, gh cadence, and error recovery
# --------------------------------------------------------------------------


def test_overlay_pr_keeps_open_pr_between_gh_polls() -> None:
    cached = {"slices": [{"id": "pro", "status": "pr-open", "pr": {"state": "OPEN"}, "pr_number": 69, "pr_url": "u"},
                         {"id": "mrg", "status": "pr-open", "pr": {"state": "OPEN"}, "pr_number": 71, "pr_url": "v"}]}
    fresh = {"slices": [{"id": "pro", "status": "building", "pr": "unknown", "pr_number": None, "pr_url": None},
                        {"id": "mrg", "status": "merged", "pr": "unknown", "pr_number": None, "pr_url": None}]}
    out = {s["id"]: s for s in bd.overlay_pr(fresh, cached)["slices"]}
    assert out["pro"]["status"] == "pr-open" and out["pro"]["pr_number"] == 69
    assert out["mrg"]["status"] == "merged" and out["mrg"]["pr_number"] == 71
    assert bd.overlay_pr(fresh, None) == fresh
    assert fresh["slices"][0]["status"] == "building", "inputs are not mutated"


def test_overlay_pr_never_overrides_blocked_or_known_pr() -> None:
    cached = {"slices": [{"id": "a", "status": "pr-open", "pr": {"state": "OPEN"}, "pr_number": 1, "pr_url": "u"},
                         {"id": "b", "status": "pr-open", "pr": {"state": "OPEN"}, "pr_number": 2, "pr_url": "v"}]}
    fresh = {"slices": [{"id": "a", "status": "blocked", "pr": "unknown", "pr_number": None, "pr_url": None},
                        {"id": "b", "status": "building", "pr": None, "pr_number": None, "pr_url": None}]}
    out = {s["id"]: s for s in bd.overlay_pr(fresh, cached)["slices"]}
    assert out["a"]["status"] == "blocked" and out["a"]["pr_number"] == 1
    assert out["b"]["status"] == "building" and out["b"]["pr_number"] is None, "gh answered: no PR"


def test_collect_status_retries_without_gh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[bool] = []

    def gather(root: Path, slug: str, live_ids: Any, use_gh: bool, with_lease: bool = False,
               launchers: bool = True) -> dict[str, Any]:
        assert with_lease is True, "the board asks for the watcher's lease facts"
        assert launchers is False, "a detached board never reads whose lead it is (no process list per poll)"
        calls.append(use_gh)
        if use_gh:
            raise rs.gs.GitStateError("gh timed out")
        return {"slug": slug}

    monkeypatch.setattr(bd.rs, "gather_status", gather)
    state = board_state(tmp_path)
    assert bd.collect_status(state, tmp_path, True) == {"slug": "demo"} and calls == [True, False]


def test_poller_gh_cadence_and_dedupe(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    calls, now = [], [0.0]

    def collect(st: rs.State, repo: Path, use_gh: bool) -> dict[str, Any]:
        calls.append(use_gh)
        return fake_status(st, {})

    poller = bd.Poller([state.path, state.path], tmp_path, collect=collect, clock=lambda: now[0])
    for t in (0, 5, 61):
        now[0] = t
        poller.tick()
    assert calls == [True, False, True] and len(poller.payload["roadmaps"]) == 1


def test_poller_without_gh_never_asks(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    calls: list[bool] = []
    poller = bd.Poller([state.path], tmp_path, use_gh=False,
                       collect=lambda st, repo, gh: calls.append(gh) or fake_status(st, {}), clock=lambda: 0.0)
    poller.tick()
    assert calls == [False]


def test_poller_overlays_cached_pr_between_gh_polls(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    now = [0.0]

    def collect(st: rs.State, repo: Path, use_gh: bool) -> dict[str, Any]:
        if use_gh:
            return fake_status(st, {"pro": {"status": "pr-open", "pr": {"state": "OPEN"}, "pr_number": 69}})
        return fake_status(st, {"pro": {"status": "building", "pr": "unknown", "lead-id": "lead-pro"}})

    poller = bd.Poller([state.path], tmp_path, collect=collect, clock=lambda: now[0])
    poller.tick()
    now[0] = 5
    view = poller.tick()["roadmaps"][0]
    assert ids(view, "pr-open") == ["pro"]


def test_poller_keeps_last_good_view_on_half_written_file(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    poller = bd.Poller([state.path], tmp_path, collect=lambda st, repo, gh: fake_status(st, {}), clock=lambda: 0.0)
    poller.tick()
    v1 = poller.version
    good = state.path.read_text(encoding="utf-8")
    state.path.write_text(good[: len(good) // 2], encoding="utf-8")
    view = poller.tick()["roadmaps"][0]
    assert view["slug"] == "demo" and "showing data from" in view["error"] and poller.version > v1
    state.path.write_text(good, encoding="utf-8")
    assert poller.tick()["roadmaps"][0]["error"] == ""


def test_poller_first_tick_failure_raises(tmp_path: Path) -> None:
    bad = tmp_path / "docs" / "roadmap" / "demo.md"
    bad.parent.mkdir(parents=True)
    bad.write_text("nope\n")
    with pytest.raises(rs.RoadmapError):
        bd.Poller([bad], tmp_path, collect=lambda *a: {}, clock=lambda: 0.0).tick()


def test_poller_version_ignores_generated_at(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    poller = bd.Poller([state.path], tmp_path, collect=lambda st, repo, gh: fake_status(st, {}), clock=lambda: 0.0)
    poller.tick()
    v = poller.version
    poller.tick()
    assert poller.version == v and poller.wait_for_change(v, 0.05) == v


def test_poller_wait_for_change_wakes_on_new_version(tmp_path: Path) -> None:
    import threading
    state = board_state(tmp_path)
    over: dict[str, dict[str, Any]] = {}
    poller = bd.Poller([state.path], tmp_path, collect=lambda st, repo, gh: fake_status(st, over), clock=lambda: 0.0)
    poller.tick()
    v = poller.version
    over["tri"] = {"status": "planned"}
    timer = threading.Timer(0.1, poller.tick)
    timer.start()
    try:
        assert poller.wait_for_change(v, 10) == v + 1
    finally:
        timer.join()


# --------------------------------------------------------------------------
# HTTP server, SSE, CLI
# --------------------------------------------------------------------------

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", check=True
    ).stdout.strip()


def fixture_repo(tmp_path: Path) -> Path:
    """A clone with a bare origin and one commit on main, holding BOARD_TRIAGE committed and
    pushed at `docs/roadmap/demo.md` with home = the clone. Returns the state path."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    home = tmp_path / "shop"
    subprocess.run(["git", "clone", "-q", str(origin), str(home)], check=True, capture_output=True)
    git(home, "config", "user.email", "t@example.com")
    git(home, "config", "user.name", "t")
    git(home, "checkout", "-q", "-b", "main")
    (home / "README.md").write_text("hi\n", encoding="utf-8")
    git(home, "add", "README.md")
    git(home, "commit", "-q", "-m", "init")
    git(home, "push", "-q", "-u", "origin", "main")
    state = board_state(home, home=home)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "origin", "main")
    assert state.path is not None
    return state.path


@needs_git
def test_an_after_release_task_waits_on_the_board_until_the_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """From a real status payload: an advisory gate with `ready-when` status:released sits in Planning and waits
    for "the release" at every status before `released`, is not "yours now" and adds nothing to the attention
    count; at `released` it is ready."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    path = fixture_repo(tmp_path)
    home = path.parents[2]
    state = rs.load_state(home, "demo")
    state.gates.append(rs._blank_gate(id="ship", title="Ship the job", **{"done-when": "it runs nightly",
                                                                            "ready-when": "status:released"}))
    rs.save_state(state)
    for status in ("running", "merged", "tuning", "released"):
        state = rs.load_state(home, "demo")
        state.header["status"] = status
        rs.save_state(state)
        payload = rs.gather_status(home, None, None, use_gh=False)
        view = bd.roadmap_view(state, payload)
        column, card = _gate(view, "ship")
        if status == "released":
            assert (column, card["state"], card["waits_for"]) == ("building", "ready", ""), status
            assert view["gates_ready"] and "ship" in view["gates_ready"]
        else:
            assert (column, card["state"], card["waits_for"]) == ("planning", "waiting", "the release"), status
            assert "ship" not in view["gates_ready"], status
        assert card["ready_when"] == "status:released" and card["gate_kind"] == "advisory"
        # no tick line: done after the release; on the closed roadmap it stands in TODOS.md, its task file is gone
        section = "Roadmap demo: follow-up"
        assert card["line"] == "", status
        if status == "released":
            assert (card["note"], card["detail"]) == (
                bd.GATE_TODOS_NOTE, rs.MESSAGE_3_ALREADY[0].format(section=section)), status
            assert card["note"] == "in TODOS.md" and "you_path" not in card
        else:
            assert (card["note"], card["detail"]) == (bd.GATE_AFTER_NOTE, bd.GATE_AFTER_DETAIL.format(section=section))
            assert card["you_path"].endswith("/docs/roadmap/demo.you.md"), status
        # env alone; at merged the open advisory `rel` holds the close too (`close_holds`), so it needs attention
        assert view["attention"] == payload["attention"] and payload["attention"]["gates"] == (
            2 if status == "merged" else 1), status


def _stop_signal() -> int:
    return signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM


def start_board(
    state_path: Path, *args: str, env: dict[str, str] | None = None,
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    """Launch the board the way a user would, read its one startup line (20 s guard). `env`: more variables."""
    options: dict[str, Any] = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        [sys.executable, str(BOARD), "--state", str(state_path), *args], stdout=subprocess.PIPE,
        encoding="utf-8", env={**os.environ, "ROADMAP_NO_GH": "1", **(env or {})}, **options,
    )
    assert proc.stdout is not None
    try:
        line = rs.read_startup_line(proc.stdout, 20.0)
    except rs.RoadmapError:
        proc.kill()
        proc.wait(timeout=10)
        proc.stdout.close()
        raise
    return proc, line


def stop_board(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.send_signal(_stop_signal())
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    if proc.stdout is not None:
        proc.stdout.close()


@needs_git
def test_http_smoke(tmp_path: Path) -> None:
    proc, line = start_board(fixture_repo(tmp_path))
    try:
        # pid is the interpreter's own: a Windows venv python.exe is a launcher with a child, so not proc.pid
        assert line["url"].startswith("http://127.0.0.1:") and isinstance(line["pid"], int) and line["roadmaps"] == ["demo"]
        assert line["url"] == f"http://127.0.0.1:{line['port']}/" and line["port"] in bd.PORT_RANGE
        state = json.loads(urlopen(line["url"] + "api/state", timeout=10).read())
        assert state["roadmaps"][0]["slug"] == "demo" and len(state["roadmaps"][0]["columns"]) == 5
        page = urlopen(line["url"], timeout=10).read().decode("utf-8")
        assert "board.js" in page and "board.css" in page
        assert urlopen(line["url"] + "board.js", timeout=10).status == 200
        assert urlopen(line["url"] + "board.css", timeout=10).status == 200
        with pytest.raises(HTTPError) as exc:
            urlopen(line["url"] + "../roadmap_state.py", timeout=10)
        assert exc.value.code == 404
        with pytest.raises(HTTPError) as exc:
            urlopen(line["url"] + "README.md", timeout=10)
        assert exc.value.code == 404
        with pytest.raises(HTTPError) as exc:
            urlopen(Request(line["url"] + "api/state", data=b"{}", method="POST"), timeout=10)
        assert exc.value.code == 405
        assert rs.board_alive(line["url"], "demo") is True
    finally:
        stop_board(proc)


@needs_git
def test_foreign_host_header_is_forbidden(tmp_path: Path) -> None:
    proc, line = start_board(fixture_repo(tmp_path))
    try:
        for path in ("api/state", "api/events", ""):
            with pytest.raises(HTTPError) as exc:
                urlopen(Request(line["url"] + path, headers={"Host": "evil.example"}), timeout=10)
            assert exc.value.code == 403, path
        with pytest.raises(HTTPError) as exc:
            urlopen(Request(line["url"] + "api/state", headers={"Host": f"evil.example:{line['port']}"}), timeout=10)
        assert exc.value.code == 403
        for host in (f"127.0.0.1:{line['port']}", f"localhost:{line['port']}", f"[::1]:{line['port']}"):
            assert urlopen(Request(line["url"] + "api/state", headers={"Host": host}), timeout=10).status == 200
        assert urlopen(line["url"] + "api/state", timeout=10).status == 200
    finally:
        stop_board(proc)


@needs_git
def test_sse_first_event_then_disconnect(tmp_path: Path) -> None:
    proc, line = start_board(fixture_repo(tmp_path))
    try:
        stream = urlopen(line["url"] + "api/events", timeout=10)
        assert stream.headers["Content-Type"].startswith("text/event-stream")
        lines = [stream.readline().decode("utf-8").strip() for _ in range(2)]
        assert lines[0] == "event: state" and json.loads(lines[1][len("data: "):])["roadmaps"][0]["slug"] == "demo"
        stream.close()
        assert urlopen(line["url"] + "api/state", timeout=10).status == 200
    finally:
        stop_board(proc)


@needs_git
def test_port_in_use_is_an_error(tmp_path: Path) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        out = subprocess.run([sys.executable, str(BOARD), "--state", str(fixture_repo(tmp_path)), "--port", str(port)],
                             capture_output=True, encoding="utf-8", timeout=30, env={**os.environ, "ROADMAP_NO_GH": "1"})
    assert out.returncode == 1 and "error" in json.loads(out.stdout)
    assert len(out.stdout.strip().splitlines()) == 1


def test_auto_port_skips_a_busy_one() -> None:
    poller = bd.Poller([], Path.cwd())
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        with pytest.raises(OSError):
            bd.make_server(poller, port)
    server = bd.make_server(poller, None)
    try:
        assert server.server_address[0] == "127.0.0.1" and server.server_address[1] in bd.PORT_RANGE
    finally:
        server.server_close()


def test_make_server_never_looks_up_a_host_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """HTTPServer.server_bind names the server by socket.getfqdn("127.0.0.1"), a reverse DNS
    lookup that stalled every board start on macOS runners past the startup deadline."""
    def no_lookup(*args: Any) -> str:
        raise AssertionError(f"socket.getfqdn{args}")

    monkeypatch.setattr(socket, "getfqdn", no_lookup)
    server = bd.make_server(bd.Poller([], Path.cwd()), None)
    try:
        assert server.server_address[0] == "127.0.0.1" and server.server_address[1] in bd.PORT_RANGE
        assert (server.server_name, server.server_port) == server.server_address[:2]
    finally:
        server.server_close()


def test_missing_state_file_is_an_error(tmp_path: Path) -> None:
    out = subprocess.run([sys.executable, str(BOARD), "--state", str(tmp_path / "nope.md")],
                         capture_output=True, encoding="utf-8", timeout=30)
    assert out.returncode == 1 and "error" in json.loads(out.stdout)


def test_missing_state_argument_is_an_error() -> None:
    out = subprocess.run([sys.executable, str(BOARD)], capture_output=True, encoding="utf-8", timeout=30)
    assert out.returncode == 1 and "error" in json.loads(out.stdout)


@needs_git
def test_stop_signal_exits_zero(tmp_path: Path) -> None:
    proc, _ = start_board(fixture_repo(tmp_path))
    try:
        proc.send_signal(_stop_signal())
        assert proc.wait(timeout=15) == 0
    finally:
        stop_board(proc)


def test_stop_handlers_are_set_before_the_startup_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whoever reads the startup line may send the stop signal at once; were the handlers set
    after it, the signal's default action would end the board (exit -15; 0xC000013A on Windows)."""
    names = [name for name in ("SIGTERM", "SIGINT", "SIGBREAK") if hasattr(signal, name)]
    before = {name: signal.getsignal(getattr(signal, name)) for name in names}
    seen: dict[str, Any] = {}

    class FakePoller:
        payload: dict[str, Any] = {"roadmaps": [{"slug": "demo"}]}
        frozen_at = None

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def tick(self) -> dict[str, Any]:
            return self.payload

        def run(self, stop: Any) -> None:
            stop.wait()

    class FakeServer:
        server_address = ("127.0.0.1", 5399)
        tabs = bd.TabWatch()

        def serve_forever(self) -> None:
            pass

        def shutdown(self) -> None:
            pass

        def server_close(self) -> None:
            pass

    def emit(obj: dict[str, Any]) -> None:
        seen["line"] = obj
        seen.update({name: signal.getsignal(getattr(signal, name)) for name in names})

    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")  # main sets it; monkeypatch puts it back
    monkeypatch.setattr(bd, "Poller", FakePoller)
    monkeypatch.setattr(bd, "make_server", lambda poller, port: FakeServer())
    monkeypatch.setattr(bd, "_emit", emit)
    try:
        assert bd.main(["--state", "demo.md"]) == 0
    finally:
        for name, handler in before.items():
            signal.signal(getattr(signal, name), handler)
    assert seen["line"]["url"] == "http://127.0.0.1:5399/" and seen["line"]["pid"] == os.getpid()
    handlers = {name: seen[name] for name in names}
    assert all(callable(h) and h is not before[name] for name, h in handlers.items()), handlers
    assert len({id(h) for h in handlers.values()}) == 1, "one handler for every stop signal"


def test_stalled_startup_leaves_its_stack_on_stderr(tmp_path: Path) -> None:
    """A startup that hangs writes the main thread's stack to stderr (once), which board_start
    then puts in its error: a missing board says where it stalled."""
    code = (
        "import sys, time\n"
        f"sys.path.insert(0, {str(BOARD.parent)!r})\n"
        "import roadmap_board as bd\n"
        "bd.STARTUP_STACK_SECONDS = 0.5\n"
        "def stalled_tick(self):\n"
        "    time.sleep(5)\n"
        "    raise SystemExit(7)\n"
        "bd.Poller.tick = stalled_tick\n"
        f"sys.exit(bd.main(['--state', {str(tmp_path / 'demo.md')!r}]))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, encoding="utf-8", timeout=60)
    assert out.returncode == 7 and out.stdout == ""
    assert out.stderr.count("board startup still busy after 0.5 s") == 1, out.stderr
    assert "in stalled_tick" in out.stderr and "in main" in out.stderr, out.stderr


# --------------------------------------------------------------------------
# the page
# --------------------------------------------------------------------------

BOARD_DIR = BOARD.parent / "board"


def test_static_assets_are_self_contained() -> None:
    for name in ("index.html", "board.css", "board.js"):
        text = (BOARD_DIR / name).read_text(encoding="utf-8")
        assert "http://" not in text and "https://" not in text, name


def test_board_js_never_injects_html() -> None:
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    for api in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert api not in js


def test_board_js_survives_a_malformed_hash() -> None:
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    calls = [m.start() for m in re.finditer(r"decodeURIComponent\(", js)]
    assert calls, "board.js decodes the location hash"
    for at in calls:
        assert "try {" in js[max(0, at - 80):at], "decodeURIComponent sits inside a try block"
        assert "catch" in js[at:at + 200], "a malformed #%E0 must not throw at load"


def test_the_page_holds_no_tag_that_would_end_its_inline_copy() -> None:
    """A saved copy carries board.js inside a script element and board.css inside a style element: neither may
    hold the text that ends its element or starts a comment that would hide the end."""
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    css = (BOARD_DIR / "board.css").read_text(encoding="utf-8")
    assert not re.search(r"<(?:/?script|!--)", js, re.I)
    assert not re.search(r"</style", css, re.I) and "url(" not in css and "@import" not in css


def test_a_copy_asks_the_board_for_nothing() -> None:
    """The copy's branch at the start applies its own data and writes the footer line; the event stream, the polls
    and the "stopped updating" clock run only on the live page. The Save button is never put in a copy."""
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    start = js.index("  if (copyData) {\n")
    copy_branch = js[start:js.index("  } else {", start)]
    live_branch = js[js.index("  } else {", start):]
    for call in ("connect(", "fetch(", "EventSource", "setInterval", "startPolling("):
        assert call not in copy_branch, call
    assert "connect();" in live_branch and "setInterval(renderConn" in live_branch
    assert '"A copy saved " +' in copy_branch and '". It holds paths on this computer."' in copy_branch
    assert "if (!copyData) strip.appendChild(saveBox(" in js
    assert 'get("/"), get("/board.css"), get("/board.js")' in js and 'cache: "no-store"' in js


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(
    NODE is None, reason="node is not on PATH: the copy is built by board.js's own function, which needs a JS engine")
# text a card title, a log line or a checklist item may hold: each must stay text in the copy
HOSTILE = ["</script><script>alert(1)</script>", "<!--<script>", "</SCRIPT >", "a\u2028b\u2029c", "]]>",
           "$& $' $` $$", "<b>bold</b> & co", "-->", "\\u003c"]
COPY_RUNNER = r"""
const fs = require("fs");
const path = require("path");
const [boardJs, dataFile] = process.argv.slice(2);
const dir = path.dirname(boardJs);
const { boardCopyHtml } = require(boardJs);
const read = (name) => fs.readFileSync(path.join(dir, name), "utf8");
const index = read("index.html"), css = read("board.css"), js = read("board.js");
const data = JSON.parse(fs.readFileSync(dataFile, "utf8"));
process.stdout.write(JSON.stringify({
  html: boardCopyHtml(index, css, js, data),
  refused: [boardCopyHtml(index, css + "</style>", js, data), boardCopyHtml(index, css, js + "<!--", data),
            boardCopyHtml(index, css, js + "</script>", data), boardCopyHtml("<html></html>", css, js, data)],
}));
"""


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.starts: list[tuple[str, dict[str, str]]] = []
        self.scripts: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Any]]) -> None:
        self.starts.append((tag, {k: v or "" for k, v in attrs}))
        if tag == "script":
            self._in_script = True
            self.scripts.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_script = False

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self.scripts[-1] += data


@needs_node
def test_save_a_copy_builds_one_file_that_keeps_every_text_as_text(tmp_path: Path) -> None:
    """Plan item 4.2, without a browser: board.js's own builder, run under Node on the files the board serves and a
    payload whose card title, log line and checklist item hold hostile text. One file; nothing in it loads from the
    board (no `src`, no link but the inline icon); exactly the two script elements, the data one holding no `<` at
    all; the data parses back equal; a stylesheet or script that would break the copy is refused."""
    state = board_state(tmp_path)
    view = bd.roadmap_view(state, fake_status(state, EVERY))
    card = next(c for col in view["columns"] for c in col["cards"] if c.get("id") == "bld")
    card["title"] = card["description"] = " ".join(HOSTILE)
    card["log"] = list(HOSTILE)
    card["checklist"] = [{"text": text, "done": False} for text in HOSTILE]
    view["closing_message"] = "\n".join(HOSTILE)
    data = {"generated_at": "2026-12-19T23:41:00", "frozen": True, "roadmaps": [view], "saved": "2026-12-19 23:42"}
    data_file = tmp_path / "data.json"
    data_file.write_text(json.dumps(data), encoding="utf-8")
    runner = tmp_path / "runner.js"
    runner.write_text(COPY_RUNNER, encoding="utf-8")
    out = subprocess.run([str(NODE), str(runner), str((BOARD_DIR / "board.js").resolve()), str(data_file)],
                         capture_output=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    result = json.loads(out.stdout)
    html = result["html"]
    assert result["refused"] == ["", "", "", ""]
    assert html.count("<html") == 1 and html.count("</html>") == 1
    parser = _Tags()
    parser.feed(html)
    parser.close()
    scripts = [attrs for tag, attrs in parser.starts if tag == "script"]
    assert scripts == [{"type": "application/json", "id": "board-copy"}, {}]
    assert len(re.findall(r"<script", html, re.I)) == 2 and len(re.findall(r"</script", html, re.I)) == 2
    assert not [attrs for _, attrs in parser.starts if "src" in attrs]
    assert [attrs["href"] for _, attrs in parser.starts if "href" in attrs] == ["data:,"]
    assert [tag for tag, _ in parser.starts].count("style") == 1
    assert [attrs for tag, attrs in parser.starts if tag == "link"] == [{"rel": "icon", "href": "data:,"}]
    raw = parser.scripts[0]
    assert "<" not in raw and ">" not in raw and "&" not in raw and "\u2028" not in raw
    assert json.loads(raw) == data
    # as the board serves them: the bytes on disk, whatever their line ends
    assert parser.scripts[1].strip() == (BOARD_DIR / "board.js").read_bytes().decode("utf-8").strip()
    assert (BOARD_DIR / "board.css").read_bytes().decode("utf-8").strip() in html


def test_index_has_the_mount_points_board_js_uses() -> None:
    html = (BOARD_DIR / "index.html").read_text(encoding="utf-8")
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    for ident in ("tabs", "banner", "strip", "board", "links", "drawer"):
        assert f'id="{ident}"' in html and f'"{ident}"' in js
    assert "/api/events" in js and "/api/state" in js


def test_css_carries_the_theme() -> None:
    css = (BOARD_DIR / "board.css").read_text(encoding="utf-8").lower()
    for token in ("#0b0b0c", "#1c1c1f", "#2e2e32", "#f97316", "#3fae6a", "#8ab4f8", "#ff6b6b", "jetbrains mono"):
        assert token in css


# --------------------------------------------------------------------------
# the state tool's board start / board stop against this real server
# --------------------------------------------------------------------------


def pid_alive(pid: int) -> bool:
    """Is `pid` a running process? Never signals it (on Windows signal 0 is CTRL_C_EVENT)."""
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            kernel32.CloseHandle(handle)
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)  # reap it if it is our own exited child
        if done == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_board(url: str, slug: str, pid: int | None) -> None:
    """Stop a board `board start` started detached, only while `url` still answers with `slug` and this `pid` (the
    rule of `board_stop`). Never by the bare pid: a board that ended by itself (a frozen one, after its tabs) leaves
    its pid to the next process, often another test worker's git or state tool, which would be killed instead."""
    if pid is None or not url or not rs.board_alive(url, slug, pid=pid):
        return
    try:  # Windows refuses to stop a process that is already exiting; that error
        os.kill(pid, signal.SIGTERM)  # would hide the assertion that brought us here
    except OSError:
        pass


def _wait_until(check: Any, seconds: float) -> bool:
    import time
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.2)
    return check()


@needs_git
def test_board_start_real_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    home = fixture_repo(tmp_path).parents[2]
    state = rs.load_state(home, "demo")
    pid: int | None = None
    url = ""
    try:
        started = rs.board_start(state, port=None)
        saved = rs.load_state(home, "demo")
        pid = int(saved.header["board-pid"])
        url = saved.header["board-url"]
        assert started == {"url": url, "pid": pid, "reused": False, "opened": False}
        assert url.startswith("http://127.0.0.1:") and pid != os.getpid()
        assert rs.board_alive(url, "demo") is True
        # the stored pid is the serving interpreter's own, not a venv launcher's
        served = json.loads(urlopen(url + "api/state", timeout=10).read())
        assert served["pid"] == pid and pid_alive(pid)
        assert rs.board_start(saved, port=None)["reused"] is True
        assert rs.board_stop(saved) == {"stopped": True}
        # killing a launcher instead would leave the server answering
        assert _wait_until(lambda: not pid_alive(pid), 10), f"board pid {pid} still running"
        assert _wait_until(lambda: not rs.board_alive(url, "demo", timeout=0.5), 10)
        after = rs.load_state(home, "demo")
        assert after.header["board-url"] == "" and after.header["board-pid"] == ""
    finally:
        kill_board(url, "demo", pid)


# --------------------------------------------------------------------------
# intake pills, the card's description and model, the Close card
# --------------------------------------------------------------------------

ALL_MERGED: dict[str, dict[str, Any]] = {
    **{sid: {"status": "merged"} for sid in ("tri", "pla", "que", "bld", "stl", "pro", "mrg", "blk")},
    "prk": {"status": "parked"},
}


def _close(view: dict[str, Any]) -> dict[str, Any] | None:
    return next((c for col in view["columns"] for c in col["cards"] if c["kind"] == "close"), None)


def test_slice_card_carries_description_model_tunes_codex_result() -> None:
    it = item(id="t1-api", description="Return the order table | not a list.", model="opus-5-5", tunes="api",
              codex_result="failed: timeout")
    card = bd.slice_card(it, {"t1-api": it}, [], 45)
    assert card["description"] == "Return the order table | not a list."
    assert card["model"] == "opus-5-5" and card["tunes"] == "api" and card["codex_result"] == "failed: timeout"
    bare = bd.slice_card(item(id="x"), {}, [], 45)
    assert (bare["description"], bare["model"], bare["tunes"], bare["codex_result"]) == ("", "", "", "")


@pytest.mark.parametrize("status", ["discussing", "settled"])
def test_intake_pills_sit_in_planning(status: str) -> None:
    it = item(id="x", status=status)
    assert bd.column_of(it) == "planning"
    card = bd.slice_card(it, {"x": it}, [], 45)
    assert card["status"] == status and card["column"] == "planning" and card["led"] == "off" and card["why"]


def test_intake_view_places_discussing_and_settled_cards(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "intake"
    over = {sid: {"status": "settled"} for sid in ("tri", "pla", "que", "bld", "stl", "pro", "mrg", "blk")}
    over["que"] = {"status": "discussing"}
    over["prk"] = {"status": "parked"}
    view = bd.roadmap_view(state, fake_status(state, over))
    planning = next(col for col in view["columns"] if col["id"] == "planning")["cards"]
    assert [c["id"] for c in planning if c["kind"] == "slice"] == ["tri", "pla", "que", "bld", "stl", "pro", "mrg", "blk"]
    assert {c["status"] for c in planning if c["kind"] == "slice"} == {"settled", "discussing"}
    assert view["status"] == "intake" and _close(view) is None


def test_close_card_ends_the_merged_column_at_merged(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "merged"
    status = fake_status(state, ALL_MERGED, preview_url="https://dev.example.test/",
                         you_path="/r/docs/roadmap/demo.you.md")
    view = bd.roadmap_view(state, status)
    merged = next(col for col in view["columns"] if col["id"] == "merged")["cards"]
    card = merged[-1]
    assert card["kind"] == "close" and card["id"] == "close" and card["column"] == "merged"
    assert card["state"] == "merged" and card["tune_round"] == 0 and card["owner"] == "you"
    home = Path(state.header["home"]).as_posix()
    # message 2's Step 1 head and Step 2, in its words: the constants, never retyped; the header has no preview
    assert card["lines"] == [
        rs.MESSAGE_2_STEP_1_RESULT.format(where="the trunk `dev`"),
        rs.MESSAGE_2_STEP_2.format(folder=home),
        rs.MESSAGE_2_DONE.format(folder="", what=rs.MESSAGE_2_RELEASES_ONE.format(trunk="dev", main="main")),
        rs.MESSAGE_2_TUNE.format(folder=""),
    ]
    payload = {**status, "main_branch": "main"}
    assert card["lines"] == [rs.message_two_step_one(state, tmp_path, payload),
                             *rs.message_two_choices(state, tmp_path, payload)]
    assert card["lines"][0] == "**Step 1: review the result** on the trunk `dev`"
    assert card["lines"][2] == ("- **It looks right:** type `/roadmap:done`. It asks once, then releases the trunk"
                                " `dev` to `main` (this may deploy your live site).")
    assert not any("Satisfied" in line for line in card["lines"])
    assert card["text"] == "Waiting on you"
    assert card["preview_url"] == "https://dev.example.test/"
    assert card["you_path"] == "/r/docs/roadmap/demo.you.md"
    assert view["status"] == "merged · waiting on you"
    gates = [c for c in merged if c["kind"] == "gate"]
    assert gates and all(g["you_path"] == "/r/docs/roadmap/demo.you.md" for g in gates)
    # a task that holds the close: message 1's count and that it comes before the review, nothing else
    held = _close(bd.roadmap_view(state, {**status, "close_holds": ["env", "rel"]}))
    assert held is not None and held["lines"] == [rs.MESSAGE_1_HOLD.format(tasks=rs.MESSAGE_1_TASKS[1].format(n=2))]
    assert held["lines"] == ["2 manual tasks need you before you can review it."]
    one = _close(bd.roadmap_view(state, {**status, "close_holds": ["env"]}))
    assert one is not None and one["lines"] == ["1 manual task needs you before you can review it."]


def test_close_card_names_no_release_for_a_repository_whose_slices_were_all_parked(tmp_path: Path) -> None:
    """At `merged` with no hold, a second repository whose only slice was parked received no merge: the Close card
    (through `_close_choices` and the status payload, whose slices carry `repo` as `gather_status` writes it) names
    one release, this repository's, never "both repositories". A merge there makes it two."""
    state = board_state(tmp_path)
    state.header["status"] = "merged"
    state.repos.append({**{col: "" for col in rs.REPO_COLUMNS}, "name": "api", "path": (tmp_path / "api").as_posix(),
                        "trunk": "dev", "home": (tmp_path / "api-dev").as_posix()})
    over = {sid: {**value, "repo": ""} for sid, value in ALL_MERGED.items()}  # `prk`, parked, names no repository
    card = _close(bd.roadmap_view(state, fake_status(state, over, status="merged", main_branch="main")))
    assert card is not None and card["lines"][2] == rs.MESSAGE_2_DONE.format(
        folder="", what=rs.MESSAGE_2_RELEASES_ONE.format(trunk="dev", main="main"))
    assert not any("both repositories" in line for line in card["lines"])
    over["mrg"] = {"status": "merged", "repo": "api"}
    two = _close(bd.roadmap_view(state, fake_status(state, over, status="merged", main_branch="main")))
    assert two is not None and two["lines"][2] == rs.MESSAGE_2_DONE.format(folder="", what=rs.MESSAGE_2_RELEASES_TWO)


def test_close_card_during_a_tune_round_reads_the_round(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "tuning"
    state.header["tune-round"] = "1"
    view = bd.roadmap_view(state, fake_status(state, ALL_MERGED, tune_round=2))
    card = _close(view)
    assert card is not None and card["state"] == "tuning" and card["tune_round"] == 2, "the payload wins"
    assert card["text"] == "Tune round 2 in progress" and view["status"] == "tune round 2"
    assert card["lines"] == [], "no choice while the round runs"
    status = fake_status(state, ALL_MERGED)
    assert bd.roadmap_view(state, status)["status"] == "tune round 1", "the header when the payload has none"


def test_close_card_at_released_reads_the_close_date(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "released"
    rs.append_log(state, "set header - status=released", now=rs.datetime(2026, 11, 7, 18, 30))
    view = bd.roadmap_view(state, fake_status(state, ALL_MERGED, you_path="/r/docs/roadmap/demo.you.md"))
    card = _close(view)
    assert card is not None and card["state"] == "released" and card["text"] == "Closed 2026-11-07"
    assert view["status"] == "released" and card["lines"] == []
    # the close deleted the task file: no card names it, and no task card says to tick it
    assert "you_path" not in card and ".you.md" not in json.dumps(view)
    gates = [c for col in view["columns"] for c in col["cards"] if c["kind"] == "gate"]
    assert gates and all(g["line"] == "" and "you_path" not in g for g in gates)


@pytest.mark.parametrize("text", [
    "look-at keys: status=released", "go took: set header - status=released", "set header - status=released now",
    "notes on set header - status=released", "set header - status=released extra", "set header status=released",
])
def test_close_date_reads_only_the_line_done_writes(tmp_path: Path, text: str) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "released"
    rs.append_log(state, text, now=rs.datetime(2026, 11, 3, 9, 0))
    card = _close(bd.roadmap_view(state, fake_status(state, ALL_MERGED)))
    assert card is not None and card["text"] != "Closed 2026-11-03", text
    rs.append_log(state, "set header - status=released", now=rs.datetime(2026, 11, 7, 18, 30))
    card = _close(bd.roadmap_view(state, fake_status(state, ALL_MERGED)))
    assert card is not None and card["text"] == "Closed 2026-11-07"


def test_no_close_card_while_running(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "running"
    view = bd.roadmap_view(state, fake_status(state, ALL_MERGED))
    assert _close(view) is None and view["status"] == "running"
    assert bd.close_card({"status": "running"}) is None


# --------------------------------------------------------------------------
# card face, drawer, pills, strip
# --------------------------------------------------------------------------


def test_board_js_shows_description_model_tunes_codex_and_close() -> None:
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    for token in ("card.description", "card.model", 'kind === "close"', "card.tunes", "codex_result", "you_path",
                  '"p-discuss"', '"p-settled"', '"badge tune"', '"model"'):
        assert token in js, token
    assert 'startsWith("failed:")' in js, "a failed Codex review reads red"
    assert "closeCard(card)" in js and "fillCloseDrawer(card, view)" in js, "a close card never takes the slice path"


def test_css_styles_intake_pills_tune_badge_and_close() -> None:
    css = (BOARD_DIR / "board.css").read_text(encoding="utf-8")
    for token in (".p-discuss", ".p-settled", ".badge.tune", ".sc.close", ".drawer .model", "#e6d36a",
                  "text-overflow: ellipsis", "font-family: system-ui, sans-serif"):
        assert token in css, token


# --------------------------------------------------------------------------
# hover lines
# --------------------------------------------------------------------------


def test_board_js_draws_lines_by_side_and_state() -> None:
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    for token in ("#c084fc", "#38bdf8", "marker-end", '"faded"', "needs · ", '"feeds"', '"5 4"',
                  '"stroke-width", "2"', "- 28", "+ 28"):
        assert token in js, token
    assert js.count('createElementNS(SVG_NS, "marker")') == 1 and js.count('createElementNS(SVG_NS, "defs")') == 1
    body = js[js.index("function linkedIds("):]
    body = body[:body.index("\n  }\n")]
    assert re.search(r"return \{\s*up", body), "linkedIds returns {up, down}"
    clear_links = js[js.index("function clearLinks("):]
    clear_links = clear_links[:clear_links.index("\n  }\n")]
    assert ".tag" in clear_links and "faded" in clear_links, "clearLinks removes the tags and the fade"


def test_css_fades_and_tags() -> None:
    css = (BOARD_DIR / "board.css").read_text(encoding="utf-8")
    for token in (".sc.faded { opacity: .35", ".tag {", ".tag.needs", ".tag.feeds", "#c084fc", "#38bdf8"):
        assert token in css, token


def test_cross_column_lines_attach_at_facing_edges() -> None:
    js = (BOARD_DIR / "board.js").read_text(encoding="utf-8")
    body = js[js.index("function sideLine("):]
    body = body[:body.index("\n  }\n")]
    assert "Math.abs(a.left - b.left) < 4" in body, "one column keeps the outward bow"
    assert "depOnRight ? dep.left : dep.right" in body and "depOnRight ? dependent.right : dependent.left" in body
    assert "(sx + ex) / 2" in body, "across columns the curve bends midway between the facing edges"


def _merged_view(tmp_path: Path, **top: Any) -> tuple[rs.State, dict[str, Any]]:
    state = board_state(tmp_path)
    state.header["status"] = "merged"
    return state, bd.roadmap_view(state, fake_status(state, ALL_MERGED, status="merged", **top))


def test_close_lines_when_the_trunk_is_main_and_no_preview(tmp_path: Path) -> None:
    state, view = _merged_view(tmp_path, trunk="main", main_branch="main")
    card = _close(view)
    home = Path(state.header["home"]).as_posix()
    assert card is not None and card["lines"] == [
        rs.MESSAGE_2_STEP_1_RESULT.format(where="`main`"),
        rs.MESSAGE_2_STEP_2.format(folder=home),
        rs.MESSAGE_2_DONE.format(folder="", what=rs.MESSAGE_2_CLOSES),
        rs.MESSAGE_2_TUNE.format(folder=""),
    ]
    assert card["lines"][2] == "- **It looks right:** type `/roadmap:done`. It closes the roadmap; the work is already on main."


def test_close_lines_send_done_to_the_main_checkout_when_intake_made_home(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    state.header["status"] = "merged"
    state.header["home-created"] = "yes"
    state.header["preview-url"] = "https://dev.example.test/"
    home = Path(state.header["home"]).as_posix()
    view = bd.roadmap_view(state, fake_status(state, ALL_MERGED, status="merged", main_checkout="/r/app"))
    card = _close(view)
    assert card is not None and card["lines"] == [
        rs.MESSAGE_2_STEP_1,
        rs.MESSAGE_2_STEP_2_EACH,
        rs.MESSAGE_2_DONE.format(folder=rs.MESSAGE_2_IN.format(folder="/r/app"),
                                 what=rs.MESSAGE_2_RELEASES_ONE.format(trunk="dev", main="main")),
        rs.MESSAGE_2_TUNE.format(folder=rs.MESSAGE_2_IN.format(folder=home)),
    ]
    assert card["lines"][0] == "**Step 1: review the preview**"
    assert card["lines"][2].startswith("- **It looks right:** in `/r/app`, type `/roadmap:done`.")
    state.header["home-created"] = ""
    plain = _close(bd.roadmap_view(state, fake_status(state, ALL_MERGED, status="merged", main_checkout="/r/app")))
    assert plain is not None and plain["lines"][1] == rs.MESSAGE_2_STEP_2.format(folder=home)


def test_close_lines_name_the_detected_main(tmp_path: Path) -> None:
    _, view = _merged_view(tmp_path, main_branch="master")
    card = _close(view)
    assert card is not None and card["lines"][2] == rs.MESSAGE_2_DONE.format(
        folder="", what=rs.MESSAGE_2_RELEASES_ONE.format(trunk="dev", main="master"))
    _, same_view = _merged_view(tmp_path / "same", trunk="master", main_branch="master")
    same = _close(same_view)
    assert same is not None and same["lines"][2] == rs.MESSAGE_2_DONE.format(folder="", what=rs.MESSAGE_2_CLOSES)


def test_roadmap_view_passes_the_status_main_branch_to_the_close_card(tmp_path: Path) -> None:
    _, view = _merged_view(tmp_path, main_branch="trunk-main")
    card = _close(view)
    assert card is not None and card["lines"][2].endswith("to `trunk-main` (this may deploy your live site).")
    _, bare = _merged_view(tmp_path / "bare", trunk="")
    assert _close(bare) is not None and _close(bare)["lines"] == [], "no trunk in the payload: no choice is guessed"


def test_strip_accent_outranks_the_strip_value_colour() -> None:
    css = (BOARD_DIR / "board.css").read_text(encoding="utf-8")
    assert ".rm .top .v.acc { color: #F97316; }" in css, "waiting on you reads orange"


# --------------------------------------------------------------------------
# a paused slice (relaunch --pause) is neither building nor blocked
# --------------------------------------------------------------------------


@needs_git
def test_board_payload_separates_paused_from_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime

    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    state_path = fixture_repo(tmp_path)
    home = state_path.parents[2]
    wt = tmp_path / "worktrees" / "shop-bld"
    git(home, "worktree", "add", "-q", str(wt), "-b", "feature/bld")
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "bld", [f"worktree={wt.as_posix()}", "branch=feature/bld", "lead-id=lead-bld"])
    rs.apply_set(state, "slice", "blk", ["blocked=needs the API key; yours: add it, then /roadmap:run"])
    rs.save_state(state)
    building = bd.board_payload([bd.load_state_file(state_path)], home)["roadmaps"][0]
    assert building["leads"]["live"] == 1 and building["attention"]["blocked"] == 1
    rs.relaunch(rs.load_state(home, None), home, "bld", pause="limit", now=datetime(2026, 11, 26, 14, 5), use_gh=False)
    status = rs.gather_status(home, None, None, use_gh=False, now=datetime(2026, 11, 26, 14, 10).timestamp())
    for payload in (status, {**status, "attention": None}):  # the status's own count, and the board's fallback
        view = bd.roadmap_view(bd.load_state_file(state_path), payload)
        assert view["attention"]["blocked"] == 1, view["attention"]
        assert view["leads"]["live"] == 0, "a paused slice holds no lead"
        cards = {c["id"]: c for col in view["columns"] for c in col["cards"]}
        paused, blocked = cards["bld"], cards["blk"]
        assert paused["status"] == "paused" and paused["column"] == "building"
        assert paused["why"] == "Paused: usage limit; the run relaunches it after 2026-11-26T15:05.", paused["why"]
        assert paused["action"] == "" and paused["led"] != "bad"
        assert paused["paused"] == {"cause": "limit", "retry_after": "2026-11-26T15:05", "due": False}
        assert blocked["status"] == "blocked" and blocked["led"] == "bad"
        assert blocked["action"] == "needs the API key; yours: add it, then /roadmap:run"
    # an older payload with no `paused` field: the card asks the state script's own judge
    older = {**status, "slices": [{k: v for k, v in s.items() if k != "paused"} for s in status["slices"]]}
    card = bd.slice_card(next(s for s in older["slices"] if s["id"] == "bld"), {}, [], 45)
    assert card["why"] == "Paused: usage limit; the run relaunches it after 2026-11-26T15:05." and card["paused"] is None
    rs.relaunch(rs.load_state(home, None), home, "bld", pause="slot", now=datetime(2026, 11, 26, 14, 6), use_gh=False)
    view = bd.board_payload([bd.load_state_file(state_path)], home)["roadmaps"][0]
    slot = next(c for col in view["columns"] for c in col["cards"] if c["id"] == "bld")
    assert slot["why"] == "Paused: waiting for a lead slot; the run relaunches it when one is free."
    assert view["attention"]["blocked"] == 1


@needs_git
def test_status_attention_leaves_out_a_resolving_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    state_path = fixture_repo(tmp_path)
    home = state_path.parents[2]
    state = rs.load_state(home, None)
    rs.apply_set(state, "slice", "blk", ["blocked=needs the API key; yours: add it, then /roadmap:run"])
    rs.save_state(state)
    assert rs.gather_status(home, None, None, use_gh=False)["attention"]["blocked"] == 1
    rs.apply_set(state, "slice", "bld", [f"blocked={CUT_RESOLVING}"])
    rs.save_state(state)
    status = rs.gather_status(home, None, None, use_gh=False)
    assert status["attention"]["blocked"] == 1 and status["counts"]["blocked"] == 2
    rs.apply_set(state, "slice", "bld", [f"blocked={CUT_QUESTION}"])
    rs.save_state(state)
    status = rs.gather_status(home, None, None, use_gh=False)
    assert status["attention"]["blocked"] == 2
    view = bd.roadmap_view(bd.load_state_file(state_path), status)
    assert view["attention"]["blocked"] == 2


@needs_git
def test_the_label_names_the_repository_not_the_home_folder(tmp_path: Path) -> None:
    """Under `<worktree_root>/<repo>/<trunk>` the home folder is named after the trunk; the board
    takes the repository's name from the main checkout, so the key stays `shop/demo`."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    main = tmp_path / "shop"
    subprocess.run(["git", "clone", "-q", str(origin), str(main)], check=True, capture_output=True)
    git(main, "config", "user.email", "t@example.com")
    git(main, "config", "user.name", "t")
    git(main, "checkout", "-q", "-b", "main")
    (main / "README.md").write_text("hi\n", encoding="utf-8")
    git(main, "add", "README.md")
    git(main, "commit", "-q", "-m", "init")
    git(main, "branch", "dev")
    git(main, "branch", "feature/flat")
    layouts = {"new": (tmp_path / "wt" / "shop" / "dev", "dev"), "flat": (tmp_path / "wt" / "shop-dev", "feature/flat")}
    for name, (home, branch) in layouts.items():
        git(main, "worktree", "add", "-q", str(home), branch)
        state = board_state(tmp_path / name, home=home)
        view = bd.board_payload([state], tmp_path, statuses=[fake_status(state, {})], now=0)["roadmaps"][0]
        assert view["repo"] == "shop" and view["key"] == "shop/demo", name
    # a home that is gone falls back to its own folder name
    state = board_state(tmp_path / "gone", home=tmp_path / "gone-home" / "gone")
    view = bd.board_payload([state], tmp_path, statuses=[fake_status(state, {})], now=0)["roadmaps"][0]
    assert view["repo"] == "gone"


# --------------------------------------------------------------------------
# task 4: running now, the integration steps, paused and waiting, go and models,
# a gate's look-at, the tick, the build
# --------------------------------------------------------------------------

AGENTS: list[dict[str, Any]] = [
    {"name": "lead-bld", "role": "lead", "subject": "bld", "attempt": 2, "since": "2026-11-28T10:00", "age": 5,
     "stage": "", "lost": False, "restarts": 1,
     "helpers": [{"name": "implementer-1", "since": "2026-11-28T10:20"}, {"name": "reviewer", "since": "2026-11-28T10:40"}]},
    {"name": "plan-tri", "role": "planner", "subject": "tri", "attempt": 1, "since": None, "age": None,
     "stage": "", "lost": False, "restarts": 0},
    {"name": "integrator-w2", "role": "integrator", "subject": "2", "attempt": 1, "since": "2026-11-28T11:00",
     "age": 50, "stage": "", "lost": False, "restarts": 0},
    {"name": "librarian-w2", "role": "librarian", "subject": "2", "attempt": 1, "since": "2026-11-28T11:05",
     "age": 100, "stage": "", "lost": False, "restarts": 0},
    {"name": "cut-pro", "role": "cut", "subject": "pro", "attempt": 1, "since": "2026-11-28T11:10", "age": 3,
     "stage": "", "lost": True, "restarts": 0},
    {"name": "mf-mrg", "role": "merge-forward", "subject": "mrg", "attempt": 1, "since": "2026-11-28T11:12", "age": 1,
     "stage": "stale", "lost": False, "restarts": 0},
]
INTEGRATION: dict[str, Any] = {
    "wave": 2, "started": True, "landed": None, "blocked": False, "needs_checks": ["bld"],
    "steps": [
        {"kind": "started", "id": None, "via": None, "pr": None, "stamp": "2026-11-28T11:00"},
        {"kind": "merging", "id": "bld", "via": None, "pr": None, "stamp": "2026-11-28T11:01"},
        {"kind": "merged", "id": "bld", "via": "pro", "pr": None, "stamp": "2026-11-28T11:02"},
    ],
    "current": {"kind": "merged", "id": "bld", "via": "pro", "pr": None, "stamp": "2026-11-28T11:02"},
}


def _view_of(tmp_path: Path, over: dict[str, dict[str, Any]] | None = None, state: rs.State | None = None,
             **top: Any) -> dict[str, Any]:
    """The view of `state`, or of a new one. A new state's Log line carries the minute it was made,
    so two views that are compared share one state."""
    state = state or board_state(tmp_path)
    return bd.board_payload([state], tmp_path, statuses=[fake_status(state, over or {}, **top)], now=0)["roadmaps"][0]


def test_running_now_lists_every_agent_with_its_mark_and_helpers(tmp_path: Path) -> None:
    view = _view_of(tmp_path, {"bld": {"status": "building", "lead-id": "lead-bld"}}, agents=AGENTS)
    rows = {a["name"]: a for a in view["agents"]}
    assert list(rows) == [a["name"] for a in AGENTS]
    assert rows["lead-bld"]["helpers"] == [
        {"name": "implementer-1", "since": "2026-11-28T10:20"}, {"name": "reviewer", "since": "2026-11-28T10:40"}]
    assert rows["lead-bld"]["mark"] == "" and rows["lead-bld"]["attempt"] == 2 and rows["lead-bld"]["restarts"] == 1
    assert rows["plan-tri"]["age"] is None and rows["plan-tri"]["since"] == "" and rows["plan-tri"]["mark"] == ""
    assert rows["integrator-w2"]["mark"] == "stale"          # 50 min past the 45 min limit
    assert rows["librarian-w2"]["mark"] == "dead"            # past twice the limit
    assert rows["cut-pro"]["mark"] == "lost"                 # no live watcher owns it
    assert rows["mf-mrg"]["mark"] == "stale"                 # the payload's own stage
    assert rows["integrator-w2"]["helpers"] == []


def test_an_agent_that_waits_out_a_usage_limit_is_marked_limit(tmp_path: Path) -> None:
    waiting = {**AGENTS[2], "age": None, "wait_until": "2026-11-28T12:00"}
    view = _view_of(tmp_path, agents=[waiting, {**AGENTS[3], "age": 500, "wait_until": "2026-11-28T12:00"}])
    assert [a["mark"] for a in view["agents"]] == ["limit", "limit"], "a plain word, never stale or dead"


def test_running_now_lost_outranks_a_stage(tmp_path: Path) -> None:
    view = _view_of(tmp_path, agents=[{**AGENTS[2], "lost": True, "stage": "dead"}])
    assert view["agents"][0]["mark"] == "lost"


def test_view_without_the_new_keys_renders_as_before(tmp_path: Path) -> None:
    view = _view_of(tmp_path, EVERY)
    assert view["agents"] == [] and view["integration"] is None and view["go"] is None and view["models"] is None
    assert view["counts"] == {"paused": 0, "waiting": 0}
    cards = {c["id"]: c for col in view["columns"] for c in col["cards"]}
    assert cards["pla"]["why"] == "Planned; dispatches when a lead slot is free." and cards["pla"]["waiting"] == ""
    assert cards["pla"]["helpers"] == [] and cards["env"]["look_at"] == ""
    assert view["attention"] == bd.attention_of(fake_status(board_state(tmp_path), EVERY))


def test_integration_steps_pass_through_with_the_current_one(tmp_path: Path) -> None:
    view = _view_of(tmp_path, integration=INTEGRATION)
    integ = view["integration"]
    assert integ["wave"] == 2 and [s["kind"] for s in integ["steps"]] == ["started", "merging", "merged"]
    assert integ["current"]["kind"] == "merged" and integ["needs_checks"] == ["bld"]
    assert integ["steps"][2]["via"] == "pro" and integ["blocked"] is False and integ["landed"] is None
    # a payload that names no steps list is read as none
    assert _view_of(tmp_path, integration={"wave": 2})["integration"] is None


def test_a_payload_with_marks_flaky_and_a_closed_step_renders(tmp_path: Path) -> None:
    closed = {"kind": "closed", "id": None, "via": None, "pr": None, "stamp": "2026-11-28T12:00"}
    landed = {"kind": "landed", "id": None, "via": None, "pr": 9, "stamp": "2026-11-28T11:50"}
    widened = {**INTEGRATION, "landed": 9, "steps": [*INTEGRATION["steps"], landed, closed], "current": closed}
    state = board_state(tmp_path)
    view = _view_of(tmp_path, state=state, integration=widened, marks={"smoke-start": "0123abc", "memory-w1": "done"},
                    flaky={"bld": ["tests/a.py::t"]})
    integ = view["integration"]
    assert [s["kind"] for s in integ["steps"]][-2:] == ["landed", "closed"] and integ["landed"] == 9
    assert integ["current"] == closed
    plain = _view_of(tmp_path, state=state)
    assert {k: v for k, v in view.items() if k != "integration"} == {k: v for k, v in plain.items() if k != "integration"}, (
        "marks and flaky change nothing else on the board")


def test_go_and_models_are_shown_as_the_payload_gives_them(tmp_path: Path) -> None:
    view = _view_of(
        tmp_path, standing_go={"on": True, "section": "run", "since": "2026-11-28T10:00"},
        models={"top": "opus", "builder": "sonnet", "source": "roadmap"})
    assert view["go"] == {"on": True, "section": "run", "since": "2026-11-28T10:00"}
    assert view["models"] == {"top": "opus", "builder": "sonnet", "source": "roadmap"}
    off = _view_of(tmp_path, standing_go={"on": False, "section": None, "since": None},
                   models={"top": None, "builder": None, "source": "machine"})
    assert off["go"]["on"] is False and off["models"] == {"top": None, "builder": None, "source": "machine"}


def test_paused_and_waiting_slices_are_named_and_counted_apart(tmp_path: Path) -> None:
    over = {**EVERY, "stl": {"status": "paused", "blocked": rs.pause_text("limit", rs.datetime(2026, 11, 28, 14, 5)),
                             "paused": {"cause": "limit", "retry_after": "2026-11-28T15:05", "due": False}},
            "bld": {"status": "paused", "blocked": rs.PAUSE_SLOT_TEXT, "lead-id": "lead-bld",
                    "paused": {"cause": "slot", "retry_after": None, "due": False}}}
    view = _view_of(tmp_path, over, status="running")
    cards = {c["id"]: c for col in view["columns"] for c in col["cards"]}
    assert cards["stl"]["wait_line"] == "paused: usage limit; retry after 2026-11-28 15:05"
    assert cards["bld"]["wait_line"] == "paused: waiting for a lead slot"
    assert cards["pla"]["waiting"] == "slot" and cards["pla"]["wait_line"] == "waiting for a lead slot"
    assert cards["pla"]["why"] == "Waiting for a lead slot; the run dispatches it when one is free."
    assert cards["que"]["waiting"] == "deps" and cards["que"]["wait_line"] == "waiting for bld"
    assert view["counts"] == {"paused": 2, "waiting": 2}
    assert view["attention"]["blocked"] == 1, "only the blocked slice is the owner's"
    for sid in ("stl", "bld", "pla", "que"):
        assert cards[sid]["led"] != "bad", sid
    due = _view_of(tmp_path, {"stl": {"status": "paused", "paused": {"cause": "limit", "retry_after": "2026-11-28T15:05",
                                                                    "due": True}}}, status="running")
    assert next(c for col in due["columns"] for c in col["cards"] if c["id"] == "stl")["wait_line"].endswith("(due now)")


def test_a_planned_slice_waits_only_while_the_run_is_on(tmp_path: Path) -> None:
    for status in ("planning", "manifest", "merged"):
        view = _view_of(tmp_path, EVERY, status=status)
        assert view["counts"]["waiting"] == 0, status
    queued_later = _view_of(tmp_path, {"que": {"status": "queued", "depends-on": ""}}, status="running")
    card = next(c for col in queued_later["columns"] for c in col["cards"] if c["id"] == "que")
    assert card["waiting"] == "wave" and card["wait_line"] == "waiting for a later wave"


def test_a_paused_card_without_the_paused_key_still_says_its_cause(tmp_path: Path) -> None:
    blocked = rs.pause_text("limit", rs.datetime(2026, 11, 28, 14, 5))
    view = _view_of(tmp_path, {"stl": {"status": "paused", "blocked": blocked}}, status="running")
    card = next(c for col in view["columns"] for c in col["cards"] if c["id"] == "stl")
    assert card["wait_line"] == "paused: usage limit; retry after 2026-11-28 15:05" and card["paused"] is None


def test_a_gate_carries_its_look_at(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    status = fake_status(state, {})
    status["gates"] = [{**g, "look_at": "C:/work/shop/out/index.html"} if g["id"] == "env" else g for g in status["gates"]]
    view = bd.board_payload([state], tmp_path, statuses=[status], now=0)["roadmaps"][0]
    gates = {c["id"]: c for col in view["columns"] for c in col["cards"] if c["kind"] == "gate"}
    assert gates["env"]["look_at"] == "C:/work/shop/out/index.html" and gates["rel"]["look_at"] == ""


def test_a_lead_card_lists_its_helpers() -> None:
    card = bd.slice_card(item(id="bld", status="building", helpers=[{"name": "reviewer", "since": "2026-11-28T10:40"},
                                                                     {"bad": 1}, "x"]), {}, [], 45)
    assert card["helpers"] == [{"name": "reviewer", "since": "2026-11-28T10:40"}]
    assert bd.slice_card(item(id="bld", status="building"), {}, [], 45)["helpers"] == []


# the page: the suite never runs board.js, so each new element is a token in its source


def _js() -> str:
    return (BOARD_DIR / "board.js").read_text(encoding="utf-8")


def _css() -> str:
    return (BOARD_DIR / "board.css").read_text(encoding="utf-8")


def _function(js: str, name: str) -> str:
    start = js.index(f"function {name}(")
    return js[start:js.index("\n  function ", start + 1)]


def test_board_js_renders_running_now_and_the_integration_steps() -> None:
    js, css = _js(), _css()
    for token in ("renderRunning(view)", '"running now · "', "agentRow(agent)", '"last sign of life "', '"since "',
                  "agent.mark", '"└ helper "', "agent.helpers", "integrationBlock(integ)", '"integration · wave "',
                  'setAttribute("aria-current", "step")', "stepText(step)", '"checks still to run: "'):
        assert token in js, token
    for kind in ("started", "merging", "merged", "conflict", "checks-passed", "checks-failed", "opened", "landed",
                 "closed"):
        assert f'case "{kind}"' in js, kind
    for token in (".running", ".agent", ".mark.lost", ".mark.stale", ".mark.dead", ".steps", ".step.current", ".helper"):
        assert token in css, token
    html = (BOARD_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="running"' in html and '$("running")' in js


def test_board_js_shows_paused_and_waiting_quietly_and_the_go_and_models() -> None:
    js, css = _js(), _css()
    for token in ('"on the run"', "counts.paused", "counts.waiting", "card.wait_line", 'card.waiting) return ["p-queued"',
                  '"on for "', '"the run"', '"/roadmap:ask"', '" switches it off"', '"/roadmap:go"',
                  '"judgement "', '", building "', '" (this roadmap\'s)"', '" (machine defaults)"'):
        assert token in js, token
    # nothing that waits on the run is red: the pill is the grey one, the line the muted one
    assert 'card.status === "paused") return ["p-queued"' in js
    wait_rule = re.search(r"\.sc \.m\.wait \{([^}]*)\}", css)
    assert wait_rule and "#ff6b6b" not in wait_rule.group(1)
    assert "waitText(view)" in js and "attentionText" in js and "counts" not in _function(js, "attentionText")


def test_safe_link_never_makes_a_board_origin_link_from_a_path() -> None:
    js = _js()
    safe = _function(js, "safeLink")
    assert "window.location" not in safe and "new URL(url)" in safe and "new URL(url, " not in safe
    assert 'parsed.protocol !== "http:" && parsed.protocol !== "https:"' in safe
    look = _function(js, "lookAt")
    path_branch = look[look.index('kind === "path"'):look.index('return compact ? null')]
    assert "safeLink" not in path_branch and "copyButton" in path_branch
    assert "safeLink" in look[:look.index('kind === "path"')]
    kind = _function(js, "lookKind")
    assert "https?" in kind and '"url"' in kind and '"path"' in kind and '"text"' in kind


def test_board_js_copies_a_path_with_the_clipboard_and_a_fallback() -> None:
    js = _js()
    copy = _function(js, "copyButton")
    for token in ("navigator.clipboard.writeText", "fallbackCopy(text)", "event.stopPropagation()", '"copied"'):
        assert token in copy, token
    assert 'execCommand("copy")' in _function(js, "fallbackCopy")
    gate, drawer = _function(js, "gateCard"), _function(js, "fillGateDrawer")
    assert "lookAt(card.look_at, true)" in gate and 'section("look at", lookAt(card.look_at, false))' in drawer
    assert 'closest("a, button")' in js, "a click on the copy button does not open the drawer"
    assert "button.copy" in _css()


def test_board_js_listens_for_the_tick_and_warns_when_it_stops() -> None:
    js, css = _js(), _css()
    for token in ('addEventListener("tick"', "STALL_MS = 30000", '"board has stopped updating"', '"checked "',
                  '"changed "', 'classList.toggle("warn", stalled)', "window.setInterval(renderConn, 1000)",
                  "data.checked || data.generated_at", "data.changed"):
        assert token in js, token
    assert 'addEventListener("state"' in js, "the state event is still the one that redraws"
    assert ".rm .foot .warn" in css and "#f97316" in css.lower().split(".foot .warn")[1]
    # the tick only touches the footer: it never renders the board
    tick = js[js.index('addEventListener("tick"'):js.index('addEventListener("error"')]
    assert "apply(" not in tick and "render(" not in tick


# the poller: the tick sits outside the comparison that makes a new version


def test_poller_tick_is_counted_outside_the_dedupe(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    now = [100.0]
    poller = bd.Poller([state.path], tmp_path, collect=lambda st, repo, gh: fake_status(st, {}), clock=lambda: now[0])
    poller.tick()
    version, first = poller.version, poller.tick_facts()
    assert poller.ticks == 1 and first["checked"] == first["changed"] != ""
    now[0] = 200.0
    poller.tick()
    later = poller.tick_facts()
    assert poller.version == version and poller.ticks == 2, "an unchanged tick makes no new version"
    assert later["checked"] != first["checked"] and later["changed"] == first["changed"]
    assert poller.payload["generated_at"] == later["checked"]
    assert poller.wait_for_change(version, 0.05) == version


def test_poller_wait_for_tick_wakes_on_an_unchanged_tick(tmp_path: Path) -> None:
    import threading
    state = board_state(tmp_path)
    poller = bd.Poller([state.path], tmp_path, collect=lambda st, repo, gh: fake_status(st, {}), clock=lambda: 0.0)
    poller.tick()
    seen = poller.ticks
    timer = threading.Timer(0.1, poller.tick)
    timer.start()
    try:
        assert poller.wait_for_tick(seen, 10) == seen + 1
    finally:
        timer.join()
    assert poller.wait_for_tick(poller.ticks, 0.05) == poller.ticks


@needs_git
def test_api_state_names_the_build_and_the_stamps(tmp_path: Path) -> None:
    proc, line = start_board(fixture_repo(tmp_path))
    try:
        body = json.loads(urlopen(line["url"] + "api/state", timeout=10).read())
        assert body["build"] == rs.board_build() and re.fullmatch(r"[0-9a-f]{16}", body["build"])
        assert body["checked"] == body["generated_at"] != "" and body["changed"] != ""
        assert rs.board_build_of(line["url"], "demo") == body["build"]
        assert rs.board_build_of(line["url"], "other-slug") is None
    finally:
        stop_board(proc)


@needs_git
def test_sse_sends_a_tick_at_every_poll_tick(tmp_path: Path) -> None:
    proc, line = start_board(fixture_repo(tmp_path))
    try:
        stream = urlopen(line["url"] + "api/events", timeout=30)
        events: list[tuple[str, dict[str, Any]]] = []
        name = ""
        while len([e for e in events if e[0] == "tick"]) < 2:  # the first at once, the next at the 5 s tick
            raw = stream.readline().decode("utf-8").strip()
            if raw.startswith("event: "):
                name = raw[len("event: "):]
            elif raw.startswith("data: "):
                events.append((name, json.loads(raw[len("data: "):])))
        stream.close()
        names = [n for n, _ in events]
        assert names[0] == "state" and names[1] == "tick", "the old page's first event, then the tick"
        ticks = [d for n, d in events if n == "tick"]
        assert ticks[0]["checked"] != "" and ticks[1]["checked"] >= ticks[0]["checked"]
        assert ticks[1]["version"] >= ticks[0]["version"]
    finally:
        stop_board(proc)


# board start: the build check, under a lock


def test_board_build_hashes_the_script_and_the_files_it_serves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert rs.BOARD_STATIC_FILES == tuple("board/" + name for name, _ in bd.STATIC.values())
    scripts = tmp_path / "scripts"
    shutil.copytree(BOARD.parent, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(rs, "BOARD_SCRIPT", scripts / "roadmap_board.py")
    assert rs.board_build() == bd.BUILD, "the same files, the same build"
    names = [name for name, _ in rs.board_build_files()]
    assert {"roadmap_board.py", "roadmap_state.py", "doctor.py", "settings.py", "plugin_paths.py",
            "roadgit/gitstate.py", *rs.BOARD_STATIC_FILES} <= set(names), names
    for name in [n for n in names if n != "roadgit/gitstate.py"]:
        target = scripts / name
        before = rs.board_build()
        original = target.read_bytes()
        target.write_bytes(original + b"\n// changed\n")
        assert rs.board_build() != before, name
        target.write_bytes(original)
        assert rs.board_build() == before, name
    readme = scripts / "board" / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
    assert rs.board_build() == bd.BUILD, "a file the board does not serve is not part of its build"
    target = scripts / "board" / "board.js"
    target.write_bytes(target.read_bytes().replace(b"\r\n", b"\n"))
    assert rs.board_build() == bd.BUILD, "line ends do not change the build"


@needs_git
def test_board_start_replaces_an_old_build_and_a_parallel_start_reuses_the_new_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    home = fixture_repo(tmp_path).parents[2]
    old_scripts = tmp_path / "old-scripts"
    shutil.copytree(BOARD.parent, old_scripts, ignore=shutil.ignore_patterns("__pycache__"))
    old_js = old_scripts / "board" / "board.js"
    old_js.write_bytes(old_js.read_bytes() + b"\n// the build before the update\n")
    boards: list[tuple[str, int]] = []  # (url, pid) of every board started here
    try:
        monkeypatch.setattr(rs, "BOARD_SCRIPT", old_scripts / "roadmap_board.py")
        old_build = rs.board_build()
        first = rs.board_start(rs.load_state(home, "demo"), port=None)
        old_pid = int(first["pid"])
        boards.append((first["url"], old_pid))
        saved = rs.load_state(home, "demo")
        assert first["reused"] is False and rs.board_build_of(saved.header["board-url"], "demo") == old_build
        assert rs.board_start(rs.load_state(home, "demo"), port=None)["reused"] is True, "the same build is reused"
        # the update: the script on disk is now the installed one; two sessions start at once
        monkeypatch.setattr(rs, "BOARD_SCRIPT", BOARD)
        assert rs.board_build() == bd.BUILD != old_build
        results: list[dict[str, Any]] = []
        errors: list[BaseException] = []

        def start() -> None:
            try:
                results.append(rs.board_start(rs.load_state(home, "demo"), port=None))
            except BaseException as exc:  # reported below, never lost in the thread
                errors.append(exc)

        states = [threading.Thread(target=start) for _ in range(2)]
        for thread in states:
            thread.start()
        for thread in states:
            thread.join(timeout=120)
        assert not errors, errors
        assert len(results) == 2
        boards.extend((r["url"], int(r["pid"])) for r in results)
        replaced = [r for r in results if r["reused"] is False]
        reused = [r for r in results if r["reused"] is True]
        assert len(replaced) == 1 and len(reused) == 1, results
        assert replaced[0]["replaced"] is True and "replaced" not in reused[0]
        assert reused[0]["url"] == replaced[0]["url"] and reused[0]["pid"] == replaced[0]["pid"] != old_pid
        after = rs.load_state(home, "demo")
        assert after.header["board-url"] == replaced[0]["url"] and after.header["board-pid"] == str(replaced[0]["pid"])
        assert rs.board_build_of(after.header["board-url"], "demo") == bd.BUILD
        assert _wait_until(lambda: not pid_alive(old_pid), 15), f"the old board {old_pid} still runs"
        log = after.sections["Log"].splitlines()
        assert sum(1 for line in log if "board started" in line) == 2, "the old board's start and the one new start"
        assert sum(1 for line in log if line.endswith("board stopped")) == 1
        rs.board_stop(after)
        assert _wait_until(lambda: not pid_alive(int(replaced[0]["pid"])), 15)
    finally:
        for url, pid in boards:
            kill_board(url, "demo", pid)


def test_board_start_waits_for_the_board_lock_then_gives_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = board_state(tmp_path)
    monkeypatch.setattr(rs, "BOARD_LOCK_WAIT_S", 0.3)
    fd = os.open(str(rs._board_lock_path(state.path)), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        rs._lock_file(fd, "board", 1.0)
        with pytest.raises(rs.RoadmapError, match="^board lock busy for 0.3s$"):
            rs.board_start(state, None)
    finally:
        rs._unlock_file(fd)
        os.close(fd)
    assert rs._board_lock_path(state.path).parent.name == "roadmap-locks"
    assert rs._board_lock_path(state.path) != rs._state_lock_path(state.path)
    assert not any(tmp_path.rglob("*.lock")), "nothing is written inside the repository"


# a slow poll does not hold the tick back; a lead whose slice is past building is not "running now"


def test_a_slow_poll_still_lets_the_ticks_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The scaled form of a poll that outlasts the page's 30 s: the poll blocks, the ticks keep coming every
    TICK_SECONDS with the last `checked` and a growing `lag`."""
    import threading
    state = board_state(tmp_path)
    release = threading.Event()
    calls: list[int] = []
    now = [100.0]

    def collect(st: rs.State, repo: Path, gh: bool) -> dict[str, Any]:
        calls.append(1)
        if len(calls) > 1:
            release.wait(60)  # the second poll takes "longer than 30 s"
        return fake_status(st, {})

    monkeypatch.setattr(bd, "TICK_SECONDS", 0.2)
    poller = bd.Poller([state.path], tmp_path, collect=collect, clock=lambda: now[0])
    poller.tick()
    first_checked = poller.tick_facts()["checked"]
    slow = threading.Thread(target=poller.tick, daemon=True)
    slow.start()
    server = bd.make_server(poller, None)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    try:
        now[0] = 500.0
        stream = urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/events", timeout=10)
        ticks: list[dict[str, Any]] = []
        name = ""
        while len(ticks) < 4:
            raw = stream.readline().decode("utf-8").strip()
            if raw.startswith("event: "):
                name = raw[len("event: "):]
            elif raw.startswith("data: ") and name == "tick":
                ticks.append(json.loads(raw[len("data: "):]))
        stream.close()
        assert len(calls) == 2 and slow.is_alive(), "the poll is still blocked while four ticks went out"
        assert {t["checked"] for t in ticks} == {first_checked}, "`checked` stays the last real read"
        assert all(t["lag"] == 400 for t in ticks)
    finally:
        release.set()
        slow.join(timeout=10)
        server.shutdown()
        server.server_close()


def test_board_js_says_a_slow_read_in_grey_and_keys_the_warning_on_ticks() -> None:
    js, css = _js(), _css()
    for token in ("SLOW_READ_S = 120", '"board is slow to read the state"', "link.lag = facts.lag || 0",
                  "link.lag > SLOW_READ_S", "lag: data.lag"):
        assert token in js, token
    render = _function(js, "renderConn")
    assert "!stalled && link.lag > SLOW_READ_S" in render and 'toggle("warn", stalled)' in render
    assert "TICK_SECONDS = 5" in BOARD.read_text(encoding="utf-8")


def test_a_lead_whose_slice_is_past_building_is_not_running_now(tmp_path: Path) -> None:
    lead = {"name": "lead-pro", "role": "lead", "subject": "pro", "attempt": 1, "since": "2026-11-28T10:00", "age": 3,
            "stage": "", "lost": False, "restarts": 0}
    other = {"name": "lead-bld", "role": "lead", "subject": "bld", "attempt": 1, "since": "2026-11-28T10:00", "age": 3,
             "stage": "", "lost": False, "restarts": 0}
    cut = {"name": "cut-pro", "role": "cut", "subject": "pro", "attempt": 1, "since": "2026-11-28T10:00", "age": 3,
           "stage": "", "lost": False, "restarts": 0}
    view = _view_of(tmp_path, EVERY, agents=[lead, other, cut])
    assert [a["name"] for a in view["agents"]] == ["lead-bld", "cut-pro"], "pro is pr-open; only its lead goes"
    # a lead of a slice the payload does not know stays (an older payload keeps what it names)
    ghost = {**lead, "name": "lead-ghost", "subject": "ghost"}
    assert [a["name"] for a in _view_of(tmp_path, EVERY, agents=[ghost])["agents"]] == ["lead-ghost"]


def test_the_poller_drops_a_leads_entry_on_a_git_only_tick_whose_pr_is_open(tmp_path: Path) -> None:
    state = board_state(tmp_path)
    lead = {"name": "lead-pro", "role": "lead", "subject": "pro", "attempt": 1, "since": "2026-11-28T10:00", "age": 3,
            "stage": "", "lost": False, "restarts": 0}
    ticks: list[bool] = []

    def collect(st: rs.State, repo: Path, gh: bool) -> dict[str, Any]:
        ticks.append(gh)
        if gh:  # the gh tick: the PR is open
            return fake_status(st, {"pro": {"status": "pr-open", "pr": "open", "pr_number": 7}}, agents=[])
        # the git-only tick: the row derives `building`, the PR is unknown, and the lead is listed
        return fake_status(st, {"pro": {"status": "building", "lead-id": "lead-pro", "pr": "unknown"}}, agents=[lead])

    poller = bd.Poller([state.path], tmp_path, collect=collect, clock=lambda: 1000.0)
    poller.tick()
    poller.tick()
    assert ticks == [True, False]
    view = poller.payload["roadmaps"][0]
    card = next(c for col in view["columns"] for c in col["cards"] if c["id"] == "pro")
    assert card["status"] == "pr-open" and card["pr_number"] == 7, "the overlay carries the open PR"
    assert view["agents"] == [], "and the finished lead is not running now"


def test_the_build_changes_with_the_state_script_and_the_roadgit_module_the_board_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The board runs `gather_status` in-process: an update that changes only `roadmap_state.py`, or only the
    roadgit `gitstate.py` it loads, is a new build and replaces the running board."""
    import types
    scripts = tmp_path / "scripts"
    shutil.copytree(BOARD.parent, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    gitstate = tmp_path / "roadgit" / "gitstate.py"
    gitstate.parent.mkdir()
    gitstate.write_text("API_VERSION = 1\n", encoding="utf-8")
    monkeypatch.setattr(rs, "BOARD_SCRIPT", scripts / "roadmap_board.py")
    monkeypatch.setattr(rs, "gs", types.SimpleNamespace(__file__=str(gitstate)))
    before = rs.board_build()
    state_script = scripts / "roadmap_state.py"
    state_script.write_bytes(state_script.read_bytes() + b"\n# only the state script changed\n")
    after_state = rs.board_build()
    assert after_state != before
    gitstate.write_text("API_VERSION = 2\n", encoding="utf-8")
    assert rs.board_build() not in (before, after_state)


def _held_board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> rs.State:
    """A state that records a board at port 5399 (pid 4242), with no process spawned: a spawn fails the test."""
    state = board_state(tmp_path)
    state.header["board-url"] = "http://127.0.0.1:5399/"
    state.header["board-pid"] = "4242"
    rs.save_state(state)

    def no_spawn(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("no board may be spawned")

    monkeypatch.setattr(rs.subprocess, "Popen", no_spawn)
    return state


def test_board_start_refuses_to_replace_a_board_whose_pid_is_not_the_recorded_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _held_board(tmp_path, monkeypatch)
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    # it answers with this slug, but the server's own pid is another one: the safe stop would not signal it
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: pid is None)
    monkeypatch.setattr(rs, "board_build_of", lambda url, slug, timeout=2.0: "another-build")
    with pytest.raises(rs.RoadmapError, match=r"another build, but its server pid is not the recorded one \(4242\)"):
        rs.board_start(state, None)
    assert kills == []
    saved = rs.load_state(tmp_path, "demo")
    assert saved.header["board-url"] == "http://127.0.0.1:5399/" and saved.header["board-pid"] == "4242"
    assert not saved.sections["Log"].strip().endswith("board stopped"), "the header and the Log are untouched"


@pytest.mark.parametrize("timeouts", [1, 2])
def test_an_unreadable_build_is_never_a_reason_to_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timeouts: int,
) -> None:
    """A slow `/api/state` reads as "unknown": tried again with more time, and a board that still cannot be read
    is reused (replacing a current board on a timeout is the worse mistake)."""
    state = _held_board(tmp_path, monkeypatch)
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: pytest.fail("a board that cannot be read is never stopped"))
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: True)
    asked: list[float] = []

    def build_of(url: str, slug: str, timeout: float = 2.0) -> str | None:
        asked.append(timeout)
        return None if len(asked) < 2 or timeouts == 2 else rs.board_build()

    monkeypatch.setattr(rs, "board_build_of", build_of)
    assert rs.board_start(state, None) == {"url": "http://127.0.0.1:5399/", "pid": 4242, "reused": True, "opened": False}
    assert asked == [2.0, rs.BOARD_BUILD_RETRY_S] and rs.BOARD_BUILD_RETRY_S > 2.0


def test_board_build_of_reads_unknown_from_a_timeout_and_nothing_from_an_old_board(monkeypatch: pytest.MonkeyPatch) -> None:
    import http.server
    import threading

    answers = {"/new/api/state": b'{"roadmaps": [{"slug": "demo"}], "build": "abc"}',
               "/old/api/state": b'{"roadmaps": [{"slug": "demo"}]}', "/junk/api/state": b"not json demo"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = answers.get(self.path)
            if body is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert rs.board_build_of(base + "/new/", "demo") == "abc"
        assert rs.board_build_of(base + "/old/", "demo") == "", "answers with the slug and names no build: definite"
        assert rs.board_build_of(base + "/junk/", "demo") is None and rs.board_build_of(base + "/gone/", "demo") is None
        # the check path first; an old board answers it 404 and is read from `api/state`, as before
        assert rs.board_alive(base + "/old/", "demo") is True and rs.board_alive(base + "/gone/", "demo") is False
        assert rs.board_build_of(base + "/new/", "another-slug") is None
    finally:
        server.shutdown()
        server.server_close()
    assert rs.board_build_of(base + "/new/", "demo", timeout=0.5) is None, "no server any more: unknown"


def test_a_board_that_names_no_build_is_replaced_through_the_safe_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    state = board_state(tmp_path)
    state.header["board-url"] = "http://127.0.0.1:5399/"
    state.header["board-pid"] = "4242"
    rs.save_state(state)
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(rs.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    # alive (with the recorded pid) until the stop signal went out
    monkeypatch.setattr(rs, "board_alive", lambda url, slug, timeout=2.0, pid=None: not kills)
    monkeypatch.setattr(rs, "board_build_of", lambda url, slug, timeout=2.0: "")

    class Proc:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.stdout = io.StringIO('{"url": "http://127.0.0.1:5388/", "port": 5388, "pid": 777}\n')
            self.stderr = io.StringIO("")

    monkeypatch.setattr(rs.subprocess, "Popen", Proc)
    result = rs.board_start(state, None)
    assert result == {"url": "http://127.0.0.1:5388/", "pid": 777, "reused": False, "opened": False, "replaced": True}
    assert kills == [(4242, signal.SIGTERM)]
    saved = rs.load_state(tmp_path, "demo")
    assert saved.header["board-url"] == "http://127.0.0.1:5388/" and saved.header["board-pid"] == "777"


# --------------------------------------------------------------------------
# the board stays up: it runs from the data folder, takes `board freeze`, and counts its tabs
# --------------------------------------------------------------------------

STATE_SCRIPT = BOARD.parent / "roadmap_state.py"
CHECKLIST = "# mrg\n\n- [x] Write the parser\n- [ ] Wire the page\n"
# the tabs' durations for a board process the tests start: a tab counts 0.5 s after the page's request,
# the board lingers 1 s after its last tab, and gives up 2 s after a freeze no tab saw
SHORT_TABS = {"ROADMAP_BOARD_TAB_S": "0.5", "ROADMAP_BOARD_LINGER_S": "1", "ROADMAP_BOARD_IDLE_S": "2"}


def _api(url: str, path: str) -> dict[str, Any]:
    return json.loads(urlopen(url + path, timeout=10).read())


def _walk(node: Any) -> Any:
    """Every (key, value) pair of a JSON value, at any depth; a list item's key is ""."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield "", value
            yield from _walk(value)


def _released(home: Path) -> rs.State:
    state = rs.load_state(home, "demo")
    state.header["status"] = "released"
    rs.save_state(state)
    return state


def _freeze_cli(home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(STATE_SCRIPT), "board", "freeze"], cwd=home, capture_output=True,
                          encoding="utf-8", timeout=120, env={**os.environ, "ROADMAP_NO_GH": "1"})


def worktree_home(tmp_path: Path) -> tuple[Path, Path]:
    """A main checkout `repo` (on main, with a bare origin) and home, a `git worktree` of it on the trunk `dev`,
    holding the roadmap `demo` at merged with one slice `mrg`: built in a worktree that is gone now and merged into
    dev with its checklist `tasks/roadmap/mrg.md`. All committed and pushed. Returns (repo, home)."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True, capture_output=True)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("roadmap.trunk", "dev")):
        git(repo, "config", key, value)
    git(repo, "checkout", "-q", "-b", "main")
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "push", "-q", "-u", "origin", "main")
    home = tmp_path / "home"
    git(repo, "worktree", "add", "-b", "dev", str(home))
    base = git(home, "rev-parse", "HEAD")
    slice_wt = tmp_path / "wt-mrg"
    git(repo, "worktree", "add", "-b", "feature/mrg", str(slice_wt), "dev")
    (slice_wt / "tasks" / "roadmap").mkdir(parents=True)
    (slice_wt / "tasks" / "roadmap" / "mrg.md").write_text(CHECKLIST, encoding="utf-8")
    git(slice_wt, "add", ".")
    git(slice_wt, "commit", "-q", "-m", "Build mrg")
    git(home, "merge", "-q", "--no-ff", "-m", "Merge mrg", "feature/mrg")
    git(repo, "worktree", "remove", str(slice_wt))
    state = rs.init_state("demo", home, {"concurrency": 1, "gates": [],
                                         "slices": [{"id": "mrg", "title": "Merged", "size": "S"}]})
    state.path = home / rs.STATE_DIR / "demo.md"
    state.slices[0].update({"worktree": slice_wt.resolve().as_posix(), "branch": "feature/mrg", "base-sha": base})
    state.header["status"] = "merged"
    rs.save_state(state)
    git(home, "add", ".")
    git(home, "commit", "-q", "-m", "Update roadmap demo")
    git(home, "push", "-q", "-u", "origin", "dev")
    return repo, home


@needs_git
def test_board_start_runs_the_board_in_the_data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The server's own working folder is the board folder of the data folder, never home; it is told home."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    home = fixture_repo(tmp_path).parents[2]
    pid: int | None = None
    url = ""
    try:
        started = rs.board_start(rs.load_state(home, "demo"), None)
        pid, url = started["pid"], started["url"]
        alive = _api(started["url"], "api/alive")
        cwd = Path(alive["cwd"]).resolve()
        assert alive["pid"] == pid and alive["slugs"] == ["demo"] and alive["frozen"] is False
        assert cwd == rs.board_dir().resolve() == (Path(os.environ["ROADMAP_DATA_DIR"]) / "board").resolve()
        assert home.resolve() not in (cwd, *cwd.parents)
    finally:
        kill_board(url, "demo", pid)


@needs_git
def test_home_is_removed_while_the_frozen_board_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan item 4.1's check, on every system (on Windows a board whose working folder is home makes the removal
    fail): the board started by `board start`, the roadmap released, `board freeze`, then home removed with `git
    worktree remove` (no --force) while the board runs. After it `/api/state` reads the frozen view: released,
    message 3's words, the merged slice's checklist read from home once its worktree was gone, and no error."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    monkeypatch.setenv("ROADMAP_NO_FETCH", "1")
    repo, home = worktree_home(tmp_path)
    state = rs.load_state(home, "demo")
    state.gates.append(rs._blank_gate(id="ship", title="Ship the job", **{"done-when": "it runs nightly",
                                                                            "ready-when": "status:released"}))
    state.gates.append(rs._blank_gate(id="keys", title="Rotate the keys", **{"done-when": "new keys in use"}))
    rs.save_state(state)
    pid: int | None = None
    url = ""
    try:
        started = rs.board_start(rs.load_state(home, "demo"), None)
        pid, url = started["pid"], started["url"]
        _released(home)
        expected = rs.next_block(rs.load_state(home, "demo"), home, rs.gather_status(home, "demo", None, use_gh=False))
        assert rs.MESSAGE_3_DASHBOARD.format(url=url) in expected
        out = _freeze_cli(home)
        assert out.returncode == 0, out.stdout + out.stderr
        answer = json.loads(out.stdout)
        target = rs.board_frozen_file(rs.board_dir(), "demo")
        assert answer["frozen"] is True and answer["url"] == url and Path(answer["file"]).resolve() == target.resolve()
        git(home, "add", "-A")
        git(home, "commit", "-q", "-m", "Close roadmap demo")
        removed = subprocess.run(["git", "worktree", "remove", str(home)], cwd=repo, capture_output=True,
                                 encoding="utf-8", timeout=60)
        assert removed.returncode == 0, removed.stderr
        assert not home.exists()
        first = _api(url, "api/state")
        # one more poll tick after the removal: it reads nothing in home either
        assert _wait_until(lambda: _api(url, "api/state")["checked"] > first["checked"], 15)
        body = _api(url, "api/state")
        view = body["roadmaps"][0]
        assert body["frozen"] is True and view["frozen"] is True and view["status"] == "released"
        assert view["closing_message"] == expected and view["error"] == ""
        card = next(c for col in view["columns"] for c in col["cards"] if c.get("id") == "mrg")
        assert card["status"] == "merged"
        assert card["checklist"] == [{"text": "Write the parser", "done": True}, {"text": "Wire the page", "done": False}]
        assert card["tasks"] == {"done": 1, "total": 2}
        assert json.loads(target.read_text(encoding="utf-8"))["roadmaps"][0] == view
        # plan item 4.3: the frozen view names no file the close deleted, anywhere in the payload
        pairs = list(_walk(body))
        assert pairs and not [key for key, _ in pairs if key == "you_path"]
        assert not [value for _, value in pairs if isinstance(value, str) and ".you.md" in value]
        gates = {c["id"]: c for col in view["columns"] for c in col["cards"] if c["kind"] == "gate"}
        assert (gates["ship"]["line"], gates["ship"]["note"]) == ("", "in TODOS.md")
        assert gates["ship"]["detail"] == 'It is already in `TODOS.md`, under "Roadmap demo: follow-up".'
        assert (gates["keys"]["line"], gates["keys"]["note"]) == ("", ""), "no tick line on a closed roadmap"
        close = _close(view)
        assert close is not None and close["lines"] == [] and close["text"].startswith("Closed")
        assert view["banner"].startswith("Roadmap demo is on ") and "Next:" not in view["banner"]
    finally:
        kill_board(url, "demo", pid)


@needs_git
def test_freeze_is_refused_before_the_release_and_a_second_freeze_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The board refuses to freeze a roadmap whose state file does not read released (a stray request cannot stop
    its polling). The freeze clears the header's board keys and logs it in one save; a second freeze answers the
    same and changes nothing; `board stop` then signals nothing."""
    monkeypatch.setenv("ROADMAP_NO_GH", "1")
    home = fixture_repo(tmp_path).parents[2]
    with socket.socket() as probe:  # outside the boards' range: no parallel test's board takes it after this one
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    pid: int | None = None
    url = ""
    try:
        started = rs.board_start(rs.load_state(home, "demo"), port)
        pid, url = started["pid"], started["url"]
        refused = rs.board_freeze(rs.load_state(home, "demo"))
        assert refused["frozen"] is False and "not released" in refused["why"], refused
        assert rs.board_freeze_request(url, "demo")["frozen"] is False, "a stray request is refused the same"
        assert "shows no roadmap other" in rs.board_freeze_request(url, "other")["why"]
        saved = rs.load_state(home, "demo")
        assert saved.header["board-url"] == url and "board frozen" not in saved.sections["Log"]
        assert _api(url, "api/alive")["frozen"] is False
        _released(home)
        done = rs.board_freeze(rs.load_state(home, "demo"))
        assert done["frozen"] is True and done["url"] == url, done
        after = rs.load_state(home, "demo")
        assert after.header["board-url"] == "" and after.header["board-pid"] == ""
        assert after.sections["Log"].rstrip().endswith(f"board frozen {url}")
        assert after.header["status"] == "released"
        text = after.path.read_bytes()
        assert rs.board_freeze(after) == done and after.path.read_bytes() == text, "a second freeze changes nothing"
        assert _api(url, "api/alive")["frozen"] is True
        kills: list[tuple[int, int]] = []
        with monkeypatch.context() as patch:
            patch.setattr(rs.os, "kill", lambda p, sig: kills.append((p, sig)))
            assert rs.board_stop(rs.load_state(home, "demo")) == {"stopped": False}
        assert kills == [] and rs.board_alive(url, "demo") is True
        # message 3 after the freeze (a resumed close, a later `kickoff next`) names the frozen board while it runs
        dashboard = rs.MESSAGE_3_DASHBOARD.format(url=url)

        def message_three() -> str:
            return rs.next_block(rs.load_state(home, "demo"), home, rs.gather_status(home, "demo", None, use_gh=False))

        assert dashboard in message_three() and rs.board_frozen_alive(url, "demo") is True
        kill_board(url, "demo", pid)
        pid = None  # never signalled again: Windows reuses a pid at once, and another test's git may hold it
        assert _wait_until(lambda: not rs.board_alive(url, "demo", timeout=0.5), 15)
        assert dashboard not in message_three(), "a board that is gone is never named"
    finally:
        kill_board(url, "demo", pid)


@needs_git
def test_a_freeze_without_an_answering_board_lets_the_close_go_on(tmp_path: Path) -> None:
    """A recorded board that is gone, or no board at all: `{"frozen": false, "why"}`, exit code 0, the state file
    untouched."""
    path = fixture_repo(tmp_path)
    home = path.parents[2]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    state = _released(home)
    state.header["board-url"] = f"http://127.0.0.1:{port}/"
    state.header["board-pid"] = "4242"
    rs.save_state(state)
    for why in ("does not answer", "no board is recorded"):
        before = path.read_bytes()
        out = _freeze_cli(home)
        assert out.returncode == 0, out.stdout + out.stderr
        answer = json.loads(out.stdout)
        assert answer["frozen"] is False and why in answer["why"], answer
        assert path.read_bytes() == before
        state = rs.load_state(home, "demo")
        state.header["board-url"] = state.header["board-pid"] = ""
        rs.save_state(state)


def _open_stream(url: str) -> Any:
    stream = urlopen(url + "api/events", timeout=10)
    assert stream.readline().decode("utf-8").strip() == "event: state"
    return stream


@needs_git
def test_after_the_freeze_the_board_ends_with_its_last_tab(tmp_path: Path) -> None:
    """With short durations: an open stream keeps the frozen board past the no-tab time; a refresh (closed, then
    opened again within the linger) keeps it; closing it for good ends the process, exit code 0."""
    import time
    path = fixture_repo(tmp_path)
    _released(path.parents[2])
    # a linger well above the refresh's gap, and the gap above STREAM_CHECK_S: the server sees no stream at all
    proc, line = start_board(path, env={**SHORT_TABS, "ROADMAP_BOARD_LINGER_S": "2.5"})
    url = line["url"]
    try:
        stream = _open_stream(url)
        assert rs.board_freeze_request(url, "demo")["frozen"] is True
        time.sleep(2.5)  # past the 2 s a board with no tab waits
        assert proc.poll() is None, "an open stream is a tab"
        stream.close()
        time.sleep(0.8)
        stream = _open_stream(url)  # the refresh
        time.sleep(2.5)  # past the linger after the first stream closed
        assert proc.poll() is None, "a refresh keeps the board"
        stream.close()
        assert proc.wait(timeout=15) == 0
    finally:
        stop_board(proc)


@needs_git
def test_a_frozen_board_with_no_tab_ends_after_the_idle_time(tmp_path: Path) -> None:
    """No tab after the freeze: the board ends after the idle time; the state tool's checks and a state request
    the page did not mark do not keep it."""
    import time
    path = fixture_repo(tmp_path)
    _released(path.parents[2])
    proc, line = start_board(path, env=SHORT_TABS)
    url = line["url"]
    try:
        assert rs.board_freeze_request(url, "demo")["frozen"] is True
        deadline = time.monotonic() + 15
        while proc.poll() is None and time.monotonic() < deadline:  # the checks go on until the board has gone
            rs.board_alive(url, "demo", timeout=1.0)
            rs.board_build_of(url, "demo", timeout=1.0)
            try:
                urlopen(url + "api/state", timeout=1).close()
            except OSError:
                pass
            time.sleep(0.2)
        assert proc.wait(timeout=5) == 0
    finally:
        stop_board(proc)


@needs_git
def test_before_the_freeze_a_closed_tab_never_stops_the_board(tmp_path: Path) -> None:
    """During a run a tab closes, and the page polls: past the linger and the idle time the board still answers."""
    import time
    proc, line = start_board(fixture_repo(tmp_path), env=SHORT_TABS)
    url = line["url"]
    try:
        _open_stream(url).close()
        assert urlopen(url + "api/state?tab=1", timeout=10).status == 200
        time.sleep(2.5)
        assert proc.poll() is None and rs.board_alive(url, "demo") is True
    finally:
        stop_board(proc)


def test_tab_watch_counts_streams_and_the_pages_own_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """`TabWatch.due` by the rules: never before the freeze; a stream or a page request within TAB_SEEN_S is a
    tab; the linger runs from the last tab's close; with no tab at or since the freeze, the idle time."""
    monkeypatch.setattr(bd, "TAB_SEEN_S", 30.0)
    monkeypatch.setattr(bd, "FROZEN_LINGER_S", 120.0)
    monkeypatch.setattr(bd, "FROZEN_IDLE_S", 1800.0)
    tabs = bd.TabWatch()
    assert tabs.due(10_000.0, None) is False, "never before the freeze"
    assert tabs.due(1000.0 + 1799, 1000.0) is False and tabs.due(1000.0 + 1800, 1000.0) is True
    tabs.stream_opened()
    assert tabs.due(9_999.0, 1000.0) is False, "an open stream"
    tabs.stream_closed(2000.0)
    assert tabs.due(2119.0, 1000.0) is False and tabs.due(2120.0, 1000.0) is True
    closed_before = bd.TabWatch()
    closed_before.stream_opened()
    closed_before.stream_closed(900.0)
    assert closed_before.due(1000.0 + 1799, 1000.0) is False, "a tab closed before the freeze: the idle time"
    page = bd.TabWatch()
    page.page_request(1000.0)
    assert page.due(1029.0, 1000.0) is False, "the page asked within 30 s"
    assert page.due(1030.0 + 119, 1000.0) is False and page.due(1030.0 + 120, 1000.0) is True


def test_a_merged_slice_reads_its_checklist_from_home_or_keeps_the_last_one(tmp_path: Path) -> None:
    """A merged slice whose worktree is gone reads `tasks/roadmap/<id>.md` in home, with its counts; when home does
    not hold it either, the card keeps the poller's last view of it. Never an error for a gone worktree."""
    state = board_state(tmp_path, home=tmp_path)
    worktree = tmp_path / "wt-mrg"
    (worktree / "tasks" / "roadmap").mkdir(parents=True)
    (worktree / "tasks" / "roadmap" / "mrg.md").write_text(CHECKLIST, encoding="utf-8")
    gone = {"mrg": {"status": "merged", "worktree": str(worktree), "tasks": {"done": 0, "total": 0}}}
    poller = bd.Poller([state.path], tmp_path, collect=lambda st, repo, gh: fake_status(st, gone), clock=lambda: 0.0)

    def card() -> dict[str, Any]:
        view = poller.tick()["roadmaps"][0]
        assert view["error"] == ""
        return next(c for col in view["columns"] for c in col["cards"] if c.get("id") == "mrg")

    expected = [{"text": "Write the parser", "done": True}, {"text": "Wire the page", "done": False}]
    assert card()["checklist"] == expected, "read in the worktree while it is there"
    shutil.rmtree(worktree)
    kept = card()
    assert kept["checklist"] == expected and kept["tasks"] == {"done": 1, "total": 2}, "the last view kept"
    (tmp_path / "tasks" / "roadmap").mkdir(parents=True)
    (tmp_path / "tasks" / "roadmap" / "mrg.md").write_text("- [x] Write the parser\n- [x] Wire the page\n",
                                                          encoding="utf-8")
    from_home = card()
    assert [c["done"] for c in from_home["checklist"]] == [True, True] and from_home["tasks"] == {"done": 2, "total": 2}
