# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 0.7.x   | Yes       |
| < 0.7   | No        |

## Reporting a vulnerability

Open a private security advisory on GitHub
(<https://github.com/Aslan008/lmtrust/security/advisories/new>) rather than a
public issue. Please include the version, a minimal reproduction, and what an
attacker gains. Expect an initial response within a week.

## What this tool does with your code

LMTrust is a local analysis tool, but it is not inert. Be deliberate about
which of the following you accept before running it.

### 1. Your source code leaves the machine

`analyse`, `audit`, `polish`, `heal`, `generate` and `run` send the source you
point them at to whichever OpenAI-compatible endpoint you configure
(`--base-url`, default `api.openai.com`). The full file body is included in the
prompt — there is no local redaction.

Consequences worth stating plainly:

* Do not point it at code you are not allowed to send to that endpoint.
* Point `--base-url` at a local model (Ollama, LM Studio) if the code must stay
  on the machine.
* `--offline` and the heuristic audit (`lmtrust audit --offline`, or `audit`
  with no credentials) never send anything: they are static AST analysis.
* `CacheProvider` writes prompts and responses to `.lmtrust_cache/` on disk.
  That directory contains your source code — exclude it from version control
  and from backups you do not control.

### 2. `prove` executes the code it finds

Formal verification imports the spec modules (`spec_*.py`, `verify_*.py`) it
discovers under the target path in order to call their `prove_*` / `verify_*`
functions. Importing a module runs it, including import-time side effects.

Therefore `lmtrust prove` **refuses to import spec files unless you pass
`--trust-specs`** (or set `LMTRUST_TRUST_SPECS=1`). Without the flag it lists
the files that would have been executed and exits non-zero.

Treat `lmtrust prove <some-cloned-repo>` the same way you would treat
`python <some-cloned-repo>/setup.py`. On a CI runner this matters more than on
your workstation, because the runner holds tokens.

### 3. Subprocess execution

`verify` shells out to mutation-testing tools (`mutmut`, `dotnet-stryker`,
`cargo-mutants`, `mull`) found on `PATH`. `run`/`generate` execute generated
test files through `pytest` in a temporary sandbox directory. Generated tests
are model output: they are untrusted code. They run with the same privileges as
the `lmtrust` process — the "sandbox" is a temp directory, not an OS-level
isolate. Do not run LMTrust as root, and prefer a container or a throwaway
checkout when processing code you do not control.

### 4. `heal --apply` rewrites source in place

`lmtrust heal <file> --apply` writes a model-proposed patch over your file after
syntax validation. Use version control. There is no automatic rollback beyond
the retry loop.

## Not in scope

* Malicious model endpoints returning hostile patches. LMTrust validates syntax
  (and optionally runs a PoC in a temp dir) but cannot tell whether a
  semantically valid patch is safe.
* Prompt injection from analysed source: a comment telling the model to
  exfiltrate secrets is not something the tool currently defends against.
* Findings being wrong. A missed or false-positive defect is a quality issue,
  not a vulnerability.
