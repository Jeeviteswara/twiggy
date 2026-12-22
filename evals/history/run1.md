# Run 1: first full run

Checked by hand afterwards: X5 is counted as a pass here but should not be. Genie swapped Chilli Paneer for another Chilli Paneer, and the check only looked at the spice level. The check is stricter from run 2 on.

Model: `gemini-3.5-flash-lite, gemini-3.1-flash-lite`. Run on 23 Dec 2026.

| Measure | Result |
|---|---|
| Task success | 37 of 45 (82%) |
| Cases with a constraint violation | 0 |
| Cases that could not run (model errors) | 0 |
| Average tool calls per case | 2.0 |
| Time per message | median 4.2s, slowest 5% from 11.7s |
| Tokens per case | 7,319 in, 94 out |
| Cost per case at the paid rate | $0.0024 ($0.109 in total) |

| Case | Request | What went wrong |
|---|---|---|
| 9 | jain food, gluten free | nothing in the cart although the city has it |
| 13 | a dessert under 150 | nothing in the cart although the city has it |
| 14 | a vegetarian dinner without dairy under 350 | nothing in the cart although the city has it |
| 16 | jain food, gluten free | nothing in the cart although the city has it |
| 23 | jain food, gluten free | nothing in the cart although the city has it |
| 30 | jain food, gluten free | nothing in the cart although the city has it |
| 35 | a vegetarian dinner without dairy under 350 | nothing in the cart although the city has it |
| 37 | jain food, gluten free | nothing in the cart although the city has it |
