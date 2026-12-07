# Antigravity MCP Gateway

**PROJECT AUTONOMIA — AGENT NEXUS**

Google Antigravity を、Meta Muse / Claude Code / Codex / ChatGPT / GrokBot など複数の
AI エージェントから共通の「開発実行エージェント」として安全に利用するための
MCP ゲートウェイです。

A secured MCP gateway that lets multiple AI agents (Meta Muse, Claude Code,
Codex, ChatGPT, GrokBot, …) use Google Antigravity as a shared development
execution agent — through Antigravity's official interfaces only.

---

## 日本語

### 概要

- **公式インターフェースのみ**: `agy` CLI の Headless Mode（主）、`agy acp`
  （Agent Client Protocol）、`google-antigravity` Python SDK を差し替え可能な
  Adapter として実装。Antigravity の認証トークンを取得・転用するコードは
  一切含まれません（調査根拠は [docs/research.md](docs/research.md)）。
- **MCP + REST の二面**: 公式 MCP Python SDK（FastMCP、Streamable HTTP / stdio）と
  FastAPI の REST API が、同一のサービス層・同一のセキュリティ制御を共有します。
- **安全装置**: エージェント別トークン認証と権限、プロジェクトのホワイトリスト、
  任意シェル実行の禁止、deploy / destructive への Human-in-the-Loop 承認、
  プロンプトインジェクションのスキャン、レート制限、実行予算、再帰上限、監査ログ。
- **実行分離**: タスクごとに git worktree + 専用ブランチで実行し、同一プロジェクトの
  同時実行を直列化します。ゲートウェイは本体へ merge / push しません。

### アダプターの検証状態（正直な現状）

| Adapter | 実装 | 実機検証 |
|---|---|---|
| CLI (`agy -p --output-format stream-json`) | 公式ドキュメント準拠 | テストダブル（フェイク `agy`）でパース検証済み。実 `agy` では未検証 |
| ACP (`agy acp`, JSON-RPC/stdio) | ACP 標準ライフサイクル実装 | 未検証 |
| SDK (`google-antigravity`) | 文書化 API で実装（optional extra） | 未検証 |
| Mock | 開発・テスト用スタブ（health で `stub: true` と明示） | テストで使用 |

### クイックスタート

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp config.example.yaml config.yaml   # プロジェクトとエージェントを編集
export AGW_TOKEN_OPERATOR=$(openssl rand -hex 32)
.venv/bin/agw-server --host 127.0.0.1 --port 8765
# REST:  http://127.0.0.1:8765/api/*   (OpenAPI: /docs)
# MCP:   http://127.0.0.1:8765/mcp    (Streamable HTTP)
# stdio: AGW_AGENT_TOKEN=<token> .venv/bin/agw-server --stdio
```

実タスクを実行するには、ゲートウェイを動かすホストに公式 Antigravity CLI を
インストールし、対話セッションで一度認証してください（`agy` 自身が認証を保持します）。

### MCP ツール

| ツール | 役割 |
|---|---|
| `antigravity_health` | ゲートウェイとアダプターの状態 |
| `antigravity_projects` | アクセス可能なプロジェクト一覧 |
| `antigravity_submit` | タスク投入（非同期、worktree 実行） |
| `antigravity_plan` | 計画専用タスク（同期） |
| `antigravity_status` / `antigravity_result` | 状態・結果・ログ・リソース使用量 |
| `antigravity_test` | worktree 内で allow-list 済みテストコマンドを実行 |
| `antigravity_diff` | worktree の git diff を返す |
| `antigravity_cancel` | タスクのキャンセル |
| `antigravity_approve` | 承認者専用（Human-in-the-Loop） |

エラーは安定したコードで返ります（例: `PROJECT_NOT_ALLOWED`,
`PROMPT_INJECTION_BLOCKED`, `BUDGET_EXCEEDED`, `RECURSION_LIMIT`,
`APPROVAL_REQUIRED`, `RATE_LIMITED`）。

### ドキュメント

- [調査記録（公式インターフェースの確認事実）](docs/research.md)
- [セキュリティ設計書](docs/security.md)
- [アーキテクチャ](docs/architecture.md)
- [クライアント接続マニュアル](docs/clients.md)
- [検証結果](docs/verification.md)
- [OpenAPI 仕様](docs/openapi.json)

### テスト

```bash
.venv/bin/python -m pytest -q   # 39 tests
```

### Docker

```bash
cp .env.example .env  # トークンを設定
docker compose up --build
```

（Docker 構成は成果物として含みますが、開発環境に Docker がないため
ビルド自体は未検証です。詳細は docs/verification.md。）

---

## English

### Overview

- **Official interfaces only**: pluggable adapters for the `agy` CLI headless
  mode (primary), `agy acp` (Agent Client Protocol), and the
  `google-antigravity` Python SDK. The gateway never extracts, stores, or
  forwards Antigravity credentials — `agy` keeps its own sign-in inside the
  official runtime (see [docs/research.md](docs/research.md)).
- **Two surfaces, one core**: MCP (official Python SDK / FastMCP, Streamable
  HTTP + stdio) and a FastAPI REST API share the same service layer and the
  same security controls.
- **Safety controls**: per-agent bearer tokens and permissions, project
  allow-listing, no arbitrary shell execution (fixed argv everywhere),
  human-in-the-loop approval for deploy/destructive tasks, prompt-injection
  scanning, rate limiting, execution budgets, a recursion cap, and an audit log.
- **Isolation**: every task runs in its own git worktree on a dedicated
  `agw/<task_id>` branch; concurrent runs on the same project are serialized.
  The gateway never merges or pushes to the target repository.

### Adapter verification status (honest)

| Adapter | Implemented | Live-verified |
|---|---|---|
| CLI (`agy -p --output-format stream-json`) | From official docs | Parsing verified against a fake `agy` test double; **not** against real `agy` |
| ACP (`agy acp`) | ACP lifecycle client | Not yet |
| SDK (`google-antigravity`) | Documented API, optional extra | Not yet |
| Mock | Dev/test stub, labelled `stub: true` in health | Used by the test suite |

### Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp config.example.yaml config.yaml   # edit projects & agents
export AGW_TOKEN_OPERATOR=$(openssl rand -hex 32)
.venv/bin/agw-server --host 127.0.0.1 --port 8765
```

To execute real tasks, install the official Antigravity CLI on the gateway
host and authenticate it once interactively — the CLI holds its own
credentials; the gateway never touches them.

### Docs

Research notes, security design, architecture, per-client integration
guides (Claude Code / Codex / Meta Muse / ChatGPT / GrokBot + an
approval-gated GitHub Issues design), and the verification log live in
[`docs/`](docs/). OpenAPI: [`docs/openapi.json`](docs/openapi.json).

### Tests

```bash
.venv/bin/python -m pytest -q   # 39 tests
```

## License

MIT
