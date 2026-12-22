---
description: Django migrations
paths: ["src/webhooks/migrations/**"]
---

- Generate a migration with `make migrations` and read it before committing: a rename answered wrongly becomes a drop and an add.
- Never edit a migration that is already on `main`; add a new one.
