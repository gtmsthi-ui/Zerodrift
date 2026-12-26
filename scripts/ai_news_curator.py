#!/usr/bin/env python3
"""
ai_news_curator.py - Fully Dynamic Online AI News -> Engineering Post Pipeline

Runs 100% online in GitHub Actions (zero laptop intervention):
1. Fetches fresh AI/LLM/Systems Engineering news from public RSS/Atom/JSON APIs:
   - Hacker News Algolia API (high-signal engineering stories, >40 pts)
   - Simon Willison Weblog (practical LLM engineering notes)
   - Hugging Face Blog (open-weights, benchmarks, inference engineering)
   - OpenAI News RSS & Google AI Blog RSS
   - arXiv cs.CL / cs.AI / cs.SE recent preprints
2. Deduplicates strictly via my_account/news_ledger.json (git-tracked)
   using normalized URL + SHA-256 title hashes so topics NEVER repeat.
3. Ranks items by engineering practicality (model releases, benchmarks, pricing,
   protocols, open-weights, agent harnesses, inference optimization).
4. Calls Gemini API (GEMINI_API_KEY) with a Senior Systems Architect persona
   to draft:
   - A grounded LinkedIn post comparing new vs predecessor approaches, trade-offs,
     failure modes, and practical implementation recommendations.
   - A 3-column JSON specification for a crisp 1200x675 visual comparison card.
5. Enforces strict governance linting (zero banned buzzwords, zero personal
   undersigned references, no fabricated benchmarks).
6. Renders the visual card, writes my_account/posts/auto_news_*.md, updates
   my_account/news_ledger.json (and SQLite if present), and optionally
   schedules directly to Buffer (--schedule-buffer).
"""

import os
import re
import sys
import json
import time
import hashlib
import sqlite3
import datetime
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
POSTS_DIR = os.path.join(PROJECT_ROOT, "my_account", "posts")
ASSETS_DIR = os.path.join(PROJECT_ROOT, "my_account", "assets")
LEDGER_PATH = os.path.join(PROJECT_ROOT, "my_account", "news_ledger.json")
DB_PATH = os.path.join(PROJECT_ROOT, "my_account", "linkedin_tracker.db")

sys.path.insert(0, HERE)
from deploy_ai_news_analysis_posts import render_comparison_card

os.makedirs(POSTS_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)

USER_AGENT = "ZeroDrift-AI-Architect-Curator/1.0 (+https://github.com/gtmsthi-ui/Zerodrift)"

BANNED_BUZZWORDS = [
    "delve", "leverage", "game-changer", "game changer",
    "tapestry", "seamless", "seamlessly", "revolutionize", "revolutionizing",
]

POSITIVE_KEYWORDS = [
    "release", "released", "benchmark", "pricing", "price", "latency",
    "inference", "kv-cache", "speculative", "quantization", "moe",
    "open-weight", "open weight", "weights", "apache", "mit license",
    "mcp", "model context protocol", "agent", "harness", "eval", "evals",
    "rag", "retrieval", "context window", "token", "throughput", "gpu",
    "vllm", "sglang", "cuda", "triton", "postmortem", "migration",
    "comparison", "vs", "architecture", "security", "injection", "sandbox",
    "claude", "opus", "sonnet", "gpt-", "gemini", "deepseek", "qwen",
    "llama", "mistral", "kimi", "anthropic", "openai", "nvidia",
]

NEGATIVE_KEYWORDS = [
    "raises $", "funding round", "valuation", "acquires", "acquisition",
    "lawsuit", "sues", "celebrity", "gossip", "opinion:", "podcast",
    "hiring", "waitlist", "promo", "webinar",
]

RSS_FEEDS = [
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
    ("Simon Willison", "https://simonwillison.net/atom/everything/"),
    ("OpenAI News", "https://openai.com/news/rss.xml"),
    ("Google AI Blog", "https://blog.google/technology/ai/rss/"),
    ("arXiv AI/CL", "https://export.arxiv.org/api/query?search_query=cat:cs.CL+OR+cat:cs.AI&sortBy=submittedDate&sortOrder=descending&max_results=12"),
]


def http_get(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def normalize_url(url):
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url.strip())
    clean = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path.rstrip('/')}"
    return clean


