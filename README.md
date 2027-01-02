# Switchyard knowledge base

**Answers from your company's own files, with checked sources.** The knowledge base is the [Switchyard](https://github.com/switchyard-hq/switchyard-platform) service that makes files dropped in an S3 folder searchable, answers a team's questions from the files that team may read, and keeps pay and personal data out of what it stores, sends to a model or answers.

[![Quality checks](https://github.com/switchyard-hq/knowledge-base/actions/workflows/quality-checks.yml/badge.svg)](https://github.com/switchyard-hq/knowledge-base/actions/workflows/quality-checks.yml)
[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=switchyard-hq_knowledge-base&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=switchyard-hq_knowledge-base)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=switchyard-hq_knowledge-base&metric=coverage)](https://sonarcloud.io/summary/new_code?id=switchyard-hq_knowledge-base)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

## Where it sits

```text
S3 bucket ──event──▶ SQS ──▶ worker ──▶ check ──▶ Qdrant (passages), PostgreSQL (file states)

app ──▶ edge ──/v1/knowledge/query──▶ api ──▶ search ──▶ check ──▶ llm-gateway ──▶ model
                                       └─────── check sources and answer ◀──┘
```

One image runs as two processes, `api` and `worker`, so processing files never slows questions down. Neither keeps local state: add copies to go faster.

| Contract | Role |
|---|---|
| `http/team-manager-internal.v1.yaml` | calls, to know which team a key belongs to and who is signed in to the console |
| `http/llm-gateway-internal.v1.yaml` | calls, naming the asking team's key by its ID, so the team's budget, rate limit and usage records apply; the key itself is never passed on |
| `http/knowledge-base-internal.v1.yaml` | serves, for other services that ask for a team or have a text checked |

The canonical contracts live in the switchyard-platform repo's [`contracts/`](https://github.com/switchyard-hq/switchyard-platform/tree/main/contracts); `resources/contracts/` holds this service's copy, and CI fails if it drifts (`make check-contracts`).

## What it does

| | Behaviour | Proven by |
|---|---|---|
| Finds uploaded files | A `.md`, `.txt`, `.html`, `.docx` or `.pdf` file (up to 25 MB; text and HTML in UTF-8) becomes searchable with no other step | `test_an_uploaded_file_answers_with_its_source`, `test_word_and_pdf_files_answer_too_but_never_with_pay` |
| Finds codes exactly | `ERR_CONN_4012` finds its own passage, not its neighbours' | `test_a_code_is_answered_from_its_own_passage` |
| Keeps teams apart | The folder decides who reads a file, the API key decides which team asks | `test_a_team_never_sees_another_teams_file` |
| Keeps pay and personal data out | Of the search database, the model's prompt, the answer and the logs | `test_a_planted_salary_reaches_nothing` |
| Refuses payroll files | A table with a pay column, or a file that is mostly sensitive, is not kept at all | `test_a_payroll_file_is_refused_whole` |
| Checks every source | A citation counts only if its quote stands in a passage the model was shown; with none left there is no answer | `test_an_invented_source_or_a_leaked_salary_is_withheld` |
| Answers other services | A service that works for a team, such as an agent run, asks with the service token and the ID of the team's key; the same rules apply | `test_another_service_asks_for_a_team`, `test_only_a_service_may_ask_for_a_team_and_only_with_an_active_key` |
| Checks text for other services | A service about to store a text or send it to a model by itself learns which kinds of sensitive data it holds, never the data | `test_another_service_learns_what_a_text_gives_away` |
| Says when it doesn't know | "I can't find this in the documents"; if the search finds nothing, no model is called | `test_what_is_not_in_the_documents_costs_no_model_call` |
| Shows people signed in every file | Its state and why it is refused; an admin can have any file checked again, and the log says who did | `tests/e2e/test_files.py` |
| Follows edits and deletions | Old text stops being found | `test_an_edit_and_a_deletion_take_the_old_text_out` |
| Rebuilds itself from the bucket | One command restores lost passages and records | `test_checking_all_files_restores_everything_from_the_bucket` |
| Answers while files are processed | No question fails | `test_no_question_fails_while_files_are_processed` |

### Folders

| Folder in the bucket | Who can find it |
|---|---|
| `knowledge/teams/<team-slug>/...` | that team |
| `knowledge/shared/...` | every team: whoever may write here can publish to everyone |
| anywhere else | nobody, the file is refused |

### What is read

- **Word:** text, headings, lists and tables. Comments, deleted text, headers, footers and pictures are left out.
- **PDF:** text and tables, without headings. A scan has no text and is refused, as is a file with a password. A page set in columns is read across them, so search finds it less well.
- **HTML:** what a page shows without running its scripts.

### How search works

Every question is searched by meaning. If it holds a code, such as `ERR_CONN_4012`, `TX-200-W` or `8.4.3`, passages with exactly that code are searched for too, and count double. A code is a word with an underscore, one that mixes letters and digits, or a number of five characters or more. Both searches see only what the team may read.

`tests/search` holds 46 made-up questions over 12 made-up files, 70 passages in all. The model reads the first 6 passages found:

| Search | In other words (25): first / read | By a code (13): first / read | No answer (8): nothing found | Median time |
|---|---|---|---|---|
| By meaning only | 14 / 22 | 10 / 12 | 6 | 29 ms |
| By meaning and every word | 10 / 18 | 12 / 13 | 4 | 36 ms |
| **By meaning and code (used)** | **14 / 22** | **13 / 13** | **6** | **31 ms** |
| The same, reranked by `ms-marco-MiniLM-L-6-v2` | 14 / 22 | 11 / 13 | | 172 ms |
| The same, reranked by `bge-reranker-base` (1 GB) | 14 / 22 | 13 / 13 | | 1,060 ms |

So there is no reranker: it found nothing more and took 5 to 30 times as long. Measured on a laptop with 8 threads on 2026-12-29. The set is small, so it shows what breaks search rather than how well it does on your files. `tests/e2e/test_search.py` fails if the used search gets worse.

## Sensitive data

Removed: pay of any kind (the whole paragraph), health details (the whole paragraph), bank account and card numbers, national ID and passport numbers, phone numbers, email addresses outside `protection.company_email_domains`, home addresses, dates of birth, and passwords and keys. Names stay.

The same check runs on a file before it is saved, on the question, on the passages chosen, and on the answer. **If the check breaks, nothing passes:** the file is not saved, the question fails.

**No detector is perfect.** Text that hides what it says well enough can get through, and so can text in a language other than English. So:

- never connect payroll, HR or finance folders to the bucket: this is the strongest protection;
- the original file stays in S3, readable by anyone with access to the bucket;
- checked text is stored in Qdrant, unlike prompts and answers, which Switchyard never stores;
- a sentence found to get through belongs in `tests/unit/protection/test_pay_detection.py` or `tests/unit/infra/test_personal_data_detector.py`, which must catch every one.

## API

| Route | Auth | Use |
|---|---|---|
| `POST /v1/knowledge/query` | team key | answer `{"question": "...", "model": "smart"}`; `model` is optional |
| `POST /internal/v1/keys/{key_id}/knowledge/query` | service token | the same, for the team of that key; never routed by the edge |
| `POST /internal/v1/text-check` | service token | say which kinds of sensitive data `{"text": "..."}` holds; the text is neither stored nor logged |
| `GET /admin/v1/knowledge/files` | signed in | list files by key, 50 at a time; `status`, `limit` and `after` (the last answer's `next_after`) narrow it |
| `POST /admin/v1/knowledge/files/{id}/check-again` | admin | process a file from the start: after a failure, a change of the rules, or to rebuild Qdrant |
| `GET /health`, `GET /ready` | none | liveness; readiness (keys loaded, PostgreSQL and Qdrant answer) |
| `GET /metrics` | none | Prometheus metrics; keep it inside the network |
| `GET /openapi.json`, `GET /docs` | none | the spec, generated from code, and Swagger UI |

*Signed in* is anyone's session cookie from the console; *admin* is that of an admin. The admin token (`Authorization: Bearer`) opens both. team-manager is asked who a session belongs to on every request, so signing out or removing a person counts at once.

`api/openapi/knowledge-base.json` is a copy of the spec, which the admin console generates its types from. After changing a route, run `make docs`; CI fails if the copy is out of date.

```json
{
  "answer": "You get 90 days of paid parental leave [1].",
  "found": true,
  "citations": [
    { "id": 1, "document": "leave.md", "section": "Parental leave", "quote": "90 days of paid parental leave" }
  ]
}
```

Errors have OpenAI's shape. The gateway's own errors, such as 429 `budget_exceeded`, are passed on as they are.

## When something is down

| Down | Effect |
|---|---|
| Qdrant or PostgreSQL | questions get 503; files are tried again, then fail (below) |
| llm-gateway | questions get 503, but for those nothing is found for |
| team-manager | the last known keys stay valid |
| S3 or SQS | new files wait; questions still work |

A message that fails comes back after `aws.hold_seconds`. Give the queue a redrive policy, so that a file that always fails ends in a failed-message queue instead of being tried forever. With 5 tries, 60 seconds apart, an outage of more than about 5 minutes sends files there too. Once the cause is gone, have them checked again: one at a time through the admin API, or all of them with `check-all`.

### Backup and rebuild

**The bucket is the only thing to back up.** Turn on its versioning. The passages and the file records are made from it:

```sh
python -m knowledge_base check-all   # in the worker's container
```

It has the workers process every file from the start, those in the bucket and those only recorded, and returns once they are told. It is safe to repeat, and files stay searchable meanwhile. Use it after losing Qdrant, after a long outage, or after a change of the sensitive-data rules. **After losing PostgreSQL**, delete the collection in Qdrant first and restart both processes: without its record, a file's old text would never be removed.

## Metrics

The `api` serves `/metrics` on `server.port`, the `worker` on `worker.metrics_port`. All names start with `switchyard_`; none holds a team, a file name or a question.

| Metric | From | Tells |
|---|---|---|
| `knowledge_queue_messages{state}` | api | messages `waiting`, `in_work` (or waiting for another try) and `failed` for good; the api reports them, so a dead worker is noticed |
| `knowledge_queue_up` | api | 0 if SQS cannot be asked |
| `knowledge_files{status}` | api | files, by status |
| `knowledge_questions_total{result}` | api | `answered`, or `nothing`: none found, or the answer withheld |
| `knowledge_search_duration_seconds`, `knowledge_model_duration_seconds` | api | where a question's time goes |
| `policy_snapshot_age_seconds` | api | how old the known keys are |
| `http_requests_total{route,method,status}`, `http_request_duration_seconds`, `inflight_requests` | api | as in every Switchyard service |
| `knowledge_file_duration_seconds{result}` | worker | files done and how long each took: `ready`, `refused`, `deleted`, `failed` |

The dashboard, the alerts and their runbooks are in the switchyard-platform repo.

## Load test

`make test-load` runs `api` and `worker` as separate processes, sends questions on a fixed schedule, first alone and then while new files keep coming, and fails if any question does. The model is a stand-in that answers at once, so the times are this service's own. On a laptop with 8 threads that also ran the stores and the load generator, on 2026-12-29:

| Questions a second | Load | Answered | p50 | p95 | p99 |
|---|---|---|---|---|---|
| 10 | questions alone | 250 of 250 | 72 ms | 116 ms | 216 ms |
| 10 | with 117 files a minute processed | 250 of 250 | 103 ms | 197 ms | 256 ms |
| 20 | questions alone | 200 of 200 | 80 ms | 272 ms | 568 ms |
| 20 | with 101 files a minute processed | 200 of 200 | 139 ms | 253 ms | 324 ms |
| 40 | questions alone | 400 of 400 | 2.3 s | 3.7 s | 3.8 s |

So one `api` keeps up with 20 questions a second here, not with 40: add copies before that. The files are small, about 6 passages each. The runs are short, so read the p99 as a rough figure.

## Configuration

One file per profile, `resources/config/configuration-<profile>.yaml`, picked by `PROFILE` (default `local`). Secrets come from these variables, or from the files `<NAME>_FILE` points at:

| Variable | Holds |
|---|---|
| `DATABASE_URL` | the PostgreSQL address (`database.dsn_env`) |
| `QDRANT_API_KEY` | Qdrant's key (`qdrant.api_key_env`) |
| `SWITCHYARD_SERVICE_TOKEN` | the token the services share, 32+ characters (`internal_api.service_token_env`); `api` only |
| `SWITCHYARD_ADMIN_TOKEN` | the admins' token, 32+ characters (`admin_api.admin_token_env`); `api` only |

Both processes find their AWS credentials the standard way; in AWS, give them IAM roles instead of keys. The `api` needs `sqs:SendMessage` on the queue, and `sqs:GetQueueAttributes` on it and on the failed-message queue. The worker needs `s3:GetObject` and `s3:ListBucket` on the bucket, and `sqs:ReceiveMessage`, `sqs:DeleteMessage` and `sqs:ChangeMessageVisibility` on the queue; `check-all` also needs `sqs:SendMessage`.

## Development

Python 3.12, [uv](https://docs.astral.sh/uv/) and Docker (for the e2e tests and the image). `make help` lists every target; the everyday ones:

```sh
make all       # install, lint, types, unit tests: everything a PR needs without Docker
make test-e2e  # both processes over PostgreSQL, Qdrant and an S3 and SQS emulator
make test-all  # both suites side by side
make test-load # the load test, about a minute and a half
make cover     # unit and e2e coverage merged; fails under 90%
make docker    # the image, failing over its size budget
```

Layout, under `src/knowledge_base`: `documents` (folders, passages, file states), `protection` (what is sensitive), `ingestion` and `answering` (the two use cases, which declare the ports they need), `infra` (the adapters), `bootstrap.py` (the wiring).

To run the whole system, use the switchyard-platform repo's Docker Compose stack.

## License

[Apache 2.0](LICENSE)
