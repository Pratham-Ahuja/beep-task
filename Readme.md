# Support inbox workflow (Beep task)

Tags 200 Pehla Kadam support messages into 8 intents, drafts 10 replies from the policy,
and reports cost per 1,000 messages.

## Run
```
pip install groq python-dotenv
python beep_run.py --price-in 0.15 --price-out 0.60
```
Needs Node.js installed (the script builds the CSV with the task page's own data.js) and a
`.env` file next to the script containing `GROQ_API_KEY=...`.

## Outputs
`output.csv` (message_id, intent, draft_reply) and `cost_report.md`.

Model: openai/gpt-oss-120b on Groq. Prompts are in `beep_run.py`
(`TAG_SYSTEM_PROMPT`, `REPLY_SYSTEM_PROMPT_TEMPLATE`).