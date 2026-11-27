---
name: add-knowledge
description: 作業台が参照するナレッジ（フォルダ）を追加・差し替え・削除し、用途の説明を直す。「このフォルダをナレッジに追加して」「参照先を変えたい」「フォルダを移動した」「ナレッジを外して」「用途を直して」「クローンしたので設定して」「/add-knowledge」で使う。
---

# ナレッジの追加・差し替え・削除

ナレッジの登録は**環境（パソコン）ごと**に持ち、git には入れない。正本は `knowledge.local.json`。
Claude は `tools/knowledge.py` のコマンドだけで直す。`.claude/settings.local.json` のナレッジの部分と `REPOS.local.md` は、
正本から作り直されるので、手で直しても消える。ユーザーが `knowledge.local.json` を手で直したときは、
`python3 tools/knowledge.py sync` で作り直す（`GUIDE.md` の「手で直す場合」）。

## 手順
1. `python3 tools/knowledge.py list` で、この環境の今の登録を示す
2. 何をしたいかを確かめる。足りない情報だけを、まとめて 1 回で聞く
   - 追加：名前（英数字・ハイフン・下線。例 `claude-academy`）、フォルダの場所、用途（1 文）
   - 差し替え：どの名前を、どの場所に
   - 用途や「最初に読むファイル」の修正：どの名前の、何を
   - 削除：どの名前を（フォルダそのものは消さないことを伝える）
   - 場所が分からない人には、次を案内する：
     「Finder でフォルダを選び、option キーを押しながら右クリック →『"〜"のパス名をコピー』を選び、ここに貼り付けてください」
3. `python3 tools/kaizen.py snapshot` で控えを取り、控えの名前を覚えておく。そのあと実行する
   - 追加：`python3 tools/knowledge.py add --name <名前> --path "<場所>" --purpose "<用途>"`
   - 差し替え：`python3 tools/knowledge.py replace --name <名前> --path "<場所>"`
   - 修正：`python3 tools/knowledge.py update --name <名前> --purpose "<用途>"`（`--first "<ファイル, ...>"` も使える）
   - 削除：`python3 tools/knowledge.py remove --name <名前>`
   - `NG:` が出たら、その文をそのまま伝えて、場所を確かめ直す
4. 追加のときは、フォルダの中の `CLAUDE.md` や `README.md` を読み、用途の 1 文と「最初に読むファイル」が合っているか確かめる。
   合っていなければ、3 の「修正」で直す
5. `python3 tools/doctor.py` を実行し、NG が 0 件であることを確かめる
6. `python3 tools/kaizen.py log --local --title "ナレッジを<追加/差し替え/修正/削除>: <名前>" --files "knowledge.local.json" --reason "<ユーザーの依頼>" --snapshot <控えの名前>` で記録する
   （この環境だけの記録 `kaizen/CHANGELOG.local.md` に入る。共有の `CHANGELOG.md` には書かない）
7. 「新しい会話を始めると確実に反映されます」と伝えて終える

## 元に戻すよう頼まれたとき
`kaizen/CHANGELOG.local.md` でその変更の控えを探し、`python3 tools/kaizen.py restore <控えの名前> --only knowledge --dry-run` で
変わるものを示して承認を得てから、`--dry-run` を外して実行する。そのあと doctor を通し、`log --local` で記録する
