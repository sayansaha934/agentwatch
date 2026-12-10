# Reply to the security lead (week 2)

**To:** Meera (security lead)
**Re:** Fwd: "The agent got blocked yesterday around 3 p.m. while writing to my project. I lost an hour. What happened?"

Hi Meera,

**Short answer:** AgentWatch blocked Rahul's agent from writing `checkout-api/.env.local` at 2:58 p.m. yesterday, under the `protect-env-files` rule. That rule has been in the policy since day one; nobody changed it last week. The agent then tried twice more through the shell and was blocked each time. The hour went on those retries and on Rahul not seeing the block message. You can decide whether `.env.local` should stay blocked: two options are at the end, and you can make either change yourself in the policy editor.

Here is how I found it, so you or anyone on your team can do the same next time without me.

## 1. Search by user and time

Console → **Events**, User `rahul`, From yesterday 14:30 to 15:30. Times are in your own time zone.

| Time | Laptop | Decision | Rule | Tool | Path | Event |
| --- | --- | --- | --- | --- | --- | --- |
| 15:04:51 | rahul-mbp | deny | protect-env-files | Bash | /Users/rahul/code/checkout-api/.env.local | evt_01a3f2c9d4e85b17a6c2 |
| 15:01:12 | rahul-mbp | deny | protect-env-files | Bash | /Users/rahul/code/checkout-api/.env.local | evt_01a3f2b61f09c4d82e57 |
| 14:58:37 | rahul-mbp | deny | protect-env-files | Write | /Users/rahul/code/checkout-api/.env.local | evt_01a3f2a8e7713b0c9f44 |
| 14:58:02 | rahul-mbp | allow | | Read | /Users/rahul/code/checkout-api/.env.example | evt_01a3f2a6b2c08d5e1a39 |

Those are the only three blocks for Rahul all day, all on the same file, under the same rule.

## 2. Open the first block

Clicking `evt_01a3f2a8e7713b0c9f44` opens `/events/evt_01a3f2a8e7713b0c9f44`:

- **Time:** 14:58:37 local (09:28:37 UTC)
- **Decision:** deny, enforced; mode enforce
- **Rule:** protect-env-files
- **Policy version:** 4
- **Message:** Environment files can hold secrets. Ask the user to share the values the agent needs.
- **Agent:** claude-code. **Tool:** Write. **Action:** write
- **Path:** /Users/rahul/code/checkout-api/.env.local
- **Working folder:** /Users/rahul/code/checkout-api

The two later events are Bash calls. Their **Command** field shows the agent trying other routes to the same file:

- 15:01: `cp .env.example .env.local`
- 15:04: `printf 'STRIPE_KEY=...' > .env.local`

AgentWatch reads the paths in a shell command, so both were blocked too.

The agent copied `.env.example` (allowed) and then tried to create `.env.local` from it: a normal first step for a Next.js service. Each block message told the agent to stop and give Rahul the event id. It stopped after the third attempt, but by then the message was buried in its output.

## 3. Check whether last week's policy change caused it

Console → **Policies**:

| Version | Saved | Author | Note |
| --- | --- | --- | --- |
| v4 | last Tuesday | meera | Block ~/.ssh reads; let build/ through |
| v3 | 2 weeks ago | priya | Switch to enforce |
| v2 | 2 weeks ago | priya | Pilot rules |
| v1 | 2 weeks ago | priya | Default policy |

v4, your change, touched only `~/.ssh` and `build/`. `protect-env-files` with the pattern `**/.env.*` is unchanged since v1. In monitor mode it only logged. Priya's switch to enforce in v3 is what made it block. So this was the rule doing what it says, not a regression from last week.

## 4. Rule out a stale laptop

Console → **Fleet**: rahul-mbp is **ok**, on the expected version, with **Policy v4** and a heartbeat a minute ago. The laptop had the current rules, and the event says the same (Policy version 4).

If the server had been unreachable, the laptop keeps its own log, and Rahul or Priya could run:

```bash
agentwatch log --since 24h --decision deny
agentwatch log --id evt_01a3f2a8e7713b0c9f44
```

## 5. Your decision: should `.env.local` stay blocked?

`.env.local` is where many frameworks expect local secrets: API keys and database passwords. That's why the rule covers it.

1. **Keep it blocked (my recommendation).** Developers create `.env.local` themselves, and the agent is told to ask for the values. Nothing to change. I'll ask Priya to tell developers: "If the agent says AgentWatch blocked something, it gives an event id. Send that id to security." That turns an hour into a two-minute lookup.
2. **Let agents create it, but never read it.** Add this rule above `protect-env-files` in the editor:

   ```yaml
   - id: allow-env-local-writes
     description: Agents may create local env files from the example, not read them
     actions: [write]
     paths: ["**/.env.local"]
     decision: allow
   ```

   Click **Check** to validate, then **Save** with a note. Laptops pick it up within a minute. The risk is that an agent can overwrite a developer's existing `.env.local` and lose their keys. It still can't read them.

Before saving option 2, you can test what it decides: paste the editor's YAML into `rules.yaml` and run:

```bash
agentwatch policy test rules.yaml --action write --path /Users/rahul/code/checkout-api/.env.local
agentwatch policy test rules.yaml --action read  --path /Users/rahul/code/checkout-api/.env.local
```

The first should say decision `allow`, rule `allow-env-local-writes`. The second should say `deny (blocked)`, rule `protect-env-files`.

Tell me which you prefer. If it's option 1, I'll send Priya the note for developers today.

Thanks,
Sayan

---

*Scenario walkthrough: the people, times and event ids are illustrative. Every step uses features on `main`: event search by user and time, event detail by id, policy versions with author and note, the fleet page, `agentwatch log`, and `agentwatch policy test`.*