def sha256_text(text):
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"&#39;", "'", text)
    return re.sub(r"\s+", " ", text).strip()


def load_ledger():
    if not os.path.exists(LEDGER_PATH):
        return {"seen_urls": [], "seen_title_hashes": [], "generated_posts": []}
    with open(LEDGER_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("seen_urls", [])
    data.setdefault("seen_title_hashes", [])
    data.setdefault("generated_posts", [])
    return data


def save_ledger(ledger):
    with open(LEDGER_PATH, "w", encoding="utf-8") as f:
        json.dump(ledger, f, indent=2)


# ---------------------------------------------------------------------------
# Feed Collectors
# ---------------------------------------------------------------------------
def fetch_hn_stories():
    items = []
    query = urllib.parse.quote("LLM OR Claude OR GPT OR Gemini OR DeepSeek OR Qwen OR MCP OR inference OR agent")
    url = f"https://hn.algolia.com/api/v1/search_by_date?query={query}&tags=story&numericFilters=points>40&hitsPerPage=20"
    try:
        raw = http_get(url, timeout=12)
        data = json.loads(raw)
        for hit in data.get("hits", []):
            title = (hit.get("title") or "").strip()
            story_url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
            points = hit.get("points", 0)
            comments = hit.get("num_comments", 0)
            summary = f"Hacker News engineering discussion ({points} pts, {comments} comments)."
            if hit.get("story_text"):
                summary += " " + strip_html(hit["story_text"])[:500]
            if title:
                items.append({
                    "source": "Hacker News",
                    "title": title,
                    "url": story_url,
                    "published": hit.get("created_at", ""),
                    "summary": summary,
                    "signal_boost": min(25, points // 10),
                })
    except Exception as e:
        print(f"[!] HN fetch warning: {e}")
    return items


def fetch_rss_or_atom(source_name, url):
    items = []
    try:
        xml_text = http_get(url, timeout=6)
        root = ET.fromstring(xml_text)

        # RSS <item>
        for item in root.findall(".//item")[:12]:
            title = strip_html(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            desc = strip_html(item.findtext("description") or "")[:700]
            if title and link:
                items.append({
                    "source": source_name,
                    "title": title,
                    "url": link,
                    "published": pub,
                    "summary": desc,
                    "signal_boost": 8,
                })

        # Atom <entry>
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entries = root.findall("a:entry", ns) or root.findall(".//entry")
        for entry in entries[:12]:
            t_el = entry.find("a:title", ns)
            if t_el is None:
                t_el = entry.find("title")
            title = strip_html(t_el.text if t_el is not None else "")

            l_el = entry.find("a:link", ns)
            if l_el is None:
                l_el = entry.find("link")
            link = ""
            if l_el is not None:
                link = l_el.attrib.get("href") or (l_el.text or "").strip()

            p_el = entry.find("a:updated", ns)
            if p_el is None:
                p_el = entry.find("a:published", ns)
            if p_el is None:
                p_el = entry.find("updated")
            pub = (p_el.text or "").strip() if p_el is not None else ""

            s_el = entry.find("a:summary", ns)
            if s_el is None:
                s_el = entry.find("a:content", ns)
            if s_el is None:
                s_el = entry.find("summary")
            desc = strip_html(s_el.text if s_el is not None else "")[:700]

            if title and link:
                items.append({
                    "source": source_name,
                    "title": title,
                    "url": link,
                    "published": pub,
                    "summary": desc,
                    "signal_boost": 8,
                })
    except Exception as e:
        print(f"[!] Feed warning ({source_name}): {e}")
    return items


def score_item(item):
    hay = f"{item['title']} {item['summary']}".lower()
    score = item.get("signal_boost", 0)
    for kw in POSITIVE_KEYWORDS:
        if kw in hay:
            score += 4
    for kw in NEGATIVE_KEYWORDS:
        if kw in hay:
            score -= 10
    if item.get("title", "").lower().startswith("quoting "):
        score -= 15
    if item.get("source") in ("Hugging Face Blog", "arXiv AI/CL", "OpenAI News", "Google AI Blog"):
        score += 6
    return score


def collect_fresh_candidates(ledger, limit=10):
    seen_urls = set(ledger.get("seen_urls", []))
    seen_hashes = set(ledger.get("seen_title_hashes", []))

    raw_items = fetch_hn_stories()
    for name, url in RSS_FEEDS:
        raw_items.extend(fetch_rss_or_atom(name, url))

    deduped = []
    local_seen = set()
    for it in raw_items:
        nurl = normalize_url(it["url"])
        thash = sha256_text(it["title"])
        if not nurl or nurl in seen_urls or thash in seen_hashes or nurl in local_seen:
            continue
        local_seen.add(nurl)
        it["norm_url"] = nurl
        it["title_hash"] = thash
        it["score"] = score_item(it)
        if it["score"] > 0:
            deduped.append(it)

    deduped.sort(key=lambda x: x["score"], reverse=True)
    return deduped[:limit]


# ---------------------------------------------------------------------------
# Gemini Synthesis Engine (Senior Systems Architect Persona)
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """You are a Staff+ Systems Architect writing practical, zero-hype LinkedIn engineering analyses from real AI world news.

STRICT RULES:
1. Ground every technical claim, price, or benchmark strictly in the provided source item. NEVER fabricate numbers, percentages, or release dates. If a metric is missing from the source, explicitly note what should be benchmarked instead of inventing it.
2. Focus on PRACTICAL ENGINEERING VALUE:
   - Compare the new release/finding against the previous generation or existing baseline approach.
   - Give concrete implementation recommendations, failure modes, migration guardrails, or cost/latency trade-offs.
   - End with one sharp technical question for engineering leaders.
3. ZERO BUZZWORDS. Never use: "delve", "leverage", "game-changer", "tapestry", "seamless", "seamlessly", "revolutionize", "revolutionizing".
4. ZERO personal undersigned references (no author names, no "Save & Repost", no "Follow me").
5. Return ONLY valid JSON matching this exact schema:
{
  "title": "Crisp technical title (max 85 chars)",
  "pillar": "Production AI & Harness Architecture" | "Edge & Distributed Web Platforms" | "Kernel-Level Observability & Performance" | "Cloud FinOps & Distributed Data",
  "slug": "short-kebab-case-slug",
  "linkedin_post": "Full LinkedIn post (1200-1900 chars) ending with 5-7 relevant hashtags and the Source URL on its own line before hashtags",
  "card_spec": {
    "badge": "SHORT UPPERCASE BADGE (e.g., AI NEWS ANALYSIS)",
    "title": "Card headline (max 58 chars)",
    "subtitle": "One-sentence technical takeaway (max 105 chars)",
    "footer_note": "SOURCE: <source name>  •  VERIFY AGAINST YOUR OWN EVAL SUITE",
    "columns": [
      {
        "tag": "SHORT TAG",
        "name": "Column 1 Header (Baseline/Old)",
        "rows": [["Label", "Concise value max 50 chars"], ["Label", "Value"], ["Label", "Value"]]
      },
      {
        "tag": "SHORT TAG",
        "name": "Column 2 Header (New Release/Finding)",
        "rows": [["Label", "Concise value max 50 chars"], ["Label", "Value"], ["Label", "Value"]]
      },
      {
        "tag": "SHORT TAG",
        "name": "Column 3 Header (Engineering Action)",
        "rows": [["Label", "Concise value max 50 chars"], ["Label", "Value"], ["Label", "Value"]]
      }
    ]
  }
}"""


def call_gemini_api(item, api_key, model="gemini-2.5-flash"):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    user_content = (
        f"SOURCE: {item['source']}\n"
        f"TITLE: {item['title']}\n"
        f"URL: {item['url']}\n"
        f"PUBLISHED: {item['published']}\n"
        f"SUMMARY:\n{item['summary']}\n\n"
        "Write the LinkedIn engineering analysis and 3-column comparison card JSON."
    )
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_content}]}],
        "generationConfig": {
            "temperature": 0.35,
            "responseMimeType": "application/json",
        },
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    text = res["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def lint_post(result):
    post_text = (result.get("linkedin_post") or "").lower()
    title_text = (result.get("title") or "").lower()
    combined = post_text + " " + title_text
    violations = [bw for bw in BANNED_BUZZWORDS if bw in combined]
    if "gautam" in combined or "save & repost" in combined:
        violations.append("personal_reference")
    if len(result.get("linkedin_post", "")) < 400:
        violations.append("post_too_short")
    if len(result.get("card_spec", {}).get("columns", [])) != 3:
        violations.append("card_columns_invalid")
    return violations


def next_publish_slot(offset_days=0):
    """Picks the next Tue/Thu (03:00 UTC) or Sat (11:00 UTC) slot in UTC."""
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=offset_days)
    for delta in range(1, 15):
        d = now.date() + datetime.timedelta(days=delta)
        if d.weekday() in (1, 3, 5):
            hour = 11 if d.weekday() == 5 else 3
            return datetime.datetime(d.year, d.month, d.day, hour, 0, 0, tzinfo=datetime.timezone.utc)
    return now + datetime.timedelta(days=2)


