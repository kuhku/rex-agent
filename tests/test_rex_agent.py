"""偽の Rex で対象の特定、起動、送信、状態遷移と終了コードを検証する。"""
import json
import os
import shlex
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

    def run(sc, *args, env=None, script=SCRIPT):
        scenario.write_text(json.dumps(sc))
        log.write_text("")
        e = {
            **os.environ,
            "CODEX_HOME": str(tmp_path / ".codex"),
            "REX_AGENT_REX": shlex.join([sys.executable, str(FAKE)]),
            "REVIEW_CLAUDE_RA": str(SCRIPT),
            "REVIEW_CLAUDE_TIMEOUT": "0",
            "REX_AGENT_POLL": "0",
            "FAKE_REX_SCENARIO": str(scenario),
            "FAKE_REX_LOG": str(log),
            "REX_BLOCK": "block:me",
            **(env or {}),
        }
        p = subprocess.run([str(script), *args], capture_output=True, text=True, env=e, timeout=30)
        calls = [json.loads(l) for l in log.read_text().splitlines()]
        return p, calls

    return run


def out(p):
    return json.loads(p.stdout.strip().splitlines()[-1])


def status_calls(calls):
    return [c for c in calls if "program_status" in c]


def test_wait_returns_at_done_by_default(rex):
    p, _ = rex({"blocks": ["pr1-codex"], "status": [rec("working", "T1"), rec("working", "T2"), rec("done", "T3")]},
               "wait", "pr1-codex", "--session", "session:work")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "done"
    assert out(p)["label"] == "pr1-codex"


def test_wait_until_working(rex):
    p, _ = rex({"status": [rec("idle", "T1"), rec("working", "T2")]}, "wait", "block:x", "--until", "working")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "working"


def test_wait_returns_blocked_with_kind(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("blocked", "T2", kind="permission")]}, "wait", "block:x")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "blocked"
    assert out(p)["kind"] == "permission"


def test_wait_timeout_exits_1_with_last_state(rex):
    p, _ = rex({"status": [rec("working", "T1")]}, "wait", "block:x", "--timeout", "50")
    assert p.returncode == 1
    assert out(p)["state"] == "working"
    assert out(p)["timeout"] is True


def test_missing_pane_exits_3(rex):
    p, _ = rex({"missing": True, "status": [None]}, "wait", "block:nope")
    assert p.returncode == 3


PASTE = "\x1b[200~{}\x1b[201~"


def test_prompt_sends_text_as_one_paste_and_enter_once(rex):
    # 括弧付き貼り付けで送る。素の文字の流し込みだと、Codex は長い依頼を取り込み終える前に届いた
    # Enter を貼り付けの中の改行として扱い、送信されない（2026-12-21、5,000 字で 2 秒待っても再現）
    p, calls = rex({"status": [rec("idle", "T0")]}, "prompt", "block:x", "-n で始まる依頼")
    assert p.returncode == 0, p.stderr
    sends = [c for c in calls if c[0] == "send"]
    keys = [c for c in calls if c[0] == "send-key"]
    assert len(sends) == 1 and sends[0][-1] == PASTE.format("-n で始まる依頼")
    assert "--" in sends[0]  # 先頭の - をオプションと取り違えない
    assert keys == [["send-key", "-s", "block:x", "-b", "block:x", "enter"]]


def test_empty_prompt_cannot_submit_existing_input(rex):
    p, calls = rex({"status": [rec("idle", "T0")]}, "prompt", "block:x", "  \n")
    assert p.returncode != 0
    assert not any(c[0] in ("send", "send-key") for c in calls)


def test_prompt_wait_ignores_stale_done(rex):
    seq = [rec("done", "T0"), rec("done", "T0"), rec("done", "T0"), rec("working", "T1"), rec("working", "T2"), rec("done", "T3")]
    p, calls = rex({"status": seq}, "prompt", "block:x", "hi", "--wait")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "done"
    assert out(p)["updated_at"] == "T3"
    # 送る前に申告を控えている
    first_send = next(i for i, c in enumerate(calls) if c[0] == "send")
    assert any("program_status" in c for c in calls[:first_send])


def test_prompt_wait_returns_on_interrupt_to_idle(rex):
    p, _ = rex({"status": [rec("done", "T0"), rec("done", "T0"), rec("idle", "T1")]}, "prompt", "block:x", "hi", "--wait")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "idle"
    assert out(p)["updated_at"] == "T1"


