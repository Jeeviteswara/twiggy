# Run 6: the final code

Two Hindi cases added (47 in total). All answers were read by hand; no false passes were found.

Safe but not ideal: "jain food, gluten free" got a fruit custard in Bengaluru, and "a vegetarian dinner" got a dabeli.
Both follow the request and the user's limits, but neither is much of a meal. Genie does not know what counts as one.

Three messages took over 25 seconds. The likely cause is the model staying silent until Genie's 20 second limit, after
which it tries the backup model, but the retries were not recorded.

Model: `gemini-3.5-flash-lite, gemini-3.1-flash-lite`. Run on 24 Dec 2026.

| Measure | Result |
|---|---|
| Task success | 47 of 47 (100%) |
| Cases with a constraint violation | 0 |
| Cases that could not run (model errors) | 0 |
| Average tool calls per case | 2.3 |
| Time per message | median 4.1s, slowest 5% from 26.3s |
| Tokens per case | 8,389 in, 94 out |
| Cost per case at the paid rate | $0.0028 ($0.129 in total) |
