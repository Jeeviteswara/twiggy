Model: `gemini-3.5-flash-lite, gemini-3.1-flash-lite`. Run on 23 Dec 2026.

| Measure | Result |
|---|---|
| Task success | 43 of 45 (96%) |
| Cases with a constraint violation | 0 |
| Cases that could not run (model errors) | 0 |
| Average tool calls per case | 2.2 |
| Time per message | median 5.2s, slowest 5% from 11.0s |
| Tokens per case | 7,791 in, 99 out |
| Cost per case at the paid rate | $0.0026 ($0.116 in total) |

| Case | Request | What went wrong |
|---|---|---|
| 37 | jain food, gluten free | nothing in the cart although the city has it |
| X5 | one chilli paneer | the cart still has paneer, or is empty |
