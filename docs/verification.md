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
| 実 `agy` での CLI Adapter ライブ実行 | **未検証** | 本 VM に `agy` 未インストール・認証なし。パースはドキュメント準拠のテストダブルで検証済み |
| ACP Adapter の実セッション | **未検証** | 同上。ACP 標準ライフサイクルに対する実装のみ |
| SDK Adapter の実実行 | **未検証** | `google-antigravity` は optional extra で未導入 |
| Docker イメージのビルド | **未検証** | 本 VM に Docker なし。Dockerfile / compose は未実行の成果物 |
| GitHub Actions の実行 | **未検証** | リポジトリはローカルのみ（push していない）ため CI は未発火 |

## 既知の制約

- MCP SDK は v1 系 API（FastMCP）にピン留め（`mcp>=1.12,<2`、解決 1.30.0）。
  v2（MCPServer 改名）への追随は今後の課題。
- レート制限はプロセス内メモリ実装のため、複数プロセス構成では共有されない
  （単一プロセス運用が前提）。
