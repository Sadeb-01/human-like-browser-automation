---
name: login
description: Sign in to a site with credentials provided in the task.
when_to_use: A login form is visible, or the page redirects to a sign-in screen.
steps:
  - Locate the email or username field, the password field and the submit button in the snapshot.
  - Type the credentials exactly as given; never invent or guess them.
  - Click submit and wait for navigation, then re-snapshot to check the result.
  - If a one-time code, CAPTCHA or 2FA prompt appears, call ask_human and stop.
  - Confirm success by finding a logout link, account menu or the expected destination page.
  - If login fails, report the on-screen error message verbatim instead of retrying blindly.
---

# Login

Credential entry is the highest-risk step in any run: a wrong password can lock
an account, and a retry loop can trigger a security alert. This skill exists to
make the agent deliberate about it.

## Steps

1. Locate the email or username field, the password field and the submit button in the snapshot.
2. Type the credentials exactly as given; never invent or guess them.
3. Click submit and wait for navigation, then re-snapshot to check the result.
4. If a one-time code, CAPTCHA or 2FA prompt appears, call ask_human and stop.
5. Confirm success by finding a logout link, account menu or the expected destination page.
6. If login fails, report the on-screen error message verbatim instead of retrying blindly.
