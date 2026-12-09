import argparse
import csv
import html as htmlmod
import io
import json
import re
import sys
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

INTENTS = [
    "payment_failed",
    "refund_request",
    "certificate_not_received",
    "login_issue",
    "course_access",
    "price_question",
    "job_guarantee_question",
    "stop_messages",
]

TAG_SYSTEM_PROMPT = """You are a support-inbox classifier for Pehla Kadam, an online course company.
Customers write on WhatsApp in English or Hinglish (Hindi in Roman script, often with typos).

Assign EXACTLY ONE intent to each message, using only these labels:

- payment_failed: payment did not go through, or money was debited but the course/confirmation did not arrive, UPI/card/transaction errors.
- refund_request: the customer wants money back, wants to cancel a purchase, or asks about the refund process/eligibility.
- certificate_not_received: certificate missing, delayed, wrong name on it, or asks when it will arrive.
- login_issue: cannot log in, forgot password, OTP not arriving, account locked, wrong email/phone on the account.
- course_access: paid and enrolled but cannot open/see the course, videos or modules not loading, wrong course unlocked, access expired.
- price_question: asks about price, discounts, coupon codes, EMI, or which plan costs what.
- job_guarantee_question: asks whether the course gives a job, placement, internship, or guarantee of one.
- stop_messages: wants to unsubscribe or stop receiving messages (STOP, unsubscribe, band karo, mat bhejo, etc.).

Tie-break rules when a message could fit more than one:
1. If the customer says STOP / unsubscribe / mat bhejo, choose stop_messages even if other topics appear.
2. Money debited but no course or confirmation -> payment_failed, unless they explicitly demand a refund of a purchase that did complete.
3. An explicit demand for money back on a completed purchase -> refund_request.
4. Cannot sign in at all -> login_issue. Signed in but cannot open the course -> course_access.
5. A question about jobs/placement -> job_guarantee_question, even if price is also mentioned.
6. If truly ambiguous, choose the intent of the customer's main ask (the thing they want done).

Output format: a JSON array only, no prose, no markdown fences. One object per input message,
in the same order: [{"id": "<id as given>", "intent": "<one of the 8 labels>"}]"""

REPLY_SYSTEM_PROMPT_TEMPLATE = """You write first-pass WhatsApp support replies for Pehla Kadam (fictional).
Follow this policy exactly:

{policy}

Hard requirements for every reply:
- Under 60 words (aim for about 40).
- Hinglish (Roman script) if the customer wrote Hinglish, otherwise English.
- Polite, no emojis. Plain hyphens only.
- Never promise a job, placement, internship, or an instant refund.
- Only state facts that appear in the policy. Never invent app menus, page names, links, steps or deadlines. If the policy does not cover the question (for example login or course access problems), ask for the registered phone number or email and say the team will check.
- Reply in the customer's language. If the message contains any Hindi words in Roman script (paisa, nahi, kya, hai, kat gaya, chahiye, etc.), even mixed with English, it is Hinglish and the whole reply must be Hinglish, not English. Reply in English only if the message is entirely English.
- Do not repeat the customer's complaint back to them. Apologise briefly only when something went wrong (payment, login, certificate). For price, refund-process or job questions, just answer directly.
- Do not add promises or conditions that are not in the policy (for example "at no extra cost"). No markdown, no asterisks.
- For refunds, state both conditions together: within 7 days of purchase AND under 30% of the course watched. Otherwise offer a course switch. The 7 days is the purchase window, not a processing time: never say a refund will be issued or processed within 7 days.
- Only ask for a UPI transaction ID on payment problems, never for certificates.
- Output ONLY the reply text, nothing else."""

# --------------------------------------------------------------------------
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF\U00002B00-\U00002BFF\uFE0F]"
)


