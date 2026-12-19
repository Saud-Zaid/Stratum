# The Jev decision gate (optional)

The `proposal-critique-gate` skill ends each design decision at a gate. Without Jev, the gate is a second written critique recorded in the decision ledger (`AI-Agent/state/ledger/`; refer to a row by the first 12 hex digits of its `content_hash`, since the numeric id is local to one device). With Jev, the agent asks [Jev](https://openrouter.ai/typesafe/jev-1.14), a decision model made by [TypeSafe](https://docs.typesafe.ai), a typed question and records its answer and a `state_hash` fingerprint. Stratum ships both pieces: the client `AI-Agent/scripts/jev_client.py` and the server `AI-Agent/scripts/jev_mcp.py`.

## Setup

**You need one key: an OpenRouter API key.** Jev is reached through OpenRouter's Decisions API (`POST https://openrouter.ai/api/alpha/decisions`), billed to your OpenRouter account. There is no separate TypeSafe key.

1. Create a key at [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys) and add credits to your account.
2. Install the optional libraries:

   ```sh
   uv sync --locked --no-dev --no-editable --extra jev
   ```

3. Put the key in your shell, never in the vault:

   ```sh
   export OPENROUTER_API_KEY="your-key"                # macOS / Linux: add the line to ~/.zshrc or ~/.bashrc
   ```

   ```powershell
   setx OPENROUTER_API_KEY "your-key"                  # Windows: then open a new terminal
   ```

4. Check that it works:

   ```sh
   .venv/bin/python AI-Agent/scripts/jev_client.py jev_check '{"state":"The file count is 3.","question":"Is the file count greater than 2?","if_true":"count above 2","if_false":"count 2 or less"}'
   ```

   A working setup prints JSON with `"noul"` close to `1` and a `cost_usd`. On Windows use `.venv\Scripts\python.exe`, and in PowerShell wrap the JSON in single quotes.

## Good to know

- **Model.** The server is pinned to `typesafe/jev-1.14` so that confidence thresholds stay stable. To try another release, set `JEV_MODEL`, and treat the change as a decision of its own.
- **Cost.** A question costs about `0.00001` to `0.00003` USD (measured on `jev-1.14`).
- **What leaves your machine.** Everything in a question (the question, the options and the evidence: file paths, numbers and note text) goes to OpenRouter and to the model provider. Do not put secrets or private notes in the evidence.
- **The key stays out of the vault.** The commit gate's secret scan rejects a commit that contains an OpenRouter key.
- **Alpha API.** OpenRouter marks the Decisions API as alpha, so its shape may change.
- **Another server.** Set `JEV_MCP_PATH` to run a server other than the shipped one.

**Asking Jev well.** One question asks about one thing and fits in one sentence of at most 40 words (the client warns when it does not). Write each option's criterion in terms that can be seen in the evidence, not as an opinion, and never hint at the answer you want. Give a gate at least three pieces of evidence from disk. A refusal or an error from Jev is never a pass.

## Calibrate before you rely on it

A high confidence does not prove that a question tells right from wrong: an empty file can pass a badly worded question at 0.99. Before an agent relies on a question it asks Jev **more than once** (a check that runs on every note, every task or every release), calibrate it on cases from your own work:

1. Write the question's exact wording in `AI-Agent/config/jev-questions.yaml` (the shipped example `evidence_supports_claim` shows the format).
2. Label cases for it in its case file under `AI-Agent/config/jev-golden/`: passes, fails, and **deceptive** fails that look like passes. Label each case by what is true, not by what you expect Jev to say.
3. Check the files and see the cost, then run it:

   ```sh
   .venv/bin/python AI-Agent/scripts/jev_calibrate.py          # checks the files and prints the plan; sends nothing
   .venv/bin/python AI-Agent/scripts/jev_calibrate.py --run    # asks Jev for every case (paid calls)
   ```

A question is usable when it has **no false accept** (no fail case passed) and rejects at most 15% of the pass cases. It reports `PROVISIONAL` until it has at least 29 deceptive cases, the number needed to certify that false accepts stay under 10% (Neyman-Pearson umbrella threshold, Tong, Feng and Li 2018). Any change to the wording, the criteria, the threshold or the model makes it a new question, so calibrate it again; the tool refuses a registry whose model differs from the server's. The cases are your own data, and they go to OpenRouter like any other question. A one-off gate (`jev_gate` in the `proposal-critique-gate` skill) is not calibrated this way; it follows the skill's confidence and thin-margin rules.

Back to the [README](../README.md).
