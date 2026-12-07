---
name: extract-table
description: Extract structured rows from a table, search result list or card grid.
when_to_use: The task asks for data from a table, search results, a catalogue or a list of items.
steps:
  - Scroll to the table and confirm the column headers from the snapshot.
  - Note the pagination control and process one page at a time.
  - Extract each row as a list of values; use extract_text on a precise element when the page text is noisy.
  - Save intermediate results with remember so a later step or session can reuse them.
  - Continue to the next page only while new rows appear; stop on repeats or an empty page.
  - Return the collected rows in the finish summary, not a description of the process.
---

# Extract a table

## Steps

1. Scroll to the table and confirm the column headers from the snapshot.
2. Note the pagination control and process one page at a time.
3. Extract each row as a list of values; use extract_text on a precise element when the page text is noisy.
4. Save intermediate results with remember so a later step or session can reuse them.
5. Continue to the next page only while new rows appear; stop on repeats or an empty page.
6. Return the collected rows in the finish summary, not a description of the process.
