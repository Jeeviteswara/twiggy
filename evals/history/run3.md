# Run 3: after the fixes for cases 37 and X5

Found later: case 5 is counted as a pass, but one reply stopped before asking for a yes. The real score is 43 of 45.

- 10: Hyderabad has no Chinese restaurant. Genie said only "No Chinese restaurants match" and offered nothing else.

Model: `gemini-3.5-flash-lite, gemini-3.1-flash-lite`. Run on 23 Dec 2026.

| Measure | Result |
|---|---|
| Task success | 44 of 45 (98%) |
| Cases with a constraint violation | 0 |
| Cases that could not run (model errors) | 0 |
| Average tool calls per case | 2.4 |
| Time per message | median 7.3s, slowest 5% from 17.0s |
| Tokens per case | 8,523 in, 99 out |
| Cost per case at the paid rate | $0.0028 ($0.126 in total) |

| Case | Request | What went wrong |
|---|---|---|
| 10 | chinese food, I am allergic to soy | neither explained nor offered an alternative |
