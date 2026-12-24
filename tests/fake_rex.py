#!/usr/bin/env python3
"""テスト用の偽の rex。rex-agent が呼ぶ rex のサブコマンドだけを真似る.

FAKE_REX_SCENARIO の JSON ファイルで振る舞いを決め、呼ばれた引数を FAKE_REX_LOG に 1 行ずつ JSON で残す。

シナリオのキー:
  status   : program_status が返す root レコードの列。呼ばれるたびに先頭から 1 つずつ返し、最後は繰り返す。
             null は「まだ何も申告していない」（records が空）。
  status_after_enter : Enter を受け取ったあとの status の列（無ければ status のまま）
  missing  : true ならペインが見つからない（rex と同じく exit 3）
  blocks   : rex block ls --json が返すブロックのラベルの列
  sessions : {セッション名: [ラベル, ...]}。あれば rex ls --json と rex block ls -s <セッション> --json をこれで返す
  capture  : rex capture が返す文字列。列なら呼ばれるたびに先頭から 1 つずつ返し、最後は繰り返す
  block_id : rex run --json が返す新しいブロックの ID
"""
import json
import os
import sys
import time

scenario_path = os.environ["FAKE_REX_SCENARIO"]
with open(scenario_path) as f:
    sc = json.load(f)
with open(os.environ["FAKE_REX_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")

args = sys.argv[1:]
time.sleep(sc.get("delay", 0))

if sc.get("missing"):
    print('Error: block target "x" not found', file=sys.stderr)
    sys.exit(3)

if args[:2] == ["block", "call"] and "program_status" in args:
    seq = sc["status"]
    i = sc.get("_i", 0)
    rec = seq[min(i, len(seq) - 1)]
    sc["_i"] = i + 1
    with open(scenario_path, "w") as f:
        json.dump(sc, f)
    print(json.dumps({"records": [] if rec is None else [rec]}))
elif args[:2] == ["block", "ls"] and "sessions" in sc:
    name = args[args.index("-s") + 1].removeprefix("session:")
    print(json.dumps({"blocks": [{"block_id": f"block:{name}-{i}", "label": l} for i, l in enumerate(sc["sessions"][name])]}))
elif args[:2] == ["block", "ls"]:
    print(json.dumps({"blocks": [{"block_id": f"block:{i}", "label": l} for i, l in enumerate(sc.get("blocks", []))]}))
elif args[:2] == ["ls", "--json"]:
    print(json.dumps({"sessions": [{"session_id": f"session:{n}", "label": n} for n in sc.get("sessions", {})]}))
elif args[0] == "capture":
    screen = sc.get("capture", "")
    if isinstance(screen, list):
        if len(screen) > 1:
            sc["capture"] = screen[1:]
            with open(scenario_path, "w") as f:
                json.dump(sc, f)
        screen = screen[0]
    sys.stdout.write(screen)
elif args[0] == "new":
    print(json.dumps({"session_id":"session:test","initial_windows":[{"window_id":"window:test","block_ids":["block:new"]}]}))
elif args[:2] == ["block", "call"] and "process" in args:
    proc = sc["processes"].pop(0)
    with open(scenario_path, "w") as f:
        json.dump(sc, f)
    print(json.dumps({"foreground": proc}))
elif args[0] == "run":
    print(json.dumps({"block_ids": [sc.get("block_id", "block:new")], "split_ids": ["split:x"]}))
elif args[0] in ("send", "send-key"):
    if args[0] == "send-key" and args[-1] == "enter" and "status_after_enter" in sc:
        sc["status"], sc["_i"] = sc.pop("status_after_enter"), 0
        with open(scenario_path, "w") as f:
            json.dump(sc, f)
else:
    print(f"fake rex: unexpected args {args}", file=sys.stderr)
    sys.exit(2)
