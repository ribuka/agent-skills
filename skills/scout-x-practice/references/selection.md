# Selecting and comparing

## Which posts count

Any language counts. Decide from the full text.

Include a post when it is one of:

- **Practice:** the poster or their organisation really tried it, and states
  concrete steps, settings, structure, or results.
- **Commentary:** takes apart how a named developer or company works, down to
  roles, rules, steps, or settings. What it describes may be older than the
  window.

Exclude, even when it looks concrete:

- Summaries that do not say whose practice it is, and copies of others' posts
- Content creation (articles, videos, social posts, SEO), audience building, and
  side income
- Posts whose aim is to sell products, courses, or consulting, or to lead to a
  giveaway
- Beginner guides, news, and opinions only
- Fixes for one OS or environment, and installation or setup trouble

Judge the `sample:` posts by the same criteria. One that should have been
included was wrongly excluded by Grok: count it for the report, and add it to
the posts that count.

## Picking

1. Sort the posts that count by time and split them into `PICK_COUNT` groups of
   equal count (when it does not divide evenly, earlier groups get one more).
   With `PICK_COUNT` posts or fewer, every post is its own group.
2. Pick the best one of each group by two things only: how concrete it is, and
   whether the user can copy it. Never by likes, views, followers, or language.
3. Keep at most `MAX_COMMENTARY` commentary posts and one post per person over
   all picks. When a pick breaks this, drop the weaker one and take the next
   best of its group. Leave a group empty rather than take a poor post.
4. For a commentary pick, find the post of the original person: follow the
   quoted post and the links in it, then search the web. Read it when it is on
   X. If it cannot be found, say so in the report. Never use Grok for this.

Rate every post that counts, picked or not, out of 5: 5 can be copied as written
and shows results; 3 is concrete but leaves out steps or results; 1 barely meets
the criteria.

## Comparing

- Split each pick into its separate practices, and compare one by one.
- Look for each in the repository's real files (instructions for agents, skills,
  hooks, scripts, CI, settings) before giving a verdict. Never say "already
  done" from memory: name the file that does it.
- Verdict: `done`, `partly` (say what is missing), `not done`, or `does not fit`
  (say why).

Propose only what is `partly` or `not done` and meets all of these:

- It solves a problem that this repository or its user really has. Say where it
  shows.
- The benefit is worth its cost in upkeep and in longer instructions.
- It does not contradict a rule or decision of the repository.

When several qualify, propose the ones with the largest benefit for their cost.
Mention the others in the comparison only.
