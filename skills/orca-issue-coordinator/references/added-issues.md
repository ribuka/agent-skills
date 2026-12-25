# Issues the user adds during the Run

Read this when the user names Issue numbers in chat and tells you to add them
to the Run. Step numbers and bold section names mean the same as in `SKILL.md`.

Add those Issues (each called X below) behind the existing Tasks they
relate to, so that no existing Task changes:
- Assess them as step 3 does and apply step 5's DAG rules, then update
  the checkpoint's `issues:` line before dispatch. With
  `PRE_DISPATCH_CHECK: true`, start a new pre-dispatch check worker
  (step 3) whose brief lists the added Issues as **Issues to check** and
  every other Issue of the Run whose PR is not merged yet as **Issues
  for relations only**. With `PRE_DISPATCH_CHECK: false`, decide from the
  step 2 summary as step 3 says.
- For a relation between X and an Issue Y of the Run whose PR is not
  merged yet:

  | Relation | Handling |
  | --- | --- |
  | X functionally depends on Y, or `ordering` | Dispatch X after Y's PR is merged. |
  | Y functionally depends on X | If Y is not dispatched, hold its dispatch until X's PR is merged (a created Task keeps its `--deps`). If Y is dispatched, ask the user (**Asking the user**); until the reply, do not dispatch X or merge Y's PR. |
  | X is `last` | Handle X as a **Last** Task (steps 3 and 5): dispatch it after the other Tasks' PRs are merged. |
  | Y is `last` | If Y is not dispatched, Y also waits for X's PR to be merged. If Y is dispatched, dispatch X after Y's PR is merged; X's brief gets Y's criterion (step 3's **Last** brief rule). |
  | `distant-same-file` | Run them in parallel (step 3). |

  When X and Y are both **Last** and Y is not dispatched, step 3's
  **Last** rules order them. When Y is dispatched, the "Y is `last`" row
  holds whatever the Issue numbers: X waits for Y's PR to be merged.
  Record each Task held by this table in a `held:` line
  (Run checkpoint), naming what it waits for; remove the line once
  released.
- Create no Task for X before its check reports. Write X's `brief-note`
  lines into its brief when you create its Task (step 7). Never deliver
  a brief change to an existing Task, whatever its state.
- A `user-decision` for X is a **User decision in the Issue** (step 3):
  ask it with X's plan (step 6), and create X's Task, with the reply in
  its brief, only after the user replies. The Tasks that wait for X's PR
  wait for that reply too.
