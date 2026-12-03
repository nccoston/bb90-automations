#!/usr/bin/env python3
"""BB90 forum automations over the Discourse API. Standard library only.

Commands
  digest        Board report: top threads, most-liked member posts and
                questions aimed at the hosts. --numbers adds sign-ups.
  numbers       Sign-ups by week and active members.
  best-of       Public weekly post crediting top member threads and posts.
  mailbag       Open this week's mailbag thread and close last week's.
  show-thread   Create a show thread in Club90 (optional poll, optional pin).
  close-thread  Unpin and close a thread.

Settings come from the environment, never from this file:
  BB90_API_KEY   the API key (required)
  BB90_API_USER  the username the key acts as (required)
  BB90_URL       forum address (default https://bluebyninety.discourse.group)

Key scopes used: topics write, read_lists, status; search show; users list.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_URL = "https://bluebyninety.discourse.group"
CLUB90_CATEGORY = 15
DEFAULT_HOSTS = "BigBoutros,trevormccue"
PERIODS = {"daily": 1, "weekly": 7, "monthly": 30}
MAILBAG_PREFIX = "Michigan Weekly mailbag"
MAILBAG_BODY = "Questions for this week's Michigan Weekly go in this thread."
ZWSP = "​"


class ForumError(Exception):
    pass


class Forum:
    def __init__(self, base, key, user):
        self.base = base.rstrip("/")
        self.user = user
        self.headers = {
            "Api-Key": key,
            "Api-Username": user,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "bb90-automations/1.0",
        }

    def call(self, method, path, params=None, data=None):
        url = self.base + path
        if params:
            url += "?" + urlencode(params)
        body = json.dumps(data).encode() if data is not None else None
        for attempt in range(3):
            req = Request(url, data=body, method=method, headers=self.headers)
            try:
                with urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw.strip() else {}
            except HTTPError as err:
                if err.code == 429 and attempt < 2:
                    wait = err.headers.get("Retry-After", "10")
                    time.sleep(min(int(wait) if wait.isdigit() else 10, 60))
                    continue
                detail = err.read().decode(errors="replace")[:300]
                if err.code == 403:
                    raise ForumError(
                        f"403 on {method} {path}: the key is missing the scope "
                        f"for this call, or its user cannot see it. {detail}"
                    )
                raise ForumError(f"{err.code} on {method} {path}: {detail}")
            except URLError as err:
                raise ForumError(f"Could not reach {self.base}: {err.reason}")
        raise ForumError(f"Gave up on {method} {path} after repeated rate limits")

    def get(self, path, params=None):
        return self.call("GET", path, params=params)


# ---------- helpers ----------

def now_utc():
    return datetime.now(timezone.utc)


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def clean(text, limit=220):
    """One line, no live @mentions (a posted report must not ping members)."""
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"@(?=\w)", "@" + ZWSP, text)
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def md_title(text):
    return re.sub(r"([\[\]|])", r"\\\1", text or "")


def day_label(d):
    return f"{d.strftime('%b')} {d.day}"


# ---------- digest ----------

def search(forum, query):
    res = forum.get("/search.json", {"q": query})
    titles = {t["id"]: t.get("title", "") for t in res.get("topics") or []}
    return res.get("posts") or [], titles


def build_digest(forum, period, hosts, limit):
    days = PERIODS[period]
    end = now_utc()
    since = (end - timedelta(days=days)).date()
    host_set = {h.lower() for h in hosts}
    base = forum.base

    top = forum.get("/top.json", {"period": period})
    threads = (top.get("topic_list") or {}).get("topics") or []

    liked, liked_titles = search(forum, f"after:{since} order:likes")
    member_posts = [p for p in liked if p["username"].lower() not in host_set]

    questions, q_titles, seen = [], {}, set()
    for host in hosts:
        # Plain name, not "@name": in forum search "@name" means posts BY that user.
        # The plain name matches both @mentions of the host and quote-replies to them.
        posts, titles = search(forum, f"{host} after:{since} order:latest")
        q_titles.update(titles)
        for p in posts:
            if p["id"] in seen or p["username"].lower() in host_set:
                continue
            if "?" not in (p.get("blurb") or ""):
                continue
            seen.add(p["id"])
            questions.append(p)
    questions.sort(key=lambda p: p.get("created_at", ""), reverse=True)

    out = []
    out.append("### Top threads")
    if not threads:
        out.append("Nothing in this period.")
    for i, t in enumerate(threads[:limit], 1):
        out.append(
            f"{i}. [{md_title(t['title'])}]({base}/t/{t['id']}): "
            f"{t.get('posts_count', 0):,} posts, {t.get('like_count', 0):,} likes, "
            f"{t.get('views', 0):,} views"
        )

    def post_line(p, titles, show_likes):
        title = md_title(titles.get(p["topic_id"], "thread"))
        link = f"{base}/t/{p['topic_id']}/{p['post_number']}"
        likes = f" ({p.get('like_count', 0)} likes)" if show_likes else ""
        return f"- **{p['username']}**{likes} in [{title}]({link}): {clean(p.get('blurb'))}"

    out.append("")
    out.append("### Most-liked member posts")
    if not member_posts:
        out.append("Nothing in this period.")
    out.extend(post_line(p, liked_titles, True) for p in member_posts[:limit])

    bag = mailbag_replies(forum, host_set)
    if bag:
        topic_id, bag_title, replies = bag
        out.append("")
        out.append(f"### Mailbag: [{md_title(bag_title)}]({base}/t/{topic_id})")
        if not replies:
            out.append("No questions yet.")
        for p in replies[:limit * 2]:
            link = f"{base}/t/{topic_id}/{p['post_number']}"
            out.append(f"- **{p['username']}**: {clean(p.get('blurb'))} [link]({link})")

    out.append("")
    out.append("### Questions for the hosts")
    if not questions:
        out.append("None found.")
    out.extend(post_line(p, q_titles, False) for p in questions[:limit])

    title = f"Board report: {day_label(since)} to {day_label(end.date())}, {end.year}"
    return title, "\n".join(out)


# ---------- mailbag ----------

def find_mailbags(forum, open_only):
    """Mailbag threads started by the key's own user, newest first."""
    query = f"{MAILBAG_PREFIX} in:title in:first @{forum.user} order:latest"
    if open_only:
        query += " status:open"
    posts, titles = search(forum, query)
    found = []
    for p in posts:
        title = titles.get(p["topic_id"], "")
        if p.get("post_number") == 1 and title.startswith(MAILBAG_PREFIX) and p["topic_id"] not in [f[0] for f in found]:
            found.append((p["topic_id"], title))
    return found


