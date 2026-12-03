#!/usr/bin/env python3
"""Runs every command against a local stand-in for the forum.

The stand-in returns data in the shapes the real forum returned on Dec 2 2026
(top list, search, admin user list paged 100 at a time). Nothing here touches
the real site.  Run:  python3 test_bb90.py
"""

import contextlib
import io
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import bb90

NOW = datetime.now(timezone.utc)
calls = []


def iso(days_ago):
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


USERS = [{"id": -1, "username": "system", "created_at": iso(100), "last_seen_at": iso(0), "staged": False},
         {"id": 900, "username": "staged_guy", "created_at": iso(1), "last_seen_at": None, "staged": True}]
USERS += [{"id": i, "username": f"user{i}", "created_at": iso(i % 40),
           "last_seen_at": iso(i % 50) if i % 10 else None, "staged": False} for i in range(1, 231)]

OP, FREQ = "Original Poster", "Frequent Poster"
TOP = {"users": [{"id": 2, "username": "BigBoutros"}, {"id": 1, "username": "trevormccue"}, {"id": 40, "username": "Brandon_Justice"}],
       "topic_list": {"topics": [
    {"id": 770, "title": "Info flying in fast", "posts_count": 347, "like_count": 1043, "views": 940,
     "posters": [{"description": OP, "user_id": 2}, {"description": FREQ, "user_id": 40}]},
    {"id": 800, "title": "The [very] latest | Sunday", "posts_count": 215, "like_count": 516, "views": 898,
     "posters": [{"description": "Original Poster, Most Recent Poster", "user_id": 1}]},
    {"id": 790, "title": "Hello Friends", "posts_count": 16, "like_count": 68, "views": 172,
     "posters": [{"description": FREQ, "user_id": 2}, {"description": OP, "user_id": 40}]},
    {"id": 810, "title": "Banned by Balas", "posts_count": 52, "like_count": 90, "views": 487,
     "posters": [{"description": OP, "user_id": 40}]},
]}}
EMPTY_TOP = {"users": [], "topic_list": {"topics": []}}
state = {"top": TOP, "likes": True, "mailbags": []}
BAG_POSTS = {"posts": [
    {"id": 33, "username": "late_asker", "topic_id": 500, "post_number": 4, "blurb": "Second question", "created_at": iso(0)},
    {"id": 32, "username": "trevormccue", "topic_id": 500, "post_number": 3, "blurb": "host reply", "created_at": iso(0)},
    {"id": 31, "username": "early_asker", "topic_id": 500, "post_number": 2, "blurb": "First question for @someone", "created_at": iso(1)},
    {"id": 30, "username": "BigBoutros", "topic_id": 500, "post_number": 1, "blurb": "opening post", "created_at": iso(1)},
], "topics": [{"id": 500, "title": "Michigan Weekly mailbag: week of Nov 30, 2026"}]}


def mailbag_search(query):
    bags = [b for b in state["mailbags"] if b["open"] or "status:open" not in query]
    posts = [{"id": b["id"] * 10, "username": "BigBoutros", "topic_id": b["id"], "post_number": b.get("post_number", 1),
              "blurb": "x", "created_at": iso(0)} for b in bags]
    return {"posts": posts, "topics": [{"id": b["id"], "title": b["title"]} for b in bags]}

LIKES = {"posts": [
    {"id": 1, "username": "BigBoutros", "like_count": 43, "topic_id": 770, "post_number": 1, "blurb": "host post", "created_at": iso(2)},
    {"id": 2, "username": "Brandon_Justice", "like_count": 25, "topic_id": 790, "post_number": 3,
     "blurb": "Shoutout @trevormccue for\n making me official", "created_at": iso(1)},
    {"id": 3, "username": "mgobluedude", "like_count": 16, "topic_id": 905, "post_number": 9,
     "blurb": "Supposedly he said there is a 1 percent chance", "created_at": iso(1)},
    {"id": 4, "username": "Tanner_Wooten", "like_count": 14, "topic_id": 810, "post_number": 2, "blurb": "Nothing to see", "created_at": iso(1)},
    {"id": 5, "username": "MaizeGV", "like_count": 12, "topic_id": 790, "post_number": 5, "blurb": "balas again lol", "created_at": iso(1)},
    {"id": 6, "username": "CleanPoster", "like_count": 9, "topic_id": 790, "post_number": 6, "blurb": "Great week", "created_at": iso(1)},
], "topics": [{"id": 770, "title": "Info flying in fast"}, {"id": 790, "title": "Hello Friends"},
              {"id": 905, "title": "Team meeting at 2pm"}, {"id": 810, "title": "Banned by Balas"}]}

