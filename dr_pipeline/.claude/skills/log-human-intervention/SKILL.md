---
name: log-human-intervention
description: Record a point where the agent needed a human (blocked, asked for a decision, was corrected, or had to hand off) in docs/human-intervention-log.md. Use whenever that happens, and when the human redirects the work.
---

# Log a human intervention

Finding where autonomous development stops working is a goal of this repository, so every such
point is recorded, including ones the agent resolved by asking.

Append a row to the table under "実際に発生した介在点" in `docs/human-intervention-log.md`:

| Column | Content |
|---|---|
| 日付 | `YYYY-MM-DD` |
| 状況 | What the agent was doing, in one sentence |
| 種別 | One of: 権限・アクセス / 要件の曖昧さ / ドメイン判断 / 環境・リソース / 方針変更 / Agentの誤り |
| 誰が解決したか | 人 / Agentが自己解決 (and how) |
| 学び | What would let the agent avoid or handle this next time (a skill, a setting, a spec) |

Keep entries factual. If the same kind of intervention recurs, add a row and, if a pattern is
clear, note it in "パターン" at the bottom of the file.