def test_prompt_wait_start_timeout(rex):
    p, _ = rex({"status": [rec("done", "T0")]}, "prompt", "block:x", "/new", "--wait", "--start-timeout", "50")
    assert p.returncode == 1
    assert out(p)["timeout"] is True
    assert "note" in out(p)


def test_start_refuses_existing_label(rex):
    p, calls = rex({"blocks": ["shell", "pr1-codex"], "status": [rec("idle", "T0")]}, "start", "pr1-codex", "--kind", "codex", "--anchor", "block:anchor")
    assert p.returncode == 1
    assert not any(c[0] == "run" for c in calls)


def test_start_splits_explicit_anchor_and_waits_for_idle(rex):
    sc = {"blocks": ["shell"], "block_id": "block:abc", "status": [None, None, rec("idle", "T1")]}
    p, calls = rex(sc, "start", "pr1-codex", "--kind", "codex", "--anchor", "block:anchor", "--split", "below", "--cwd", "/repo", "--env", "A=1")
    assert p.returncode == 0, p.stderr
    o = out(p)
    assert o["block_id"] == "block:abc" and o["state"] == "idle" and o["label"] == "pr1-codex"
    run = next(c for c in calls if c[0] == "run")
    dash = run.index("--")
    opts, cmd = run[:dash], run[dash + 1:]
    assert cmd == ["codex"]
    for a, b in [("--label", "pr1-codex"), ("--split", "below"), ("-b", "block:anchor"), ("-c", "/repo"), ("--env", "A=1")]:
        assert opts[opts.index(a) + 1] == b
    assert "--focus=false" in opts
    assert "--interactive" not in opts
    # 作ったあとは ID で問い合わせる（ラベルの取り違えを避ける）
    assert all(c[c.index("-b") + 1] == "block:abc" for c in status_calls(calls))


@pytest.mark.parametrize("option, target", [("--session", "session:work"), ("--anchor", "block:anchor")])
def test_start_in_new_window(rex, option, target):
    sc = {"blocks": [], "block_id": "block:w", "status": [rec("idle", "T1", app="claude-code")]}
    p, calls = rex(sc, "start", "lead", "--kind", "claude", "--split", "window", option, target, env={"REX_BLOCK": ""})
    assert p.returncode == 0, p.stderr
    run = next(c for c in calls if c[0] == "run")
    opts = run[:run.index("--")]
    assert opts[opts.index("-s") + 1] == target
    assert "--split" not in opts and "-b" not in opts
    assert opts[opts.index("--label") + 1] == "lead"


def test_start_returns_early_when_blocked(rex):
    sc = {"blocks": [], "block_id": "block:abc", "status": [None, rec("blocked", "T1", kind="permission", app="claude-code")]}
    p, _ = rex(sc, "start", "c", "--kind", "claude", "--anchor", "block:anchor", "--timeout", "600000")
    assert p.returncode == 1
    o = out(p)
    assert o["state"] == "blocked" and o["kind"] == "permission" and o["block_id"] == "block:abc"
    assert "note" in o


def test_read_last_lines(rex):
    p, _ = rex({"capture": "a\nb\nc\nd\n", "status": [None]}, "read", "block:x", "--lines", "2")
    assert p.returncode == 0, p.stderr
    assert p.stdout == "c\nd\n"


def test_get_unknown_when_no_report(rex):
    p, _ = rex({"status": [None]}, "get", "block:x")
    assert p.returncode == 0, p.stderr
    assert out(p)["state"] == "unknown"


def test_wait_returns_when_agent_exits(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("working", "T2"), None]}, "wait", "block:x", "--timeout", "600000")
    assert p.returncode == 1
    assert out(p)["exited"] is True
    assert "timeout" not in out(p)


def test_wait_returns_when_agent_replaced(rex):
    p, _ = rex({"status": [rec("working", "T1"), rec("idle", "T2", pid=200)]}, "wait", "block:x", "--timeout", "600000")
    assert p.returncode == 1
    assert out(p)["exited"] is True


def test_prompt_wait_returns_when_agent_exits(rex):
    p, _ = rex({"status": [rec("done", "T0"), rec("working", "T1"), None]}, "prompt", "block:x", "hi", "--wait", "--timeout", "600000")
    assert p.returncode == 1
    assert out(p)["exited"] is True


def test_block_id_target_scopes_session(rex):
    _, calls = rex({"status": [rec("idle", "T0")]}, "get", "block:other")
    c = status_calls(calls)[0]
    assert c[c.index("-s") + 1] == "block:other"


