# vid-remixer

Python CLI that turns a source video into 3 vertical (9:16) engagement clips:
downloads the video, cuts 3 random segments, has Claude write hook captions +
additive commentary, renders each with an ElevenLabs-narrated outro card spoken
by an animated stick figure. Entry point: `python -m vidremix <url>`.

## Running parallel work without conflicts

Two agents/sessions editing the same files at once will clobber each other.
Use git worktrees to give each one an isolated copy of the repo.

### Option A — fan work out to subagents

Just ask in plain English, e.g. *"spawn two agents in separate worktrees, one
for X and one for Y."* The agent then launches each subagent with
`isolation: "worktree"` (a parameter on its Agent tool — not something typed).
Each subagent gets its own worktree + branch; unchanged ones auto-clean,
changed ones are merged back. Add *"in the background"* to run them concurrently.

Note: subagents are only spawned when explicitly asked for.

### Option B — run a second Claude Code session yourself

```sh
# from the repo root
git worktree add ../vid-remixer-featureY -b featureY
# then start a second Claude Code session inside ../vid-remixer-featureY
```

When done:

```sh
git checkout main && git merge featureY
git worktree remove ../vid-remixer-featureY
```

`git worktree list` shows active worktrees.

### Caveat

Worktrees prevent file *clobbering*, not logical conflicts. If two changes
touch the same functions, expect merge conflicts — run those sequentially.

## Notes

- Not connected to a GitHub remote; PRs aren't needed for local solo work.
- `.env` (API keys) is gitignored — never commit it. `.env.example` is tracked.
- Requires `ANTHROPIC_API_KEY`; `ELEVENLABS_API_KEY` is optional (silent figure
  without it). ElevenLabs free plans only allow *default* voices via the API.
