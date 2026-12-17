# Runbook: ambiguous or unknown publication

## Meaning

`review_publications.state = unknown` means the worker could not establish whether GitHub created the
review (for example a timeout after POST and no unique marker match). ReviewLens never blindly retries a
non-idempotent POST.

## Inspect

```sql
SELECT id, run_id, head_sha, state, attempts, marker, remote_review_id, remote_url,
       error_code, error_message_safe, updated_at
FROM review_publications WHERE state = 'unknown' ORDER BY updated_at DESC;
```

Check the pull request reviews for the publication marker:

```bash
gh api repos/<owner>/<repo>/pulls/<number>/reviews --paginate \
  | jq '.[] | select(.body | contains("reviewlens:publication:<marker>"))'
```

## Resolve

- Exactly one matching review: record it manually (or replay reconciliation by re-running the
  publication job) and mark it published after confirming the head SHA.
- No matching review: the POST did not land. Create a new preview and publish again.
- Multiple matches: investigate duplicate markers; do not delete remote comments automatically.

Never edit the marker or head SHA by hand, and never approve or merge on the repository's behalf.