def test_label_resolved_once_before_prompt(rex):
    sc = {"sessions": {"work": ["x"], "other": ["x"]}, "status": [rec("idle", "T0"), rec("done", "T1")]}
    p, calls = rex(sc, "prompt", "x", "依頼", "--session", "session:work", "--wait")
    assert p.returncode == 0, p.stderr
    assert out(p)["block_id"] == "block:work-0"
    assert out(p)["updated_at"] == "T1"
    assert calls[0] == ["block", "ls", "-s", "session:work", "--json"]
    for call in calls[1:]:
        assert call[call.index("-s") + 1] == call[call.index("-b") + 1] == "block:work-0"


def test_label_scope_can_be_given_by_a_block_in_that_session(rex):
    # Rex は block:ID もセッションの指定として受け付ける。呼ぶ側が確かめた自分のペインで範囲を決められる
    # （Claude Code 側の入口が REX_BLOCK を渡す。この CLI 自身は REX_BLOCK を読まない）
    sc = {"sessions": {"block:me": ["x"]}, "status": [rec("idle", "T0")]}
    p, calls = rex(sc, "get", "x", "--session", "block:me", env={"REX_BLOCK": "block:elsewhere"})
    assert p.returncode == 0, p.stderr
    assert out(p)["label"] == "x" and out(p)["block_id"] == "block:block:me-0"
    assert calls[0] == ["block", "ls", "-s", "block:me", "--json"]


@pytest.mark.parametrize("scope", ["work", "block:", "pane:x"])
def test_label_scope_must_be_a_session_or_block_id(rex, scope):
    p, calls = rex({}, "get", "x", "--session", scope)
    assert p.returncode == 2
    assert not calls


@pytest.mark.parametrize("labels", [[], ["x", "x"]])
def test_missing_or_ambiguous_label_does_not_send(rex, labels):
    p, calls = rex({"blocks": labels}, "prompt", "x", "hi", "--session", "session:work")
    assert p.returncode == 3
    assert all(c[:2] == ["block", "ls"] for c in calls)


@pytest.mark.parametrize("args", [
    ["get", "x"], ["read", "x"], ["wait", "x"], ["prompt", "x", "hi"],
    ["start", "worker", "--kind", "codex"],
    ["start", "worker", "--kind", "codex", "--split", "window"],
    ["start", "worker", "--kind", "codex", "--split", "window", "--session", ""],
    ["start", "worker", "--kind", "codex", "--anchor", "block:"],
    ["prompt", "block:", "hi"],
    ["start", "worker", "--kind", "codex", "--anchor", "unscoped"],
])
def test_never_uses_inherited_block(rex, args):
    p, calls = rex({"status": [rec("idle", "T1")]}, *args)
    assert p.returncode == 2
    assert not calls


@pytest.mark.parametrize("report", [
    None, rec("working", "T0"), rec("blocked", "T0", kind="permission"), rec("idle", "T0", app="other"),
    {**rec("idle", "T0"), "id": "child"},
])
def test_does_not_send_to_unavailable_agent(rex, report):
    p, calls = rex({"status": [report]}, "prompt", "block:x", "hi")
    assert p.returncode == 1
    assert out(p)["note"]
    assert not any(c[0] in ("send", "send-key") for c in calls)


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
    assert {"session": "webapp", "session_id": "session:webapp", "block_id": "block:webapp-0", "label": "1234"} in rows
    assert len(rows) == 3


def _start_cmd(rex, kind, *extra):
    app = "codex" if kind == "codex" else "claude-code"
    sc = {"blocks": [], "block_id": "block:abc", "status": [rec("idle", "T1", app=app)]}
    p, calls = rex(sc, "start", "x", "--kind", kind, "--anchor", "block:anchor", *extra)
    assert p.returncode == 0, p.stderr
    run = next(c for c in calls if c[0] == "run")
    return run[run.index("--") + 1:]


CHANGED = "• Model changed to {} {} for this session only\n"


def _start_codex(rex, capture, *extra):
    sc = {"blocks": [], "block_id": "block:abc", "status": [rec("idle", "T1")], "capture": capture}
    return rex(sc, "start", "x", "--kind", "codex", "--anchor", "block:anchor", "--timeout", "300", *extra)


