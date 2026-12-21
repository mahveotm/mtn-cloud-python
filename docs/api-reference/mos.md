# MTN Object Storage

Install `mtn-cloud[mos]` to use direct S3-compatible storage. Use [storage buckets](storage-buckets.md) to register a store in the MTN console.

## Verify the storage account

Pin the trusted HTTPS origin in `MTN_MOS_ENDPOINT`. Provide both `MTN_MOS_ACCESS_KEY` and `MTN_MOS_SECRET_KEY` or omit both to discover a single matching MOS credential pair in tenant Cypher. With Cypher the supplied endpoint must also match the public or private endpoint in that credential group.

```python
from mtn_cloud import MTNCloud

with MTNCloud() as cloud, cloud.mos.connect() as mos:
    inventory = mos.access()
    print(inventory.owner_sha256, inventory.buckets)
```

`cloud.mos.discover()` checks the signed bucket inventory and returns `MOSAccess` or `None` when no credentials are available. Misconfiguration and failed verification raise exceptions. A successful inventory does not establish permission to write a bucket.

`connect` also accepts `endpoint`, `access_key`, `secret_key` and a previously approved `expected_owner_sha256`. The session checks the owner on every inventory page and compares bucket visibility with membership. Direct storage calls use separate S3 credentials.

## Manage one dedicated key

Creating a bucket and uploading objects can incur charges. Use a unique bucket and a key managed by only one writer. The SDK limits content to 16 MiB and verifies actual bytes with SHA-256.

```python
with cloud.mos.connect(expected_owner_sha256=approved_owner) as mos:
    mos.create_bucket(bucket)
    saved = mos.put_object(bucket, "reports/daily.txt", b"first report")
    updated = mos.put_object(
        bucket, "reports/daily.txt", b"second report",
        previous=saved, exclusive_writer=True,
    )
    print(updated.sha256)
```

`get_object(bucket, key)` reads the bytes and returns a comparison record, or `None` for a missing key. It excludes the content. Updates and `delete_object(updated, exclusive_writer=True)` recheck the endpoint, owner, key, ETag and digest. Stop on an unexpected change. Serialize writes externally because a gateway may accept stale conditional headers.

`delete_bucket(bucket)` requires a confirmed empty bucket. It never purges objects. Use `bucket_exists(bucket)` to reconcile interrupted operations before retrying.

## Upload a pinned local file

Use `mos.upload_file(bucket, "reports/daily.txt", path, sha256=expected_digest)` with the expected lowercase SHA-256 of the approved bytes. The SDK reads at most 16 MiB plus one byte to detect oversize files. Each slash-separated key segment must begin with an ASCII letter, digit, hyphen or underscore. Later characters can also include dots. The same `previous` and `exclusive_writer` checks as `put_object` apply.
