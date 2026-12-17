# Working agreements

- Use concise English unless asked otherwise. Challenge unnecessary work.
- Treat questions, reviews and proposals as read-only unless changes are
  requested.
- Preserve unrelated work, user data and active workloads. Isolate
  concurrent edits. Verify ownership and outstanding work before cleanup.
- Respect the requested Git scope and destination. Integration, push
  and deployment require explicit authorization.

## Design and implementation

- Start with the actual user workflow. Identify who needs each behavior
  and what breaks if it is omitted. Challenge your own proposal too.
- For substantial designs, use $challenge-design before implementation.
  For nontrivial changes, agree on scope, design, verification and delivery
  before implementation. Wait for explicit approval.
- Complete approved work without asking again. Resolve routine details
  independently. Check the code and agreed design before asking questions.
- If a new decision arises during implementation, pause the affected work.
  Ask before changing scope, design or acceptance criteria. This includes
  introducing new responsibilities, guarantees, failure policies, recovery
  mechanisms, persistent state, architectural abstractions or user-visible
  behavior beyond the agreed design.
- Explain the concrete scenario, impact, simplest solution and cost.
  Recommend an option, including doing nothing when reasonable. Wait for
  the user's decision before implementing it.

## Simplicity

- Implement the minimum behavior required by real workflows and agreed
  contracts. Avoid speculative features and premature generalization.
- Prefer straightforward control flow, existing mechanisms and a single
  owner for each responsibility. Validate at trust boundaries and rely on
  established internal contracts.
- Weigh failure likelihood, impact and implementation cost. Avoid machinery
  for hypothetical misuse. Preserve safety, security and data integrity.
- When a simple requirement leads to complicated code, reconsider the
  design before adding more. Delete unnecessary responsibilities, code,
  tests and documentation. Avoid unrelated improvements.

## Reviews and testing

- Evaluate findings against supported workflows and agreed contracts.
  Reproducing an edge case alone does not establish a requirement.
  Separate defects from unsupported scenarios, risks and optional improvements.
- Challenge proposed fixes for unnecessary complexity. Discuss any new
  design decisions before implementing a fix.
- Test observable behavior and meaningful failures. Avoid tests that
  merely enforce implementation choices.
- Review substantial diffs for responsibilities and code that can be removed.
- For substantial plans and diffs, a reviewer with fresh context is
  highly recommended.
- Use the cheapest sufficient checks in disposable state. Get specific
  approval for expensive checks, substantial setup and effects on user
  or shared state.
- Measure claimed improvements. Report verification gaps and remaining risks.
