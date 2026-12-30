# Grok sign-in and plan

Read when `run_grok.py` prints `run-failure: grok-missing`, `sign-in`, or
`no-x-search`. X search is available only to the Grok CLI 1.x, signed in
through grok.com, on a paid plan.

| `run-failure:` | Do |
|---|---|
| `grok-missing` | Tell the user that the Grok CLI is not installed at the place in `run-reason:`, and ask them to install it. Do not install it on your own. |
| `sign-in` | Sign in as described below. |
| `no-x-search` | Ask the user to check that the Grok app shows a paid plan for the account the CLI uses. When it does, check that `~/.grok/bin/grok --version` prints 1.x, then sign in again as described below. |

## Sign in

1. Ask the user before starting: signing in needs them at a browser.
2. Start `~/.grok/bin/grok login --device-auth` in the background and give the
   user the link and the code it prints.
3. Tell the user to press the final allow button in the browser; the sign-in is
   not complete before that.
4. When the command has ended successfully, run the skill's script again, once.
   When the same failure comes back, report it and stop.

## Never

- Never accept linking or unifying accounts, and tell the user not to accept it
  when the browser offers it: it is permanent.
- Never use an API key or buy credits: both are pay-per-use.
- Never add `--tools` or `--permission-mode dontAsk` to make the search appear:
  X search was missing in the runs that used them.
