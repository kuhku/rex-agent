# rex-agent

[Rex](https://www.superlogical.com/rex/) のペインで動く Claude Code / Codex を、外から「立てる・頼む・待つ・読む」ための小さなヘルパーです。Python 3 の 1 ファイルで、標準ライブラリしか使いません。

Rex では、Claude Code と Codex が自分の状態（idle / working / done / blocked）を端末に申告します（OSC 7501 の program status）。rex-agent はそれを読んで待つだけなので、画面の文字から状態を推測しません。

## 使い方

```sh
# 右に Codex のペインを立てて、入力を受け付けるまで待つ
rex-agent start review-codex --kind codex --split right --cwd "$PWD"

# 頼んで、終わる（done / idle / blocked になる）まで待つ
rex-agent prompt review-codex "review.md を読んで、その指示に従ってください" --wait --timeout 1800000

# 画面の末尾を読む
rex-agent read review-codex --lines 40

# 状態だけ見る / 全セッションのペインを一覧にする
rex-agent get review-codex
rex-agent list
```

| コマンド | すること |
|---|---|
| `start <label> --kind claude\|codex` | ペインを立ててエージェントを起動し、入力を受け付けるまで待つ（`--split right\|left\|above\|below\|window`、`--cwd`、`--env`） |
| `prompt <label> <text> [--wait]` | 文字を送って Enter を押す。`--wait` で終わるまで待つ |
| `wait <label>` | 状態が idle / done / blocked のどれかになるまで待つ（`--until` で変えられる） |
| `read <label> [--lines N]` | 画面（履歴を含む）の末尾を出す |
| `get <label>` | 今の状態を 1 行の JSON で出す |
| `list` | 全セッションのペインを、セッション名・ID・ラベルで出す |

`<label>` はペインのラベルか、ブロックの ID（`block:…`）です。ラベルは自分のセッションの中だけで探します。別のセッションのペインは `list` で ID を引いて指してください。

出力は 1 行の JSON です。終了コードは 0 が成功、1 が時間切れ・エージェントの終了・失敗、2 が使い方の誤り、3 がペインが見つからない、です。

## 気をつけていること

- **前のターンの done は、次に送るまで残ります。** 送ったあとに wait だけを張ると、その古い done ですぐ返ってしまいます。`prompt --wait` は送る前の状態を控えておき、状態が変わってから終わりを待ちます。
- **待っている間にエージェントが終了したら、すぐ返します**（`exited: true`）。時間切れまで待ち続けません。
- **起動中に blocked になったら返します。** Claude Code の「このフォルダを信頼しますか」の確認などです。勝手には答えません。
- 文章で「承認しますか？」と聞いてくる返事は done になります。質問かどうかは `read` で本文を読んで決めてください。

## 必要なもの

- Rex（1.0.1 で確認）と、その中で動く Claude Code（2.1.337 で確認）または Codex（0.173〜0.174 で確認）
- Python 3.9 以上

リモートのホストには `REX_AGENT_REX="rex -S <host>" rex-agent list` のように、rex コマンドを差し替えて向けられます。

## テスト

```sh
python3 -m pytest tests
```

本物の rex の代わりに `tests/fake_rex.py` を差し込んで動かします。

## 謝辞

待ち合わせの考え方の一部（送る前の状態を控える、エージェントの終了を検出する）は [herdr](https://github.com/herdrdev/herdr)（Apache-2.0）の `agent prompt --wait` の実装を参考にしました。コードは含んでいません。

---

## English summary

A tiny helper (one Python file, stdlib only) to start, prompt, wait for and read Claude Code / Codex panes running in [Rex](https://www.superlogical.com/rex/). It relies on the agents' own status reports (OSC 7501 program status) instead of screen scraping. Commands: `start`, `prompt [--wait]`, `wait`, `read`, `get`, `list`. Key detail: the previous turn's `done` stays until the next prompt, so `prompt --wait` snapshots the status before sending and waits for a change first.

## License

MIT
