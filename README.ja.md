<p align="center">
  <img src="assets/banner.svg" alt="rex-agent: Rex のペインで動く Claude Code / Codex を、立てる・頼む・待つ・読む" width="100%">
</p>

<p align="center">
  <a href="https://github.com/kuhku/rex-agent/actions/workflows/test.yml"><img src="https://github.com/kuhku/rex-agent/actions/workflows/test.yml/badge.svg" alt="test"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-3776ab" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/dependencies-none-3fb950" alt="依存なし">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2f81f7" alt="MIT License"></a>
</p>

<p align="center">
  <a href="README.md">English</a> · 日本語
</p>

---

**rex-agent** は、[Rex](https://www.superlogical.com/rex/) のペインで動く AI エージェントを外から操作するための小さなヘルパーです。Claude Code や Codex のペインを立てて、頼んで、本当に終わるまで待って、書いたものを読む。Python のファイル 1 つで、標準ライブラリしか使いません。

```sh
rex-agent start review-codex --kind codex --anchor "$REX_BLOCK"
rex-agent prompt review-codex "review.md を読んで、その指示に従ってください" --session "$REX_BLOCK" --wait
rex-agent read review-codex --session "$REX_BLOCK" --lines 40
```

`REX_BLOCK` は、いま入力しているペインの ID です。Rex がどのペインにも設定します。

## なぜ作ったか

エージェント向けのマルチプレクサの多くは、エージェントの状態を画面から推測します。画面の下に `esc to interrupt` と出ていれば作業中、という具合です。このやり方は、エージェントの表示が変わるたびに崩れます。

Rex では、プログラムが自分の状態を端末に申告できます（OSC 7501 の program status）。Claude Code も Codex も、もう申告しています。rex-agent は、作業中か終わったかをこの申告で判断するので、画面から推測しません。画面を読むのは `start` の中の 2 か所だけで、Codex が `--effort` を受け付けたかを確かめるときと、フォルダの信頼の確認に答えるときです（下を参照）。

<p align="center">
  <img src="assets/fig-1-guess-vs-report.svg" alt="画面の文字から推測するやり方と、エージェント本人が状態を申告するやり方" width="100%">
</p>

状態は `idle`・`working`・`done`・`blocked` の 4 つで、`blocked` には `permission`（承認待ち）か `question`（質問）の種類が付きます。Claude Code は、バックグラウンドのサブエージェントやシェルを待っている間も `working` のままで、最後の返事を書いたところで `done` になります。

## 入れ方

```sh
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/kuhku/rex-agent/main/scripts/rex-agent -o ~/.local/bin/rex-agent
chmod +x ~/.local/bin/rex-agent
```

リポジトリを clone して、`scripts/rex-agent` に `PATH` を通してもかまいません。Rex と Python 3.9 以上が必要です。

## コマンド

| コマンド | すること |
|---|---|
| `start <label> --kind claude\|codex\|agy` | ペインを立ててエージェントを起動し、入力を受け付けるまで待つ。場所は、`--anchor block:ID` でそのペインを分割する（`--split right\|left\|above\|below`、`window` ならそのセッションに新しいタブ）、`--session session:ID --split window` でそのセッションにタブを開く、`--new-session 名前` で新しいセッションを作る、のどれか。ほかに `--cwd`、`--env NAME=VALUE`、`--model`、`--effort`。指定しなければエージェントの設定の既定で動く。Codex の `--effort` は起動後に `/model … --reasoning=…` で設定し、画面に切り替えの表示が出なければ `start` は失敗する |
| `prompt <label> <text> [--wait]` | 文字を貼り付けて Enter を押す。`--wait` を付けると、そのターンが終わるまで待つ。エージェントが入力待ち（`idle` か `done`）のときだけ送り、そうでなければ送らずに `1` で終わる |
| `wait <label>` | 状態が `idle`・`done`・`blocked` のどれかになるまで待つ（`--until` で変えられる） |
| `read <label> [--lines N]` | ペインの末尾を、履歴も含めて出す |
| `get <label>` | 今の状態を 1 行の JSON で出す |
| `list` | 全セッションのペインを、セッション名・ID・ラベルで出す |

`<label>` はペインのラベルか、ブロックの ID（`block:…`）です。ラベルで指すときは `--session` が要ります。`session:ID` か、そのセッションのどれかのブロックの ID（`"$REX_BLOCK"` など）を渡してください。エージェントのシェルは、画面に見えているペインで動いているとは限らないので、rex-agent はどのセッションかを推測しません。`list` で全ペインと ID を見られます。

出力は `read` 以外、1 行の JSON です。終了コードは `0` が成功、`1` が時間切れ・エージェントの終了・失敗、`2` が使い方の誤り、`3` がペインが見つからない、です。

## 前のターンの `done` に注意

前のターンの `done` は、次の依頼を送るまで残っています。送ってから待ち始めると、その古い `done` を見て、すぐに返ってしまいます。

<p align="center">
  <img src="assets/fig-3-stale-done.svg" alt="送ってすぐ待つと古い done で返ってしまう例と、prompt --wait で正しく待つ例" width="100%">
</p>

`prompt --wait` は、送る前の状態を控えておき、状態が変わる（`working` になるか、`updated_at` が新しくなる）のを見てから、ターンの終わりを待ちます。送るのと待つのは、いつも 1 回の呼び出しで行ってください。

ほかにも、次のような場面に対応しています。

- **待っている間にエージェントが終了した**：時間切れまで待たずに、`exited: true` を付けてすぐ返る
- **起動時にフォルダを信頼するか聞かれた**：`start --cwd DIR` が代わりに「はい」と答える。そのフォルダを選んだのは呼び出した本人だから。**信頼できるフォルダだけを渡してください**
  - Claude Code と Codex：画面のパスが `DIR` か、その Git リポジトリのルート（worktree なら本体の作業ツリー）と一致するときだけ答え、そのパスを `trusted` に出す。答えは、自分でキーを押したときと同じくエージェント側に保存される。`--cwd` が無ければ答えない
  - Antigravity：`--settings` の `trustedWorkspaces` で渡し、そのセッションだけに効く。`--cwd` が無ければ今いるフォルダを使う
  - ホームディレクトリ全体と `/` には答えない
- **それ以外のことで起動中に止まった**（MCP サーバーの承認など）：`start` は勝手に答えず、そこで返る
- **承認を文章で求めてきた**：そのターンは `blocked` ではなく `done` で終わる。何を聞かれたかは `read` で読む
- **長い依頼・複数行の依頼**：まとめて 1 回の貼り付け（bracketed paste）として送るので、改行は依頼の一部として入り、最後の Enter で送信される。そのまま打ち込むと、Codex は長い依頼の Enter を取りこぼすことがある。Antigravity には改行のない 1 行で送る
- **同じペインに 2 か所から送った**：ペインごとのロックファイル（`$CODEX_HOME/tmp/rex-delivery`、既定は `~/.codex` の下）で、後から来た `prompt` を失敗させ、2 つの依頼が混ざらないようにする
- **ペインの中身が入れ替わった**：`--expect-pid PID --expect-app codex|claude-code|antigravity` を付けると、貼り付ける前と Enter を押す前にプロセスを確かめ、違っていれば何も送らない

## 別のマシンに向ける

`rex` コマンドを差し替えれば、別のマシンのペインも操作できます。

```sh
REX_AGENT_REX="rex -S my-server" rex-agent list
```

## 確かめた版

Rex 1.0.1、Claude Code 2.1.357、Codex 0.180.0、Antigravity CLI 1.6.3 で確かめています。状態の申告はまだ新しい仕組みなので、版が上がると動きが変わるかもしれません。

## 開発

```sh
python3 -m pytest tests
```

テストは本物の Rex の代わりに偽物の `rex`（`tests/fake_rex.py`）で動くので、Rex がなくても実行できます。

## 経緯

作ったときの話は記事にしました：[Rex に引っ越したら、Claude Code と Codex が「終わったよ」って自分で言ってくれた](https://kuhaku.net/notes/rex-claude-code-codex)

送る前の状態を控える考え方と、エージェントの終了を検出する考え方は、[herdr](https://github.com/herdrdev/herdr)（Apache-2.0）の `agent prompt --wait` の実装を参考にしました。コードは含んでいません。

## ライセンス

[MIT](LICENSE)
