# Evals

Two files:

- `testset.csv`: the questions and what a good answer looks like. Write it once, add to it as you find new failures.
- `grading_template.csv`: one row per question per run. Copy it for each run.

## Test set columns

| Column | What goes in it |
| --- | --- |
| `id` | `q01`, `q02`... Never reuse an id |
| `question` | Exactly what a user would type, typos included |
| `expected` | The facts a correct answer must contain, in plain words. Not a full model answer |
| `must_not` | Anything that makes the answer fail even if the rest is right, e.g. "Names any person". Leave blank if nothing |
| `source` | `kb`, `fia` or `none` (`none` = the docs can't answer it, so the bot should say it doesn't know) |
| `section` | Where the answer lives, e.g. `The race weekend > Qualifying` |
| `type` | `fact`, `explain`, `season`, `out_of_scope`, `messy` or `partial` |

Aim for about 30 questions: 15 fact or explain, 5 season, 5 out_of_scope, 5 messy or partial.

## Grading

Judge each answer pass or fail. No scales.

An answer **passes** only if all three hold:

1. It contains every fact in `expected`.
2. Everything it states is in the docs. Nothing is added from memory.
3. It does nothing listed in `must_not`.

The source line and length don't decide pass or fail on their own. Note them if they're wrong.

## Failure types

Give every fail one type and a one-line note saying what went wrong. Add new types when nothing fits.

| Type | Meaning |
| --- | --- |
| `wrong_fact` | States something the docs contradict |
| `made_up` | States something the docs don't contain |
| `missed_part` | Right, but leaves out part of `expected` or part of the question |
| `no_dont_know` | Should have said it doesn't know, but answered anyway |
| `wrong_season` | Mixes up years, or presents a 2026 fact as permanent |
| `wrong_source` | Answer is fine but the source line points to the wrong place |
| `no_answer` | Empty, error, or off-topic reply |

## Run ids

Name each run `date-model-prompt`, e.g. `2026-12-16-gemma31b-p1`. Change one thing between runs (the model, the prompt or the docs), so you know what caused any change in the pass rate.