def mailbag_replies(forum, host_set):
    """Member replies in the newest mailbag thread, oldest first. None if there is no thread."""
    found = find_mailbags(forum, open_only=False)
    if not found:
        return None
    topic_id, title = found[0]
    posts, _ = search(forum, f"topic:{topic_id} order:latest")
    replies = [p for p in posts if p.get("post_number", 1) > 1 and p["username"].lower() not in host_set]
    replies.sort(key=lambda p: p["post_number"])
    return topic_id, title, replies


# ---------- best of the board ----------

def posts_mentioning(forum, terms, since):
    """Ids of every post in the period whose text mentions any of the terms."""
    ids = set()
    for term in terms:
        for page in range(1, 11):
            res = forum.get("/search.json", {"q": f"{term} after:{since}", "page": page})
            posts = res.get("posts") or []
            ids.update(p["id"] for p in posts)
            more = (res.get("grouped_search_result") or {}).get("more_full_page_results")
            if not posts or not more:
                break
    return ids


def build_best_of(forum, period, hosts, limit, mention, excerpts=False, exclude=()):
    days = PERIODS[period]
    end = now_utc()
    since = (end - timedelta(days=days)).date()
    host_set = {h.lower() for h in hosts}
    base = forum.base

    terms = [t.lower() for t in exclude]
    blocked_ids = posts_mentioning(forum, terms, since) if terms else set()

    def blocked(text):
        return any(t in (text or "").lower() for t in terms)

    def name(username):
        return f"@{username}" if mention else f"**{username}**"

    top = forum.get("/top.json", {"period": period})
    usernames = {u["id"]: u["username"] for u in top.get("users") or []}

    def starter(topic):
        for poster in topic.get("posters") or []:
            if "original poster" in (poster.get("description") or "").lower():
                return usernames.get(poster.get("user_id"))
        return None

    threads = []
    for t in (top.get("topic_list") or {}).get("topics") or []:
        who = starter(t)
        if who and who.lower() not in host_set and not blocked(t.get("title")):
            threads.append((t, who))

    liked, titles = search(forum, f"after:{since} order:likes")
    posts = [
        p for p in liked
        if p["username"].lower() not in host_set and p.get("like_count", 0) > 0
        and p["id"] not in blocked_ids
        and not blocked(p.get("blurb")) and not blocked(titles.get(p["topic_id"]))
    ]

    if not threads and not posts:
        return None, None

    out = []
    if threads:
        out.append("### Top member threads")
        for t, who in threads[:limit]:
            out.append(
                f"- [{md_title(t['title'])}]({base}/t/{t['id']}) by {name(who)}: "
                f"{t.get('posts_count', 0):,} posts, {t.get('like_count', 0):,} likes"
            )
    if posts:
        if out:
            out.append("")
        out.append("### Most-liked posts")
        for p in posts[:limit]:
            title = md_title(titles.get(p["topic_id"], "thread"))
            link = f"{base}/t/{p['topic_id']}/{p['post_number']}"
            line = f"- {name(p['username'])} in [{title}]({link}): {p['like_count']} likes"
            if excerpts:
                line += f". {clean(p.get('blurb'), 160)}"
            out.append(line)

    title = f"Best of the board: week ending {day_label(end.date())}, {end.year}"
    return title, "\n".join(out)


