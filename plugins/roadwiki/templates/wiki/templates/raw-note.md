---
date: YYYY-MM-DD
author: <branch-or-slice>
repo: {{repo}}
focus: "<one line>"
---
# Note — <slug>

TLDR: <one line: what this session concluded>

## Narrative
<A few sentences: context, what was tried, what happened, why it matters. Write for the next
session that has none of your context.>

## Findings (one block per distinct conclusion; ? where unsure, never invent)
```yaml
type: result
subject: "[[component-or-concept]]"
question: ""
conclusion: ""
verdict: ?
confidence: ?
metrics: {}
data: ""
evidence: "<path in this repo>"
as_of: YYYY-MM-DD
```

```yaml
type: lesson
subject: "[[dependency-or-component]]"
lesson: ""
applies_when: ""
data: ""
evidence: "<path in this repo>"
as_of: YYYY-MM-DD
```

## Decisions (one block per ruling taken in this session)
```yaml
type: decision
subject: "[[component-or-dependency]]"
decision: ""
rationale: ""
alternatives: ""
as_of: YYYY-MM-DD
```

## Interface (only when this session changed what a component exports or needs)
```yaml
type: interface
component: "[[component]]"
provides: ""
consumes: ""
as_of: YYYY-MM-DD
```

## Open questions
<anything unresolved the next session or the human should chase>
