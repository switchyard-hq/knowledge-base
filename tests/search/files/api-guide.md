# Public API guide

## Limits

Each customer may send 100 requests a second. Above that, the API answers 429 with a Retry-After header.

## Paging through results

A list returns 50 items at a time. Pass the cursor from the last answer to get the next ones.

## Webhooks

We retry a webhook that fails for 24 hours, waiting longer each time. Check the X-Signature-256 header before trusting one.

## Versions

A version of the API is supported for eighteen months after its successor comes out. Name the version in the Api-Version header.

## Trying it out

The sandbox at the test address behaves like production with made-up data, which is erased every night.

## Repeating a request safely

Send an Idempotency-Key header with every payment. A second request with the same key returns the first one's answer.
