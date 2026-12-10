#!/usr/bin/env python3
"""tests/test_rex_agent.py — scripts/rex-agent（rex の上でエージェントのペインを操作する）の契約.

本物の rex の代わりに tests/fake_rex.py を REX_AGENT_REX で差し込む。

ここで固定する契約:
  1. wait は既定で idle / done / blocked のどれかで返る。--until で待つ状態を変えられる
  2. blocked で返るときは kind（permission / question / auth）を出す
  3. 時間切れは exit 1、最後に見た状態に timeout: true を付けて出す
  4. ペインが見つからなければ rex と同じ exit 3
  5. prompt は文字列をそのまま送り（先頭が - でもオプションと取り違えない）、Enter を 1 回だけ押す
  6. prompt --wait は前のターンの done を拾わない。送る前の申告から変わる（working を見る、または
     updated_at が変わる）まで待ってから、待ち終わりの状態を待つ。中断で idle に戻った場合もそこで返る
  7. prompt --wait で申告が変わらないまま --start-timeout を過ぎたら exit 1 と注記
  8. start は同じラベルのペインがあれば作らずに exit 1。無ければ rex run で REX_BLOCK の隣に作り、
     申告が idle になってから block_id を出す。起動中に blocked（フォルダの信頼の確認など）になったら
     待ち続けずに exit 1 と注記で返す。--split window なら分割せず新しいウィンドウ（タブ）に作る
  9. read --lines N は capture の末尾 N 行。get は状態を 1 行の JSON で出し、申告が無ければ unknown
 11. ブロックの ID（block:…）で指したときは、rex に -s でもその ID を渡す（rex は既定で自分のセッションの
     中しか探さないため。別のセッションのペインにも届く）。ラベルで指したときは自分のセッションの中だけ。
     list は全セッションのブロックを、セッション名・ID・ラベルで 1 行ずつ出す
 12. start --model / --effort は起動するコマンドに渡す。codex は `-m <model>` と
     `-c model_reasoning_effort=<effort>`、claude は `--model <model>` と `--effort <effort>`。
     指定しなければ引数なしで起動する（config の既定で走る）
 10. 待っている間にエージェントが終了した（申告が消えた）か入れ替わった（申告の pid が変わった）ら、
     時間切れを待たずに exit 1 と exited: true で返す（herdr の agent_not_running にあたる）。
     起動直後のまだ申告の無い状態は終了と見なさない
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "rex-agent"
FAKE = HERE / "fake_rex.py"


def rec(state, at, kind=None, app="codex", pid=100):
    r = {"state": state, "app": app, "effective_app": app, "updated_at": at, "owner": {"pid": pid, "name": app}}
    if kind:
        r["kind"] = kind
    return r


@pytest.fixture
def rex(tmp_path):
    scenario = tmp_path / "scenario.json"
    log = tmp_path / "calls.jsonl"

    def run(sc, *args, env=None):
        scenario.write_text(json.dumps(sc))
        log.write_text("")
        e = {
            **os.environ,
            "REX_AGENT_REX": f"{sys.executable} {FAKE}",
            "REX_AGENT_POLL": "0",
            "FAKE_REX_SCENARIO": str(scenario),
            "FAKE_REX_LOG": str(log),
            "REX_BLOCK": "block:me",
            **(env or {}),
        }
        p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=e, timeout=30)
        calls = [json.loads(l) for l in log.read_text().splitlines()]
        return p, calls

    return run


def out(p):
    return json.loads(p.stdout.strip().splitlines()[-1])


def status_calls(calls):
    return [c for c in calls if "program_status" in c]


# 1
def test_wait_returns_at_done_by_default(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("working", "T2"), rec("done", "T3")]}, "wait", "pr1-codex")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "done"
    assert out(p)["label"] == "pr1-codex"


def test_wait_until_working(rex):
    p, _ = rex({"status": [rec("idle", "T1"), rec("working", "T2")]}, "wait", "x", "--until", "working")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "working"


# 2
def test_wait_returns_blocked_with_kind(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("blocked", "T2", kind="permission")]}, "wait", "x")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "blocked"
    assert out(p)["kind"] == "permission"


# 3
def test_wait_timeout_exits_1_with_last_state(rex):
    p, _ = rex({"status": [rec("working", "T1")]}, "wait", "x", "--timeout", "50")
    assert p.returncode == 1
    assert out(p)["state"] == "working"
    assert out(p)["timeout"] is True


# 4
def test_missing_pane_exits_3(rex):
    p, _ = rex({"missing": True, "status": [None]}, "wait", "nope")
    assert p.returncode == 3


# 5
def test_prompt_sends_text_verbatim_and_enter_once(rex):
    p, calls = rex({"status": [rec("idle", "T0")]}, "prompt", "x", "-n で始まる依頼")
    assert p.returncode == 0, p.stderr
    sends = [c for c in calls if c[0] == "send"]
    keys = [c for c in calls if c[0] == "send-key"]
    assert len(sends) == 1 and sends[0][-1] == "-n で始まる依頼"
    assert "--" in sends[0]  # 先頭の - をオプションと取り違えない
    assert keys == [["send-key", "-b", "x", "enter"]]


# 6
def test_prompt_wait_ignores_stale_done(rex):
    seq = [rec("done", "T0"), rec("done", "T0"), rec("done", "T0"), rec("working", "T1"), rec("working", "T2"), rec("done", "T3")]
    p, calls = rex({"status": seq}, "prompt", "x", "hi", "--wait")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "done"
    assert out(p)["updated_at"] == "T3"
    # 送る前に申告を控えている
    first_send = next(i for i, c in enumerate(calls) if c[0] == "send")
    assert any("program_status" in c for c in calls[:first_send])


def test_prompt_wait_returns_on_interrupt_to_idle(rex):
    p, _ = rex({"status": [rec("done", "T0"), rec("done", "T0"), rec("idle", "T1")]}, "prompt", "x", "hi", "--wait")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "idle"
    assert out(p)["updated_at"] == "T1"


# 7
def test_prompt_wait_start_timeout(rex):
    p, _ = rex({"status": [rec("done", "T0")]}, "prompt", "x", "/new", "--wait", "--start-timeout", "50")
    assert p.returncode == 1
    assert out(p)["timeout"] is True
    assert "note" in out(p)


# 8
def test_start_refuses_existing_label(rex):
    p, calls = rex({"blocks": ["shell", "pr1-codex"], "status": [rec("idle", "T0")]}, "start", "pr1-codex", "--kind", "codex")
    assert p.returncode == 1
    assert not any(c[0] == "run" for c in calls)


def test_start_creates_beside_me_and_waits_for_idle(rex):
    sc = {"blocks": ["shell"], "block_id": "block:abc", "status": [None, None, rec("idle", "T1")]}
    p, calls = rex(sc, "start", "pr1-codex", "--kind", "codex", "--split", "below", "--cwd", "/repo", "--env", "A=1")
    assert p.returncode == 0, p.stderr
    o = out(p)
    assert o["block_id"] == "block:abc" and o["state"] == "idle" and o["label"] == "pr1-codex"
    run = next(c for c in calls if c[0] == "run")
    dash = run.index("--")
    opts, cmd = run[:dash], run[dash + 1:]
    assert cmd == ["codex"]
    for a, b in [("--label", "pr1-codex"), ("--split", "below"), ("-b", "block:me"), ("-c", "/repo"), ("--env", "A=1")]:
        assert opts[opts.index(a) + 1] == b
    assert "--focus=false" in opts
    assert "--interactive" not in opts
    # 作ったあとは ID で問い合わせる（ラベルの取り違えを避ける）
    assert all(c[c.index("-b") + 1] == "block:abc" for c in status_calls(calls))


def test_start_in_new_window(rex):
    sc = {"blocks": [], "block_id": "block:w", "status": [rec("idle", "T1", app="claude-code")]}
    p, calls = rex(sc, "start", "lead", "--kind", "claude", "--split", "window", env={"REX_BLOCK": ""})
    assert p.returncode == 0, p.stderr
    run = next(c for c in calls if c[0] == "run")
    opts = run[:run.index("--")]
    assert "--split" not in opts and "-b" not in opts
    assert opts[opts.index("--label") + 1] == "lead"


def test_start_returns_early_when_blocked(rex):
    sc = {"blocks": [], "block_id": "block:abc", "status": [None, rec("blocked", "T1", kind="permission", app="claude-code")]}
    p, _ = rex(sc, "start", "c", "--kind", "claude", "--timeout", "600000")
    assert p.returncode == 1
    o = out(p)
    assert o["state"] == "blocked" and o["kind"] == "permission" and o["block_id"] == "block:abc"
    assert "note" in o


# 9
def test_read_last_lines(rex):
    p, _ = rex({"capture": "a\nb\nc\nd\n", "status": [None]}, "read", "x", "--lines", "2")
    assert p.returncode == 0, p.stderr
    assert p.stdout == "c\nd\n"


def test_get_unknown_when_no_report(rex):
    p, _ = rex({"status": [None]}, "get", "x")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "unknown"


# 10
def test_wait_returns_when_agent_exits(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("working", "T2"), None]}, "wait", "x", "--timeout", "600000")
    assert p.returncode == 1
    assert out(p)["exited"] is True
    assert "timeout" not in out(p)


def test_wait_returns_when_agent_replaced(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("idle", "T2", pid=200)]}, "wait", "x", "--timeout", "600000")
    assert p.returncode == 1
    assert out(p)["exited"] is True


def test_prompt_wait_returns_when_agent_exits(rex):
    p, _ = rex({"status": [rec("done", "T0"), rec("working", "T1"), None]}, "prompt", "x", "hi", "--wait", "--timeout", "600000")
    assert p.returncode == 1
    assert out(p)["exited"] is True


# 11
def test_block_id_target_scopes_session(rex):
    _, calls = rex({"status": [rec("idle", "T0")]}, "get", "block:other")
    c = status_calls(calls)[0]
    assert c[c.index("-s") + 1] == "block:other"


def test_label_target_stays_in_own_session(rex):
    _, calls = rex({"status": [rec("idle", "T0")]}, "get", "pr1-codex")
    assert "-s" not in status_calls(calls)[0]


def test_prompt_and_read_with_block_id_scope_session(rex):
    _, calls = rex({"status": [rec("idle", "T0")], "capture": "x\n"}, "prompt", "block:other", "hi")
    for c in calls:
        if c[0] in ("send", "send-key"):
            assert c[c.index("-s") + 1] == "block:other"
    _, calls = rex({"status": [None], "capture": "x\n"}, "read", "block:other")
    cap = next(c for c in calls if c[0] == "capture")
    assert cap[cap.index("-s") + 1] == "block:other"


def test_start_with_anchor_in_other_session(rex):
    sc = {"blocks": [], "block_id": "block:abc", "status": [rec("idle", "T1")]}
    p, calls = rex(sc, "start", "c", "--kind", "codex", "--anchor", "block:other")
    assert p.returncode == 0, p.stderr
    ls = next(c for c in calls if c[:2] == ["block", "ls"])
    run = next(c for c in calls if c[0] == "run")
    assert ls[ls.index("-s") + 1] == "block:other"
    assert run[run.index("-s") + 1] == "block:other"


def test_list_all_sessions(rex):
    p, _ = rex({"sessions": {"one": ["shell"], "webapp": ["1234", "shell"]}, "status": [None]}, "list")
    assert p.returncode == 0, p.stderr
    rows = [json.loads(l) for l in p.stdout.splitlines()]
    assert {"session": "webapp", "block_id": "block:webapp-0", "label": "1234"} in rows
    assert len(rows) == 3


def _start_cmd(rex, kind, *extra):
    sc = {"blocks": [], "block_id": "block:abc", "status": [rec("idle", "T1")]}
    p, calls = rex(sc, "start", "x", "--kind", kind, *extra)
    assert p.returncode == 0, p.stderr
    run = next(c for c in calls if c[0] == "run")
    return run[run.index("--") + 1:]


def test_start_codex_with_model_and_effort(rex):
    cmd = _start_cmd(rex, "codex", "--model", "gpt-6.2-sol", "--effort", "high")
    assert cmd == ["codex", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high"]


def test_start_claude_with_model_and_effort(rex):
    cmd = _start_cmd(rex, "claude", "--model", "opus", "--effort", "medium")
    assert cmd == ["claude", "--model", "opus", "--effort", "medium"]


def test_start_without_model_keeps_bare_command(rex):
    assert _start_cmd(rex, "codex") == ["codex"]
    assert _start_cmd(rex, "claude") == ["claude"]
