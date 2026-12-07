# 調査記録 — Google Antigravity 公式インターフェース

調査日: 2026-12-07。一次情報（Google 公式ドキュメント）と二次情報を区別して記録する。
本リポジトリの実装は、ここで「確認できた事実」に基づく。確認できなかったものは推測で補っていない。

## 1. Antigravity CLI（`agy`）— Headless Mode

出典: Google Antigravity Docs「Headless mode - Antigravity CLI」
（https://antigravity.google/docs/cli/headless/ 相当ページを 2026-12-07 に取得）

- 実行バイナリ名は `agy`。インストールは公式スクリプト
`curl -fsSL https://antigravity.google/cli/install.sh | bash`（`~/.local/bin/agy`）。
- Headless（print）モード: `agy -p "<prompt>"`（エイリアス `--print` / `--prompt`）。
単一プロンプトを送り、応答を返して終了する。応答は stdout、診断（エラー・認証要求・
進捗・権限通知）は stderr に分かれる。
- `--output-format` は `text`（既定）/ `json` / `stream-json` の3値。
- `json`: 完了時に1つの JSON エンベロープを1行で出力。フィールドは
`conversation_id`, `status`, `response`, `error`（失敗時のみ）,
`duration_seconds`, `num_turns`, `structured_output`（`--json-schema` 時のみ）,
`json_schema`, `usage` {`input_tokens`, `output_tokens`, `thinking_tokens`,
`cache_read_tokens`, `total_tokens`}。
- `--json-schema` にスキーマ文字列 / ファイルパス / プリミティブ型名を渡すと
構造化出力を強制でき、結果は `structured_output` に入る。
- `stream-json`: NDJSON。`init` イベント1回 → `step_update` 任意回 → `result` 1回。
`init` ペイロードは `cwd`, `tools`, `permission_mode`（既定 `request-review`、
`--dangerously-skip-permissions` 時 `always-proceed`）、任意で `model` / `agent`。
`step_update` は `step_index`, `state`（ACTIVE/DONE）, `step_type`
（`user_input` / `agent_response` / `tool` / `checkpoint`）, `tool_name`,
`text_delta`, `tool_info`, `subagent_info`, `usage` を含む。
`result` ペイロードは `json` エンベロープと同形。
- セッション継続: 既定はステートレス。`--continue`（`-c`）で直近、`--conversation <id>` で
指定した会話を再開（いずれも新プロセス）。
- 単一プロセス多ターン: `--input-format stream-json`（`--output-format stream-json` 必須）。
stdin に `{"event":"user","message":{"content":"..."}}` を1行ずつ送り、ターンごとに
`result` イベントが返る。
- モデル選択: `agy models` でスラッグ一覧、`--model` / `--agent` で固定。
- 認証: 対話セッションで一度ログインしたキャッシュ済み資格情報を使う。
未認証の非対話実行はハングせず `authentication required` エラーで終了する（公式明記）。
API キー運用（`settings.json` の `modelProvider: gemini` + `GEMINI_API_KEY`）も存在する
（二次情報：CLI チートシート）。

→ 本ゲートウェイの CLI Adapter はこの仕様通りに実装した（`--dangerously-skip-permissions`
は使わない。既定の `request-review` を維持する）。

## 2. Agent Client Protocol（ACP）

- `agy acp` は公式 CLI の組み込みサブコマンドで、ACP（JSON-RPC 2.0 over stdio、
プロトコルバージョン 1）を話すサーバーとして動作する（Google の ACP CLI リファレンス
として二次資料が引用。Zed / JetBrains 等がこの方式で接続している）。
- ACP の標準ライフサイクルは `initialize` → `session/new` → `session/prompt` →
`session/update` 通知 → `session/cancel` / `session/close`。
- サードパーティの ACP ブリッジ実装（npm `google-antigravity-acp`、`paseo-acp-agy`、
.NET `Acplite`）が複数実在し、`agy` の stream-json 入出力が ACP に写像可能であることの
傍証になる。
- 注意点（二次情報）: `agy` の stream-json には外部からの権限確認コールバックがなく、
未承認ツールの実行は内部チェックで中断する。ブリッジ系は
`--dangerously-skip-permissions` を既定にするものがあるが、本ゲートウェイは
その方針を採らない（権限は Antigravity 側の事前承認設定と本ゲートウェイの
承認フローで担保する）。

