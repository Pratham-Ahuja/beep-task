# Cost report

Model: `openai/gpt-oss-120b`. Prices used: $0.15/M input tokens, $0.6/M output tokens (passed on the command line; verify against the provider's current price list).

| Step | API calls | Input tokens | Output tokens | Cost (USD) |
|---|---|---|---|---|
| Tagging 200 messages | 10 | 9595 | 4676 | 0.0042 |
| Drafting 10 replies | 10 | 7024 | 857 | 0.0016 |

## Cost per 1,000 messages
- Tagging only: 0.000021 x 1000 = **$0.02**
- Drafting a reply for every message: 0.000157 x 1000 = **$0.16**
- Tagging + replying for all 1,000: **$0.18**

## How it was worked out
Token counts are the `usage` numbers returned by the API during the real run, so they include retries and re-sent prompts. Cost per message = run cost / messages processed; x 1000 to scale. The tagging prompt is re-sent with every batch, so a bigger batch size lowers cost per message; the reply figure assumes a reply is drafted for every message, which is the worst case since the task only required 10.
