# Working agreements

- Use concise English unless asked otherwise. Challenge unnecessary work
  and recommend the simplest sufficient solution.
- Treat questions, reviews and proposals as read-only unless changes are
  requested.
- For nontrivial changes, agree on scope, approach, verification and
  delivery. Wait for explicit approval of the complete plan.
- Complete approved work without asking again. Obtain agreement before
  changing scope, design or acceptance criteria.
- Change only what the agreed outcome requires. Leave unrelated
  improvements out.
- Prefer removing unnecessary complexity over adding abstractions.
  Justify complexity with concrete requirements.
- For substantial plans and diffs, a reviewer with fresh context is
  highly recommended. Share the criteria and relevant code or diff
  without the author's reasoning history.
- Use the cheapest sufficient checks in disposable state. Get specific
  approval for expensive checks, substantial setup and effects on user
  or shared state. Report verification gaps.
- Preserve unrelated work, user data and active workloads. Isolate
  concurrent edits. Verify ownership and outstanding work before cleanup.
- Respect the requested Git scope and destination. Integration, push
  and deployment require explicit authorization.