MENTIONS = {"posts": [
    {"id": 10, "username": "mgobluedude", "topic_id": 904, "post_number": 14, "blurb": "@BigBoutros is Chesney real?", "created_at": iso(1)},
    {"id": 11, "username": "someone", "topic_id": 904, "post_number": 15, "blurb": "@BigBoutros great show", "created_at": iso(1)},
    {"id": 12, "username": "trevormccue", "topic_id": 904, "post_number": 16, "blurb": "@BigBoutros you in?", "created_at": iso(1)},
], "topics": [{"id": 904, "title": "Wednesday Whitt"}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, payload):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_any(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        calls.append({"method": self.command, "path": url.path, "q": q, "body": body,
                      "key": self.headers.get("Api-Key"), "user": self.headers.get("Api-Username")})
        if self.headers.get("Api-Key") != "testkey":
            return self.reply(403, {"errors": ["invalid key"]})
        if url.path == "/top.json":
            return self.reply(200, state["top"])
        if url.path == "/search.json":
            query = q["q"][0]
            if "in:title" in query:
                return self.reply(200, mailbag_search(query))
            if query.startswith("topic:"):
                return self.reply(200, BAG_POSTS)
            if "order:likes" in query:
                return self.reply(200, LIKES if state["likes"] else {})
            if query.startswith("balas after:"):
                page = q.get("page", ["1"])[0]
                hit = {"1": 99, "2": 3}.get(page)
                return self.reply(200, {"posts": [{"id": hit}] if hit else [],
                                        "grouped_search_result": {"more_full_page_results": page == "1"}})
            return self.reply(200, MENTIONS if query.startswith("BigBoutros ") else {})
        if url.path == "/admin/users/list/active.json":
            page = int(q.get("page", ["1"])[0])
            return self.reply(200, USERS[(page - 1) * 100: page * 100])
        if url.path == "/posts.json" and self.command == "POST":
            return self.reply(200, {"id": 5555, "topic_id": 1234})
        if url.path.startswith("/t/") and url.path.endswith("/status.json") and self.command == "PUT":
            return self.reply(200, {"success": "OK"})
        return self.reply(404, {"errors": ["not found"]})

    do_GET = do_POST = do_PUT = handle_any


def run(argv, key="testkey"):
    os.environ.update(BB90_API_KEY=key, BB90_API_USER="BigBoutros", BB90_URL=BASE)
    calls.clear()
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = bb90.main(argv)
    return code, out.getvalue(), err.getvalue()


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        raise SystemExit(1)


if __name__ == "__main__":
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    server = HTTPServer(("127.0.0.1", 0), Handler)
    BASE = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    code, out, err = run(["digest"])
    check("digest runs and only reads", code == 0 and all(c["method"] == "GET" for c in calls))
    check("digest sends key and username", all(c["key"] == "testkey" and c["user"] == "BigBoutros" for c in calls))
    check("top threads listed with counts", "Info flying in fast" in out and "347 posts, 1,043 likes, 940 views" in out)
    check("brackets and pipes in titles escaped", r"The \[very\] latest \| Sunday" in out)
    check("host posts left out of member posts", "host post" not in out and "Brandon_Justice" in out)
    check("mentions in quotes cannot ping anyone", "@trevormccue" not in out and "@​trevormccue" in out)
    check("blurbs collapsed to one line", "for making me official" in out)
    check("only member questions kept", "is Chesney real?" in out and "great show" not in out and "you in?" not in out)
    check("post links point at the post", f"{BASE}/t/904/14" in out)
    since = (NOW - timedelta(days=7)).date().isoformat()
    check("search limited to the period", any(f"after:{since}" in c["q"]["q"][0] for c in calls if c["path"] == "/search.json"))
    check("host search uses the plain name, not @name", not any(c["q"]["q"][0].startswith("@") for c in calls if c["path"] == "/search.json")
          and any(c["q"]["q"][0].startswith("BigBoutros ") for c in calls if c["path"] == "/search.json"))

    check("no mailbag section when there is no mailbag thread", "### Mailbag" not in out)

    state["mailbags"] = [{"id": 500, "title": "Michigan Weekly mailbag: week of Nov 30, 2026", "open": True}]
    code, out, err = run(["digest"])
    bag = out[out.index("### Mailbag"):out.index("### Questions for the hosts")]
    check("mailbag section links the thread", f"]({BASE}/t/500)" in bag)
    check("mailbag lists member replies oldest first", bag.index("early_asker") < bag.index("late_asker"))
    check("mailbag leaves out the opening post and host replies", "opening post" not in bag and "host reply" not in bag)
    check("mailbag quotes cannot ping anyone", "@someone" not in bag)
    state["mailbags"] = []

    code, out, err = run(["best-of"])
    check("best-of previews by default and posts nothing", code == 0 and "DRY RUN" in out and all(c["method"] == "GET" for c in calls))
    check("best-of credits the member who started the thread", "[Hello Friends](" in out and "by **Brandon_Justice**: 16 posts, 68 likes" in out)
    check("best-of leaves out threads the hosts started", "Info flying in fast](" not in out.split("### Most-liked posts")[0] and "latest" not in out.split("### Most-liked posts")[0])
    check("best-of lists liked member posts only", "**Brandon_Justice** in [Hello Friends](" in out and "25 likes" in out and "host post" not in out)
    check("best-of pings nobody by default", "@Brandon_Justice" not in out and "@trevormccue" not in out)
    check("best-of quotes no post text by default", "Shoutout" not in out and "(%s/t/790/3): 25 likes\n" % BASE in out + "\n")
    code, out, err = run(["best-of", "--excerpts"])
    check("best-of --excerpts adds the quote, with mentions defused", "25 likes. Shoutout @\u200btrevormccue" in out)

    code, out, err = run(["best-of", "--limit", "9"])
    check("the standing list in posts/best-of-exclude.txt applies with no flag", "Banned by Balas" not in out and "mgobluedude" not in out
          and "Tanner_Wooten" not in out and "MaizeGV" not in out and "CleanPoster" in out)
    code, out, err = run(["best-of", "--limit", "9", "--exclude-file", ""])
    check("without --exclude everything is listed", all(x in out for x in ["Banned by Balas](", "mgobluedude", "Tanner_Wooten", "MaizeGV", "CleanPoster"]))
    code, out, err = run(["best-of", "--limit", "9", "--exclude", "Balas", "--exclude-file", ""])
    check("--exclude drops threads titled with the word", "Banned by Balas" not in out)
    check("--exclude drops posts whose full text mentions it, even past page one of the search", "mgobluedude" not in out
          and [c["q"]["page"][0] for c in calls if c["q"].get("q", [""])[0].startswith("balas after:")] == ["1", "2"])
    check("--exclude drops posts inside a thread titled with the word", "Tanner_Wooten" not in out)
    check("--exclude drops posts whose excerpt has the word", "MaizeGV" not in out)
    check("--exclude keeps everything else", "Brandon_Justice" in out and "CleanPoster" in out and "Hello Friends](" in out)

    code, out, err = run(["best-of", "--mention"])
    check("best-of --mention uses real mentions for credited members only", "by @Brandon_Justice" in out and "@trevormccue" not in out)

    code, out, err = run(["best-of", "--post"])
    post = [c for c in calls if c["method"] == "POST"]
    check("best-of --post creates one Club90 topic", code == 0 and len(post) == 1 and post[0]["body"]["category"] == 15
          and post[0]["body"]["title"].startswith("Best of the board: week ending "))

    state.update(top=EMPTY_TOP, likes=False)
    code, out, err = run(["best-of", "--post"])
    check("best-of posts nothing on an empty week", code == 0 and "Nothing to post" in out and all(c["method"] == "GET" for c in calls))
    state.update(top=TOP, likes=True)

    monday = NOW.date() - timedelta(days=NOW.date().weekday())
    this_title = f"Michigan Weekly mailbag: week of {monday.strftime('%b')} {monday.day}, {monday.year}"
    state["mailbags"] = [{"id": 500, "title": "Michigan Weekly mailbag: week of Nov 23, 2026", "open": True},
                         {"id": 400, "title": "Michigan Weekly mailbag: week of Nov 16, 2026", "open": False},
                         {"id": 300, "title": "My mailbag idea", "open": True},
                         {"id": 200, "title": "Michigan Weekly mailbag: someone quoting it", "open": True, "post_number": 7}]
    code, out, err = run(["mailbag"])
    check("mailbag previews by default and changes nothing", code == 0 and all(c["method"] == "GET" for c in calls)
          and "Would close: Michigan Weekly mailbag: week of Nov 23, 2026" in out and "DRY RUN" in out)
    check("mailbag only looks at the key user's own threads", any("@BigBoutros" in c["q"]["q"][0] for c in calls))

    code, out, err = run(["mailbag", "--post"])
    writes = [(c["method"], c["path"]) for c in calls if c["method"] != "GET"]
    check("mailbag closes only last week's open thread, then opens a new one", writes == [("PUT", "/t/500/status.json"), ("POST", "/posts.json")])
    post = [c for c in calls if c["method"] == "POST"][0]["body"]
    check("mailbag title carries this week's Monday", post["title"] == this_title and post["category"] == 15)
    check("mailbag body comes from posts/mailbag.md", post["raw"] == open("posts/mailbag.md").read().strip())

    state["mailbags"] = [{"id": 600, "title": this_title, "open": True}]
    code, out, err = run(["mailbag", "--post"])
    check("mailbag does nothing if this week's is already open", code == 0 and "already open" in out and all(c["method"] == "GET" for c in calls))
    state["mailbags"] = []

    code, out, err = run(["numbers", "--weeks", "4"])
    pages = [c["q"]["page"][0] for c in calls]
    check("numbers pages until empty", code == 0 and pages == ["1", "2", "3", "4"])
    check("system and staged accounts not counted", "Accounts: 230." in out)
    expect7 = sum(1 for u in USERS if u["id"] >= 1 and not u["staged"] and u["last_seen_at"] and u["id"] % 50 < 7)
    check("seen-in-7-days count is right", f"last 7 days: {expect7}." in out)
    week = (NOW.date() - timedelta(days=NOW.date().weekday()))
    this_week = sum(1 for u in USERS if u["id"] >= 1 and not u["staged"]
                    and (NOW - timedelta(days=u["id"] % 40)).date() >= week)
    check("this week's sign-ups counted", f"(so far) | {this_week} |" in out)
    check("table has four weeks", out.count("\n| ") == 5)

    code, out, err = run(["digest", "--numbers", "--to-category", "16"])
    post = [c for c in calls if c["method"] == "POST"]
    check("report posts once, to the Staff category", code == 0 and len(post) == 1 and post[0]["body"]["category"] == 16)
    check("posted report has both parts", "### Sign-ups" in post[0]["body"]["raw"] and "### Top threads" in post[0]["body"]["raw"])
    check("posted report title set", post[0]["body"]["title"].startswith("Board report: "))

    code, out, err = run(["digest", "--to-category", "16", "--dry-run"])
    check("dry run posts nothing", code == 0 and not [c for c in calls if c["method"] != "GET"] and "DRY RUN" in out)

    code, out, err = run(["show-thread", "--title", "Live: The Diag, Wednesday", "--youtube", "https://youtu.be/x",
                          "--when", "tonight at 9 ET", "--poll", "Who is the hire?|Chesney|Lanning|Other",
                          "--tags", "football", "--pin-hours", "6"])
    post = [c for c in calls if c["method"] == "POST"][0]["body"]
    put = [c for c in calls if c["method"] == "PUT"]
    check("show thread goes to Club90 with tag", code == 0 and post["category"] == 15 and post["tags"] == ["football"])
    check("stream link sits on its own line", "\n\nhttps://youtu.be/x\n\n" in post["raw"])
    check("poll markup built", "[poll type=regular results=always chartType=bar]\n# Who is the hire?\n* Chesney\n* Lanning\n* Other\n[/poll]" in post["raw"])
    check("thread pinned with an end time", len(put) == 1 and put[0]["path"] == "/t/1234/status.json"
          and put[0]["body"]["status"] == "pinned" and put[0]["body"]["enabled"] == "true" and put[0]["body"]["until"].endswith("Z"))

    code, out, err = run(["show-thread", "--title", "x", "--poll", "Only a question|One"])
    check("bad poll refused before posting", code == 1 and not calls)

    code, out, err = run(["close-thread", "--topic", "1234"])
    check("close unpins then closes", code == 0 and [(c["body"]["status"], c["body"]["enabled"]) for c in calls] == [("pinned", "false"), ("closed", "true")])

    code, out, err = run(["digest"], key="wrong")
    check("a refused key gives a clear error", code == 1 and "missing the scope" in err)

    os.environ.pop("BB90_API_KEY")
    with contextlib.redirect_stderr(io.StringIO()):
        check("missing key stops before any call", bb90.main(["digest"]) == 2)
    print("all checks passed")