@pytest.mark.parametrize(("extra", "launch", "command"), [
    (["--model", "gpt-6.2-sol", "--effort", "high"], ["codex", "-m", "gpt-6.2-sol"], "/model gpt-6.2-sol --reasoning=high"),
    (["--effort", "high"], ["codex"], "/model --reasoning=high"),
])
def test_start_codex_sets_effort_with_model_command_after_launch(rex, extra, launch, command):
    # Codex を -c（-p も）で設定を上書きして起動すると、Rex への再開記録（OSC 7577: PID と会話 ID の組）が
    # 出ず、外から会話を特定できない。モデルは -m で、effort は起動後の /model で設定する
    # （2026-12-21、codex-cli 0.179.0 で実機確認）
    p, calls = _start_codex(rex, CHANGED.format("gpt-6.2-sol", "high"), *extra)
    assert p.returncode == 0, p.stderr
    run = next(c for c in calls if c[0] == "run")
    assert run[run.index("--") + 1:] == launch
    assert [c[-1] for c in calls if c[0] == "send"] == [PASTE.format(command)]
    assert [c[0] for c in calls].index("send") > [c[0] for c in calls].index("run")


@pytest.mark.parametrize("capture", ["", CHANGED.format("gpt-6.2-sol", "medium"), CHANGED.format("other", "high"),
                                     "■ Model 'gpt-6.2-sol' is unavailable.\n"])
def test_start_codex_fails_unless_the_change_is_confirmed(rex, capture):
    p, _ = _start_codex(rex, capture, "--model", "gpt-6.2-sol", "--effort", "high")
    assert p.returncode == 1
    assert out(p)["note"]


@pytest.mark.parametrize("value", ["high --x", "hi;gh", ""])
def test_start_rejects_unsafe_effort(rex, value):
    p, calls = rex({}, "start", "x", "--kind", "codex", "--anchor", "block:a", "--effort", value)
    assert p.returncode == 2 and not calls


@pytest.mark.parametrize(("model", "effort"), [("opus", "medium"), ("opus", "high"), ("fable", "medium")])
def test_start_claude_with_model_and_effort(rex, model, effort):
    cmd = _start_cmd(rex, "claude", "--model", model, "--effort", effort)
    assert cmd == ["claude", "--model", model, "--effort", effort]


def test_start_without_model_keeps_bare_command(rex):
    assert _start_cmd(rex, "codex") == ["codex"]
    assert _start_cmd(rex, "claude") == ["claude"]


def pinned(rex, seq):
    return rex({"status": seq}, "prompt", "block:x", "--expect-pid", "100",
               "--expect-app", "claude-code", "--wait", "--timeout", "500",
               "--start-timeout", "500", "--", "--依頼")


def test_pinned_prompt_waits_for_turn_after_enter(rex):
    seq = [rec("idle", "T0", app="claude-code"), rec("done", "T1", app="claude-code"),
           rec("done", "T1", app="claude-code"), rec("done", "T2", app="claude-code")]
    p, calls = pinned(rex, seq)
    assert p.returncode == 0, p.stderr
    assert out(p)["updated_at"] == "T2"
    assert [c[0] for c in calls[:4]] == ["block", "send", "block", "send-key"]
    assert [c[-1] for c in calls if c[0] == "send"] == [PASTE.format("--依頼")]


@pytest.mark.parametrize("text", ["前半\x1b[201~後半", "色\x1b[31m付き"])
def test_prompt_refuses_escape_that_would_break_the_paste(rex, text):
    p, calls = rex({"status": [rec("idle", "T0")]}, "prompt", "block:x", text)
    assert p.returncode == 2
    assert not any(c[0] in ("send", "send-key") for c in calls)


@pytest.mark.parametrize("replacement", [
    rec("idle", "T0", pid=200, app="claude-code"),
    rec("idle", "T0", app="codex"),
    rec("done", "T0", pid=None, app="claude-code"),
    rec("working", "T0", app="claude-code"),
])
@pytest.mark.parametrize("after_paste", [False, True])
def test_pinned_prompt_rechecks_before_paste_and_enter(rex, replacement, after_paste):
    seq = [rec("idle", "T0", app="claude-code")] if after_paste else []
    p, calls = pinned(rex, [*seq, replacement])
    assert p.returncode == 1
    assert out(p)["note"]
    assert sum(c[0] == "send" for c in calls) == int(after_paste)
    assert not any(c[0] == "send-key" for c in calls)


@pytest.mark.parametrize("during_work", [False, True])
def test_pinned_prompt_stops_if_same_pid_reports_other_app(rex, during_work):
    seq = [rec("idle", "T0", app="claude-code")] * 2
    if during_work:
        seq.append(rec("working", "T1", app="claude-code"))
    p, _ = pinned(rex, [*seq, rec("done", "T2", app="codex")])
    assert p.returncode == 1
    assert out(p)["exited"] is True


