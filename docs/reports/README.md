# Repository summary

One screen of what is actually measured in this repository. Every figure
below is read from a generated artefact; none of it is typed by hand, and
the generators are in `tools/reports/`.

## The three things worth knowing

| measure | current | detail |
|---|---|---|
| Backend Python statements | not measured here | `docs/reports/backend-coverage.md` |
| Frontend JavaScript statements | not measured here | `docs/reports/frontend-coverage.md` — narrow measurement, see that file |
| State-changing routes reached by the scenario matrix | 89.8% | `docs/scenarios/generated/README.md` |

## Frontend-Backend Template Matching

| metric | value |
|---|---|
| Frontend pages matched | 6/81 (7.4%) |
| Orphaned backend templates | 65 |
| Templates with missing frontend coverage | 64 |

See `docs/reports/frontend-backend-matching.md` for detailed cross-reference.

## Scenario matrix

| measure | count |
|---|---|
| generated | 2,634 |
| hand-written and audited | 40 |
| total | 2,674 |
| templates | 267 |
| code-derived axes | 84 |
| state-changing routes reached | 362/403 |

Families:

| family | scenarios |
|---|---|
| `clinical` | 1,181 |
| `financial` | 508 |
| `platform` | 541 |
| `rbac` | 404 |

## Why scenario count and coverage are different numbers

The matrix holds 2,674 scenarios and reaches
89.8% of the state-changing routes. Those two numbers are
not supposed to track each other, and the difference is deliberate: scenarios
multiply over a dimension, so a journey with a genuine five-value state
machine yields five scenarios while still touching one route. Conversely a
route can be reached by a single scenario. Counting scenarios to claim
coverage is the padding the matrix refuses to do, which is why every axis is
required to state what it changes and where its value comes from.

