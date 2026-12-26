#!/usr/bin/env python3
"""
sync_news_to_buffer.py - Lists live Buffer scheduled posts and optionally pushes
the 6 fresh late-December 2026 AI news & model comparison posts to Buffer.
"""

import os
import sys
import json
import sqlite3
import argparse

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
MY_ACCOUNT = os.path.join(PROJECT_ROOT, "my_account")
DB_PATH = os.path.join(MY_ACCOUNT, "linkedin_tracker.db")

sys.path.insert(0, MY_ACCOUNT)
import buffer_publisher as bp


def list_scheduled():
    cfg = bp.load_config()
    org_id = cfg["buffer"]["organization_id"]
    query = """
    query GetScheduled($org: OrganizationId!) {
      posts(input: { organizationId: $org, filter: { status: [scheduled] } }) {
        edges {
          node {
            id
            status
            dueAt
            text
          }
        }
      }
    }
    """
    res = bp.execute_graphql(query, {"org": org_id})
    if not res or "errors" in res:
        # Fallback: try String type for org variable
        query2 = query.replace("OrganizationId!", "ID!")
        res = bp.execute_graphql(query2, {"org": org_id})
    if not res or not res.get("data"):
        print("[!] Buffer query response:", json.dumps(res, indent=2))
        return []
    edges = res["data"]["posts"]["edges"]
    posts = [e["node"] for e in edges]
    posts.sort(key=lambda x: x.get("dueAt") or "")
    print(f"[*] Live Buffer scheduled posts: {len(posts)} / 10")
    for i, p in enumerate(posts, 1):
        snippet = (p.get("text") or "").splitlines()[0][:72]
        print(f"  {i:2d}. {p.get('dueAt', '')[:16]} | {p.get('id')} | {snippet}")
    return posts


def push_news_posts(clear_existing=False):
    existing = list_scheduled()
    if clear_existing and existing:
        del_q = """
        mutation DelPost($input: DeletePostInput!) {
          deletePost(input: $input) {
            __typename
          }
        }
        """
        for p in existing:
            r = bp.execute_graphql(del_q, {"input": {"id": p["id"]}})
            print(f"  [-] Deleted {p['id']}: {r}")
        existing = []

    existing_texts = {(p.get("text") or "")[:60].strip() for p in existing}

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    rows = c.execute(
        """
        SELECT post_key, scheduled_at, content, image_url, title
        FROM posts
        WHERE post_key LIKE 'news_%'
        ORDER BY scheduled_at ASC
        """
    ).fetchall()

    scheduled_count = len(existing)
    for post_key, due_at, content, image_url, title in rows:
        if scheduled_count >= 10:
            print(f"[!] Buffer 10-post cap reached; skipping {post_key}")
            break
        if content[:60].strip() in existing_texts:
            print(f"[=] Already in Buffer: {post_key}")
            continue
        print(f"[*] Scheduling {post_key} for {due_at}...")
        res = bp.schedule_buffer_post(post_text=content, due_at=due_at, image_url=image_url)
        print(f"    -> {res}")
        if isinstance(res, dict) and res.get("success"):
            b_id = res.get("post_id") or res.get("id")
            c.execute(
                "UPDATE posts SET status='buffer_scheduled', buffer_post_id=?, updated_at=CURRENT_TIMESTAMP WHERE post_key=?",
                (b_id, post_key),
            )
            scheduled_count += 1
    conn.commit()
    conn.close()
    print("\n[*] Updated live Buffer queue:")
    list_scheduled()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="Schedule the 6 fresh news_ posts to Buffer")
    ap.add_argument("--clear-existing", action="store_true", help="Clear existing scheduled posts before pushing")
    args = ap.parse_args()
    if args.push:
        push_news_posts(clear_existing=args.clear_existing)
    else:
        list_scheduled()