# ---------- numbers ----------

def fetch_members(forum):
    """Every real account, paged 100 at a time. Skips system and staged users."""
    members, page = [], 1
    while page <= 200:
        batch = forum.get("/admin/users/list/active.json", {"page": page})
        if not isinstance(batch, list) or not batch:
            break
        members.extend(u for u in batch if u["id"] >= 1 and not u.get("staged"))
        page += 1
    return members


def week_start(d):
    return d - timedelta(days=d.weekday())


def build_numbers(forum, weeks):
    members = fetch_members(forum)
    now = now_utc()
    this_week = week_start(now.date())
    counts = {}
    for u in members:
        wk = week_start(parse_time(u["created_at"]).date())
        counts[wk] = counts.get(wk, 0) + 1

    def seen_within(days):
        cutoff = now - timedelta(days=days)
        return sum(1 for u in members if u.get("last_seen_at") and parse_time(u["last_seen_at"]) >= cutoff)

    out = ["### Sign-ups", "| Week of (Mon, UTC) | New accounts |", "|---|---|"]
    for i in range(weeks - 1, -1, -1):
        wk = this_week - timedelta(weeks=i)
        note = " (so far)" if i == 0 else ""
        out.append(f"| {day_label(wk)}{note} | {counts.get(wk, 0)} |")
    out.append("")
    out.append(
        f"Accounts: {len(members):,}. Seen in the last 7 days: {seen_within(7):,}. "
        f"Last 30 days: {seen_within(30):,}."
    )
    return "\n".join(out)


# ---------- writing ----------

def create_topic(forum, title, raw, category=None, tags=None, pm_to=None, dry_run=False):
    payload = {"title": title, "raw": raw}
    if pm_to:
        payload["archetype"] = "private_message"
        payload["target_recipients"] = pm_to
    else:
        payload["category"] = category
    if tags:
        payload["tags"] = tags
    if dry_run:
        where = f"as a message to {pm_to}" if pm_to else f"in category {category}"
        extra = f", tagged {', '.join(tags)}" if tags else ""
        print(f"DRY RUN, nothing posted. Would post {where}{extra}:\n")
        print(f"## {title}\n\n{raw}")
        return None
    res = forum.call("POST", "/posts.json", data=payload)
    return res.get("topic_id")