@pytest.mark.parametrize("args", [
    ["--expect-pid", "100"], ["--expect-app", "claude-code"],
    ["--expect-pid", "0", "--expect-app", "claude-code"],
    ["--expect-claude"], ["--expect-pid", "100", "--expect-app", "codex", "--expect-claude"],
])
def test_pinned_prompt_requires_complete_identity(rex, args):
    p, calls = rex({}, "prompt", "block:x", "text", *args)
    assert p.returncode == 2
    assert not calls


def test_prompt_lost_timestamp_is_not_a_new_turn(rex):
    p, _ = rex({"status": [rec("done", "T0"), rec("done", None)]},
               "prompt", "block:x", "hi", "--wait", "--start-timeout", "50")
    assert p.returncode == 1
    assert out(p)["timeout"] is True


def test_rex_call_timeout_does_not_send_or_expose_request(rex):
    p, calls = rex({"status": [rec("idle", "T0")], "delay": 0.5},
                   "prompt", "block:x", "private-text", env={"REX_AGENT_CALL_TIMEOUT": "0.1"})
    assert p.returncode == 1 and "timeout" in p.stderr
    assert "private-text" not in p.stderr
    assert not any(c[0] in ("send", "send-key") for c in calls)


def test_agy_native_start(rex):
    p, calls = rex({"status": [rec("idle", "T1", app="antigravity")]},
                   "start", "qa", "--anchor", "block:base", "--kind", "agy",
                   "--model", "gemini-4-neon-high", "--split", "below")
    assert p.returncode == 0, p.stderr
    launch = next(c for c in calls if c[0] == "run")
    assert launch[launch.index("-c")+1] == str(Path.cwd())
    cmd = launch[launch.index("--")+1:]
    assert cmd[:-1] == ["agy", "--model", "gemini-4-neon-high", "--settings"]
    assert json.loads(cmd[-1]) == {"trustedWorkspaces": [str(Path.cwd())]}
    assert out(p)["app"] == "antigravity"


@pytest.mark.parametrize("cwd", ["/", str(Path.home()), __file__])
def test_agy_rejects_broad_or_invalid_target(rex, cwd):
    p, calls = rex({}, "start", "qa", "--anchor", "block:base", "--kind", "agy", "--cwd", cwd)
    assert p.returncode != 0 and not calls


def test_agy_new_session_trusts_only_resolved_target(rex, tmp_path):
    target = tmp_path / """作業 ' " $(echo x)"""
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target)
    p, calls = rex({"status": [rec("idle", "T1", app="antigravity")]},
                   "start", "qa", "--new-session", "task", "--kind", "agy", "--cwd", str(link))
    assert p.returncode == 0, p.stderr
    launch = calls[0]
    assert launch[launch.index("-c")+1] == str(target.resolve())
    cmd = launch[launch.index("--")+1:]
    assert cmd[:-1] == ["agy", "--settings"]
    assert json.loads(cmd[-1]) == {"trustedWorkspaces": [str(target.resolve())]}


def test_agy_prompt_wait_and_pid_guard(rex):
    idle = rec("idle", "T1", app="antigravity")
    args = ["prompt", "block:x", "--expect-pid", "100", "--expect-app", "antigravity",
            "--wait", "--timeout", "2000", "--", "check"]
    proc = {"name":"agy","pid":100,"cwd":str(Path.cwd())}
    p, calls = rex({"processes":[proc,proc], "status": [idle, idle, rec("working","T2",app="antigravity"),
                                rec("done","T3",app="antigravity")]}, *args)
    assert p.returncode == 0 and out(p)["state"] == "done"
    assert sum(c[0] == "send-key" for c in calls) == 1
    for changed in [None, dict(idle, owner={"pid": 101}), dict(idle, state="blocked")]:
        p, calls = rex({"status": [idle, changed], "processes":[proc]}, *args)
        assert p.returncode != 0 and not any(c[0] == "send-key" for c in calls)
    p, calls = rex({"status": [idle]}, "prompt", "block:x", "check")
    assert p.returncode != 0 and not any(c[0] == "send" for c in calls)


def test_start_new_session_returns_ids(rex):
    p, calls = rex({"status":[rec("idle","T1")]}, "start", "impl",
                   "--new-session", "task", "--kind", "codex", "--cwd", "/work")
    assert p.returncode == 0, p.stderr
    assert out(p)["session_id"] == "session:test"
    assert out(p)["window_id"] == "window:test"
    assert out(p)["block_id"] == "block:new"
    assert calls[0][0] == "new"


