# farrz-ple

This README replaces the upstream documentation for this development fork.
See [LICENSE](LICENSE) for the original copyright notices and [CHANGELOG.md](CHANGELOG.md)
for local modifications.

Development harness for Physical-Engineering’s Last Exam. The initial configuration uses
`google-cloud/gemini-4-neon`, lean mode, high effort and a 120,000-token compaction threshold.
The Kit starts `serve.py`. The model endpoint and credentials come from the evaluation environment.

## Development baseline

`farrz-ple-b0` imports the engineering harness at revision
`13207d9dd32e9cf10ba69a363a2502e8851cad1f`.
No performance result has been measured for this checkout.

## Artifacts

Use a fresh checkout for evaluation. From the official Kit directory, run
`uv run python eval/run.py ../farrz-ple` only when a run has been authorized.
Inspect the resulting export with `uv run python -m kit artifacts ../farrz-ple`.
Keep each run's manifest and trajectory intact. Historical comparisons are separate from
the evaluated entry. Do not supply prior answers to the solver.
