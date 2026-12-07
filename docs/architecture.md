# アーキテクチャ — Antigravity MCP Gateway

```mermaid
flowchart TB
    subgraph Clients["AI クライアント"]
        MU["Meta Muse"]
        CC["Claude Code"]
        CX["Codex"]
        CG["ChatGPT"]
        GB["GrokBot"]
    end

    subgraph Gateway["Antigravity MCP Gateway (this repo)"]
        AUTH["Bearer Auth Middleware<br/>(per-agent token, digest compare)"]
        MCP["MCP Server (FastMCP)<br/>Streamable HTTP /mcp · stdio"]
        REST["REST API (FastAPI)<br/>/api/* · OpenAPI"]
        SVC["TaskService<br/>guard: tool/project authz · injection scan<br/>budget · rate limit · recursion cap"]
        DISP["Dispatcher<br/>priority queue · per-project exclusivity"]
        DB[("SQLite<br/>tasks · audit_log")]
        WT["WorktreeManager<br/>git worktree per task · branch agw/&lt;task_id&gt;"]
    end

    subgraph Adapters["Antigravity Adapters (pluggable)"]
        CLI["CLI Adapter<br/>agy -p --output-format stream-json"]
        ACP["ACP Adapter<br/>agy acp (JSON-RPC / stdio)"]
        SDK["SDK Adapter<br/>google-antigravity (optional)"]
        MOCK["Mock Adapter<br/>(dev/test stub, labelled)"]
    end

    AGY["Google Antigravity 公式ランタイム<br/>(agy 本体が認証を保持。Gateway はトークンに触れない)"]
    REPO[("対象プロジェクト<br/>git リポジトリ")]

    MU --> AUTH
    CC --> AUTH
    CX --> AUTH
    CG --> AUTH
    GB --> AUTH
    AUTH --> MCP
    AUTH --> REST
    MCP --> SVC
    REST --> SVC
    SVC --> DB
    SVC --> DISP
    DISP --> WT
    WT --> REPO
    DISP --> CLI
    DISP --> ACP
    DISP --> SDK
    DISP --> MOCK
    CLI --> AGY
    ACP --> AGY
    SDK --> AGY
    AGY --> WT
```

## コンポーネント

| 層 | 実装 | 役割 |
|---|---|---|
| Transport | `rest_api.py` / `mcp_server.py` | REST（FastAPI）と MCP（公式 SDK の FastMCP、Streamable HTTP / stdio）を同一プロセスで提供。認証は共通 ASGI ミドルウェア |
| Service | `service.py` | 両面共通の業務ロジック。認可、インジェクションスキャン、予算、承認、ディスパッチ、実行、diff/test/cancel |
| Persistence | `db.py` | SQLite にタスク全属性（Task ID〜Resource Usage）と監査ログを保持 |
| Isolation | `worktree.py` | タスクごとの git worktree とプロジェクト単位ロック |
| Execution | `adapters/` | CLI（主）/ ACP / SDK を差し替え可能に抽象化。Mock は開発・テスト専用スタブ |

## タスクのライフサイクル

```
submit ──► queued ──► running ──► succeeded / failed / timed_out / cancelled
   │            ▲
   └── (deploy/destructive) ──► awaiting_approval ──► approved ──► queued
                                                  └──► rejected (terminal)
```

## 設計上の不変条件

1. クライアントはプロジェクトのパスを直接指定できない（ID のみ、ホワイトリスト照合）。
2. シェル文字列はどこにも存在しない（全て固定 argv）。
3. ゲートウェイは Antigravity の資格情報を保持しない。
4. ゲートウェイは本体リポジトリへ merge / push しない（worktree の diff を返すまで）。
5. 承認なしに deploy / destructive は実行されない。
