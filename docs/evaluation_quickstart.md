# Evaluation in one page

One command runs everything: the conditions, the seeds and the scoring.

## What gets compared

| Condition | What is different | Question |
|---|---|---|
| **A** | nothing: the full system | the headline result |
| **B** | no investigation step | does checking the cause on the data help? |
| **D1** | temperature 0.0 | are the answers stable? |
| **D2** | temperature 0.7 | does more randomness help or hurt? |

Each condition runs with 3 seeds (42, 43, 44) on a list of incidents:

- **dev** (`evaluation\dev.txt`, 4 incidents): for trying things and fixing bugs;
- **held-out** (`evaluation\heldout.txt`, 8 incidents): the reported numbers, run once.

## The three steps

Run these from `E:\Aishwarya work\Saferesolve_1`, with Docker and Ollama running.

**1. Dev run and score** (about 2 hours; the passphrases are asked for once):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -Fresh
```

**2. Read the result:** `eval\dev\report\report.md`. If it looks right, commit your code.

**3. Held-out run and score** (about 3 hours; once, at the end):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -Heldout -Fresh
```

The report is `eval\heldout\report\report.md`.

## Useful variations

| I want to… | Command |
|---|---|
| continue after a stop | the same command again, without `-Fresh` (finished runs are skipped) |
| score again without running | `scripts\eval.ps1 -ScoreOnly` (add `-Heldout` for the held-out set) |
| run only some conditions | `scripts\eval.ps1 -Conditions A,B` |
| a quick check with one seed | `scripts\eval.ps1 -Conditions A -Seeds 42` |
| evaluate one demo incident (e.g. SFBENCH_53) | `scripts\eval_demo.ps1` (results and report in `eval\custom\`) |
| see the ground-truth description in the report | `scripts\eval.ps1 -Fields` lists the label fields, then `scripts\eval.ps1 -ScoreOnly -CauseField <name>` |

Every command starts with `powershell -NoProfile -ExecutionPolicy Bypass -File`.

## What is in the report

- **Results table:** for each condition, the success rate, class and root accuracy, detection, consistency across
  seeds, tokens and time, with the always-escalate baseline for comparison.
- **Outcome mix:** how many runs closed correctly, diagnosed wrongly, escalated correctly, and so on.
- **Against condition A:** wins, losses and ties on the same incident and seed. This shows what each change did.
- **Diagnoses and Causes:** SafeResolve's answer next to the ground truth, for every run.

## Rules

- Fix things only after **dev** runs. After the held-out run, do not change the code.
- `-Fresh` deletes only that split's results (`eval\dev` or `eval\heldout`), never the other one.
- The ground truth is read only by the scorer, in its own container. SafeResolve never sees it.

Details: [Evaluation runner](evaluation_runner.md) · [Scoring](scoring.md) · [Evaluation plan](evaluation_plan.md).