def generate_posts(count=1, dry_run=False, schedule_buffer=False, model="gemini-2.5-flash"):
    ledger = load_ledger()
    candidates = collect_fresh_candidates(ledger, limit=12)
    print(f"[*] Found {len(candidates)} fresh, non-duplicate AI/engineering news candidates.")

    for i, c in enumerate(candidates[:8], 1):
        print(f"  {i}. [score={c['score']:2d}] ({c['source']}) {c['title']}\n     {c['url']}")

    if dry_run:
        print("[*] Dry-run complete. No API calls or files modified.")
        return 0

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[!] GEMINI_API_KEY not set — skipping dynamic post synthesis (live feeds verified).")
        return 0

    # Build balanced 3-pillar rotation (AI News, AEM/Edge Web, Staff+ Leadership)
    balanced_pool = list(candidates)
    rotational_topics = [
        {
            "source": "Adobe Experience League & aem.live",
            "title": "AEM Edge Delivery Services & Dispatcher Cache Invalidation Tuning (/statfileslevel & /gracePeriod)",
            "url": "https://www.aem.live/docs/",
            "published": datetime.date.today().isoformat(),
            "summary": (
                "Enterprise AEM & Edge Delivery Services engineering patterns: comparing monolithic JCR rendering "
                "against vanilla EDS blocks for sub-100ms LCP, tuning Dispatcher /statfileslevel 2+ and /gracePeriod 2 "
                "to prevent cache-flush storms during author bursts, CDN cache shielding, and Core Web Vitals SLAs."
            ),
            "norm_url": normalize_url(f"https://www.aem.live/docs/eds-week-{datetime.date.today().strftime('%Y-%W')}"),
            "title_hash": sha256_text(f"aem-eds-dispatcher-{datetime.date.today().strftime('%Y-%W')}"),
            "score": 50,
        },
        {
            "source": "Google SRE Book & AWS Builders' Library",
            "title": "Staff+ Engineering Leadership: ADRs, Negative Trade-Offs, and Blameless Postmortem Loops",
            "url": "https://sre.google/sre-book/table-of-contents/",
            "published": datetime.date.today().isoformat(),
            "summary": (
                "Staff+ leadership and architecture governance: writing concise Architecture Decision Records (ADRs) "
                "that document rejected alternatives and negative consequences, managing technical debt budgets vs "
                "feature delivery, build-vs-buy frameworks, and running blameless postmortems that reduce repeat incidents."
            ),
            "norm_url": normalize_url(f"https://sre.google/sre-book/leadership-week-{datetime.date.today().strftime('%Y-%W')}"),
            "title_hash": sha256_text(f"staffplus-leadership-{datetime.date.today().strftime('%Y-%W')}"),
            "score": 50,
        },
    ]

    seen_urls = set(ledger.get("seen_urls", []))
    seen_hashes = set(ledger.get("seen_title_hashes", []))
    selected_items = []
    if count >= 3:
        if candidates:
            selected_items.append(candidates[0])  # Lane 1: Latest AI News & Model Comparison
        for rt in rotational_topics:
            if rt["norm_url"] not in seen_urls and rt["title_hash"] not in seen_hashes:
                selected_items.append(rt)         # Lane 2: AEM/Edge & Lane 3: Staff+ Leadership
    for c in balanced_pool:
        if c not in selected_items:
            selected_items.append(c)

    created = []
    for idx, item in enumerate(selected_items):
        if len(created) >= count:
            break
        print(f"\n[*] Synthesizing engineering analysis for: {item['title']}")
        try:
            result = call_gemini_api(item, api_key, model=model)
            violations = lint_post(result)
            if violations:
                print(f"[!] Governance lint failed ({violations}) — skipping candidate.")
                continue

            today_str = datetime.date.today().strftime("%Y%m%d")
            slug = re.sub(r"[^a-z0-9]+", "-", result.get("slug", "ai-update").lower()).strip("-")[:40]
            post_key = f"auto_news_{today_str}_{slug}"
            md_filename = f"{post_key}.md"
            card_filename = f"{post_key}_card.png"
            md_path = os.path.join(POSTS_DIR, md_filename)
            card_path = os.path.join(ASSETS_DIR, card_filename)

            spec = result["card_spec"]
            render_comparison_card(
                out_path=card_path,
                badge=spec.get("badge", "AI NEWS ANALYSIS"),
                title=spec.get("title", result["title"][:58]),
                subtitle=spec.get("subtitle", "")[:105],
                columns=spec["columns"],
                footer_note=spec.get("footer_note", f"SOURCE: {item['source'].upper()}"),
            )

            slot_dt = next_publish_slot(offset_days=len(created) * 2)
            due_at = slot_dt.isoformat().replace("+00:00", ".000Z")
            raw_url = f"https://raw.githubusercontent.com/gtmsthi-ui/Zerodrift/main/my_account/assets/{card_filename}"

            md_content = f"""---
id: "{post_key}"
title: "{result['title'].replace('"', "'")}"
pillar: "{result.get('pillar', 'Production AI & Harness Architecture')}"
slot: "{due_at}"
day: "{slot_dt.strftime('%A')}"
status: "queued"
format: "image"
source_name: "{item['source']}"
source_url: "{item['url']}"
image: "my_account/assets/{card_filename}"
image_url: "{raw_url}"
---

{result['linkedin_post']}
"""
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md_content)

            # Update git-tracked deduplication ledger
            ledger["seen_urls"].append(item["norm_url"])
            ledger["seen_title_hashes"].append(item["title_hash"])
            ledger["generated_posts"].append({
                "post_key": post_key,
                "title": result["title"],
                "source": item["source"],
                "source_url": item["url"],
                "scheduled_at": due_at,
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            })
            save_ledger(ledger)

            # Update SQLite tracker if present locally
            if os.path.exists(DB_PATH):
                conn = sqlite3.connect(DB_PATH)
                cur = conn.cursor()
                cur.execute("""
                    INSERT OR REPLACE INTO posts (
                        post_key, filename, title, pillar, day_slot, content,
                        status, image_path, image_url, image_summary,
                        scheduled_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """, (
                    post_key, md_filename, result["title"],
                    result.get("pillar", "Production AI & Harness Architecture"),
                    f"{slot_dt.strftime('%A')} Slot", result["linkedin_post"],
                    "queued", card_path, raw_url, spec.get("title", result["title"]),
                    due_at,
                ))
                conn.commit()
                conn.close()

            created.append((post_key, due_at, result["linkedin_post"], raw_url))
            print(f"[+] Created dynamic news post: {md_path}")
        except Exception as e:
            print(f"[!] Synthesis error for '{item['title']}': {e}")

    if schedule_buffer and created:
        try:
            sys.path.insert(0, os.path.join(PROJECT_ROOT, "my_account"))
            from buffer_publisher import schedule_buffer_post
            for post_key, due_at, body, raw_url in created:
                res = schedule_buffer_post(post_text=body, due_at=due_at, image_url=raw_url)
                print(f"[+] Buffer schedule result for {post_key}: {res}")
        except Exception as e:
            print(f"[!] Buffer scheduling skipped/error: {e}")

    return len(created)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Dynamic Online AI News -> LinkedIn Engineering Post Curator")
    parser.add_argument("--count", type=int, default=3, help="Number of fresh posts to generate per run")
    parser.add_argument("--dry-run", action="store_true", help="Fetch & rank live news without calling Gemini or writing files")
    parser.add_argument("--schedule-buffer", action="store_true", help="Schedule created posts directly to Buffer")
    parser.add_argument("--model", type=str, default="gemini-2.5-flash", help="Gemini model ID")
    args = parser.parse_args()
    generate_posts(count=args.count, dry_run=args.dry_run, schedule_buffer=args.schedule_buffer, model=args.model)
