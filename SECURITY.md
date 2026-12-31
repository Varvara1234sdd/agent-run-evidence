# Security Policy

## Scope and Posture

`agent-run-evidence` is an offline-first, standard-library-only command-line tool and Python library. By design, it:

- makes **no** network requests;
- requires **no** API keys, credentials, or cloud accounts;
- reads only the JSON input file(s) explicitly passed by the caller;
- executes no external processes or shell commands.

## Reporting a Vulnerability

Report suspected vulnerabilities privately using [GitHub private vulnerability reporting](https://github.com/Varvara1234sdd/agent-run-evidence/security/advisories/new). Avoid public disclosure of sensitive details.

Please **do not** include personal data, credentials, or private run logs in any bug report or example fixture.

## Safe Usage Notes

- The file loader rejects invalid UTF-8, duplicate JSON object keys at every depth, non-standard JSON constants (`NaN`, `Infinity`, `-Infinity`), excessive nesting depth, and inputs exceeding the default 32 MiB ceiling (`DEFAULT_MAX_BUNDLE_BYTES`).
- Treat untrusted JSON inputs carefully and apply OS-level resource limits when processing untrusted inputs in batch pipelines.
- This tool validates **structural and temporal consistency** of reported run evidence. It does **not** perform cryptographic verification or attest that an agent performed the work, nor does it scan referenced artifacts for secrets or malware.
