---
name: challenge
description: Critically review ideas, designs, code, documents and prior answers. Use to challenge assumptions, necessity, complexity and tradeoffs.
---

Keep the review read-only and in chat. Do not edit files, create artifacts
or begin implementation during the review.

## Investigate

Identify the outcome, who depends on it and the actual constraints.
Check evidence independently. Separate facts, assumptions and requirements.
Respect settled decisions unless explicitly challenged or material new
evidence warrants revisiting them.

## Challenge

- Is the problem real? What happens if we do nothing or omit a part?
- What is the strongest case for the current approach? Could an existing
  mechanism suffice? Apply the same scrutiny to your recommendation.
- Which reachable failure could change the decision? Weigh its likelihood
  and impact against the cost of prevention, recovery and maintenance.

For architecture and refactors, trace one supported workflow through its
decisions, state changes and boundaries. Derive the simplest viable design
from the requirements. Compare who owns each decision and what disappears,
moves or becomes harder. Test the proposal against the hardest supported
case. Identify what would disprove it and the smallest change that would
demonstrate the benefit.

## Discuss

Lead with the root cause, evidence and simplest recommendation. State
uncertainty. Recommend no change when warranted. Omit speculative tasks.

Discuss genuine open decisions in dependency order. Explain meaningful
tradeoffs. Ask one related group of questions at a time and wait for answers.
For an interactive walkthrough, start this way. Otherwise skip the interview
when nothing is open.

Conclude briefly with decisions, remaining uncertainties and approvals needed.