def set_status(forum, topic_id, status, enabled, until=None):
    data = {"status": status, "enabled": "true" if enabled else "false"}
    if until:
        data["until"] = until
    forum.call("PUT", f"/t/{topic_id}/status.json", data=data)


def show_thread_body(youtube, when, poll, body_file):
    if body_file:
        with open(body_file, encoding="utf-8") as fh:
            parts = [fh.read().strip()]
    else:
        parts = [f"Live {when}." if when else "Live show thread."]
    if youtube:
        parts.append(youtube)  # a bare link on its own line embeds the player
    if poll:
        bits = [b.strip() for b in poll.split("|") if b.strip()]
        if len(bits) < 3:
            raise ForumError('A poll needs a question and at least two options: "Question|A|B"')
        lines = ["[poll type=regular results=always chartType=bar]", f"# {bits[0]}"]
        lines += [f"* {opt}" for opt in bits[1:]]
        lines.append("[/poll]")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


# ---------- commands ----------

def cmd_digest(forum, args):
    hosts = [h.strip() for h in args.hosts.split(",") if h.strip()]
    title, body = build_digest(forum, args.period, hosts, args.limit)
    if args.numbers:
        body = build_numbers(forum, args.weeks) + "\n\n" + body
    deliver(forum, args, title, body)


def cmd_numbers(forum, args):
    end = now_utc().date()
    deliver(forum, args, f"Board numbers: week of {day_label(week_start(end))}, {end.year}",
            build_numbers(forum, args.weeks))


def deliver(forum, args, title, body):
    if args.to_category or args.pm:
        topic_id = create_topic(forum, title, body, category=args.to_category,
                                pm_to=args.pm, dry_run=args.dry_run)
        if topic_id:
            print(f"Posted: {forum.base}/t/{topic_id}")
    else:
        print(f"## {title}\n\n{body}")


def cmd_best_of(forum, args):
    hosts = [h.strip() for h in args.hosts.split(",") if h.strip()]
    exclude = [t.strip() for t in (args.exclude or "").split(",") if t.strip()]
    if args.exclude_file and os.path.exists(args.exclude_file):
        with open(args.exclude_file, encoding="utf-8") as fh:
            for line in fh:
                word = line.strip()
                if word and not word.startswith("#") and word.lower() not in [e.lower() for e in exclude]:
                    exclude.append(word)
    title, body = build_best_of(forum, args.period, hosts, args.limit, args.mention, args.excerpts, exclude)
    if not title:
        print("No member threads or liked member posts in this period. Nothing to post.")
        return
    topic_id = create_topic(forum, title, body, category=args.category, dry_run=not args.post)
    if topic_id:
        print(f"Posted: {forum.base}/t/{topic_id}")


def cmd_mailbag(forum, args):
    body = MAILBAG_BODY
    if args.body_file and os.path.exists(args.body_file):
        with open(args.body_file, encoding="utf-8") as fh:
            body = fh.read().strip() or MAILBAG_BODY
    monday = week_start(now_utc().date())
    title = f"{MAILBAG_PREFIX}: week of {day_label(monday)}, {monday.year}"
    previous = find_mailbags(forum, open_only=True)
    if any(t == title for _, t in previous):
        print(f"This week's mailbag is already open: {title}. Nothing to do.")
        return
    for topic_id, old_title in previous:
        if args.post:
            set_status(forum, topic_id, "closed", True)
            print(f"Closed last mailbag: {old_title}")
        else:
            print(f"Would close: {old_title} ({forum.base}/t/{topic_id})")
    topic_id = create_topic(forum, title, body, category=args.category, dry_run=not args.post)
    if topic_id:
        print(f"Posted: {forum.base}/t/{topic_id}")