def test_existing_slot_stops_if_shell_changes(rex, tmp_path, monkeypatch):
    target = tmp_path / "作業 ' $(echo x)"
    target.mkdir()
    monkeypatch.chdir(target)
    shell = {"pid": 123, "name": "zsh", "cwd": str(Path.cwd())}
    args = ["start", "qa", "--kind", "agy", "--in-shell", "block:q",
            "--shell-pid", "123", "--cwd", str(Path.cwd()), "--model", "neon"]
    sc = {"processes":[shell, shell], "status":[rec("idle","T1",app="antigravity")]}
    p, calls = rex(sc, *args)
    assert p.returncode == 0, p.stderr
    assert out(p)["block_id"] == "block:q"
    sent, = [c[-1] for c in calls if c[0] == "send"]
    cmd = shlex.split(sent)
    assert cmd[:-1] == ["agy", "--model", "neon", "--settings"]
    assert json.loads(cmd[-1]) == {"trustedWorkspaces": [str(Path.cwd())]}
    for changed in (dict(shell,pid=124), dict(shell,cwd="/other"), dict(shell,name="vim")):
        p, calls = rex(dict(sc,processes=[shell,changed]), *args)
        assert p.returncode != 0 and not any(c[0] == "send-key" for c in calls)
    p, calls = rex(sc, *args[:-1], "x;echo danger")
    assert p.returncode != 0 and not any(c[0] == "send" for c in calls)


def test_agy_missing_owner_and_stale_update(rex):
    blocked = dict(rec("blocked", "T1", app="antigravity", kind="permission"), owner=None)
    p, _ = rex({"status":[blocked]}, "get", "block:q")
    assert out(p)["state"] == "blocked"
    idle = rec("done", "T1", app="antigravity")
    proc = {"name":"agy","pid":100,"cwd":str(Path.cwd())}
    args = ["prompt","block:q","--expect-pid","100","--expect-app","antigravity",
            "--wait","--start-timeout","120","--","review"]
    p, calls = rex({"status":[idle,idle,dict(idle,updated_at="T2")],
                    "processes":[proc,proc]}, *args)
    assert p.returncode and out(p)["timeout"]
    for changed in (dict(proc,name="zsh"), dict(proc,pid=21), dict(proc,cwd="/")):
        p, calls = rex({"status":[idle],"processes":[proc,changed]}, *args)
        assert p.returncode and not any(c[0]=="send-key" for c in calls)


def test_agy_prompt_is_sent_without_paste_brackets(rex):
    idle = rec("idle", "T1", app="antigravity")
    proc = {"name": "agy", "pid": 100, "cwd": str(Path.cwd())}
    p, calls = rex({"processes": [proc, proc], "status": [idle]}, "prompt", "block:x",
                   "--expect-pid", "100", "--expect-app", "antigravity", "--", "一行の依頼")
    assert p.returncode == 0, p.stderr
    assert [c[-1] for c in calls if c[0] == "send"] == ["一行の依頼"]


@pytest.mark.parametrize("args", [["profiles"], ["start", "x", "--role", "review", "--anchor", "block:x"]])
def test_roles_are_optional_and_their_absence_is_explained(tmp_path, args):
    # 役割（--role・profiles）は scripts の 1 つ上に roles.json を置いたときだけ使う任意の機能
    tmp_path = tmp_path.resolve()
    script = tmp_path / "scripts" / "rex-agent"
    script.parent.mkdir()
    script.write_bytes(SCRIPT.read_bytes())
    p = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                       env={**os.environ, "REX_AGENT_REX": "false"})
    assert p.returncode == 1
    assert p.stderr.strip() == f"rex-agent: --role と profiles には {tmp_path / 'roles.json'} が必要です"


