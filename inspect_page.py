"""Diagnostic: shows how the task page serves its files. Run: python inspect_page.py"""
import re, urllib.request, urllib.parse

URL = "https://beep-hiring-tasks.vercel.app/gen-ai-tools/"


def get(u):
    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


html = get(URL)
print("HTML length:", len(html))
print("\nLINKS (href):", re.findall(r'href=["\']([^"\']+)["\']', html)[:20])
scripts = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html)
print("\nSCRIPT FILES:", scripts)
for key in ("createObjectURL", "Blob(", "download=", "data:text", ".csv", "support_messages"):
    print(f"contains {key!r}:", key in html)
for m in list(re.finditer(r"support_messages", html))[:4]:
    print("\n--- context ---\n", html[max(0, m.start() - 150): m.end() + 250].replace("\n", " "))
for s in scripts[:6]:
    try:
        js = get(urllib.parse.urljoin(URL, s))
        print(f"\nscript {s}: {len(js)} chars; csv mentions: {js.count('.csv')}; Blob: {'Blob(' in js}")
    except Exception as e:
        print("\nscript", s, "failed:", e)
