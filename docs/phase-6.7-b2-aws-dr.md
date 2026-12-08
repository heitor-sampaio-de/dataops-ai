# Phase 6.7-B.2.1 AWS disaster recovery storage

The operator approved the `dataopsai` account in `us-east-1` as an
independent destination for DataOps AI's Cloudflare R2 and local RustFS
data. The source systems and Mac Mini stable deployment are separate from
this AWS stack. This phase qualifies storage and identity controls for an
isolated synthetic backup pipeline. A full independent restore still
requires a separately authorized PostgreSQL and lake catalog drill.

## Architecture and deployment

- Stack `dataops-ai-disaster-recovery`, region `us-east-1`.
- The operator bootstraps the dedicated CloudFormation service role
  `dataops-ai-disaster-recovery-deployment` with CloudFormation-only trust
  and the [execution policy](../infra/proposals/dr-execution-policy.json).
  The policy scopes S3 and IAM to this stack's named resources, KMS
  creation and management to the project tags, and Budgets to the approved
  names. The existing operator identity supplied the bootstrap authority.
- The [template](../infra/proposals/independent-backup.yaml) provisions a
  private bucket with S3 Object Ownership, all four public-access blocks,
  versioning, 30-day Object Lock in compliance mode, one rotating KMS key
  and dedicated backup writer and restore reader roles. Both roles trust
  the approved operator for synthetic qualification. Each role uses its
  own short-lived session and resource-scoped inline policy.
- S3 denies non-TLS requests and requires the dedicated SSE-KMS key
  and an explicit `If-None-Match: *` under `snapshots/`. The key policy
  allows wrapping through S3 to the writer and unwrapping through S3 to
  the reader, bound to this bucket's snapshot encryption context.
  The deployment role administers the key policy. Root policy recovery is
  covered separately. Do not schedule key deletion while backups depend
  on it.
- Monthly account budget is USD 5 with an actual-spend email alert.
  Notifications can lag usage and do not enforce a spending cap.

## Operating procedure

1. Verify STS identifies the dedicated account and select `us-east-1`.
   Confirm the stack status, tags, execution role and template version.
   Use a reviewed change set for updates. Stop if the bucket or key would
   be replaced. Keep the execution role restricted and control access to
   stack updates because CloudFormation reuses that role.
2. For an authorized synthetic run, capture a consistent database and
   catalog cutoff. Encrypt the backup locally before transmission.
   Retain the application decryption key separately from the data. A
   different application-key policy is needed for an independent restore.
3. Assume the writer role with short-lived credentials. Use a single-part
   upload with checksum, the dedicated KMS key ARN, and
   `If-None-Match: *`. Record the key, S3 version ID, SHA-256 and retention
   time in the encrypted backup inventory. Treat 412 as a collision and
   reconcile the existing receipt. Do not retry as an unconditional put.
4. Assume the restore role independently. Fetch the exact version by ID,
   verify the ciphertext checksum before decryption, and validate the
   authenticated plaintext. Restore databases only into disposable
   infrastructure during future qualification.
5. Confirm the backup cutoff, recovered migration revision, catalog
   manifests, checkpoints and object reconciliation in the full drill.
   Start RTO timing at restore initiation and end at an authenticated
   recovered query. Measure RPO from the newest committed source cutoff
   to the latest validated restored cutoff.

The retained bucket and key survive stack deletion. Individual compliance
versions remain locked until expiration. Changing default retention does
not shorten an existing version's lock. Expired versions continue to
incur storage costs until removed through a separately reviewed retention
process. Budget and deployment administration roles must be managed
separately from the reader and writer.

## Cost model

For 10 GB of total retained Standard versions, 10,000 PUTs, 10,000 GETs,
one customer-managed KMS key and 20,000 cryptographic requests, the
pre-free-tier estimate is USD 1.344/month. Components are USD 0.23
storage, USD 0.054 S3 requests, USD 1.00 key and USD 0.06 KMS requests.
Retention growth, transfer, future key rotations and tax can increase
costs. The budget is configured for notifications only.
[S3 pricing](https://aws.amazon.com/s3/pricing/) ·
[KMS pricing](https://aws.amazon.com/kms/pricing/) ·
[AWS Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/).

## Deployment and qualification evidence

CloudFormation reached `UPDATE_COMPLETE` after applying the final scoped
KMS policy and USD 5 alert. The update preserved the bucket and KMS key.
The deployment, writer and reader roles have no attached managed policies.
AWS Budgets showed one USD 5 monthly budget with an actual-spend notification
at 100% and the approved email subscriber. Notification delivery was not
tested by incurring spend.

| Item | Verified value |
| --- | --- |
| Stack | `dataops-ai-disaster-recovery` |
| Bucket | `dataops-ai-dr-053598201002-us-east-1` |
| Synthetic object | `snapshots/qualification/af54124ecb6341bcb8ecd7170217484c.aesgcm` |
| Version ID | `3JLeLUJK8t6ewd51olo9gooLgZd8Oj0q` |
| Ciphertext SHA-256 | `3bae7d95e29e1a9954e4af6b23536183654eaa44402cedd5ffa9aa8252b2c6f3` |
| KMS key ARN | `arn:aws:kms:us-east-1:053598201002:key/d3858849-7d37-499e-875d-7f06e1686fc4` |
| Retained until | `2027-01-07T11:35:37.383Z`, COMPLIANCE |
| Payload and timing | 57 ciphertext bytes, 599 ms upload, 476 ms exact-version download |

The reader verified the exact S3 version, SHA-256 and plaintext integrity
while the synthetic application key was held in memory. One object version
remained after the tests. The disposable application key was not retained.

S3 returned 403 for unsigned HTTPS and HTTP access, writer reads, writer
deletion of the retained version, reader writes, writes missing the
conditional header and writes requesting the wrong encryption algorithm.
Duplicate conditional PUT returned 412. An invalid KMS key was rejected
with `KMS.NotFoundException`. Direct KMS data-key creation from the
writer was rejected with `AccessDeniedException`. The live bucket policy
explicitly denied non-TLS transport. No signed credentials were sent over
HTTP. Compliance retention was verified on the exact version and the
delete test used the writer only. No retention bypass was attempted.

The combined suite passed 320 tests with four optional live fixtures
skipped. Ruff, mypy, JavaScript syntax, cfn-lint and Git checks passed.
All 12 stable security checks passed. The Mac Mini remained at `3ce08c2`
and GitHub main remained at `8353d50`.

`READY_FOR_DR_BACKUP_PIPELINE` applies to the isolated synthetic pipeline.
`OPERATIONAL_READY=NOT_READY`. The full independent database and catalog
restore remains pending. RPO and RTO remain unmeasured.
