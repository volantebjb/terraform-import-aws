# Inventory classification

- Account: `123456789012`
- Discovered: 2024-12-30T09:00:00+00:00
- Classified: 2024-12-30T12:00:00+00:00 (window: 90 days)

| Kind | Status | Count |
|---|---|---|
| bucket | EMPTY | 1 |
| bucket | HAS_OBJECTS | 1 |
| group | EMPTY | 1 |
| group | HAS_MEMBERS | 1 |
| instance_profile | IN_USE | 1 |
| instance_profile | ROLE_NOT_USED | 1 |
| policy | ATTACHED | 1 |
| policy | ATTACHED_TO_UNUSED | 1 |
| policy | NOT_ATTACHED | 1 |
| role | NEW | 1 |
| role | NOT_USED | 1 |
| role | STALE | 1 |
| role | USED | 1 |
| user | USED | 1 |

## Cleanup candidates (4)

- `policy:unused-policy`: not attached to anything
- `role:legacy-etl`: no use in the last 400 days (IAM keeps role use for 400 days)
- `policy:etl-only`: attached only to 1 not used role(s)
- `instance_profile:legacy-etl`: its role is not used

## S3 findings

- `eu-public-site`: no public access block; versioning is not enabled; no lifecycle rules; bucket policy allows any principal with no condition
