# farrz-ple

**An engineering agent that checks the work it is about to submit.** It reads project files and drawings, writes and runs calculations, and checks saved deliverables. When a file changes, the agent can tell which earlier checks need another look.

[Results](#development-results) · [How it works](#how-a-design-reaches-the-evaluator) · [Contributions](#implementation-and-credits) · [Exports](#what-is-in-this-submission) · [Run the Kit](#reproduce-the-entry) · [Apache 2.0](LICENSE)

| Competition target | Development experiments | Selected exports |
|---|---|---|
| [Gemini 4 Neon](submission.yaml) | Two GPT models via SIWC, 29 tasks each | [25 Astra exports](artifacts/manifest.json), four omitted |

Built on [Google Research's PLE sample](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3/sample_submissions/custom-openai) with substantial code from [Omar Mohamed's Veritas PLE v2.5](https://github.com/omar7550/veritas-ple/tree/49e54970f36126b6e6391a114947218da64dd4b3). Our FreeHand experiments motivated the revision checks. G7 names the evaluation of this separate codebase.

## Development results

Both GPT solvers, their same-model reviewers and the GPT-6.2 Sol Medium development judge ran via **SIWC**, our personal subscription access. The judge assessed only tasks with a rubric. The competition entry uses the evaluator's endpoint and requires no SIWC components.

| First normal result on each task | Tasks | GPT-6.3 Astra | GPT-6.2 Sol |
|---|---:|---:|---:|
| **All public tasks** | **29** | **0.521060** | **0.459117** |
| Program only | 12 | 0.428995 | 0.427367 |
| Program and judge | 3 | 0.643842 | 0.476763 |
| Rubric only | 14 | 0.573663 | 0.482550 |
| Results below 0.40 | 29 | 13 | 14 |
| Reported tokens per selected task, excluding judge | 29 | 9.97M | 4.90M |

A normal result required a completed solve, a completed review if triggered, and a confirmed Kit score. We retained zeros. We used High for both routing tasks and XHigh on the remaining 27. Cached input is counted once. Unresolved usage makes totals lower bounds. Both models belong to one family. The table contains no sponsored-model or hidden-set results.

**Why check versions?** Across 344 audit reports the output changed after a passing script check 61 times. The system flagged all 61 earlier results as stale. In 58 cases the author had already supplied a new passing check in the same audit. Both models still scored below 0.40 on the same 11 tasks. A current check can overlook a governing requirement.

## How a design reaches the evaluator

| Stage | What happens | Where to inspect |
|---|---|---|
| 1 · Read the brief | Find requested files, package members and generators. The author can add more paths. | [brief.py](brief.py) |
| 2 · Build | Inspect drawings, run calculations, edit files and query connected applications. | [harness.py](harness.py), [taskbridge.py](taskbridge.py) |
| 3 · Audit | Reopen the saved files, check formats and geometry, compare versions and run a requested script. | [field.py](field.py) |
| 4 · Challenge | If selected, a second conversation can inspect originals and rerun calculations. The author handles revisions. | [harness.py](harness.py) |
| 5 · Finish | Recheck the candidate and pending application edits. Return actionable findings or hand off to the Kit. | [serve.py](serve.py), [harness.py](harness.py) |

The author has seven tools. `bash` runs calculations. `read_file`, `write_file` and `edit_file` handle files. `inspect_drawing` searches or renders a sheet. `audit_deliverables` checks work on disk. `finish` requests handoff. Application tools appear directly or through `mcp_find` and `mcp_call` for large catalogs.

<details>
<summary><strong>Example · What changes invalidate a calculation?</strong></summary>

Suppose a source specifies 170 L/s and a system supplies 180 L/s. A revision raises the requirement to 185 L/s. The memo and spreadsheet could still agree on the original decision. Comparing their contents to each other would miss the revision.

The author can provide `check_script` and `sources` to `audit_deliverables`. The no-argument script runs in the task workspace on explicit request with a 60-second limit. It should read the current files, exit zero on success and end standard output with one JSON line.

```json
{"passed": true, "detail": "Available 180 L/s exceeds the 170 L/s requirement in revision 1."}
```

Use `false` for a failed check. The detail must be a string. A change to the declared source, script or saved outputs invalidates the earlier evidence. The final audit checks versions without silently running arbitrary scripts. A script can omit a source or test the wrong condition. A stale result can ultimately be reported as unverified.

</details>

<details>
<summary><strong>Limits · Geometry, applications and review</strong></summary>

- The IFC screen groups systems by model relationships or names and looks for splits or detached endpoints within 250 mm. `ple route MODEL.ifc` runs the screen. Adding `MAP.json` supplies explicit sources, relays, targets and gaps. Both paths depend on the objects represented. Neither establishes flow.
- Supported application edits track returned record IDs and explicit state changes. The author must verify other effects such as recipients, attachments and nested fields.
- Review uses a fresh conversation with the same model and shares the workspace. The instructions request read-only investigation. The shell does not enforce it. File identities are checked after review.
- A focused review allows up to three investigation turns within 120 seconds. A full review allows up to 12 within 420 seconds. Eligibility depends on time, the task and inspection findings. A cited gap can be returned once for investigation.

</details>

## Implementation and credits

| Source | Contribution |
|---|---|
| Google Research PLE, Apache 2.0 | Custom OpenAI example and task bridge underpin the native implementation at `c3c8d09`. |
| Omar Mohamed, Veritas PLE v2.5, Apache 2.0 | Via our local R2 fork `ab2a344` we incorporated author and peer loops, prompts, tool schemas, image and context budgets, application discovery, request handling, generator detection and finalization. |
| farrz-ple | Integrated local file and geometry probes, extended generator recognition, tracked declared sources and output versions, added focused review and record-specific readback, and retained recovery from incomplete summaries. Preview compression runs on the harness side. |

All submitted outputs came from our own development runs. The **FreeHand for PLE** research archive separately documents earlier prototypes, paired data, failures and offline controls.

## What is in this submission?

**Local export mean over 29 tasks · 0.469755.** The [artifacts](artifacts/) directory contains the original scored files and final messages from 25 Astra runs. We omitted the optional trajectories because they contain task briefs. We used first normal results except for offset routing, where a later normal attempt scored 0.955621. The comparison above keeps the earlier zero.

Four application exports contained private-key markers in database snapshots. We withheld the four folders in full. Each contributes zero to the local export mean. We supplied no placeholder files. The organizer may rescore the exports.

| Development source | Revision |
|---|---|
| G7 executable | `df18a7b3afadd9ebb828f692256043a50ffd3fd0` |
| Astra High · two exported routing tasks | `b3bbf71cafbb4edc397a23decc69fc385c029c79` |
| Astra XHigh · 23 other exports | `3368bebb9cb8ded198fb465dcd2f5925be3839cd` |

The release changes the README and [submission.yaml](submission.yaml) relative to development. The executable source is unchanged. The single declared model is `google-cloud/gemini-4-neon`. Automatic effort requests High for a detected generator requirement and XHigh otherwise. The gateway determines the effective effort.

## Reproduce the entry

Check out the [official Kit at 40357c9](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3) alongside this repository. From the Kit root, inspect the entry and exports.

```sh
uv run python -m kit validate ../farrz-ple
uv run python -m kit artifacts ../farrz-ple
```

The next commands require Docker and a configured evaluation proxy. They may incur model charges. Keep credentials outside the repository. Use a fresh output directory to preserve the supplied artifacts.

```sh
uv run python -m kit check ../farrz-ple --cancel-test --env-file ../local.env
uv run python eval/run.py ../farrz-ple --tasks data-hall-mep-routing-offset --trials 1 --attempts 1 --no-export --out ../local-run --env-file ../local.env
```

The local protocol rehearsal used simulated replies. Live sponsored evaluation remains unverified.