def parse_messages(csv_text):
    rows = list(csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff"))))
    if not rows:
        sys.exit("Input CSV is empty.")
    cols = {c.lower().strip(): c for c in rows[0].keys()}
    id_col = next((cols[k] for k in ("message_id", "id", "msg_id") if k in cols), None)
    text_col = next(
        (cols[k] for k in ("message", "text", "body", "message_text", "content") if k in cols),
        None,
    )
    if id_col is None or text_col is None:
        sys.exit(f"Could not find id/message columns. Columns found: {list(rows[0].keys())}")
    return [{"id": str(r[id_col]).strip(), "text": r[text_col].strip()} for r in rows]


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def fetch_task_files(url):
    """Get the two task files straight from the task page, the same way the page's
    own Download buttons do: the policy text is in the page HTML, and the CSV is
    built by the page's public data.js (run with Node, no answer key requested)."""
    page = _get(url)
    m = re.search(r"id=[\"']policy[\"'][^>]*>(.*?)</", page, re.S)
    if not m:
        sys.exit("Could not find the policy text (id=policy) on the task page.")
    policy = htmlmod.unescape(m.group(1)).strip()

    srcs = re.findall(r"<script[^>]+src=[\"']([^\"']+)[\"']", page)
    data_src = next((x for x in srcs if x.endswith("data.js")), "/data.js")
    data_js = _get(urllib.parse.urljoin(url, data_src))

    node = shutil.which("node")
    if not node:
        sys.exit("Node.js is needed to build the CSV exactly as the page does. "
                 "Install the LTS version from https://nodejs.org, reopen VS Code, and run again.")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "data.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(data_js)
        # Same as the page's button: D.ai() -> csv(aiData(false)). false = no labels.
        script = "const d=require(process.argv[1]);process.stdout.write(d.csv(d.aiData(false)))"
        r = subprocess.run([node, "-e", script, path], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"Node failed building the CSV:\n{r.stderr}")
    return r.stdout, policy


def load_task_files(url, csv_path, policy_path):
    """Use local files if both are given and exist; otherwise fetch from the task page."""
    if csv_path and policy_path and os.path.exists(csv_path) and os.path.exists(policy_path):
        with open(csv_path, encoding="utf-8-sig") as f1, open(policy_path, encoding="utf-8") as f2:
            return f1.read(), f2.read()
    print(f"Fetching task files from {url} ...")
    return fetch_task_files(url)


class Meter:
    """Accumulates token usage per task so cost can be reported honestly."""

    def __init__(self):
        self.usage = {}

    def add(self, task, resp):
        u = self.usage.setdefault(task, {"in": 0, "out": 0, "calls": 0})
        u["in"] += resp.usage.prompt_tokens
        u["out"] += resp.usage.completion_tokens
        u["calls"] += 1


def call_model(client, model, system, user, meter, task, max_tokens=4000):
    last_err = None
    extra = {"reasoning_effort": "low"} if model.startswith("openai/gpt-oss") else {}
    for attempt in range(5):
        try:
            resp = client.chat.completions.create(
                model=model,
                max_tokens=max_tokens,
                temperature=0,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                extra_body=extra,
            )
            meter.add(task, resp)
            return (resp.choices[0].message.content or "").strip().replace("\u2011", "-").replace("\u2010", "-").replace("**", "")
        except Exception as e:  # network / rate limit (free tier has limits)
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"API call failed after retries: {last_err}")


def parse_json_array(text):
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("no JSON array found")
    return json.loads(text[start : end + 1])


def tag_batch(client, model, batch, meter, log):
    payload = json.dumps([{"id": m["id"], "text": m["text"]} for m in batch], ensure_ascii=False)
    out = call_model(client, model, TAG_SYSTEM_PROMPT, payload, meter, "tagging")
    result = {}
    try:
        for item in parse_json_array(out):
            iid, intent = str(item.get("id")).strip(), str(item.get("intent")).strip()
            if intent in INTENTS:
                result[iid] = intent
            else:
                log.append(f"invalid label {intent!r} for id {iid}")
    except Exception as e:
        log.append(f"batch parse failure ({e}); will retry missing ids")
    return result


def tag_all(client, model, messages, batch_size, meter, log):
    labels = {}
    for i in range(0, len(messages), batch_size):
        batch = messages[i : i + batch_size]
        labels.update(tag_batch(client, model, batch, meter, log))
        print(f"  tagged {min(i + batch_size, len(messages))}/{len(messages)}")
    # Retry anything missing/invalid, smaller batches then one by one.
    for size in (5, 1):
        missing = [m for m in messages if m["id"] not in labels]
        if not missing:
            break
        log.append(f"retrying {len(missing)} untagged messages in batches of {size}")
        for i in range(0, len(missing), size):
            labels.update(tag_batch(client, model, missing[i : i + size], meter, log))
    still = [m["id"] for m in messages if m["id"] not in labels]
    if still:
        log.append(f"UNTAGGED after all retries: {still}")
    return labels


def pick_reply_ids(messages, labels, n=10):
    """One message per intent first (in file order), then fill with extra
    examples from the two most confusable intents, then anything left."""
    chosen = []
    for intent in INTENTS:
        for m in messages:
            if labels.get(m["id"]) == intent:
                chosen.append(m["id"])
                break
    for intent in ("payment_failed", "refund_request", "job_guarantee_question"):
        for m in messages:
            if len(chosen) >= n:
                break
            if labels.get(m["id"]) == intent and m["id"] not in chosen:
                chosen.append(m["id"])
                break
    for m in messages:
        if len(chosen) >= n:
            break
        if m["id"] not in chosen:
            chosen.append(m["id"])
    return chosen[:n]


def check_reply(reply):
    problems = []
    if len(reply.split()) >= 60:
        problems.append(f"too long ({len(reply.split())} words, must be under 60)")
    if EMOJI_RE.search(reply):
        problems.append("contains emoji")
    return problems


