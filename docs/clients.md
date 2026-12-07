# クライアント接続マニュアル — Client Integration Guide

共通事項（全クライアント）:

- ゲートウェイは2つの面を持つ: **MCP（Streamable HTTP）** `http://<host>:8765/mcp` と
  **REST API** `http://<host>:8765/api/*`（OpenAPI: `/openapi.json`、生成物は `docs/openapi.json`）。
- 認証はどちらも `Authorization: Bearer <agent-token>`。トークンはエージェントごとに
  発行し、ゲートウェイの `config.yaml` の `agents` に `token_env` で登録する。
- stdio で起動する場合は `agw-server --stdio`（同一マシン上のクライアント向け）。
  この場合の認証は環境変数 `AGW_AGENT_TOKEN`。

---

## 1. Claude Code（MCP 直接接続）

HTTP 接続:

```bash
claude mcp add --transport http antigravity http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer <agent-token>"
```

stdio 接続（`.mcp.json`）:

```json
{
  "mcpServers": {
    "antigravity": {
      "command": "agw-server",
      "args": ["--stdio", "--config", "/path/to/config.yaml"],
      "env": { "AGW_AGENT_TOKEN": "<agent-token>" }
    }
  }
}
```

接続後は `antigravity_submit` 等のツールがそのまま使える。承認が必要な
deploy / destructive は、運用者が別途承認するまで実行されない。

## 2. Codex（MCP 直接接続）

`~/.codex/config.toml`:

```toml
[mcp_servers.antigravity]
url = "http://127.0.0.1:8765/mcp"
bearer_token_env_var = "AGW_TOKEN_CODEX"
```

stdio の場合は `command = "agw-server"`, `args = ["--stdio"]`,
`env = { AGW_AGENT_TOKEN = "..." }` 形式で登録する。

## 3. Meta Muse（MCP 直接接続 / REST）

Muse のカスタムコネクタ（MCP サーバー登録）で、リモート MCP サーバーとして
`http://<host>:8765/mcp` を登録し、ヘッダーに `Authorization: Bearer <agent-token>`
を設定する。コネクタ登録が使えない環境では、同じトークンで REST API
（`/api/tasks` 等）をツール実行先として利用する。設定手順の詳細は Muse 側の
コネクタ仕様に依存するため、本書では接続パラメータのみを正とする。

## 4. ChatGPT（リモート MCP / REST Actions）

- Developer Mode / カスタムコネクタ経由のリモート MCP サーバーとして
  `http://<host>:8765/mcp` を登録し、Bearer トークンを設定する。
- MCP が使えないプラン・環境では、**REST + OpenAPI** で連携する:
  `docs/openapi.json` を Actions / コネクタ定義に取り込み、認証ヘッダーに
  同じ Bearer トークンを設定する。機能は MCP 版と等価（submit / status /
  result / diff / test / cancel）。

## 5. GrokBot（REST 主体 / MCP は環境依存）

- Grok 側の MCP 対応状況は利用形態（アプリ / API / サードパーティハーネス）に
  よって異なるため、本ゲートウェイでは **REST API 連携を正規ルート**とする:
  `POST /api/tasks` で投入し、`GET /api/tasks/{id}` と
  `GET /api/tasks/{id}/result` で追跡する。
- MCP 対応ハーネス（ACP/MCP を話す実行環境）から使う場合は、Claude Code と
  同じ Streamable HTTP 設定がそのまま使える。

## 6. 承認制 GitHub Issues 連携（設計 — 直接接続できないクライアント向け）

MCP も REST も直接呼べないクライアント（例: 汎用チャット UI のみ）向けの
フォールバックとして、GitHub Issues をチケット面にする連携を設計する。
**本連携は設計のみで、本リポジトリにはポーリング実装を含まない。**

フロー:

1. クライアント（または人間）が対象リポジトリに Issue を作成し、
   ラベル `agw:task` と本文の構造化ブロック（project / task_type / prompt）を含める。
2. 運用側の小さなポーラー（n8n / GitHub Actions 等、実装は運用側）が Issue を検出し、
   低権限の専用エージェントトークンで `POST /api/tasks` に投入する。
3. 実行結果（status / diff 要約）はポーラーが Issue コメントに書き戻す。
4. deploy / destructive はゲートウェイ側の承認に加え、Issue 上で運用者が
   `agw:approve` ラベルを付けた場合のみポーラーが承認 API を呼ぶ二重ゲートにする。

これにより、直接接続できないクライアントでも「投入と承認の主体が分離された」
形でゲートウェイを利用できる。
