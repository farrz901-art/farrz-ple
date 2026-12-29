# farrz-ple

An engineering agent for the PLE Kit. Run with the provided submission.yaml. The evaluation environment supplies the model endpoint. No local gateway is required in competition.

## Origin

This branch starts from farrz-ple c3c8d09, built on Google Research PLE [custom-openai](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3/sample_submissions/custom-openai). The native bridge, Responses transport, engineering probes and output contract remain in use.

The runtime incorporates code from [Veritas PLE v2.5 by Omar Mohamed](https://github.com/omar7550/veritas-ple/tree/49e54970f36126b6e6391a114947218da64dd4b3) through the local farrz-ple R2 fork ab2a344. Both sources use the Apache License 2.0. See LICENSE. The exported task results in this entry were produced by our development runs. No upstream contest results are included.

We imported the author and peer loops, prompts, tool schemas, context and image budgets, MCP discovery, effort and request handling, generator detection, and finalization logic. The adapter runs the R2 preview compressor in the harness so that raster previews work without Pillow in the task container. We retained native version checks and incomplete-summary handling. For supported application actions the author tracks returned record IDs and explicit state changes until a matching readback. Other actions need manual verification by the solver. Reading an unrelated record does not verify an edit. The native preflight supplies findings and checked paths to the R2 gates.

## Interface

The author has seven native tools. Bash runs calculations. read_file, write_file and edit_file handle incremental work. inspect_drawing searches or renders drawings. audit_deliverables opens the files on disk. finish repeats the checks and can return the work for correction. Application tools are published directly when possible. Large schemas use mcp_find and mcp_call.

An independent review has a separate conversation and receives the brief, author summary, candidate paths and audit findings. It can check files, images and application data or run calculations. The shared shell has no enforced read-only sandbox. File identity is checked again after review. The author owns revisions.

The automatic checks cover detectable file, citation and geometry defects. IFC screening groups modeled systems or infers groups from labels. It reports possible splits and detached endpoints within a 250 mm search radius. Use ple route MODEL.ifc for this screen or add MAP.json for checks with explicit source, relay, target and gap definitions. Neither mode verifies flow or the completeness of the input list. Scripts must independently verify design requirements. The reviewer can miss facts and the automatic checks cannot establish full compliance.

## Revision checks

The author can pass check_script and sources to audit_deliverables. The script runs only on that explicit request in the task container, with no arguments, from the workspace and with a 60 second limit. It should read the saved outputs and governing files, exit zero and end stdout with a JSON object such as {"passed": true, "detail": "Peak 32 kW at 09:00 against a 35 kW rating in sheet B"}. Use false for a failed check. The author controls the script, so this records its stated evidence without proving coverage or independence. A later change to the listed sources, script or outputs invalidates that evidence. The final audit compares versions without automatically executing the author's check.

A consequential decision can trigger a focused read-only review of up to three investigation turns and a verdict within 120 seconds. The normal R2 review remains available for structured outputs and preflight warnings. A cited gap can be returned once for investigation. The review and readback rules guide the author and do not grant permissions. If an engineering summary is cut off, the agent rejects the partial summary and can offload large earlier visible replies in the task workspace.

## Development exports and privacy

The repository contains the scored outputs of 25 public development runs produced by our harness. We withheld four complete application-task folders after detecting private-key markers in database snapshots created by the official exporter. We have no confirmation that the embedded application state is safe to release. No replacement files or placeholder solutions were created. The evaluator assigns zero to the four missing folders. Summary statistics in the accompanying research report cover all 29 tasks and are labeled separately.

The development solver was GPT-6.3 Astra via a personal subscription. Local model-based grading used GPT-6.2 Sol Medium. Astra High generated the two routing outputs at b3bbf71cafbb4edc397a23decc69fc385c029c79. Astra XHigh generated the other 23 at 3368bebb9cb8ded198fb465dcd2f5925be3839cd. We used the first normally completed result for each included task except offset routing, for which we used a later normal run scoring 0.955621. These selections are independent of the first-normal-completion analysis.

The development harness source was df18a7b3afadd9ebb828f692256043a50ffd3fd0. The competition profile uses google-cloud/gemini-4-neon. The development and release trees differ in submission.yaml and this README. The executable source is unchanged. The harness requests High for explicit generator contracts and XHigh otherwise. The evaluation gateway determines the effective setting.

## Verification

Use the [official PLE Kit](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3). With this repository checked out as a sibling named farrz-ple, run the following from the Kit root. Docker and model connectivity are needed for the last command. Keep local credentials in an external environment file.

    uv run python -m kit validate ../farrz-ple
    uv run python -m kit artifacts ../farrz-ple
    uv run python -m kit check ../farrz-ple --cancel-test --env-file ../local.env

To run one public task independently with a configured evaluation proxy, use a clean checkout, an external environment file and a fresh output folder. This command can incur API charges and does not replace the shipped outputs.

    uv run python eval/run.py ../farrz-ple --tasks data-hall-mep-routing-offset --trials 1 --attempts 1 --no-export --out ../local-run --env-file ../local.env

The entry requires no personal subscription, private host or private data archive in the competition environment. The evaluator supplies the task, model credentials and endpoint.