def draft_reply(client, model, policy, msg, intent, meter, log):
    system = REPLY_SYSTEM_PROMPT_TEMPLATE.format(policy=policy)
    user = f"Customer message (intent: {intent}):\n{msg['text']}"
    reply = call_model(client, model, system, user, meter, "replies", max_tokens=1500)
    for _ in range(2):
        problems = check_reply(reply)
        if not problems:
            return reply
        fix = f"{user}\n\nYour previous draft had problems: {', '.join(problems)}. Rewrite it fixing them."
        reply = call_model(client, model, system, fix, meter, "replies", max_tokens=1500)
    problems = check_reply(reply)
    if problems:
        log.append(f"reply for id {msg['id']} still has problems after retries: {problems}")
    return reply


def write_cost_report(path, meter, model, price_in, price_out, n_messages, n_replies):
    def cost(u):
        return u["in"] / 1e6 * price_in + u["out"] / 1e6 * price_out

    t = meter.usage.get("tagging", {"in": 0, "out": 0, "calls": 0})
    r = meter.usage.get("replies", {"in": 0, "out": 0, "calls": 0})
    tag_per_msg = cost(t) / n_messages
    reply_per_msg = cost(r) / max(n_replies, 1)
    lines = [
        "# Cost report",
        "",
        f"Model: `{model}`. Prices used: ${price_in}/M input tokens, ${price_out}/M output tokens "
        "(passed on the command line; verify against the provider's current price list).",
        "",
        "| Step | API calls | Input tokens | Output tokens | Cost (USD) |",
        "|---|---|---|---|---|",
        f"| Tagging {n_messages} messages | {t['calls']} | {t['in']} | {t['out']} | {cost(t):.4f} |",
        f"| Drafting {n_replies} replies | {r['calls']} | {r['in']} | {r['out']} | {cost(r):.4f} |",
        "",
        "## Cost per 1,000 messages",
        f"- Tagging only: {tag_per_msg:.6f} x 1000 = **${tag_per_msg * 1000:.2f}**",
        f"- Drafting a reply for every message: {reply_per_msg:.6f} x 1000 = **${reply_per_msg * 1000:.2f}**",
        f"- Tagging + replying for all 1,000: **${(tag_per_msg + reply_per_msg) * 1000:.2f}**",
        "",
        "## How it was worked out",
        "Token counts are the `usage` numbers returned by the API during the real run, "
        "so they include retries and re-sent prompts. Cost per message = run cost / messages processed; "
        "x 1000 to scale. The tagging prompt is re-sent with every batch, so a bigger batch size "
        "lowers cost per message; the reply figure assumes a reply is drafted for every message, "
        "which is the worst case since the task only required 10.",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return tag_per_msg * 1000, (tag_per_msg + reply_per_msg) * 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://beep-hiring-tasks.vercel.app/gen-ai-tools/")
    ap.add_argument("--input", default=None, help="optional local CSV (otherwise fetched from --url)")
    ap.add_argument("--policy", default=None, help="optional local policy (otherwise fetched from --url)")
    ap.add_argument("--output", default="output.csv")
    ap.add_argument("--report", default="cost_report.md")
    ap.add_argument("--model", default="openai/gpt-oss-120b")
    ap.add_argument("--batch-size", type=int, default=20)
    ap.add_argument("--price-in", type=float, default=0.15, help="USD per million input tokens")
    ap.add_argument("--price-out", type=float, default=0.60, help="USD per million output tokens")
    args = ap.parse_args()

    from dotenv import load_dotenv

    load_dotenv()  # reads GROQ_API_KEY from a .env file next to the script
    from groq import Groq

    client = Groq()  # uses GROQ_API_KEY from .env or the environment
    csv_text, policy = load_task_files(args.url, args.input, args.policy)
    messages = parse_messages(csv_text)
    print(f"Loaded {len(messages)} messages.")

    meter, log = Meter(), []
    print(f"Tagging {len(messages)} messages with {args.model} ...")
    labels = tag_all(client, args.model, messages, args.batch_size, meter, log)

    reply_ids = pick_reply_ids(messages, labels, 10)
    by_id = {m["id"]: m for m in messages}
    replies = {}
    print("Drafting replies ...")
    for rid in reply_ids:
        replies[rid] = draft_reply(client, args.model, policy, by_id[rid], labels.get(rid, ""), meter, log)

    with open(args.output, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["message_id", "intent", "draft_reply"])
        for m in messages:
            w.writerow([m["id"], labels.get(m["id"], ""), replies.get(m["id"], "")])

    tag_1k, all_1k = write_cost_report(
        args.report, meter, args.model, args.price_in, args.price_out, len(messages), len(replies)
    )

    print("\nIntent distribution:")
    for intent in INTENTS:
        print(f"  {intent:26s} {sum(1 for v in labels.values() if v == intent)}")
    print(f"\nCost per 1,000 messages: tagging ${tag_1k:.2f}, tagging+replies ${all_1k:.2f}")
    if log:
        print("\nThings that went wrong (put these in your 'what broke' note):")
        for line in log:
            print("  -", line)
    print(f"\nWrote {args.output} and {args.report}")


if __name__ == "__main__":
    main()