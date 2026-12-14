![CGC Labs project: Permission-aware RAG.](docs/assets/cover.svg)

# Permission-aware RAG

How can staff search internal guidance while only using records their organization and role allow? This Streamlit explorer makes those permission decisions inspectable using synthetic company records.

The public demo runs with **Python and Streamlit**. The repository also includes the separate **FastAPI, PostgreSQL, and pgvector** service. Both use synthetic records and deterministic generation.

An independent project by [Christian G. Callahan](https://www.christiangcallahan.tech/), presented through [CGC Labs](https://cgclabs.org/), a data engineering consulting firm.

[Streamlit app](#streamlit-app) · [Architecture](#architecture) · [Deploy](docs/streamlit-deployment.md) · [Portfolio integration](docs/portfolio-integration.md) · [Verification](docs/verification.md)

## Streamlit app

```powershell
python -m pip install -r portfolio_app/requirements.txt
python -m streamlit run streamlit_app.py
```

The app needs no database, model download, or API key. Choose a simulated company identity, enter a question, and inspect the answer, sources, and citations.

![Local Streamlit app showing authorized retrieval, source citations, and the CGC Labs visual system.](docs/assets/streamlit-desktop.png)

| Explore | What happens |
|---|---|
| Authorized retrieval | Local Python permission filters run before lexical cosine ranking. |
| Cross-tenant ranking | Matching records belonging to another company stay outside the authorized candidate set. |
| Retrieved instruction attack | The real context assembler quarantines a synthetic attack chunk. |
| Fabricated citation | A deliberately faulty demo provider triggers output suppression and a DENY audit event. |
| No matching records | Empty context produces a refusal without calling the provider. |
| Audit trail | Verify the session's tenant chains, alter a copy to detect tampering, or start a new trail. |

The audit uses the backend's actual hash algorithm, with a limit of 50 events per browser session. It is not durable audit storage. Simulated profile selection is not authentication, and this public app does not execute PostgreSQL RLS.

For Community Cloud, select **`portfolio_app/streamlit_app.py`**. Its adjacent pinned requirements file provides the small hosting environment. Both entrypoints load the same app.

[Deployment guide](docs/streamlit-deployment.md) · [Add it to Christian's portfolio](docs/portfolio-integration.md)

Without a database the suite runs **178 tests** and skips **19 PostgreSQL cases**. With `TEST_DATABASE_URL` set, all **197** pass (PostgreSQL 16.15, pgvector 0.6.0). Streamlit service and interaction coverage accounts for **59** of them. [Streamlit verification](docs/streamlit-verification.md) records the browser flows and remaining hosted checks.

## The engineering problem

A close vector match can still belong to another tenant or exceed a user's clearance. This project applies permissions in PostgreSQL before ranking records. Authorized chunk identifiers then carry through context assembly and answer verification.

Each retrieval records its query digest and returned chunk identifiers in a tenant-specific audit chain.

## Architecture

The diagram below describes the database-backed service. The Streamlit app demonstrates its permission boundaries locally and reuses its context, generation, and hash implementations.

![Request path from JWT identity to authorized retrieval, tenant audit chains, bounded context, and citation checks.](docs/assets/architecture.svg)

| Decision | Implementation | Tradeoff |
|---|---|---|
| Apply permissions before top-k selection | Forced RLS filters tenant, role, and clearance; a materialized candidate set receives exact cosine ranking. | The shared HNSW index remains installed but is not used by this retrieval path. |
| Keep audit writes independent across tenants | Stable tenant-row locks protect separate SHA-256 chains, including the first event. | Writes within one tenant still serialize. |
| Bound the context before generation | Include complete chunks within a 2,048-byte default budget; quarantine known attack signatures and escape XML. | Pattern matching cannot identify every indirect injection. |
| Check references after generation | Verify citation syntax, assertion coverage, and membership in assembled context; suppress invalid output. | Reference checks do not prove factual accuracy. |

The default provider returns sanitized source excerpts with citations. Empty usable context bypasses the provider and returns a deterministic refusal.

## Example output

![Real offline output identifying the Operations team as the data dictionary owner, with a source reference.](docs/assets/output.svg)

```powershell
python -m examples.generate_response
python -m examples.generate_response --json
```

The example runs the real context and generation modules with a fixed synthetic operations note. It does not perform database retrieval or persist an audit event. The JSON retains full UUID citations and a null audit hash.

[Inspect the JSON](examples/response.json) · [Read the three response outcomes](docs/output.md) · [View the example source](examples/generate_response.py)

## Data model

Five tables hold tenants, users, documents, chunks, and retrieval audit events. A separate ledger records applied migrations.

<details>
<summary>View the database diagram</summary>

![Database key-column diagram with four declared foreign keys and independent audit references.](docs/assets/schema.svg)

</details>

[Schema reference](docs/schema.md) · [Mermaid source](docs/schema.mmd) · [SQL migrations](migrations)

## Verified behavior

The recorded database run passed **106 tests**, including **ten adversarial security vectors**. Twenty simultaneous requests committed exactly twenty audit events with intact tenant chains.

| Check | Observed result |
|---|---|
| Tenant, role, and clearance attacks | Returned chunk identifiers matched the authorized fixture sets. |
| Top-k starvation | Higher-scoring records from another tenant did not displace authorized records. |
| Audit concurrency and tampering | Concurrent chains remained intact; covered payload changes were detected. |
| Generation boundaries | Known injection chunks were quarantined; unknown citations were suppressed; empty context bypassed generation. |
| Tenant lock independence | Another tenant completed a retrieval while one tenant's audit lock remained held. |

Tests ran on **PostgreSQL 18.4 / pgvector 0.8.7**, and this branch's suite also passed on **PostgreSQL 16.15 / pgvector 0.6.0**, both with deterministic embeddings. Latency targets remain unverified.

[Verification record and limits](docs/verification.md) · [Adversarial tests](tests/test_adversarial_security.py)

## Evaluation

160 labelled questions, asked by 15 simulated identities (employee, manager, HR, finance and executive at three fictional companies: Kestrel Logistics, Juniper Analytics and Orchard Retail). Every company has a near-duplicate of every document with different numbers, so a ranker with no access filter would happily return another company's answer. Thirty questions ask for records the identity may not read, such as an employee asking about board minutes; the right behavior there is to abstain.

| Configuration | Recall@5 | MRR@5 | Queries with an unauthorized chunk in top 5 | Abstain recall | Abstain precision | Answer cites correct source | p50 / p95 ms |
|---|---|---|---|---|---|---|---|
| No access filter (unsafe baseline) | 60.3% | 0.342 | 100.0% | 55.6% | 16.4% | 10.3% | 8.08 / 8.31 |
| Python ACL filter, hashing vectors | 75.6% | 0.666 | 0.0% | 94.4% | 39.5% | 47.4% | 1.73 / 2.8 |
| PostgreSQL RLS app, hashing vectors | 75.6% | 0.666 | 0.0% | 94.4% | 39.5% | 47.4% | 8.17 / 11.6 |
| PostgreSQL RLS app, bge-small vectors | not yet run | | | | | | |
| + Kev relevance judge | not yet run | | | | | | |
| + Kev answer gate | not yet run | | | | | | |
| + Ollama generation | not yet run | | | | | | |

How to read it, all on the 96-question test split:

- **No access filter** is the unsafe baseline: every question got at least one chunk from another company or above the user's clearance, and 69.8% got a near-duplicate or hidden version of the answer itself.
- **PostgreSQL RLS** returned **zero** unauthorized chunks and cited none. Its top-5 similarity scores matched a Python reference filter for 160 of 160 questions.
- **Abstention** uses `min_similarity`. The threshold (0.19) was picked on the 64-question dev split and applied once to test. It catches 94% of the questions the user may not answer, but with hashing vectors it also abstains on a third of answerable ones. That gap is what bge-small vectors and the Kev answer gate are for.
- Latency is in-process on a 4-vCPU container with a local PostgreSQL, so treat it as relative, not as a service-level number.
- Hashing vectors are word-overlap only (no model download). The bge-small, Kev and Ollama rows need weights or services this run could not reach and are left as "not yet run" rather than estimated.

```bash
python -m evals.build_queries            # regenerate evals/queries.jsonl (seeded)
python -m evals.run_eval --database-url "$TEST_DATABASE_URL"
python -m evals.run_eval --database-url "$TEST_DATABASE_URL" --embedding fastembed
KEV_URL=http://127.0.0.1:8009 python -m evals.run_eval --database-url "$TEST_DATABASE_URL" --embedding fastembed --kev-gate 0.5
```

Each run writes `results/runs/<config>.json`, the dev threshold sweep, per-question records, and rebuilds [results/eval_summary.md](results/eval_summary.md). The Streamlit app shows the same table in its Evaluation tab.

### Optional Kev gates and Ollama

[Kev](https://github.com/jaredpalmer/kev) is a small decision model that answers yes/no questions with probabilities. Two optional gates call a Kev server you run yourself (`app/kev.py`), each one request with no retries:

| Gate | Setting | What it does | If Kev is down |
|---|---|---|---|
| Relevance judge | `KEV_JUDGE_THRESHOLD` | Scores each retrieved, already-authorized passage and drops weak ones. It can remove passages, never add one. | Keeps the authorized passages and reports `relevance_judge: unavailable`. |
| Answer gate | `KEV_GATE_THRESHOLD` | Asks whether the assembled context answers the question; abstains below the threshold. | Refuses (fails closed). |

Both are off unless the threshold is set. `GENERATION_PROVIDER=ollama` swaps the extractive provider for a local Ollama model; its answers still go through citation verification, so a fabricated source ID is suppressed. Tests mock both services. Kev 4B needs a GPU to serve; see its repository for setup.

## Run it

Use Python 3.11 or newer. Database tests need a disposable PostgreSQL database with native pgvector.

For the Streamlit app alone, use the smaller environment in [Streamlit app](#streamlit-app). The commands below install the complete development environment, including the backend:

```powershell
python -m pip install -r requirements.txt
python -m examples.generate_response
python -m pytest tests -q
```

Set `TEST_DATABASE_URL` to run the database tests. Without it, those tests skip. `EMBEDDING_PROVIDER=hashing` runs the service with no model download. Settings are listed in [.env.example](.env.example). Service startup also requires separate runtime and migration credentials; follow the [setup guide](docs/operations.md).

## Repository map

```text
app/                  Authentication, retrieval, context, generation, audit
  corpus.py           Seeded three-company corpus (303 documents, 606 chunks)
  kev.py              Optional Kev relevance judge and answer gate
  providers.py        Optional Ollama generation provider
evals/                Question set builder, eval runner, isolated PostgreSQL harness
results/              Committed eval output
demo/                 Synthetic corpus, local ranking, session audit logic
streamlit_app.py      Interactive CGC Labs portfolio app
streamlit_ui.py       Shared branding and rendered response helpers
portfolio_app/        Community Cloud entrypoint and pinned demo dependencies
.streamlit/           Brand theme; secrets remain ignored
migrations/           Schema, RLS policies, audit index, runtime permissions
tests/                Adversarial integration tests and focused unit cases
examples/             Executable synthetic output and its JSON response
docs/
  assets/             Vector artwork and sharing images
  schema.md           Tables, keys, constraints, and retrieval indexes
  operations.md       Environment, setup, grants, and operating limits
  verification.md     Recorded checks and their scope
  portfolio.md        Project card and case-study copy
  github-about.md     Repository description and topics
  preview.html        Local visual preview
scripts/              Reproducible presentation assets
```

## Project scope

This is an independent engineering project using synthetic records. The Streamlit demo uses local filtering and lexical search. Database RLS and concurrency belong to the separate backend. Kev and Ollama integrations are optional, off by default, and covered by mocked tests only. Neither implementation has production deployment evidence. Citation checks establish reference structure and authorized membership. They do not establish deployment security or regulatory compliance.

The [operating limits](docs/operations.md) cover process-local rate limiting, trusted identity issuance, audit hash coverage, and migration cutover requirements.

[Portfolio copy](docs/portfolio.md) · [GitHub About copy](docs/github-about.md) · [Visual preview](docs/preview.html) · [Presentation assets](docs/presentation.md)
