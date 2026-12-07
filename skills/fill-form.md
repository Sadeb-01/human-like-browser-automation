---
name: fill-form
description: Complete a multi-field form accurately and submit it.
when_to_use: The page shows a form with labelled inputs, selects or checkboxes.
steps:
  - Map every visible field to a value from the task before typing anything.
  - Fill text fields one at a time, re-snapshotting when the form re-renders.
  - Use select_option for dropdowns instead of typing into them.
  - Leave optional fields empty unless the task supplies a value.
  - Check the filled values in the snapshot, then submit.
  - Confirm the success message or validation errors before calling finish.
---

# Fill a form

## Steps

1. Map every visible field to a value from the task before typing anything.
2. Fill text fields one at a time, re-snapshotting when the form re-renders.
3. Use select_option for dropdowns instead of typing into them.
4. Leave optional fields empty unless the task supplies a value.
5. Check the filled values in the snapshot, then submit.
6. Confirm the success message or validation errors before calling finish.
