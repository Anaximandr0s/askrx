## Summary

<!-- What problem does this change solve? -->

## Changes

<!-- List the main changes and any user-visible behaviour differences. -->

## Verification

- [ ] `pre-commit run --all-files` passes.
- [ ] `docker compose run --rm --no-deps -v "$PWD:/app" backend python -m pytest -q` passes.
- [ ] UI changes were checked in Light and Dark modes, and in Presentation mode when relevant.

```text
paste the commands and results here
```

## Checklist

- [ ] Seed data remains deterministic and API compatibility is preserved.
- [ ] No secrets, `.env` files, real patient data, raw `.webm` recordings, or `docs/demo/*.mp4` are included.
- [ ] Docs, screenshots, or changelog were updated when behaviour changed.
- [ ] The change is focused and keeps unrelated refactors out.