→ ACP Adapter は標準ライフサイクルのクライアントとして実装した。実機未検証。

## 3. Antigravity SDK（Python）

- PyPI パッケージ `google-antigravity`（2026-10-28 時点で 0.1.23。2026-11 の
チュートリアルでは 0.1.24 の利用が報告されている）。ライセンス Apache-2.0。
公式リポジトリ: github.com/google-antigravity/antigravity-sdk-python。
- Python 3.10+。wheel にコンパイル済みランタイムバイナリが同梱されるため、
GitHub のクローンではなく PyPI からインストールする必要がある（README 明記）。
- API: `from google.antigravity import Agent, LocalAgentConfig`、
`async with Agent(LocalAgentConfig()) as agent:` → `await agent.chat(...)` →
`await response.text()`。3層構造（Agent / Session / 低レイヤ）。
- 認証: SDK 自体に Google アカウントの OAuth フローはない。`GEMINI_API_KEY`、
または Vertex AI（Gemini Enterprise Agent Platform）の Express モード / ADC。
- 位置づけ: Pre-1.0（PyPI では Alpha / Research Preview 表記）。API は変わり得るため
本番ではバージョン固定が必須。

→ SDK Adapter は optional extra として実装した。本環境には未インストールで実機未検証。

## 4. 利用規約上の位置づけ

- Google Antigravity Additional Terms of Service 第6条（2026-12-01 改定とされる）では、
「未改変の Antigravity ハーネスを、サポートされるインターフェース経由で使うこと
（ACP によるサードパーティ UI への組み込み、他ハーネスからのツール／サブエージェント
としての呼び出し、CLI の headless 利用、カスタマイズ機構の利用）」が明示的に許可された。
- 一方で禁止事項として「Antigravity の資格情報（OAuth トークン等）を公式ランタイム外の
サードパーティソフトウェアで直接使うこと」が挙げられている。
- 本ゲートウェイはこの線引きに従う: 呼び出しは公式 CLI / ACP / SDK 経由のみとし、
Antigravity の認証トークンを取得・保存・転送するコードは一切含まない。
（最終判断は公式の最新規約原文で確認すること。）

## 5. 確認できなかったこと・未検証事項

- 本 VM には `agy` がインストールされておらず、認証済みアカウントもないため、
**実 Antigravity に対するライブ実行は行っていない**。CLI Adapter の検証は、
公式ドキュメント記載の NDJSON を出力するフェイク `agy`（テストダブル）に対する
パース検証まで。ACP / SDK Adapter は仕様実装のみで実機未検証。
- `agy --version` の正確な出力形式、`agy acp` の capability 詳細（`loadSession` 等の
サポート範囲）は実機でしか確定できない。
- SDK の `chat()` 応答オブジェクトの詳細（usage 取得方法等）は Pre-1.0 のため変動し得る。

## 6. 依存関係の検証（本リポジトリ）

検証環境: Python 3.12.3（要件は 3.11+）。

| パッケージ | 解決バージョン | 備考 |
|---|---|---|
| mcp（公式 MCP Python SDK） | 1.30.0 | **2.x は FastMCP が MCPServer に改名され API 非互換**のため `>=1.12,<2` にピン留め |
| fastapi | 0.165.2 | OpenAPI 自動生成を確認 |
| uvicorn | 0.55.0 | |
| pydantic | 2.14.4 | |
| pyyaml | 6.0.4 | |
| httpx | 0.29.0 | 開発・テスト用 |
| pytest | 9.2.0 | |
| google-antigravity | 未導入 | optional extra。0.1.23 時点の API で実装 |
