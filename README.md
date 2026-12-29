# farrz-ple

**Run an engineering agent on a PLE task.** Give the agent a project brief and drawings through the [Physical-Engineering’s Last Exam Kit](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3). It can write calculation scripts, inspect files and geometry, and revise a design after review. The Kit starts the agent, provides an isolated workspace and grades the handoff.

[Run one task](#run-one-task) · [Read the result](#read-the-result) · [Change the setup](#change-the-setup) · [Troubleshooting](#troubleshooting) · [How it works](#how-a-design-reaches-the-evaluator) · [Results](#development-results) · [MEP reruns](#same-harness-different-routes) · [Credits](#implementation-and-credits) · [License](LICENSE)

| Start here | What you need |
|---|---|
| Inspect an existing run · [final response](artifacts/data-hall-mep-routing-offset/final_message.md), [IFC generator](artifacts/data-hall-mep-routing-offset/files/app/files/dc_model__hall_seed005_d100__mep_routing/output/solution.py) | A browser. This is an archived GPT-6.3 Astra run. |
| [Check the entry](#1-check-the-entry) | Git and uv. No model account or dataset access. |
| [Generate and grade a fresh design](#2-connect-a-model) | Docker, Harbor, dataset access and a model endpoint. Model calls may incur charges. |

**Version.** The [frozen competition entry](https://github.com/farrz901-art/farrz-ple/tree/ple-g7-final) targets `google-cloud/gemini-4-neon`. The commands below pin that commit and the matching Kit. SIWC was used for our development experiments only. You do not need our subscription or any private code to use the entry.

## Run one task

The example routes overhead services in a data hall with an offset structural grid. The agent writes a Python generator for an IFC building model. A program grades this task, so you can try it without configuring an LLM judge.

### 1. Check the entry

Use Bash with [Git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/). On Windows, use WSL 2 with Docker Desktop integration and keep both clones under your Linux home directory. Start in a fresh directory.

```bash
mkdir -p ~/ple-demo
cd ~/ple-demo
git clone https://github.com/farrz901-art/farrz-ple.git
git -C farrz-ple switch --detach ple-g7-final
git clone https://github.com/google-research/ple.git
cd ple
git switch --detach 40357c967e22240509792623c54ffd4a61e044d3

uv run python -m kit validate ../farrz-ple
uv run python -m kit artifacts ../farrz-ple
```

Run the remaining commands **from `~/ple-demo/ple`**. Expect the entry name `farrz-ple` and 25 usable exports. [Four folders were withheld](#what-is-in-this-submission). The Kit may also flag changes to `README.md` and `submission.yaml` since the development runs.

### 2. Connect a model

Start [Docker](https://docs.docker.com/engine/install/) with Linux containers. Install the Kit’s task runner and confirm that the shell can find it.

```bash
docker info >/dev/null
uv tool install harbor==0.20.0 --with websockets
export PATH="$(uv tool dir --bin):$PATH"
harbor --version
```

Choose **one** proxy setup. Keep the same Bash session for the next steps.

**A. Use the Kit’s Vertex AI proxy.** You need the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install), OpenSSL and a billed Google Cloud project with Vertex AI enabled and access to Gemini 4 Neon. The generated key authenticates local clients to the proxy. Google Cloud uses your application default credentials.

```bash
gcloud auth application-default login
read -rp "Google Cloud project ID: " VERTEXAI_PROJECT
export VERTEXAI_PROJECT
export MODEL_PROXY_KEY="$(openssl rand -hex 24)"
export MODEL_PROXY_URL=http://localhost:4000
kit/model_proxy/start.sh &
PROXY_PID=$!
```

Wait for the server to finish starting. The [Kit launcher](https://github.com/google-research/ple/blob/40357c967e22240509792623c54ffd4a61e044d3/kit/model_proxy/start.sh) listens on all interfaces by default. Keep port 4000 on a trusted network and restrict inbound access.

<details>
<summary><strong>B. Use an existing proxy</strong></summary>

It must serve `gemini-4-neon` with streaming OpenAI Chat Completions, tool calls and image inputs. Use the proxy root URL, for example `http://localhost:4000`. The Kit supplies the API path to the container.

```bash
read -rp "Proxy URL: " MODEL_PROXY_URL
read -rsp "Proxy key: " MODEL_PROXY_KEY
echo
export MODEL_PROXY_URL MODEL_PROXY_KEY
```

</details>

Keep credentials out of Git. The Kit also accepts `--env-file` for a private file outside both repositories. See the [model setup guide](https://github.com/google-research/ple/blob/40357c967e22240509792623c54ffd4a61e044d3/docs/models.md).

### 3. Test the connection and run the task

**Both the connection check and the task run can spend model credits.** The first builds the container and exercises the model, WebSocket, file tools, MCP and cancellation. The Kit launches [serve.py](serve.py) for you.

```bash
uv run python -m kit check ../farrz-ple --cancel-test
```

After the check passes, accept the [dataset terms](https://huggingface.co/datasets/google/physical-engineerings-last-exam) and create a [Hugging Face read token](https://huggingface.co/settings/tokens). The first run downloads task files and may build several Docker images.

```bash
read -rsp "Hugging Face read token: " HF_TOKEN
echo
export HF_TOKEN
RUN_DIR="$(mktemp -d "$HOME/ple-demo/offset.XXXXXXXX")"
echo "$RUN_DIR"
uv run python eval/run.py ../farrz-ple \
  --tasks data-hall-mep-routing-offset \
  --trials 1 --attempts 1 --no-export --out "$RUN_DIR"
```

`--tasks` selects one task. Omitting it selects all 29. `--trials 1` runs one task at a time. `--attempts 1` prevents a second full trial after an evaluator fault. These flags impose no spending cap. `--no-export` keeps new files in the run directory and leaves the repository’s archived outputs untouched.

## Read the result

```bash
uv run python - "$RUN_DIR/results.json" <<'PY'
import json, sys
from pathlib import Path
result = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for task in result["tasks"]:
    print(task["id"], task["status"], "measured", task["measured"],
          "score", task["score"], "tokens", task.get("tokens"))
PY
```

| Under `$RUN_DIR` | What to look for |
|---|---|
| `results.json` | A measured score of zero is a graded result. If `measured` is false, inspect the trial before retrying. |
| `artifacts/data-hall-mep-routing-offset/files/` | Look for `solution.py` under the exported workspace. The grader runs the generator to create the IFC. |
| `artifacts/data-hall-mep-routing-offset/trajectory.json` | Optional local log of agent actions and tool responses. Keep it private because it can contain the task brief. |
| `attempt1/harbor.log` | Check setup failures, container startup and grading progress. |

If you started the proxy in option A, run `kill "$PROXY_PID"` when finished. Clear the session credentials with `unset HF_TOKEN MODEL_PROXY_KEY`.

## Change the setup

- **Another task.** Replace the task ID with one from the [dev task list](https://github.com/google-research/ple/blob/40357c967e22240509792623c54ffd4a61e044d3/eval/README.md). Use a fresh `RUN_DIR` for every run. For a local dataset copy, add `--tasks-dir /path/to/tasks` pointing at the parent of the task folders.
- **Judge.** Tasks marked `rubric` or `checks-judge` need a judge. With the supplied proxy the Kit defaults to `claude-opus-5-5`. For a separate OpenAI-compatible judge, set `JUDGE_BASE_URL`, `JUDGE_API_KEY` and `JUDGE_MODEL` together. This is separate from the agent’s internal review.
- **Harness behavior.** For experiments, create a branch with `git -C ../farrz-ple switch -c local-experiment`. Edit the `env` block of [submission.yaml](submission.yaml) and commit the change before running `kit check` again. For example, add `ENABLE_PEER_REVIEW: "0"` to disable the internal reviewer. This leaves benchmark grading enabled.

## Troubleshooting

| Symptom | First check |
|---|---|
| `harbor` missing or wrong version | Run `uv tool list` and verify the shell uses Harbor 0.20.0 with websockets. |
| Proxy connection refused or model unknown | Wait for startup, verify the URL and key, and check that Docker can reach the service and that the proxy exposes `gemini-4-neon`. |
| Dataset access denied | Confirm the account that issued `HF_TOKEN` accepted the dataset terms. |
| Kit reports dirty files or disabled symlinks | Check `git -C ../farrz-ple status`. On Windows clone with Linux Git under WSL 2. |
| Output directory already exists and contains files | Create a fresh empty directory outside the entry. Keep the old run for diagnosis. |

Our local Docker rehearsal used simulated model replies. We verified the connection protocol and a measured result on the offset task with an intentionally empty model. Live sponsored evaluation remains unverified.

## Development results

G7 is our development evaluation of this harness.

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

### Same harness, different routes

**Both GPT models scored zero on their first offset run with a completed review. Each later exceeded 0.95.** We reran `data-hall-mep-routing-offset` via SIWC at High effort. Each model kept its own fixed configuration. Both used the same G7 Python code and dependencies.

The table includes all seven runs that completed both solving and review. Wave IDs match the [routing records](https://github.com/farrz901-art/Ple-Freehand-farrz/blob/f4b47377bbcd0e78a92ce63267bd6a06f63e37e3/data/routing.csv). Six other attempts ended during solving or review. Power gap measures how close the electrical supply route came to the service entry used for grading. The limit is **2,500 mm**.

| Solver | Wave | Power gap | Total route length | Connectivity | Kit score |
|---|---:|---:|---:|---|---:|
| GPT-6.3 Astra | 4 | 2,800 mm | 184.2 m | Fail (power) | 0 |
| GPT-6.3 Astra | 6 | 3,350 mm | 225.3 m | Fail (power + cooling) | 0 |
| GPT-6.3 Astra | 7 | 836 mm | 253.8 m | Pass | **0.686246** |
| GPT-6.3 Astra | 10 | 1,930 mm | 152.4 m | Pass | **0.955621** |
| GPT-6.2 Sol | 1 | 2,770 mm | 261.7 m | Fail (power) | 0 |
| GPT-6.2 Sol | 3 | 4,430 mm | 241.2 m | Fail (power) | 0 |
| GPT-6.2 Sol | 4 | 1,950 mm | 142.6 m | Pass | **0.958457** |

**What changed between runs?** All seven designs used the 12.47 m entry dimension on the west wall and had zero hard clashes. The [grader’s reference entry differed from the drawing](https://github.com/farrz901-art/Ple-Freehand-farrz/blob/f4b47377bbcd0e78a92ce63267bd6a06f63e37e3/RESEARCH.md#geometric-sensitivity). It used a point about 4.91 m along that wall. Four routes failed the power entry check, and one of those also failed the cooling entry check. Sol’s power route missed the limit by 270 mm in wave 1 and cleared it by 550 mm in wave 4.

The harness also leaves modeling decisions to the solver. In wave 7 Astra drew 32 physical pipe connections to 16 cooling units. In [wave 10](artifacts/data-hall-mep-routing-offset/final_message.md) it represented those branches as logical connections in the building model. Both designs passed connectivity, but the grader counted 253.8 m of routing in one and 152.4 m in the other. Other design choices changed too, so we cannot isolate the effect of that decision on the score.

We saw substantial autonomy in how the GPT models interpreted the brief and built their routes. Gemini 4 Neon may behave differently. We have no matched Neon reruns to establish whether its scores vary less. We deliberately retried failures, so these seven runs cannot estimate the probability of success on a fresh attempt. The 29-task averages retain both initial zeros. The [published export](artifacts/data-hall-mep-routing-offset/) uses Astra wave 10.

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

Built on [Google Research's PLE sample](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3/sample_submissions/custom-openai) with substantial code from [Omar Mohamed's Veritas PLE v2.5](https://github.com/omar7550/veritas-ple/tree/49e54970f36126b6e6391a114947218da64dd4b3). Our FreeHand experiments motivated the revision checks.

| Source | Contribution |
|---|---|
| Google Research PLE, Apache 2.0 | Custom OpenAI example and task bridge underpin the native implementation at `c3c8d09`. |
| Omar Mohamed, Veritas PLE v2.5, Apache 2.0 | Via our local R2 fork `ab2a344` we incorporated author and peer loops, prompts, tool schemas, image and context budgets, application discovery, request handling, generator detection and finalization. |
| [Ple-Freehand-farrz](https://github.com/farrz901-art/Ple-Freehand-farrz) | Our FreeHand prototypes tested how to link checks to specific files and detect when edits invalidate earlier results. Those experiments informed the revision checks in farrz-ple. |
| farrz-ple | Integrated local file and geometry probes, extended generator recognition, tracked declared sources and output versions, added focused review and record-specific readback, and retained recovery from incomplete summaries. Preview compression runs on the harness side. |

All submitted outputs came from our own development runs. See [the FreeHand experiments](https://github.com/farrz901-art/Ple-Freehand-farrz/blob/main/EXPERIMENTS.md) for paired results and [the offline controls](https://github.com/farrz901-art/Ple-Freehand-farrz/blob/main/CONTROLS.md) for the tests behind these decisions.

## What is in this submission?

**Local export mean over 29 tasks · 0.469755.** The [artifacts](artifacts/) directory contains the original scored files and final messages from 25 Astra runs. We omitted the optional trajectories because they contain task briefs. We used first normal results except for offset routing, where a later normal attempt scored 0.955621. The comparison above keeps the earlier zero.

Four application exports contained private-key markers in database snapshots. We withheld the four folders in full. Each contributes zero to the local export mean. We supplied no placeholder files. The organizer may rescore the exports.

| Development source | Revision |
|---|---|
| G7 executable | `df18a7b3afadd9ebb828f692256043a50ffd3fd0` |
| Astra High · two exported routing tasks | `b3bbf71cafbb4edc397a23decc69fc385c029c79` |
| Astra XHigh · 23 other exports | `3368bebb9cb8ded198fb465dcd2f5925be3839cd` |

The release changes the README and [submission.yaml](submission.yaml) relative to development. The executable source is unchanged. The single declared model is `google-cloud/gemini-4-neon`. Automatic effort requests High for a detected generator requirement and XHigh otherwise. The gateway determines the effective effort.
