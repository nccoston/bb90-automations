# BB90 forum automations

One Python file, no installs. It talks to the Club90 forum through its API and runs on GitHub Actions, so nothing depends on anyone's computer being on.

## What runs

| Workflow | When | What it does |
|---|---|---|
| Weekly board report | Tuesdays 15:17 UTC, or the Run workflow button | Sign-ups by week, top threads, most-liked member posts, questions aimed at the hosts. The scheduled run posts into the Staff category. A manual run previews by default and posts nothing. |
| Show thread | Run workflow button only | Creates a thread in Club90 with an optional stream link, poll, tags and timed pin. Tick "Preview only" to see it without posting. |

Both are under the Actions tab of this repo. Results of a preview show on the run's summary page.

## The one secret

The workflows read the forum API key from a repo secret named `BB90_API_KEY`. Until it exists, every run fails with a clear message and touches nothing.

Create the key in the forum under Admin > API keys > Add API key:

- Description: `BB90 automations`
- User level: Single user, `BigBoutros`
- Scope: Granular, with only these ticked
  - topics: `write`, `read_lists`, `status`
  - search: `show`
  - users: `list`

The forum shows the key once. Paste it into this repo under Settings > Secrets and variables > Actions > New repository secret, with the name `BB90_API_KEY`. It never goes in a file or a chat.

Posts come from the account the key belongs to. To post from a different account, make the key for that account and change `BB90_API_USER` in both workflow files.

## Commands

The workflows call `bb90.py`, which can also be run by hand:

```
python bb90.py digest                                   # print the report, change nothing
python bb90.py digest --numbers --to-category 16        # post it in Staff
python bb90.py numbers                                  # sign-ups and active members only
python bb90.py show-thread --title "Live: The Diag" --youtube https://youtu.be/... \
    --when "tonight at 9 ET" --poll "Question|Option A|Option B" --tags football --pin-hours 6
python bb90.py close-thread --topic 1234
```

Every command that writes accepts `--dry-run`.

## Tests

`python3 test_bb90.py` runs every command against a local stand-in for the forum. It never contacts the real site.
