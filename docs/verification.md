# 検証結果 — Verification Log

検証日: 2026-12-07 / 環境: 本 VM（Linux, Python 3.12.3, git 2.43.0）

## 実施した検証

### 1. 自動テスト（pytest）

```
$ .venv/bin/python -m pytest -q
39 passed in 9.04s
```

内訳: DB 永続化（5）、セキュリティ（認証・認可・レート制限・インジェクション検出、4）、
git worktree（2）、サービス（承認フロー、予算、再帰上限、排他ロック、ディスパッチャ、
diff/test、15）、CLI アダプターのパース（フェイク `agy` テストダブル使用、3）、
REST API（7）、MCP ツール登録と呼び出し（3）。

### 2. 実サーバー スモークテスト（uvicorn + Mock Adapter）

実プロセスを起動し、HTTP 越しに以下を確認した（全て成功）:

- `GET /api/health` → 200（adapter=mock が `stub: true` と正直に返る）
- トークンなし → 401
- `POST /api/tasks`（implement）→ ディスパッチャ実行 → `succeeded`、ブランチ `agw/<task_id>`
- `GET /api/tasks/{id}/diff` → モックの変更ファイルが untracked として返る
- `POST /api/tasks/{id}/test` → プロジェクトの pytest が worktree 内で実行され `passed: true`
- MCP `initialize` → 200 / `tools/list` → 全10ツール / `tools/call antigravity_health` → 正常
- MCP `tools/call antigravity_submit`（deploy）→ `awaiting_approval`（承認ゲートが HTTP 越しにも効く）

### 3. stdio モード

`agw-server --stdio` に JSON-RPC を流し、`initialize` と
`tools/call antigravity_health` の応答を確認した。

### 4. OpenAPI

FastAPI の OpenAPI を生成し `docs/openapi.json` に保存（11 パス）。

## 実施できていない検証（未検証として明記）

| 項目 | 状態 | 理由 |
|---|---|---|
| 実 `agy` での CLI Adapter ライブ実行 | **検証済み（2026-12-07 JST、下記「実 agy での検証」）** | agy 1.5.25 で plan / implement の2タスクを REST 経由で実行。MCP 経由・他クライアント接続は未検証 |
| ACP Adapter の実セッション | **未検証** | 同上。ACP 標準ライフサイクルに対する実装のみ |
| SDK Adapter の実実行 | **未検証** | `google-antigravity` は optional extra で未導入 |
| Docker イメージのビルド | **未検証** | 本 VM に Docker なし。Dockerfile / compose は未実行の成果物 |
| GitHub Actions の実行 | 下記「実 agy での検証」の CI 結果を参照 | 以前は未 push のため未検証だった |

## 既知の制約

- MCP SDK は v1 系 API（FastMCP）にピン留め（`mcp>=1.12,<2`、解決 1.30.0）。
  v2（MCPServer 改名）への追随は今後の課題。
- レート制限はプロセス内メモリ実装のため、複数プロセス構成では共有されない
  （単一プロセス運用が前提）。

## 実 agy での検証（2026-12-07 JST）

環境: agy 1.5.25（Google OAuth でサインイン済み、データ共有は OFF のまま）、`127.0.0.1:8767`、サンプルプロジェクト。
認証トークンは agy 公式ランタイムのみが扱い、本ゲートウェイは読み取り・転用していない。

**修正前の状態（実測）**: アダプタは `--mode` も `--sandbox` も渡しておらず、`type=plan` は
プロンプト文面（"PLAN ONLY"）だけで抑止していた。実行は成功したが、agy 側で plan が強制されているわけではなかった。

**修正内容**
- `plan_only` のとき `--mode plan`、それ以外は `--mode accept-edits`、常に `--sandbox` を渡す。
- `--disable-slash-commands` は渡さない（agy 1.5.25 ではこれを付けると `--mode plan` が無効になり警告が出る。Grok 版で確認）。
  代わりにプロンプトが `/` で始まらないようにヘッダ行を付与する。
- plan 実行後に worktree の変更を `git checkout/clean` で破棄（二重の安全策）。
- 発見したバグ: plan モードで agy が `ls` 等を実行しようとすると headless では自動拒否され、**status=SUCCESS なのに response が空**になる。
  `--settings`（そのセッション限りで保存されない）で読み取り専用コマンド（`ls`, `cat`, `git status|log|diff`）だけを許可して解消。
  plan モードでは `touch` を含むコマンドは許可ルールがあっても実行されないことを直接確認。
- plan モードの agy は計画を `~/.gemini/antigravity-cli/brain/<会話ID>/implementation_plan.md` に書き、返信にはリンクしか出さない。
  そのファイル1つだけ（会話IDは UUID 検証済み）を読み、タスクの result_text に追記する。

**実測結果**
- `python scripts/real_agy_plan_proof.py`（アダプタ直接、"plan only" の文言なし、後処理の破棄なし）:
  `plan_only=True` → `hello.txt` は作られない（SUCCESS, ~3-14s）。`plan_only=False` → 作られる（SUCCESS, ~4-7s）。警告なし。
- `python scripts/real_agy_e2e.py`（起動中のゲートウェイへ REST）: plan タスク succeeded（2-21s、worktree にファイルなし）、
  implement タスク succeeded（~4-5s、worktree に `e2e_probe.txt` が作成）。
- 読み取り専用 plan タスク（README の要約）: succeeded、約22s、result_text 2.2k 文字（修正前は空）。

**未検証**: MCP エンドポイント経由の実行、ACP / SDK アダプタ、プロンプト途中に現れる `/command` が展開されるか、
Docker。実 agy 実行のモデル出力は毎回変わる（plan の中身は再現性なし）。
