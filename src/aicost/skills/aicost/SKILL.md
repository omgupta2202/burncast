---
name: aicost
description: Forecast AI inference and infrastructure costs from a repository or product brief, simulate traffic, or compare cost optimizations using the aicost CLI. Use for prospective estimates, not live billing or tracing.
---

Run the installed `aicost` CLI at the project root. For an existing project run `aicost scan`. For a new idea use `aicost plan` and the user's brief. For a savings review with an existing plan run `aicost optimize` and inspect the most expensive items. If the plan is missing, start with a scan.

Carry out the analysis described by the CLI. Check the actual code beyond its candidate index. Trace routes through wrappers, configuration and workers in any language. Keep estimates read-only with respect to the application. Preserve user overrides and prior scenarios. For a scan or brief, write `.aicost/plan.json` and run `aicost report`. For optimization, preserve the baseline, write `.aicost/optimized.json` and run `aicost report .aicost/optimized.json`. Correct validation errors before presenting results. Use `aicost guide` for the plan contract and `aicost catalog` for exact units. Do not use a remote provider unless requested.

Return the local HTML path, monthly scenario range, important assumptions, any unpriced costs, and the largest testable saving. Explain what is proposed versus supported by code. Never claim exhaustive coverage from pattern matches.
