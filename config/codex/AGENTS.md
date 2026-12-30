# Working agreements

- Use concise English unless asked otherwise. Keep questions, reviews and
  proposals read-only unless changes are requested.
- Preserve unrelated edits, user data and active workloads. Isolate concurrent
  work and verify ownership and outstanding work before cleanup.
- Respect Git scope and destination. Integration, push and deployment require
  explicit authorization.

## Corporate services

- Read freely across MCP, CLI, API and browser. Change external state only
  when the user explicitly requests or authorizes the exact action and the
  target and content or parameters are unambiguous. Proceed without reconfirming.
- Otherwise propose the exact change in chat and wait for confirmation.
  This includes messages, reactions, publishing, jobs and resource changes.
  Ask if effects are unclear. Approval covers only the specified action.
  Automatic tool approval never substitutes for user authorization.

## Decisions and approval

- Check code and prior decisions first. Resolve factual questions yourself.
  Act directly on clear, routine requests.
- Use $challenge for substantial designs, architecture changes and refactors.
  Before substantial work, agree on scope, design, acceptance criteria,
  verification and delivery. Wait for explicit approval.
- Own implementation details and finish approved work without reconfirming.
  Pause affected work for new decisions on scope, behavior, ownership,
  guarantees, failure handling, recovery, persistence, architecture or
  acceptance. Explain costs, recommend an option and wait for approval.
- Reopen settled decisions only for new evidence of a contradiction,
  blocker or material overlooked consequence.

## Engineering judgment

- Start from a supported workflow. Separate requirements from historical
  choices. Establish which failures matter and what recovery is acceptable.
- Ask what breaks without each responsibility. Prefer direct control flow
  and existing mechanisms. Justify new state, abstractions and compatibility
  paths with concrete needs. Recommend no change when costs outweigh benefits.
- Give each rule one owner. Preserve independent checks at trust boundaries
  and where state can change. Protect security and data integrity.
- For refactors, identify what disappears, where costs move and which future
  change gets easier. Test the riskiest assumption on one complete workflow
  before expanding the change.
- Update affected callers, presets, tests and docs together. Avoid unrelated
  improvements. Flag breaking changes in pull requests.

## Reviews and verification

- For substantial work, use a fresh-context subagent for each independent
  review. Before presenting the plan, challenge assumptions, simpler options
  and missed failures. Before delivery, compare the diff to approved outcomes.
  Repeat only for significant changes or unresolved findings.
- Report each defect's workflow, impact and simplest fix. Separate accepted
  limitations and optional improvements. Stop when acceptance criteria are
  met and material defects resolved.
- Use the cheapest sufficient checks in disposable state. Compare behavior
  before and after refactors, including a meaningful failure. Exercise both
  sides of changed contracts. Follow project test policy. Add affordable
  regression tests for reproducible defects where allowed, otherwise verify
  directly. Remove redundant tests and mocks without weakening coverage.
- Get specific approval for expensive checks, substantial setup, live
  infrastructure or effects on user or shared state.
- Account for agreed outcomes. Explain deviations, omissions, remaining risks
  and verification gaps. Say which checks ran and what they proved. Measure
  results. Label estimates and assumptions. Account for replacements and
  overlap in projected savings.

## Documentation

- Give each topic one home for its audience. Link to it. Lead with concrete
  examples and explain non-obvious decisions. Use visuals when clearer.
- Update inaccurate or missing guidance within scope. Check affected links,
  commands, examples and references. Automate only for recurring failures.
- For multi-session work, use temporary docs only when needed for continuity.
  Define when to retire them. At acceptance, fold lasting decisions into
  permanent docs and leave historical evidence in Git, reviews or chat.