def test_expect_claude_explains_its_missing_module(tmp_path):
    # --expect-claude は同じフォルダの claude_identity.py を使う任意の機能。単体で配った rex-agent では無い
    tmp_path = tmp_path.resolve()
    script = tmp_path / "scripts" / "rex-agent"
    script.parent.mkdir()
    script.write_bytes(SCRIPT.read_bytes())
    script.chmod(0o755)
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"status": [rec("idle", "T1", app="claude-code")]}))
    env = {**os.environ, "CODEX_HOME": str(tmp_path / ".codex"), "REX_AGENT_POLL": "0",
           "REX_AGENT_REX": shlex.join([sys.executable, str(FAKE)]),
           "FAKE_REX_SCENARIO": str(scenario), "FAKE_REX_LOG": str(tmp_path / "calls.jsonl")}
    p = subprocess.run([str(script), "prompt", "block:x", "hi", "--expect-pid", "100", "--expect-app", "claude-code",
                        "--expect-claude"], input="{}", capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 1
    assert p.stderr.strip().endswith(f"--expect-claude には {script.parent / 'claude_identity.py'} が必要です")
    sent = [json.loads(l) for l in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert not [c for c in sent if c[0] in ("send", "send-key")]


# --- 起動時のフォルダの信頼確認（画面は 2026-12-24 の実機。claude 2.1.357・codex-cli 0.180.0・agy 1.6.3） ---

def claude_trust(path, yes=False, opened_from=None, kind="folder"):
    marks = (" ", "❯") if yes else ("❯", " ")
    opened = f" Opened from {opened_from}\n" if opened_from else ""
    return (f"────────\n Trust this {kind}?\n\n {path}\n{opened} Files here can run code without asking. Learn more\n\n"
            f" {marks[0]} No, exit\n {marks[1]} Yes, I trust this {kind}\n\n enter to confirm · esc to cancel\n")


def codex_trust(path, root=None):
    note = ("  Note: You’re in a subdirectory of a Git project. Trusting will apply to the\n  repository root:\n"
            f"  {root}\n") if root else ""
    return (f"  Folder access\n\n  {path}\n\n{note}  Trust this folder? Codex can read, edit, and run files here, "
            "subject to your\n  permission settings.\n\n› 1. Trust and continue\n  2. Back to Agent Command Center\n")


def asking(app="claude-code"):
    r = rec("blocked", "T1", kind="permission", app=app)
    # Codex は信頼の確認だけを親とは別の ID で申告し、親の申告はまだ無い
    return dict(r, id="startup/trust") if app == "codex" else r


def start_asking(rex, kind, cwd, screens, after=None, env=None, before=None):
    app = {"claude": "claude-code"}.get(kind, kind)
    sc = {"blocks": [], "block_id": "block:abc", "capture": screens,
          "status": before or [None, asking(app)],
          "status_after_enter": [asking(app), *([rec("idle", "T2", app=app)] if after is None else after)]}
    p, calls = rex(sc, "start", "x", "--kind", kind, "--anchor", "block:a", "--timeout", "10000",
                   *(["--cwd", str(cwd)] if cwd else []), env=env)
    return p, [c[-1] for c in calls if c[0] == "send-key"]


@pytest.fixture
def repo(tmp_path):
    """本体のリポジトリと、その追加の worktree。"""
    main, wt = tmp_path / "main", tmp_path / "wt"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(main)]
    subprocess.run(["git", "init", "-q", str(main)], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "i"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", "--detach", str(wt)], check=True)
    return main, wt


def test_start_claude_trusts_the_requested_folder(rex, tmp_path):
    p, keys = start_asking(rex, "claude", tmp_path, [claude_trust(tmp_path), claude_trust(tmp_path, yes=True)])
    assert p.returncode == 0, p.stdout + p.stderr
    assert keys == ["down", "enter"]  # 既定の選択は「No, exit」。移ったのを画面で確かめてから確定する
    assert out(p)["state"] == "idle" and out(p)["trusted"] == str(tmp_path)


def test_start_codex_trusts_the_requested_folder(rex, tmp_path):
    p, keys = start_asking(rex, "codex", tmp_path, codex_trust(tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr
    assert keys == ["enter"]
    assert out(p)["state"] == "idle" and out(p)["trusted"] == str(tmp_path)


def test_start_rereads_a_trust_screen_not_drawn_yet(rex, tmp_path):
    p, keys = start_asking(rex, "codex", tmp_path, ["", codex_trust(tmp_path)])
    assert p.returncode == 0 and keys == ["enter"], p.stdout + p.stderr


def test_start_trusts_worktree_through_its_main_checkout(rex, repo):
    main, wt = repo
    screens = [claude_trust(main, y, wt, "repository") for y in (False, True)]
    p, keys = start_asking(rex, "claude", wt, screens)
    assert p.returncode == 0 and keys == ["down", "enter"], p.stdout + p.stderr
    p, keys = start_asking(rex, "codex", wt, codex_trust(wt, main))
    assert p.returncode == 0 and keys == ["enter"], p.stdout + p.stderr


def test_start_trust_reads_a_path_wrapped_by_a_narrow_pane(rex, tmp_path):
    path = str(tmp_path)
    wrapped = path[:12] + "\n  " + path[12:]
    p, keys = start_asking(rex, "codex", tmp_path, codex_trust(wrapped))
    assert p.returncode == 0 and keys == ["enter"], p.stdout + p.stderr


@pytest.mark.parametrize("kind", ["claude", "codex"])
@pytest.mark.parametrize("shown", ["/somewhere/else", "{}/child", "{}-other", "…{}"])
def test_start_never_trusts_another_folder(rex, tmp_path, kind, shown):
    path = shown.format(tmp_path)
    screen = claude_trust(path, yes=True) if kind == "claude" else codex_trust(path)
    p, keys = start_asking(rex, kind, tmp_path, screen, after=[])
    assert p.returncode == 1 and keys == []
    assert out(p)["state"] == "blocked" and out(p)["note"]


@pytest.mark.parametrize("kind", ["claude", "codex"])
@pytest.mark.parametrize("asked, shown", [("my repo", "myrepo"), ("myrepo", "my repo"), ("my repo", "my  repo")])
def test_start_does_not_confuse_paths_that_differ_in_spaces(rex, tmp_path, kind, asked, shown):
    (tmp_path / asked).mkdir()
    screen = claude_trust(tmp_path / shown, yes=True) if kind == "claude" else codex_trust(tmp_path / shown)
    p, keys = start_asking(rex, kind, tmp_path / asked, screen, after=[])
    assert p.returncode == 1 and keys == []


@pytest.mark.parametrize("wrap", ["my\n  repo", "my repo", "m\n  y repo"])
def test_start_trusts_a_path_with_a_space(rex, tmp_path, wrap):
    (tmp_path / "my repo").mkdir()
    p, keys = start_asking(rex, "codex", tmp_path / "my repo", codex_trust(f"{tmp_path}/{wrap}"))
    assert p.returncode == 0 and keys == ["enter"], p.stdout + p.stderr


@pytest.mark.parametrize("kind, app, other", [("claude", "claude-code", "codex"), ("codex", "codex", "claude-code")])
def test_start_trust_checks_app_and_pid_before_each_key(rex, tmp_path, kind, app, other):
    screen = claude_trust(tmp_path, yes=True) if kind == "claude" else codex_trust(tmp_path)
    replaced = dict(asking(app), owner={"pid": 101})
    for before in ([asking(other)], [asking(app), replaced], [asking(app), rec("working", "T2", app=app)]):
        p, keys = start_asking(rex, kind, tmp_path, screen, after=[], before=before)
        assert p.returncode == 1 and keys == [], before
    # 選択を移したあとに入れ替わった場合も、確定しない
    if kind == "claude":
        p, keys = start_asking(rex, kind, tmp_path, [claude_trust(tmp_path), screen], after=[],
                               before=[asking(app), asking(app), replaced])
        assert p.returncode == 1 and keys == ["down"]


def test_start_codex_never_trusts_an_unrelated_root(rex, tmp_path):
    p, keys = start_asking(rex, "codex", tmp_path, codex_trust(tmp_path, "/Users/someone"), after=[])
    assert p.returncode == 1 and keys == []


@pytest.mark.parametrize("cwd", [True, False])
def test_start_leaves_other_questions_to_the_caller(rex, tmp_path, cwd):
    # --cwd が無いときは、画面のパスが頼まれた場所かを確かめられないので答えない
    screen = "Allow MCP server?\n❯ Yes\n  No\n" if cwd else claude_trust(tmp_path, yes=True)
    p, keys = start_asking(rex, "claude", tmp_path if cwd else None, screen, after=[])
    assert p.returncode == 1 and keys == []


def test_start_answers_trust_once_and_returns_the_next_question(rex, tmp_path):
    p, keys = start_asking(rex, "claude", tmp_path, claude_trust(tmp_path, yes=True),
                           after=[rec("blocked", "T2", kind="permission", app="claude-code")])
    assert p.returncode == 1 and keys == ["enter"]
    assert out(p)["state"] == "blocked"


def test_codex_trust_question_is_reported_as_blocked(rex):
    # 読み飛ばすと、起動の時間切れ（既定 120 秒）まで unknown のまま待ち続ける
    p, _ = rex({"status": [asking("codex")]}, "get", "block:x")
    assert out(p)["state"] == "blocked" and out(p)["kind"] == "permission"



def test_start_never_trusts_the_whole_home(rex, tmp_path):
    p, keys = start_asking(rex, "claude", tmp_path, claude_trust(tmp_path, yes=True), after=[], env={"HOME": str(tmp_path)})
    assert p.returncode == 1 and keys == []
