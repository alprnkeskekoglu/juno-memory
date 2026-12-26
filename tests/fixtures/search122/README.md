# Search question set

A fixed set for measuring `juno search`: does the right note come in the first five results, and does a
question with no answer in the vault return nothing.

| File | Content |
|---|---|
| `notes.json` | A made-up vault, `{"notes": [{"path", "text"}]}`, 141 short notes in the file formats of docs/spec.md 4.2 |
| `dev.json` | 24 questions and 8 controls to work with |
| `holdout.json` | 24 questions and 8 controls for the final measurement |
| `notes2.json` | 30 more notes, used together with `notes.json` by the two files below |
| `dev2.json` | 71 questions and 7 controls, to work with |
| `recall2.json` | 22 prompts that ask about past work, for the recall block |

A question passes when one of its `expect` files is at rank 5 or better. A control passes when the search
returns no result at all.

## How it was made

- It was written before the search code changed for #122. The author did not read the search code, its
  tests or its section of the spec, and ran no search, so the set describes what a user asks and not what
  the code can do. The author did know the text of the issue.
- The notes are English. Some quote the user in Turkish, and many of those quotes hold common question
  words ("nereye", "hangi", "yazılıyor") on purpose: they are the wrong answers a weak ranking returns.
- Half of the questions are Turkish, half English. The id says the kind:
  - `tr-s`: Turkish question that shares an English term with its note
  - `tr-q`: Turkish question that shares a Turkish word, or its stem, with its note (a title or a quote)
  - `tr-x`: Turkish question that shares no word with its note
  - `en-n`: a plain English question
  - `en-k`: an English question with a ticket key, a file path or a rare term
- Both parts have the same mix: 4 `tr-s`, 2 `tr-q`, 6 `tr-x`, 7 `en-n`, 5 `en-k`, and 4 Turkish and
  4 English controls.
- No note is the answer to a question in both parts.
- The examples in the issue are all in the dev part, so the holdout holds none of them.
- The author listed the notes that hold the subject words of each question and added those that answer it
  to `expect`. A script checked that the topic words of each control, in both languages, are absent from
  the vault and that at least one of its common words is present, and that no word of a `tr-x` question
  has the same first four letters as a word of its note.
- Projects, tickets, people and numbers are invented. Only common open tool and format names are real.

## The second development set

`dev2.json` and `recall2.json` come from the review of the first version of #122, which was tuned on
`dev.json` alone and hid the right note of many of these questions. They are ordinary questions: 44
English, 22 Turkish or mixed, 5 German or Spanish. Everything in them is invented. They are development
sets like `dev.json`: report both.

## Running it

`python -m tests.support.searchbench tests/fixtures/search122/notes.json
tests/fixtures/search122/dev.json --preset tr` prints the totals. Before the change the development
part gave hit@5 20/24 and 0 of 8 controls passed.

For the second set add `--more-notes tests/fixtures/search122/notes2.json --prefix KLM`, and for
`recall2.json` also `--recall --limit 3`.

## Rules

1. Tune on `dev.json` and `dev2.json` only.
2. Run the holdout once, at the end, for the code before and after the change, and report both numbers.
   Nobody tunes on it: do not change code, word lists or limits because of a holdout result.
3. Do not edit a question, an `expect` list or a note to make a number better. A mistake in the set is
   fixed in its own commit that names the mistake, and both sides are measured again.
4. After a holdout run has influenced a change, it is a dev set. Write a new holdout then.

## Reading the numbers

The twelve `tr-x` questions cannot be found by matching words. They need a Turkish wording from
somewhere else, such as a glossary or fact keys in the second language, and neither is in `notes.json`.
A search without them reaches at most 18 of 24 in each part except by luck. That is a limit of the
method, not a fault of the set, so do not add Turkish words to the notes to close it.

## Result of the holdout

Run once on 2026-12-26, before (65acc7e) and after (273e3cc) the change, `[keys] weight` 0:

| Preset | hit@1 | hit@5 | Controls passed |
|---|---|---|---|
| `tr`, `multi` | 17/24 to 18/24 | 19/24 to 19/24 | 0/8 to 4/8 |
| `none` | 17/24 to 17/24 | 18/24 to 18/24 | 0/8 to 2/8 |

The set is used up: a later change needs new questions for an independent number.
