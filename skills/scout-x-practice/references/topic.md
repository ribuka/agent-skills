# Topic mode

Collect how people use and evaluate one topic that the user named, and report a
summary and lists. Topic mode works the same inside and outside a git
repository.

Follow the steps below in order, without asking the user in between. They use
steps 1 to 3 of `SKILL.md` with the changes given here. Never do step 4
(compare) or step 6 (proposals and issues), and write the report as described
here instead of step 5. `WINDOW_HOURS`, `PICK_COUNT`, `MAX_COMMENTARY`,
`MAX_PROPOSALS`, and `ISSUE_LABEL` have no effect.

Read [selection.md](selection.md) before you run Grok, and again when its content
is lost from the conversation. If it cannot be read, do not run Grok: report that
and stop.

## 1. Choose phrases

Write 1 to 3 phrases that people on X would really write for the topic (e.g.
`Claude Projects`, `Projects in Claude`).

- A phrase finds only posts with exactly these words in this order. Singular and
  plural are different phrases too.
- To find posts that contain several phrases anywhere in the text, combine them
  in one `--topic` with a `+` that has a space on each side: `Orca + group chat`
  finds posts with both `Orca` and `group chat`. Use a combination when:
  - the topic is a product and one of its features (`Orca + group chat`), since
    people often write the two apart;
  - the name is also a common word or the name of something else
    (`Parley + Claude Code`);
  - a phrase is too general in another way: combine it with the product's name.
- A combination counts as one phrase everywhere below, also towards the 3.
- Put the phrase that names the topic best first: Grok is told to collect posts
  about the first phrase, and the search by meaning uses only that one.
- The phrases are sent to an outside service: put no personal information about
  the user or their project in them.
- A phrase has 1 to 60 characters, in a combination counted over the whole value
  with every `+`, and no `"`, `{`, `}`, or line break. Phrases must differ in
  more than upper and lower case.
- Every separating `+` needs a phrase before and after it. A `+` that touches
  another character, as in `C++ agent`, belongs to the phrase.

## 2. Estimate

Run the estimate once, in the way step 1 of `SKILL.md` says to run the script:

```bash
uv run --no-project ~/.agents/skills/scout-x-practice/scripts/run_grok.py --estimate --topic "<phrase>" --topic "<phrase>"
```

- It looks back 30 days. When the user named a period, add `--days <days>` with
  that period in whole days (rounded up), here and in the main search. Use 365
  for anything longer, and say so in the report.
- Read the posts of the `read:` lines as step 2 of `SKILL.md` says. There is no
  `sample:` line.
- Exit 1: do what `run-next:` says, and do not go on to the main search unless an
  estimate that it has you run again succeeds.

## 3. Decide the phrases and the period

Drop a phrase when any of these holds:

- Fewer than half of its posts (`estimate-posts:`) that you could read are about
  the topic. Count every post whose opening shows what it is about, also ones
  that fail the criteria of step 5 below (e.g. promotion): those you dropped
  while reading still belong to the total.
- It has `returned=0`.
- None of its posts could be read.
- Its number is in a `query-not-run-as-given:` line.

When no phrase is left, do not run the main search, and do not estimate again.
Report the phrases you tried with their estimates and what the posts you read
showed, and stop.

Unless the user named a period, choose it by the largest `per-day` of the
phrases that are left:

| `per-day` | `--days` |
|---|---|
| 5 or less | 30 |
| More than 5, up to 50 | 7 |
| More than 50, or `unknown` for any phrase | 1 |

When what you read shows that another period fits better, you may choose another
one of 1, 7, and 30 days. Say why in the report.

## 4. Main search

Run it once, with the phrases that are left and the period:

```bash
uv run --no-project ~/.agents/skills/scout-x-practice/scripts/run_grok.py --topic "<phrase>" --topic "<phrase>" --days <days>
```

Then read every post of the `read:` lines as step 2 of `SKILL.md` says, except
those you already read for the estimate. These lines also hold the posts that
Grok marked out of scope (`out-of-scope:`); there is no `sample:` line. Treat them
like the others: only one whose opening plainly fails the criteria of step 5
below can be dropped there.

When it exits 1, do what `run-next:` says. Unless a main search that it has you
run again succeeds, report from the posts of the estimate alone, and say plainly
that the main search failed and why.

## 5. Select

Judge every post you read, whatever Grok's mark, by the same criteria: "Which
posts count" in [selection.md](selection.md), including what it excludes, with
these changes:

- A third kind of post counts besides practice and commentary. **Evaluation:**
  the poster really used it, and states concretely a strength, a complaint, a
  limit, a workaround, or a comparison with other features.
- Only posts about the topic the user named count.
- Posts read for the estimate count too when they are in the `window:` of the
  main search. Count a post found by both once.

Do not pick: skip the numbered steps of "Picking", and use every post that
counts. Rate each one, evaluations included, by the scale out of 5 at the end of
"Picking".

## 6. Report

1. **Conditions:** the topic, the phrases used and dropped (with the reason),
   the estimate of each phrase, and the period with the reason for it.
2. **Summary:** how people use it, what works well, complaints and limits, and
   workarounds.
   - Link the posts that each point rests on.
   - Where posts contradict each other, say so. Where a point rests on a single
     post, make that clear.
   - Leave out a heading that no post supports.
3. **Lists:** every post that counts, in three tables: practice, commentary, and
   evaluation. Put a post in one table only, the one that fits it best. For the
   columns, the order, the headings, and empty tables, follow "Other posts that
   count" in step 5 of `SKILL.md`; what it says about picks and about the
   comparison with the repository does not apply.
4. **Collection:** what "Collection" in step 5 of `SKILL.md` lists, but in place
   of the sampled posts, the number of posts that Grok marked out of scope
   (`out-of-scope:`) and how many of them count by step 5 above.
