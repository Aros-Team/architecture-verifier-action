# ADR inspector

Policy:

```yaml
- id: EXAMPLE-005
  title: Local-first data ownership decision is accepted
  severity: warning
  verification:
    strategy: adr
    inspector: adr
    params:
      decision: ADR-0001
      required_status: Aceptado          # default: Aceptado
      required_sections:                 # optional override
        - Contexto
        - Decisión
```

## Where ADRs live

ADRs are read from the **architecture repository** (never the consumer
target), under `decisions.directory` from `architecture.yaml` (default
`decisions`). The directory must stay inside the architecture root. Markdown
files are walked recursively (case-insensitive `.md`, symlinks skipped).

## Matching and parsing

- A file matches when a heading `# ADR-0001: <title>` exists outside fenced
  code blocks (backtick/tilde fences). `<title>` must be non-empty; the
  decision ID must match exactly.
- `- **Estado:** Aceptado` is parsed from the body outside fences. Variants
  such as `- **Estado**: Aceptado`, `* **estado:** aceptado` and extra spacing
  are accepted; comparison with `required_status` is case-insensitive and
  whitespace-trimmed. Backticks around the value are stripped.
- Level-2 headings `## <Section>` outside fenced code blocks are collected;
  comparison is case-insensitive with collapsed internal whitespace. Trailing
  `#` and `:` are stripped.
- Default required sections:
  `Estado`, `Contexto`, `Problema`, `Decisión`,
  `Alternativas consideradas`, `Consecuencias`,
  `Reglas o restricciones derivadas`, `Referencias relacionadas`.
- Default `Estado` is satisfied by either a `## Estado` heading **or** the
  metadata `- **Estado:** ...` line (the template uses the metadata form).
  Custom `required_sections` replace the defaults entirely; the `Estado`
  metadata shortcut still applies only when `Estado` is among them.

## Results

| Situation | Result | Diagnostics / evidence |
| --- | --- | --- |
| One matching ADR, status matches, all required sections present | `PASS` | `decision`, `file`, `status`, `required_status`, `sections`, `required_sections`, `missing_sections: []` |
| Status differs or is missing | `FAIL` | `violations` includes `required_status_mismatch` (`expected`, `actual`) |
| Required section missing | `FAIL` | `missing_sections` and `violations` `missing_sections` |
| Decision not found (or decisions directory missing) | `FAIL` | `reason: adr_not_found` + `searched_directory`/`files_searched`, or `decisions_directory_missing` |
| File(s) named for the decision lack a valid heading | `NOT_VERIFIABLE` | warning `PARSE_ERROR`, `unverified` reason `adr_parse_error` |
| More than one file defines the same heading | `NOT_VERIFIABLE` | warning `PARSE_ERROR` listing files, evidence `ambiguous_files` |
| Unreadable/non-UTF-8 ADR file or unreadable directory | `NOT_VERIFIABLE` | warning `PARSE_ERROR` |
| `decision` missing or params invalid | `NOT_VERIFIABLE` | error `MODEL_VALIDATION_ERROR` (exit 2) |

Malformed ADR files are not silently treated as missing decisions: name-based
candidates (`ADR-0001*.md`) with missing/malformed headings are parse errors
so the rule becomes `NOT_VERIFIABLE` with a diagnostic. ADR content is parsed
as text only; nothing is executed.