def cmd_show_thread(forum, args):
    body = show_thread_body(args.youtube, args.when, args.poll, args.body_file)
    tags = [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None
    topic_id = create_topic(forum, args.title, body, category=args.category,
                            tags=tags, dry_run=args.dry_run)
    if not topic_id:
        return
    print(f"Posted: {forum.base}/t/{topic_id}")
    if args.pin_hours:
        until = (now_utc() + timedelta(hours=args.pin_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        set_status(forum, topic_id, "pinned", True, until=until)
        print(f"Pinned until {until}")


def cmd_close_thread(forum, args):
    if args.dry_run:
        print(f"DRY RUN, nothing changed. Would unpin and close topic {args.topic}.")
        return
    set_status(forum, args.topic, "pinned", False)
    set_status(forum, args.topic, "closed", True)
    print(f"Unpinned and closed: {forum.base}/t/{args.topic}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="BB90 forum automations")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_delivery(p):
        p.add_argument("--to-category", type=int, help="post the result as a topic in this category id")
        p.add_argument("--pm", help="or send it as a message to these usernames, comma separated")
        p.add_argument("--dry-run", action="store_true", help="show what would be posted, post nothing")
        p.add_argument("--weeks", type=int, default=8, help="weeks of sign-ups to show")

    p = sub.add_parser("digest", help="board report")
    p.add_argument("--period", choices=PERIODS, default="weekly")
    p.add_argument("--hosts", default=DEFAULT_HOSTS, help="usernames left out of member posts")
    p.add_argument("--limit", type=int, default=8, help="rows per section")
    p.add_argument("--numbers", action="store_true", help="add the sign-ups table")
    add_delivery(p)
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("numbers", help="sign-ups by week and active members")
    add_delivery(p)
    p.set_defaults(func=cmd_numbers)

    p = sub.add_parser("best-of", help="public weekly post crediting member threads and posts")
    p.add_argument("--period", choices=PERIODS, default="weekly")
    p.add_argument("--hosts", default=DEFAULT_HOSTS, help="usernames left out")
    p.add_argument("--limit", type=int, default=5, help="rows per section")
    p.add_argument("--mention", action="store_true", help="@mention the credited members (this notifies them)")
    p.add_argument("--excerpts", action="store_true", help="quote the start of each liked post")
    p.add_argument("--exclude", help="comma separated words; threads titled with them and posts mentioning them are left out")
    p.add_argument("--exclude-file", default="posts/best-of-exclude.txt", help="standing list of such words, one per line")
    p.add_argument("--category", type=int, default=CLUB90_CATEGORY)
    p.add_argument("--post", action="store_true", help="really post; without this it only previews")
    p.set_defaults(func=cmd_best_of)

    p = sub.add_parser("mailbag", help="open this week's mailbag thread, close last week's")
    p.add_argument("--body-file", default="posts/mailbag.md", help="text file used as the post body")
    p.add_argument("--category", type=int, default=CLUB90_CATEGORY)
    p.add_argument("--post", action="store_true", help="really post; without this it only previews")
    p.set_defaults(func=cmd_mailbag)

    p = sub.add_parser("show-thread", help="create a show thread")
    p.add_argument("--title", required=True)
    p.add_argument("--youtube", help="stream link")
    p.add_argument("--when", help='shown in the post, e.g. "tonight at 9 ET"')
    p.add_argument("--poll", help='"Question|Option A|Option B"')
    p.add_argument("--body-file", help="use this text file as the post body instead")
    p.add_argument("--tags", help="comma separated, e.g. football")
    p.add_argument("--category", type=int, default=CLUB90_CATEGORY)
    p.add_argument("--pin-hours", type=float, help="pin it, and unpin automatically after this many hours")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_show_thread)

    p = sub.add_parser("close-thread", help="unpin and close a thread")
    p.add_argument("--topic", type=int, required=True, help="topic id (the number in its link)")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_close_thread)

    args = parser.parse_args(argv)
    key, user = os.environ.get("BB90_API_KEY"), os.environ.get("BB90_API_USER")
    if not key or not user:
        print("Set BB90_API_KEY and BB90_API_USER in the environment first.", file=sys.stderr)
        return 2
    forum = Forum(os.environ.get("BB90_URL", DEFAULT_URL), key, user)
    try:
        args.func(forum, args)
    except ForumError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
